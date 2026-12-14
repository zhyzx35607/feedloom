#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"
export TMPDIR="${TMPDIR:-/tmp}"

exec python3 - "$ROOT" <<'PY'
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from playwright.sync_api import sync_playwright


ROOT = Path(sys.argv[1])
TMP_ROOT = Path(os.environ["TMPDIR"])
TMP_ROOT.mkdir(parents=True, exist_ok=True)
ARTIFACTS = Path(tempfile.mkdtemp(prefix="feedloom-keyword-mute-", dir=TMP_ROOT))
LOG_PATH = ARTIFACTS / "smoke.log"
WEB_LOG_PATH = ARTIFACTS / "web.log"
ERRORS_PATH = ARTIFACTS / "browser-errors.json"
EVENTS: list[str] = []


def record(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    EVENTS.append(line)
    LOG_PATH.write_text("\n".join(EVENTS) + "\n", encoding="utf-8")
    print(message, flush=True)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def make_feed_server():
    items = {
        "/first.xml": [
            ("甲站限时优惠", "first-offer"),
            ("甲站产品更新", "first-update"),
        ],
        "/second.xml": [
            ("乙站优惠指南", "second-offer"),
            ("乙站社区动态", "second-news"),
        ],
    }
    server_ref: dict[str, ThreadingHTTPServer] = {}

    def make_rss(path: str) -> bytes:
        server = server_ref["server"]
        title = "甲站" if path == "/first.xml" else "乙站"
        origin = f"http://127.0.0.1:{server.server_port}"
        root = ElementTree.Element("rss", {"version": "2.0"})
        channel = ElementTree.SubElement(root, "channel")
        ElementTree.SubElement(channel, "title").text = title
        ElementTree.SubElement(channel, "link").text = origin + "/"
        for article_title, slug in items[path]:
            item = ElementTree.SubElement(channel, "item")
            ElementTree.SubElement(item, "title").text = article_title
            ElementTree.SubElement(item, "link").text = origin + "/article/" + slug
            ElementTree.SubElement(item, "description").text = "來自本地 RSS 服務的樣例文章。"
        return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            path = self.path.split("?", 1)[0]
            if path in items:
                document = make_rss(path)
                content_type = "application/rss+xml; charset=utf-8"
            elif path.startswith("/article/"):
                document = f"<html><body>原文 {path}</body></html>".encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    server_ref["server"] = server
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, items


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned HTTP {error.code}: {body}") from error


def start_web(database: Path, port: int, log) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "feedloom",
            "--db",
            str(database),
            "web",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def wait_for_web(process: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 20
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Feedloom web exited with status {process.returncode}; see {WEB_LOG_PATH}")
        try:
            payload = request_json(base_url, "/api/feeds")
            require(isinstance(payload.get("feeds"), list), "Web readiness returned invalid feeds data")
            return
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom web failed to start ({last_error}); see {WEB_LOG_PATH}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def wait_for(predicate, message: str, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, URLError) as error:
            last_error = error
        time.sleep(0.1)
    suffix = f" (last request error: {last_error})" if last_error else ""
    raise RuntimeError(message + suffix)


def capture_browser_errors(page, errors: dict[str, list[str]]) -> None:
    page.on("pageerror", lambda error: errors["pageerror"].append(str(error)))

    def capture_console(message) -> None:
        if message.type == "error":
            errors["console.error"].append(message.text)

    def capture_response(response) -> None:
        if response.status >= 500:
            errors["http_5xx"].append(f"HTTP {response.status} {response.url}")

    page.on("console", capture_console)
    page.on("response", capture_response)


def article_titles(base_url: str, path: str = "/api/articles") -> set[str]:
    return {article["title"] for article in request_json(base_url, path)["articles"]}


def muted_titles(base_url: str) -> set[str]:
    return {article["title"] for article in request_json(base_url, "/api/muted-articles")["articles"]}


def require_hidden_count(base_url: str, page, count: int) -> None:
    rules = request_json(base_url, "/api/mute-rules")["rules"]
    require(len(rules) == 1 and rules[0].get("hidden_count") == count,
            f"Expected one mute rule hiding {count} articles, got {rules}")
    row = page.locator("#muteRules .mute-rule-row")
    wait_for(
        lambda: row.is_visible() and f"当前隐藏：{count} 篇" in row.inner_text(),
        f"Mute-rule UI did not show a hidden count of {count}",
    )


def find_article(base_url: str, title: str) -> dict | None:
    visible = request_json(base_url, "/api/articles")["articles"]
    muted = request_json(base_url, "/api/muted-articles")["articles"]
    return next((article for article in visible + muted if article["title"] == title), None)


def require_read_favorite_state(base_url: str, title: str) -> None:
    article = find_article(base_url, title)
    require(article is not None, f"Article disappeared while checking saved state: {title}")
    require(bool(article.get("read_at")), f"Read state was lost for {title}")
    require(article.get("is_favorite") is True, f"Favorite state was lost for {title}")


feed_server = None
feed_thread = None
web_process = None
web_log = WEB_LOG_PATH.open("w", encoding="utf-8")
playwright_manager = None
playwright = None
browser = None
page = None
browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}

try:
    feed_server, feed_thread, feed_items = make_feed_server()
    with urlopen(f"http://127.0.0.1:{feed_server.server_port}/first.xml", timeout=3) as response:
        require(response.status == 200, "Local RSS fixture did not start")

    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    database = ARTIFACTS / "feedloom.json"
    web_process = start_web(database, port, web_log)
    wait_for_web(web_process, base_url)
    record(f"Feedloom started at {base_url}; artifacts: {ARTIFACTS}")

    opml = ElementTree.Element("opml", {"version": "2.0"})
    body = ElementTree.SubElement(opml, "body")
    for title, path in (("甲站", "/first.xml"), ("乙站", "/second.xml")):
        ElementTree.SubElement(
            body,
            "outline",
            {
                "type": "rss",
                "text": title,
                "xmlUrl": f"http://127.0.0.1:{feed_server.server_port}{path}",
            },
        )
    opml_path = ARTIFACTS / "feeds.opml"
    opml_path.write_bytes(ElementTree.tostring(opml, encoding="utf-8", xml_declaration=True))

    playwright_manager = sync_playwright()
    playwright = playwright_manager.start()
    executable = Path(
        os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or playwright.chromium.executable_path
    )
    require(
        executable.is_file() and os.access(executable, os.X_OK),
        f"Preinstalled Chromium executable not found or not executable: {executable}; set PLAYWRIGHT_CHROMIUM_EXECUTABLE",
    )
    browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
    page = browser.new_page(viewport={"width": 1440, "height": 1100})
    capture_browser_errors(page, browser_errors)
    page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
    page.goto(base_url + "/", wait_until="domcontentloaded")
    page.screenshot(path=str(ARTIFACTS / "homepage.png"), full_page=True)
    record(f"Opened homepage with cached Chromium at {executable}")

    # Import the local subscriptions through the file picker and confirmation panel.
    page.locator("#opmlFile").set_input_files(str(opml_path))
    page.locator("#opmlPanel").wait_for(state="visible", timeout=10000)
    require(page.locator("#opmlList .opml-item").count() == 2, "OPML UI preview did not show both local feeds")
    page.locator("#opmlConfirm").click()
    wait_for(
        lambda: len(request_json(base_url, "/api/feeds")["feeds"]) == 2
        and len(request_json(base_url, "/api/articles")["articles"]) == 4,
        "OPML confirmation did not import two feeds and fetch four articles",
        timeout=15,
    )
    page.locator("#opmlPanel").wait_for(state="hidden", timeout=10000)
    require(
        article_titles(base_url) == {"甲站限时优惠", "甲站产品更新", "乙站优惠指南", "乙站社区动态"},
        "OPML import fetched an unexpected article set",
    )
    page.screenshot(path=str(ARTIFACTS / "opml-imported.png"), full_page=True)
    record("OPML UI import completed: two feeds and four articles are present")

    # Give a matching article both statuses before muting it, then ensure later
    # rule changes, feed refreshes, and a process restart preserve them.
    state_article = next(
        article
        for article in request_json(base_url, "/api/articles")["articles"]
        if article["title"] == "甲站限时优惠"
    )
    request_json(
        base_url,
        "/api/digest/read",
        "POST",
        {"article_id": state_article["id"]},
    )
    favorite_result = request_json(
        base_url,
        f"/api/articles/{quote(state_article['id'], safe='')}/favorite",
        "POST",
    )
    require(favorite_result.get("is_favorite") is True, "Could not mark the matching article as a favorite")
    require_read_favorite_state(base_url, "甲站限时优惠")
    record("Marked the future mute match read and favorite")

    # Navigate and verify the actual user-facing mute editor before using it.
    page.locator("#muteRulesTab").click()
    if not page.locator("#muteRulesView").is_visible():
        page.screenshot(path=str(ARTIFACTS / "failure-mute-navigation.png"), full_page=True)
        raise RuntimeError(
            "Mute UI navigation failed: clicked #muteRulesTab, but #muteRulesView remained hidden; "
            "the browser cannot reach #muteRuleForm through the navigation tab. "
            f"See {ARTIFACTS / 'failure-mute-navigation.png'} and {WEB_LOG_PATH}."
        )
    page.locator("#muteRuleForm").wait_for(state="visible", timeout=5000)
    page.screenshot(path=str(ARTIFACTS / "mute-rules-view.png"), full_page=True)
    record("Mute-rule editor opened from #muteRulesTab")

    feeds = request_json(base_url, "/api/feeds")["feeds"]
    first_feed = next(feed for feed in feeds if feed["title"] == "甲站")
    page.locator("#muteRuleName").fill("隐藏甲站优惠")
    page.locator("#muteRuleKeyword").fill("优惠")
    page.locator("#muteRuleFeed").select_option(first_feed["id"])
    page.locator("#muteRulePreview").click()
    page.locator("#muteRuleDraftPreview").wait_for(state="visible", timeout=10000)
    require(
        page.locator("#muteRuleDraftPreview").inner_text().find("甲站限时优惠") >= 0,
        "Mute-rule UI preview did not include the matching first-feed article",
    )
    require(
        page.locator("#muteRuleDraftPreview").inner_text().find("乙站优惠指南") < 0,
        "Feed-scoped mute-rule preview included a matching article from another feed",
    )
    page.screenshot(path=str(ARTIFACTS / "mute-rule-preview.png"), full_page=True)
    page.locator("#muteRuleSave").click()
    wait_for(
        lambda: len(request_json(base_url, "/api/mute-rules")["rules"]) == 1
        and {article["title"] for article in request_json(base_url, "/api/muted-articles")["articles"]}
        == {"甲站限时优惠"},
        "Saving the mute rule did not hide the matching first-feed article",
    )
    require(
        article_titles(base_url) == {"甲站产品更新", "乙站优惠指南", "乙站社区动态"},
        "Mute rule hid an unexpected article or failed to hide its match",
    )
    page.screenshot(path=str(ARTIFACTS / "mute-rule-created.png"), full_page=True)
    require_read_favorite_state(base_url, "甲站限时优惠")
    require_hidden_count(base_url, page, 1)
    record("Saved a feed-scoped mute rule; only its matching article is hidden")

    # Expand the same rule to all subscriptions. Its preview and hidden count
    # must include the same keyword from both feeds.
    page.locator('#muteRules button[data-mute-rule-action="edit"]').click()
    page.locator("#muteRuleFeed").select_option("")
    page.locator("#muteRulePreview").click()
    page.locator("#muteRuleDraftPreview").wait_for(state="visible", timeout=10000)
    all_source_preview = page.locator("#muteRuleDraftPreview").inner_text()
    require("甲站限时优惠" in all_source_preview, "All-source preview omitted the first-feed match")
    require("乙站优惠指南" in all_source_preview, "All-source preview omitted the second-feed match")
    page.screenshot(path=str(ARTIFACTS / "mute-rule-all-sources-preview.png"), full_page=True)
    page.locator("#muteRuleSave").click()
    wait_for(
        lambda: muted_titles(base_url) == {"甲站限时优惠", "乙站优惠指南"},
        "Changing the rule to all sources did not hide the matching article from each feed",
    )
    require(
        article_titles(base_url) == {"甲站产品更新", "乙站社区动态"},
        "All-source mute rule did not hide exactly the two matching articles",
    )
    require_hidden_count(base_url, page, 2)
    page.screenshot(path=str(ARTIFACTS / "mute-rule-all-sources.png"), full_page=True)
    record("Expanded the rule to all feeds; both matching articles are hidden and counted")

    # Toggle from the browser and check that disabling and re-enabling affects
    # both feeds while retaining the saved rule.
    page.locator('#muteRules button[data-mute-rule-action="toggle"]').click()
    wait_for(
        lambda: not request_json(base_url, "/api/mute-rules")["rules"][0]["enabled"]
        and not muted_titles(base_url),
        "Disabling the all-source rule did not restore its matched articles",
    )
    require(
        article_titles(base_url) == {"甲站限时优惠", "甲站产品更新", "乙站优惠指南", "乙站社区动态"},
        "Disabling the rule did not restore articles from both feeds",
    )
    require_hidden_count(base_url, page, 0)
    page.screenshot(path=str(ARTIFACTS / "mute-rule-disabled.png"), full_page=True)
    page.locator('#muteRules button[data-mute-rule-action="toggle"]').click()
    wait_for(
        lambda: request_json(base_url, "/api/mute-rules")["rules"][0]["enabled"]
        and muted_titles(base_url) == {"甲站限时优惠", "乙站优惠指南"},
        "Re-enabling the all-source rule did not hide both matches",
    )
    require_hidden_count(base_url, page, 2)

    # Publish another matching article after the rule is active and refresh
    # through the reading page to verify it applies to future feed content.
    feed_items["/first.xml"].append(("甲站周末优惠", "first-weekend-offer"))
    page.locator("#refreshBtn").click()
    wait_for(
        lambda: "甲站周末优惠" in muted_titles(base_url),
        "A new matching article was not muted after refresh",
        timeout=15,
    )
    require(
        muted_titles(base_url) == {"甲站限时优惠", "乙站优惠指南", "甲站周末优惠"},
        "The all-source rule produced an unexpected set of muted articles after refresh",
    )
    require_hidden_count(base_url, page, 3)
    page.screenshot(path=str(ARTIFACTS / "new-article-muted.png"), full_page=True)
    require_read_favorite_state(base_url, "甲站限时优惠")
    record("A later browser refresh applied the all-source rule to a new matching article")

    # Restore one article through the actual muted-articles view. The exception
    # is temporary and scoped to this rule; other matches remain hidden.
    page.locator("#mutedArticlesTab").click()
    require(
        page.locator("#mutedArticlesView").is_visible(),
        "Muted-article navigation failed: clicked #mutedArticlesTab, but #mutedArticlesView remained hidden",
    )
    first_match = page.locator("#mutedArticles article").filter(has_text="甲站限时优惠")
    first_match.locator("button[data-restore-article]").click()
    wait_for(
        lambda: "甲站限时优惠" in article_titles(base_url)
        and muted_titles(base_url) == {"乙站优惠指南", "甲站周末优惠"},
        "Restore action did not return one article while keeping other matches muted",
    )
    page.screenshot(path=str(ARTIFACTS / "muted-article-restored.png"), full_page=True)
    require_read_favorite_state(base_url, "甲站限时优惠")
    page.locator("#muteRulesTab").click()
    require_hidden_count(base_url, page, 2)
    record("Restored one article from the browser; the remaining matches stay hidden")

    # Restart while the rule remains enabled and two articles remain hidden.
    # The next deletion is intentionally performed only after this persistence
    # check, through the browser's rule-management control.
    stop_web(web_process)
    web_process = start_web(database, port, web_log)
    wait_for_web(web_process, base_url)
    rules_after_restart = request_json(base_url, "/api/mute-rules")["rules"]
    require(len(rules_after_restart) == 1 and rules_after_restart[0]["enabled"],
            "Enabled mute rule was not retained after web restart")
    require(muted_titles(base_url) == {"乙站优惠指南", "甲站周末优惠"},
            "Restart did not retain the hidden articles and temporary restore exception")
    require_read_favorite_state(base_url, "甲站限时优惠")
    page.goto(base_url + "/", wait_until="domcontentloaded")
    page.locator("#muteRulesTab").click()
    require_hidden_count(base_url, page, 2)
    page.screenshot(path=str(ARTIFACTS / "rule-after-restart.png"), full_page=True)
    record("Restart retained the enabled rule, hidden articles, restore exception, and saved states")

    # Delete the rule after restart through the browser. Every matching article,
    # including the one temporarily restored earlier, should be visible again.
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator('#muteRules button[data-mute-rule-action="delete"]').click()
    wait_for(
        lambda: not request_json(base_url, "/api/mute-rules")["rules"]
        and not muted_titles(base_url),
        "Deleting the rule after restart did not restore all articles",
    )
    require(
        article_titles(base_url)
        == {"甲站限时优惠", "甲站产品更新", "甲站周末优惠", "乙站优惠指南", "乙站社区动态"},
        "Deleting the rule after restart did not restore the full article set",
    )
    require_read_favorite_state(base_url, "甲站限时优惠")
    page.screenshot(path=str(ARTIFACTS / "mute-rule-deleted.png"), full_page=True)
    record("Deleted the rule after restart; all articles returned without changing saved states")

    # A final process restart proves both the rule deletion and article states
    # were persisted in the application's local store.
    stop_web(web_process)
    web_process = start_web(database, port, web_log)
    wait_for_web(web_process, base_url)
    require(not request_json(base_url, "/api/mute-rules")["rules"], "Deleted mute rule returned after web restart")
    require(not muted_titles(base_url), "Deleted rule muted articles again after web restart")
    require(
        article_titles(base_url)
        == {"甲站限时优惠", "甲站产品更新", "甲站周末优惠", "乙站优惠指南", "乙站社区动态"},
        "Final restart did not retain the full, unmuted article set",
    )
    require_read_favorite_state(base_url, "甲站限时优惠")
    page.goto(base_url + "/", wait_until="domcontentloaded")
    page.screenshot(path=str(ARTIFACTS / "after-restart.png"), full_page=True)
    record("Final restart retained rule deletion, article visibility, and read/favorite state")

    captured = {name: values for name, values in browser_errors.items() if values}
    ERRORS_PATH.write_text(json.dumps(captured, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    require(not captured, f"Browser reported errors: {captured}")
    record("Keyword mute browser smoke passed: OPML, source/all-source scope, preview, refresh, restore, restart, delete")
except Exception as error:
    if page is not None:
        try:
            page.screenshot(path=str(ARTIFACTS / "failure.png"), full_page=True)
        except Exception:
            pass
    ERRORS_PATH.write_text(json.dumps(browser_errors, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failure = f"Failure: {type(error).__name__}: {error}\nArtifacts: {ARTIFACTS}\n"
    (ARTIFACTS / "failure.txt").write_text(failure + traceback.format_exc(), encoding="utf-8")
    record(f"{type(error).__name__}: {error}")
    print(f"Artifacts: {ARTIFACTS}", file=sys.stderr, flush=True)
    raise
finally:
    try:
        if browser is not None:
            browser.close()
    finally:
        try:
            if playwright is not None:
                playwright.stop()
        finally:
            stop_web(web_process)
            if feed_server is not None:
                feed_server.shutdown()
                feed_server.server_close()
            if feed_thread is not None:
                feed_thread.join(timeout=2)
            web_log.close()
            if not (ARTIFACTS / "failure.txt").exists():
                print(f"Artifacts: {ARTIFACTS}", flush=True)
PY
