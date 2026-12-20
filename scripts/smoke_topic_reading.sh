#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

exec python3 - "$ROOT" <<'PY'
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from playwright.sync_api import sync_playwright


ROOT = Path(sys.argv[1])


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def make_feed_server(feed_title: str, initial_entries: list[tuple[str, str, str]]):
    state = {"entries": list(initial_entries)}

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = feed_title
            ElementTree.SubElement(channel, "link").text = (
                f"http://127.0.0.1:{self.server.server_port}/"
            )
            for slug, title, summary in state["entries"]:
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = title
                ElementTree.SubElement(item, "link").text = (
                    f"http://127.0.0.1:{self.server.server_port}/articles/{slug}"
                )
                ElementTree.SubElement(item, "description").text = summary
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


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned HTTP {error.code}: {body}") from error


def start_web(database: Path, port: int) -> subprocess.Popen:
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_for_web(process: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 20
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Feedloom web exited early with status {process.returncode}")
        try:
            with urlopen(base_url + "/api/feeds", timeout=1) as response:
                require(
                    response.status == 200,
                    f"Feedloom web readiness returned HTTP {response.status}",
                )
                payload = json.loads(response.read().decode("utf-8"))
                require(
                    isinstance(payload.get("feeds"), list),
                    "Feedloom web readiness returned an invalid feeds payload",
                )
                return
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom web failed to start; last request error: {last_error}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def topic_articles(base_url: str, search: dict) -> list[dict]:
    search_id = quote(search["id"], safe="")
    return request_json(base_url, f"/api/saved-searches/{search_id}/articles")["articles"]


def titles(articles: list[dict]) -> set[str]:
    return {article["title"] for article in articles}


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


def require_browser_clean(errors: dict[str, list[str]]) -> None:
    captured = {name: values for name, values in errors.items() if values}
    require(not captured, f"Browser reported errors: {captured}")


feed_servers = []
web_process = None
playwright_manager = None
playwright = None
browser = None
page = None
browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
try:
    server_a, thread_a, state_a = make_feed_server(
        "本地来源 A",
        [
            ("climate-outlook", "Climate outlook", "Regional temperatures"),
            ("solar-launch", "Solar panel launch", "Climate-friendly generation"),
            ("solar-storage", "Solar storage guide", "Battery systems"),
        ],
    )
    server_b, thread_b, state_b = make_feed_server(
        "本地来源 B",
        [
            ("climate-budget", "Climate budget report", "Solar investment"),
            ("community-calendar", "Community calendar", "Local events"),
        ],
    )
    feed_servers.extend([(server_a, thread_a), (server_b, thread_b)])

    with tempfile.TemporaryDirectory(prefix="feedloom-topic-reading-") as directory:
        database = Path(directory) / "feedloom.json"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"

        def boot_web() -> subprocess.Popen:
            process = start_web(database, port)
            wait_for_web(process, base_url)
            return process

        web_process = boot_web()
        with urlopen(base_url + "/", timeout=5) as response:
            require(response.status == 200, f"Feedloom homepage returned HTTP {response.status}")
            homepage = response.read().decode("utf-8")
        require(
            all(
                marker in homepage
                for marker in (
                    'aria-label="阅读导航"',
                    'id="savedSearchesTab"',
                    'id="refreshBtn"',
                    'id="topicView"',
                )
            ),
            "Feedloom homepage is missing the reading navigation, saved-search entry, refresh control, or topic view",
        )
        playwright_manager = sync_playwright()
        playwright = playwright_manager.start()
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        capture_browser_errors(page, browser_errors)
        page.goto(base_url + "/", wait_until="domcontentloaded")

        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        for title, server in (("本地来源 A", server_a), ("本地来源 B", server_b)):
            ElementTree.SubElement(
                body,
                "outline",
                {
                    "type": "rss",
                    "text": title,
                    "xmlUrl": f"http://127.0.0.1:{server.server_port}/feed.xml",
                },
            )
        preview = request_json(
            base_url,
            "/api/opml/preview",
            "POST",
            {"xml": ElementTree.tostring(opml, encoding="unicode")},
        )
        require(len(preview["feeds"]) == 2, "OPML preview did not return both local feeds")
        imported = request_json(base_url, "/api/opml/import", "POST", {"feeds": preview["feeds"]})
        require(imported.get("added") == 2, f"Expected two imported feeds, got {imported}")
        feed_by_url = {feed["url"]: feed for feed in request_json(base_url, "/api/feeds")["feeds"]}
        feed_a = feed_by_url[f"http://127.0.0.1:{server_a.server_port}/feed.xml"]
        feed_b = feed_by_url[f"http://127.0.0.1:{server_b.server_port}/feed.xml"]

        first_refresh = request_json(base_url, "/api/refresh", "POST", {})
        require(first_refresh["new_articles"] == 5, f"Expected five initial articles, got {first_refresh}")
        require(not first_refresh["errors"], f"Initial refresh had errors: {first_refresh['errors']}")

        any_a = request_json(
            base_url,
            "/api/saved-searches",
            "POST",
            {
                "name": "任一关键词 · 来源 A",
                "keywords": ["climate", "solar"],
                "keyword_mode": "any",
                "feed_ids": [feed_a["id"]],
            },
        )["search"]
        all_a = request_json(
            base_url,
            "/api/saved-searches",
            "POST",
            {
                "name": "全部关键词 · 来源 A",
                "keywords": ["climate", "solar"],
                "keyword_mode": "all",
                "feed_ids": [feed_a["id"]],
            },
        )["search"]
        all_b = request_json(
            base_url,
            "/api/saved-searches",
            "POST",
            {
                "name": "全部关键词 · 来源 B",
                "keywords": ["climate", "solar"],
                "keyword_mode": "all",
                "feed_ids": [feed_b["id"]],
            },
        )["search"]

        require(
            titles(topic_articles(base_url, any_a))
            == {"Climate outlook", "Solar panel launch", "Solar storage guide"},
            "Any-keyword matching or source-A scoping returned unexpected articles",
        )
        all_a_results = topic_articles(base_url, all_a)
        require(titles(all_a_results) == {"Solar panel launch"}, "All-keyword matching failed for source A")
        require(
            all_a_results[0]["match_evidence"]
            == [
                {"keyword": "climate", "locations": ["summary"]},
                {"keyword": "solar", "locations": ["title"]},
            ],
            f"Unexpected source-A match evidence: {all_a_results[0].get('match_evidence')}",
        )
        all_b_results = topic_articles(base_url, all_b)
        require(titles(all_b_results) == {"Climate budget report"}, "Source-B scope was not applied")
        require(
            all_b_results[0]["match_evidence"]
            == [
                {"keyword": "climate", "locations": ["title"]},
                {"keyword": "solar", "locations": ["summary"]},
            ],
            f"Unexpected source-B match evidence: {all_b_results[0].get('match_evidence')}",
        )

        state_a["entries"].append(
            ("climate-solar-grid", "Climate solar grid update", "New battery generation")
        )
        second_refresh = request_json(base_url, "/api/refresh", "POST", {})
        require(second_refresh["new_articles"] == 1, f"Expected one newly fetched article, got {second_refresh}")
        require(not second_refresh["errors"], f"Second refresh had errors: {second_refresh['errors']}")
        require(
            "Climate solar grid update" in titles(topic_articles(base_url, all_a)),
            "A newly fetched matching article did not enter the saved topic",
        )

        new_article = next(
            article
            for article in topic_articles(base_url, all_a)
            if article["title"] == "Climate solar grid update"
        )
        request_json(base_url, "/api/digest/read", "POST", {"article_id": new_article["id"]})
        favorite = request_json(
            base_url,
            f"/api/articles/{quote(new_article['id'], safe='')}/favorite",
            "POST",
        )
        require(favorite["is_favorite"] is True, f"Could not favorite the new article: {favorite}")
        persisted_article = next(
            article
            for article in topic_articles(base_url, all_a)
            if article["id"] == new_article["id"]
        )
        require(bool(persisted_article["read_at"]), "Read state was not returned after marking read")
        require(persisted_article["is_favorite"] is True, "Favorite state was not returned after toggling")

        stop_web(web_process)
        web_process = boot_web()
        persisted_searches = request_json(base_url, "/api/saved-searches")["searches"]
        persisted_by_name = {search["name"]: search for search in persisted_searches}
        require(len(persisted_by_name) == 3, "Saved topics did not persist across web restart")
        persisted_all_a = persisted_by_name["全部关键词 · 来源 A"]
        require(
            persisted_all_a["keywords"] == ["climate", "solar"]
            and persisted_all_a["keyword_mode"] == "all"
            and persisted_all_a["feed_ids"] == [feed_a["id"]],
            f"Saved topic rules did not persist: {persisted_all_a}",
        )
        restarted_article = next(
            article
            for article in topic_articles(base_url, persisted_all_a)
            if article["id"] == new_article["id"]
        )
        require(bool(restarted_article["read_at"]), "Read state did not persist across web restart")
        require(restarted_article["is_favorite"] is True, "Favorite state did not persist across web restart")
        page.reload(wait_until="domcontentloaded")

        page.locator("#topicDigestTab").click()
        page.locator("#topicDigestKeyword").fill("Climate solar grid update")
        page.locator("#topicDigestForm button[type='submit']").click()
        topic_link = page.get_by_role("link", name="Climate solar grid update", exact=True)
        topic_link.wait_for(state="visible")
        topic_original_url = f"http://127.0.0.1:{server_a.server_port}/articles/climate-solar-grid"
        require(
            topic_link.get_attribute("href") == topic_original_url,
            "Keyword briefing title did not link to the original article",
        )
        require(
            topic_link.get_attribute("target") == "_blank",
            "Keyword briefing link did not open a new tab",
        )
        require(
            topic_link.get_attribute("rel") == "noopener noreferrer",
            "Keyword briefing link is missing safe new-tab rel attributes",
        )

        def fulfill_topic_article(route) -> None:
            route.fulfill(status=200, content_type="text/html", body="<title>Original article</title>")

        page.context.route(topic_original_url, fulfill_topic_article)
        popup = None
        try:
            with page.expect_popup() as popup_info:
                topic_link.click()
            popup = popup_info.value
            popup.wait_for_load_state("domcontentloaded")
            require(popup.url == topic_original_url, "Keyword briefing link opened the wrong article")
        finally:
            page.context.unroute(topic_original_url)
            if popup is not None:
                popup.close()
        require_browser_clean(browser_errors)
        print(
            "Topic reading smoke passed: OPML, matching, scope, refresh, evidence, read/favorite, "
            "restart, browser, and keyword briefing original link."
        )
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
            for server, thread in feed_servers:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
PY
