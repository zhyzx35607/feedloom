#!/usr/bin/env python3
"""Exercise saved topic views through the Feedloom browser UI."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FEED_A_TITLE = "主题视图烟测来源 A"
FEED_B_TITLE = "主题视图烟测来源 B"
TOPIC_VIEW_NAME = "Solar in source A"
KEYWORD = "solar"
INITIAL_MATCH_TITLE = "Solar panels: initial match"
INITIAL_SOURCE_MISMATCH_TITLE = "Solar community report"
INITIAL_KEYWORD_MISMATCH_TITLE = "Weather outlook"
INITIAL_NEITHER_MATCH_TITLE = "Community calendar"
NEW_MATCH_TITLE = "Solar wind bulletin"
NEW_SOURCE_MISMATCH_TITLE = "Solar outage in source B"
NEW_KEYWORD_MISMATCH_TITLE = "Groundwater update"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"Screenshot was not saved: {path}")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def make_feed_server(feed_title: str, entries: list[tuple[str, str, str]]):
    state = {"entries": list(entries)}

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = feed_title
            ElementTree.SubElement(channel, "link").text = origin + "/site"
            published = format_datetime(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
            for slug, title, summary in state["entries"]:
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = title
                ElementTree.SubElement(item, "link").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "guid").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "description").text = summary
                ElementTree.SubElement(item, "pubDate").text = published
            document = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, state


def write_opml(path: Path, feed_a_url: str, feed_b_url: str) -> None:
    root = ElementTree.Element("opml", {"version": "2.0"})
    body = ElementTree.SubElement(root, "body")
    ElementTree.SubElement(
        body,
        "outline",
        {"type": "rss", "text": FEED_A_TITLE, "xmlUrl": feed_a_url},
    )
    ElementTree.SubElement(
        body,
        "outline",
        {"type": "rss", "text": FEED_B_TITLE, "xmlUrl": feed_b_url},
    )
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def request_json(base_url: str, path: str) -> dict:
    try:
        with urlopen(base_url + path, timeout=5) as response:
            require(response.status == 200, f"GET {path} returned HTTP {response.status}")
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} returned HTTP {error.code}: {body}") from error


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


def wait_for_web(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    last_error: OSError | URLError | RuntimeError | None = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom web exited with status {process.returncode}")
        try:
            result = request_json(base_url, "/api/feeds")
            require(isinstance(result.get("feeds"), list), "Feedloom readiness response is invalid")
            return
        except (OSError, URLError, RuntimeError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom web failed to start: {last_error}; see {log_path}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def capture_browser_errors(page, errors: dict[str, list[str]]) -> None:
    page.on("pageerror", lambda error: errors["pageerror"].append(str(error)))
    page.on(
        "console",
        lambda message: errors["console.error"].append(message.text)
        if message.type == "error"
        else None,
    )
    page.on(
        "response",
        lambda response: errors["http_5xx"].append(f"HTTP {response.status} {response.url}")
        if response.status >= 500
        else None,
    )


def require_browser_clean(errors: dict[str, list[str]]) -> None:
    captured = {phase: values for phase, values in errors.items() if values}
    require(not captured, f"Browser reported errors: {captured}")


def article_titles(page) -> list[str]:
    return [title.strip() for title in page.locator("#articles .article h2").all_text_contents()]


def require_article_titles(page, expected: set[str], message: str) -> None:
    page.wait_for_function(
        "expected => { const titles = [...document.querySelectorAll('#articles .article h2')]"
        ".map(node => node.textContent.trim()).sort(); return JSON.stringify(titles) === "
        "JSON.stringify([...expected].sort()); }",
        arg=sorted(expected),
    )
    actual = set(article_titles(page))
    require(actual == expected, f"{message}: expected {sorted(expected)}, got {sorted(actual)}")


def saved_views_text(page) -> str:
    control = page.locator("#topicViews")
    return control.evaluate(
        "element => element.tagName === 'SELECT' "
        "? [...element.options].map(option => option.textContent).join(' ') "
        ": (element.innerText || element.textContent || '')"
    )


def select_topic_view(page, name: str) -> None:
    control = page.locator("#topicViews")
    control.wait_for(state="visible")
    tag_name = control.evaluate("element => element.tagName")
    if tag_name == "SELECT":
        control.select_option(label=name)
    else:
        named_control = control.get_by_text(name, exact=True)
        if named_control.count():
            named_control.first.click()
        else:
            page.get_by_text(name, exact=True).click()
    page.wait_for_function(
        "name => { const element = document.querySelector('#activeTopicView'); "
        "if (!element) return false; const text = element.value || element.innerText || "
        "element.textContent || ''; return text.includes(name) && !element.hidden; }",
        arg=name,
    )


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "This smoke test requires the Playwright Python package and Chromium; install Playwright "
            "and set PLAYWRIGHT_CHROMIUM_EXECUTABLE to an installed browser if needed."
        ) from error

    print(f"Artifacts: {artifacts}", flush=True)
    database = artifacts / "feedloom.json"
    opml_path = artifacts / "topic-view-feeds.opml"
    log_path = artifacts / "web.log"
    web_log = log_path.open("a", encoding="utf-8")
    feed_servers = []
    web_process = None
    page = None
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    browser_requests: list[str] = []

    try:
        server_a, thread_a, feed_a_state = make_feed_server(
            FEED_A_TITLE,
            [
                ("initial-match", INITIAL_MATCH_TITLE, "Solar panels are expanding in the region."),
                ("weather-outlook", INITIAL_KEYWORD_MISMATCH_TITLE, "A weather report without the selected keyword."),
            ],
        )
        server_b, thread_b, feed_b_state = make_feed_server(
            FEED_B_TITLE,
            [
                ("community-report", INITIAL_SOURCE_MISMATCH_TITLE, "A solar report from a different source."),
                ("calendar", INITIAL_NEITHER_MATCH_TITLE, "Events and dates for the community."),
            ],
        )
        feed_servers.extend([(server_a, thread_a), (server_b, thread_b)])
        feed_a_url = f"http://127.0.0.1:{server_a.server_port}/feed.xml"
        feed_b_url = f"http://127.0.0.1:{server_b.server_port}/feed.xml"
        write_opml(opml_path, feed_a_url, feed_b_url)

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"

        def boot_web() -> subprocess.Popen:
            process = start_web(database, port, web_log)
            wait_for_web(process, base_url, log_path)
            return process

        web_process = boot_web()

        with sync_playwright() as playwright:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path
                )
            )
            require(executable.is_file(), f"Could not find Chromium executable: {executable}")
            browser_home = artifacts / "browser-home"
            browser_home.mkdir(parents=True, exist_ok=True)
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(executable),
                env={
                    **os.environ,
                    "HOME": str(browser_home),
                    "XDG_CONFIG_HOME": str(browser_home / ".config"),
                },
            )
            try:
                context = browser.new_context(viewport={"width": 1365, "height": 1000})
                page = context.new_page()
                capture_browser_errors(page, browser_errors)
                page.on("request", lambda request: browser_requests.append(request.url))
                page.goto(base_url + "/", wait_until="networkidle")

                page.locator("#opmlImportBtn").click()
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/opml/preview"
                    and response.request.method == "POST"
                ) as preview_response:
                    page.locator("#opmlFile").set_input_files(str(opml_path))
                require(preview_response.value.status == 200, "OPML preview should return HTTP 200")
                page.locator("#opmlPanel").wait_for(state="visible")
                require("2 个可新增" in page.locator("#opmlSummary").inner_text(), "OPML should preview both local feeds")
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/opml/import"
                    and response.request.method == "POST"
                ) as import_response:
                    page.locator("#opmlConfirm").click()
                require(import_response.value.status == 200, "OPML import should return HTTP 200")
                page.wait_for_function(
                    "() => document.querySelector('#notice')?.textContent.includes('成功新增 2 个')"
                )
                require(request_json(base_url, "/api/feeds").get("feeds") and not request_json(
                    base_url, "/api/articles"
                ).get("articles"), "Imported feeds should not fetch articles before refresh")
                capture_screenshot(page, artifacts / "topic-view-after-import.png")

                with page.expect_response(
                    lambda response: response.url == base_url + "/api/refresh"
                    and response.request.method == "POST"
                ) as initial_refresh:
                    page.locator("#refreshBtn").click()
                require(initial_refresh.value.status == 200, "Initial feed refresh should return HTTP 200")
                initial_result = initial_refresh.value.json()
                require(
                    initial_result.get("updated") == 2
                    and initial_result.get("new_articles") == 4
                    and not initial_result.get("errors"),
                    f"Initial refresh should import four local articles: {initial_result}",
                )
                page.locator("#articlesTab").click()
                require_article_titles(
                    page,
                    {
                        INITIAL_MATCH_TITLE,
                        INITIAL_SOURCE_MISMATCH_TITLE,
                        INITIAL_KEYWORD_MISMATCH_TITLE,
                        INITIAL_NEITHER_MATCH_TITLE,
                    },
                    "The unfiltered article list should include both imported feeds",
                )

                page.locator("#feeds .feed").filter(has_text=FEED_A_TITLE).first.click()
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE, INITIAL_KEYWORD_MISMATCH_TITLE},
                    "Selecting source A should filter the article list by source",
                )
                page.locator("#search").fill(KEYWORD)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "The source and keyword conditions should narrow the article list",
                )
                page.locator("#topicViewName").fill(TOPIC_VIEW_NAME)
                page.locator("#saveTopicView").click()
                page.wait_for_function(
                    "name => document.querySelector('#topicViews') && "
                    "(document.querySelector('#topicViews').innerText || "
                    "document.querySelector('#topicViews').textContent || "
                    "[...document.querySelector('#topicViews').options || []].map(option => option.textContent).join(' ')).includes(name)",
                    arg=TOPIC_VIEW_NAME,
                )
                capture_screenshot(page, artifacts / "topic-view-saved.png")
                select_topic_view(page, TOPIC_VIEW_NAME)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "Applying the saved topic view should restore its current matches",
                )

                stop_web(web_process)
                web_process = boot_web()
                page.reload(wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "name => { const control = document.querySelector('#topicViews'); "
                    "if (!control) return false; const text = control.tagName === 'SELECT' "
                    "? [...control.options].map(option => option.textContent).join(' ') "
                    ": (control.innerText || control.textContent || ''); return text.includes(name); }",
                    arg=TOPIC_VIEW_NAME,
                )
                require(TOPIC_VIEW_NAME in saved_views_text(page), "Saved topic view name did not persist after web restart")
                select_topic_view(page, TOPIC_VIEW_NAME)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "The restarted web process should restore both saved conditions",
                )
                capture_screenshot(page, artifacts / "topic-view-after-restart.png")

                feed_a_state["entries"].extend(
                    [
                        ("new-match", NEW_MATCH_TITLE, "A new solar energy report from source A."),
                        ("new-keyword-mismatch", NEW_KEYWORD_MISMATCH_TITLE, "A new water-quality report."),
                    ]
                )
                feed_b_state["entries"].append(
                    ("new-source-mismatch", NEW_SOURCE_MISMATCH_TITLE, "A solar outage report from source B.")
                )
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/refresh"
                    and response.request.method == "POST"
                ) as next_refresh:
                    page.locator("#refreshBtn").click()
                require(next_refresh.value.status == 200, "Post-restart feed refresh should return HTTP 200")
                refreshed = next_refresh.value.json()
                require(
                    refreshed.get("updated") == 2
                    and refreshed.get("new_articles") == 3
                    and not refreshed.get("errors"),
                    f"Post-restart refresh should add three articles from local feeds: {refreshed}",
                )
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE, NEW_MATCH_TITLE},
                    "An active topic view should show only source-A articles matching the keyword after refresh",
                )
                capture_screenshot(page, artifacts / "topic-view-after-refresh.png")

                page.locator("#exitTopicView").click()
                require_article_titles(
                    page,
                    {
                        INITIAL_MATCH_TITLE,
                        INITIAL_SOURCE_MISMATCH_TITLE,
                        INITIAL_KEYWORD_MISMATCH_TITLE,
                        INITIAL_NEITHER_MATCH_TITLE,
                        NEW_MATCH_TITLE,
                        NEW_SOURCE_MISMATCH_TITLE,
                        NEW_KEYWORD_MISMATCH_TITLE,
                    },
                    "Exiting the topic view should restore the full article list",
                )
                capture_screenshot(page, artifacts / "topic-view-exited.png")

                require(
                    all(
                        urlsplit(request_url).netloc == urlsplit(base_url).netloc
                        for request_url in browser_requests
                        if urlsplit(request_url).scheme in {"http", "https"}
                    ),
                    f"Browser accessed an external address: {browser_requests}",
                )
                write_json(
                    artifacts / "browser-evidence.json",
                    {"browser_requests": browser_requests, "browser_errors": browser_errors},
                )
                require_browser_clean(browser_errors)
                context.close()
            finally:
                if browser.is_connected():
                    browser.close()

        print("Passed: imported and refreshed local RSS feeds through the browser UI.", flush=True)
        print("Passed: saved source and keyword conditions, then restored them after a real web restart.", flush=True)
        print("Passed: refresh kept only matching articles in the topic view; exit restored all articles.", flush=True)
        print(f"Screenshots, database, and logs: {artifacts}", flush=True)
        print(f"Application log: {log_path}", flush=True)
    except Exception:
        try:
            if page is not None and not page.is_closed():
                page.screenshot(path=str(artifacts / "topic-view-failure.png"), full_page=True)
        except Exception:
            pass
        raise
    finally:
        stop_web(web_process)
        for server, thread in feed_servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        web_log.close()


def main() -> int:
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="feedloom-saved-topic-view-", dir=temporary_root))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
