#!/usr/bin/env python3
"""Exercise duplicate story cards in a real browser against local feeds."""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SHARED_TITLE = "Shared story from two feeds"
SAME_TITLE = "Same headline, different destinations"
RSS_ONLY_TITLE = "RSS-only standalone story"
RSS_FEED_TITLE = "Local RSS · Field Notes"
ATOM_FEED_TITLE = "Local Atom · Dispatches"
SHARED_PUBLISHED = {
    RSS_FEED_TITLE: "2026-12-18T10:15:00+00:00",
    ATOM_FEED_TITLE: "2026-12-18T11:20:00+00:00",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def configure_browser_tmpdir() -> None:
    if sys.platform not in {"linux", "darwin"}:
        return
    current_tmpdir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    if len(os.fsencode(current_tmpdir)) <= 48:
        return
    short_tmpdir = Path("/tmp")
    if not short_tmpdir.is_dir() or not os.access(short_tmpdir, os.W_OK):
        raise RuntimeError(
            f"Chromium needs a shorter temporary path than {current_tmpdir}; set TMPDIR to a writable short path."
        )
    os.environ["TMPDIR"] = str(short_tmpdir)
    tempfile.tempdir = None


def iso_date(value: str) -> str:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(
        timespec="seconds"
    )


def feed_documents(origin: str) -> dict[str, tuple[bytes, str]]:
    links = {
        "rss_shared": f"{origin}/articles/shared-story?utm_source=rss",
        "atom_shared": f"{origin}/articles/shared-story?utm_source=atom",
        "rss_same": f"{origin}/articles/same-rss",
        "atom_same": f"{origin}/articles/same-atom",
        "rss_only": f"{origin}/articles/rss-only",
    }
    rss = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(rss, "channel")
    ElementTree.SubElement(channel, "title").text = RSS_FEED_TITLE
    ElementTree.SubElement(channel, "link").text = origin + "/"
    rss_entries = (
        (SHARED_TITLE, links["rss_shared"], "Fri, 18 Dec 2026 10:15:00 GMT"),
        (SAME_TITLE, links["rss_same"], "Thu, 17 Dec 2026 08:30:00 GMT"),
        (RSS_ONLY_TITLE, links["rss_only"], "Tue, 15 Dec 2026 06:00:00 GMT"),
    )
    for title, link, published in rss_entries:
        item = ElementTree.SubElement(channel, "item")
        ElementTree.SubElement(item, "title").text = title
        ElementTree.SubElement(item, "link").text = link
        ElementTree.SubElement(item, "pubDate").text = published
        ElementTree.SubElement(item, "description").text = "Local duplicate-card smoke fixture."
    rss_body = ElementTree.tostring(rss, encoding="utf-8", xml_declaration=True)

    namespace = "http://www.w3.org/2005/Atom"
    atom = ElementTree.Element(f"{{{namespace}}}feed")
    ElementTree.SubElement(atom, f"{{{namespace}}}title").text = ATOM_FEED_TITLE
    ElementTree.SubElement(atom, f"{{{namespace}}}id").text = origin + "/atom-feed"
    ElementTree.SubElement(atom, f"{{{namespace}}}updated").text = "2026-12-18T11:20:00Z"
    ElementTree.SubElement(atom, f"{{{namespace}}}link", {"href": origin + "/", "rel": "alternate"})
    atom_entries = (
        (SHARED_TITLE, links["atom_shared"], "2026-12-18T11:20:00Z"),
        (SAME_TITLE, links["atom_same"], "2026-12-16T07:45:00Z"),
    )
    for index, (title, link, published) in enumerate(atom_entries, start=1):
        entry = ElementTree.SubElement(atom, f"{{{namespace}}}entry")
        ElementTree.SubElement(entry, f"{{{namespace}}}title").text = title
        ElementTree.SubElement(entry, f"{{{namespace}}}id").text = f"urn:feedloom:local-atom:{index}"
        ElementTree.SubElement(entry, f"{{{namespace}}}link", {"href": link, "rel": "alternate"})
        ElementTree.SubElement(entry, f"{{{namespace}}}published").text = published
        ElementTree.SubElement(entry, f"{{{namespace}}}updated").text = published
        ElementTree.SubElement(entry, f"{{{namespace}}}summary").text = "Local duplicate-card smoke fixture."
    atom_body = ElementTree.tostring(atom, encoding="utf-8", xml_declaration=True)
    return {
        "/rss.xml": (rss_body, "application/rss+xml; charset=utf-8"),
        "/atom.xml": (atom_body, "application/atom+xml; charset=utf-8"),
    }


def start_feed_server() -> tuple[ThreadingHTTPServer, threading.Thread, list[str]]:
    requests: list[str] = []
    documents: dict[str, tuple[bytes, str]] = {}

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            document = documents.get(urlsplit(self.path).path)
            if document is None:
                self.send_error(404)
                return
            body, content_type = document
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    documents.update(feed_documents(origin))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requests


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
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


def wait_for_web(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    last_error = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom exited early with status {process.returncode}")
        try:
            payload = request_json(base_url, "/api/feeds")
            require(isinstance(payload.get("feeds"), list), "web readiness check returned an invalid response")
            return
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom web app did not start: {last_error}; see {log_path}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def stop_feed_server(server: ThreadingHTTPServer | None, thread: threading.Thread | None) -> None:
    if server is None:
        return
    server.shutdown()
    server.server_close()
    if thread is not None:
        thread.join(timeout=5)


def redact(value: object, origin: str) -> object:
    sensitive_names = {"authorization", "cookie", "set-cookie", "password", "token", "access_token", "api_key"}
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if str(key).casefold() in sensitive_names else redact(item, origin)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, origin) for item in value]
    if isinstance(value, str):
        return value.replace(origin, "http://127.0.0.1:<LOCAL>")
    return value


def save_responses(path: Path, responses: list[dict], origin: str) -> None:
    write_json(
        path,
        {
            "redactions": ["local host ports", "credential-like response fields"],
            "responses": redact(responses, origin),
        },
    )


def run_smoke(artifacts: Path, log) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("This smoke test requires Playwright Python and Chromium.") from error

    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None
    feed_requests: list[str] = []
    web_process: subprocess.Popen | None = None
    browser = None
    context = None
    page = None
    response_artifacts: list[dict] = []
    blocked_external_requests: list[str] = []
    browser_errors: dict[str, list[str]] = {"pageerror": [], "console.error": [], "http_5xx": []}
    database = artifacts / "feedloom.json"
    web_log_path = artifacts / "web.log"
    web_log = web_log_path.open("a", encoding="utf-8")
    base_url = ""
    feed_origin = ""
    print(f"Artifacts: {artifacts}", file=log, flush=True)
    print(f"Isolated database: {database}", file=log, flush=True)

    try:
        feed_server, feed_thread, feed_requests = start_feed_server()
        feed_origin = f"http://127.0.0.1:{feed_server.server_port}"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port, web_log)
        wait_for_web(web_process, base_url, web_log_path)

        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        ElementTree.SubElement(
            body,
            "outline",
            {"type": "rss", "text": RSS_FEED_TITLE, "xmlUrl": feed_origin + "/rss.xml"},
        )
        ElementTree.SubElement(
            body,
            "outline",
            {"type": "atom", "text": ATOM_FEED_TITLE, "xmlUrl": feed_origin + "/atom.xml"},
        )
        opml_xml = ElementTree.tostring(opml, encoding="unicode", xml_declaration=True)
        opml_path = artifacts / "subscriptions.opml"
        opml_path.write_text(opml_xml, encoding="utf-8")

        with sync_playwright() as playwright_context:
            configure_browser_tmpdir()
            executable = Path(
                os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright_context.chromium.executable_path)
            )
            require(executable.is_file(), f"Chromium executable not found: {executable}")
            browser = playwright_context.chromium.launch(headless=True, executable_path=str(executable))
            context = browser.new_context(
                accept_downloads=True,
                locale="en-US",
                timezone_id="UTC",
                viewport={"width": 1440, "height": 1100},
            )
            page = context.new_page()

            def allow_local_only(route) -> None:
                request_url = route.request.url
                parsed = urlsplit(request_url)
                allowed_ports = {port, feed_server.server_port}
                if parsed.scheme in {"data", "about"} or (
                    parsed.scheme in {"http", "https"}
                    and parsed.hostname in {"127.0.0.1", "localhost"}
                    and parsed.port in allowed_ports
                ):
                    route.continue_()
                    return
                blocked_external_requests.append(request_url)
                route.abort()

            page.route("**/*", allow_local_only)

            def capture_response(response) -> None:
                path = urlsplit(response.url).path
                if path not in {"/api/opml/preview", "/api/opml/import", "/api/refresh", "/api/articles"}:
                    return
                try:
                    body_payload = json.loads(response.body().decode("utf-8"))
                except Exception as error:
                    body_payload = {"body_read_error": str(error)}
                response_artifacts.append(
                    {
                        "method": response.request.method,
                        "path": path,
                        "status": response.status,
                        "body": body_payload,
                    }
                )

            page.on("response", capture_response)
            page.on("pageerror", lambda error: browser_errors["pageerror"].append(str(error)))
            page.on(
                "console",
                lambda message: browser_errors["console.error"].append(message.text)
                if message.type == "error"
                else None,
            )
            page.on(
                "response",
                lambda response: browser_errors["http_5xx"].append(f"HTTP {response.status} {response.url}")
                if response.status >= 500
                else None,
            )

            page.goto(base_url + "/", wait_until="networkidle")
            page.locator("#opmlImportBtn").click()
            page.locator("#opmlFile").set_input_files(str(opml_path))
            page.locator("#opmlPanel").wait_for(state="visible")
            require(page.locator("#opmlList .opml-item").count() == 2, "OPML preview did not show RSS and Atom feeds")
            with page.expect_response(
                lambda response: response.url == base_url + "/api/refresh"
                and response.request.method == "POST"
            ) as refresh_response_info:
                page.locator("#opmlConfirm").click()
            refresh_response = refresh_response_info.value
            require(refresh_response.status == 200, f"automatic refresh returned HTTP {refresh_response.status}")
            page.locator("#notice").filter(has_text="新增 5 篇文章").wait_for(timeout=15000)
            page.locator("#articlesTab").click()
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles .article').length === expected",
                arg=4,
            )

            folded_titles = page.locator("#articles .article h2").all_text_contents()
            require(folded_titles.count(SHARED_TITLE) == 1, f"folded duplicate did not produce one card: {folded_titles}")
            require(folded_titles.count(SAME_TITLE) == 2, f"same-title stories were incorrectly folded: {folded_titles}")
            require(folded_titles.count(RSS_ONLY_TITLE) == 1, f"standalone story missing from folded list: {folded_titles}")

            all_article_response = request_json(base_url, "/api/articles")
            all_articles = all_article_response.get("articles", [])
            require(len(all_articles) == 5, f"expected five fetched records from the feeds, got {len(all_articles)}")
            shared_articles = [article for article in all_articles if article.get("title") == SHARED_TITLE]
            require(len(shared_articles) == 2, f"expected two shared-story records, got {len(shared_articles)}")
            shared_groups = {article.get("duplicate_group_id") for article in shared_articles}
            require(len(shared_groups) == 1 and None not in shared_groups, "shared URL records lack one duplicate group")
            require(
                all(article.get("duplicate_count") == 2 for article in shared_articles),
                "shared duplicate group does not contain two feed sources",
            )
            shared_sources = shared_articles[0].get("duplicate_sources", [])
            expected_shared_links = {
                feed_origin + "/articles/shared-story?utm_source=rss",
                feed_origin + "/articles/shared-story?utm_source=atom",
            }
            require(
                {source.get("link") for source in shared_sources} == expected_shared_links,
                "duplicate API response omitted one of the original source links",
            )
            require(
                {source.get("feed_title") for source in shared_sources} == {RSS_FEED_TITLE, ATOM_FEED_TITLE},
                "duplicate API response omitted a feed name",
            )
            require(
                {source.get("published") for source in shared_sources} == set(SHARED_PUBLISHED.values()),
                f"duplicate API response omitted a publication date: {shared_sources!r}",
            )

            same_title_articles = [article for article in all_articles if article.get("title") == SAME_TITLE]
            require(len(same_title_articles) == 2, "same-title/different-URL API records were lost")
            require(
                len({article.get("link") for article in same_title_articles}) == 2
                and all(not article.get("duplicate_group_id") for article in same_title_articles),
                "same-title articles with different URLs were grouped together",
            )

            shared_card = page.locator("#articles .article").filter(
                has=page.locator("h2").filter(has_text=SHARED_TITLE)
            ).first
            duplicate_details = shared_card.locator("details.article-detail").nth(1)
            duplicate_details.locator("summary").click()
            source_rows = duplicate_details.locator(".duplicate-source")
            require(source_rows.count() == 2, "expanded duplicate card did not show two source rows")
            for source in shared_sources:
                matching_rows = [
                    source_rows.nth(index)
                    for index in range(source_rows.count())
                    if source.get("feed_title", "") in source_rows.nth(index).inner_text()
                ]
                require(len(matching_rows) == 1, f"expanded card is missing source {source.get('feed_title')}")
                row = matching_rows[0]
                require(source.get("title") == SHARED_TITLE and SHARED_TITLE in row.inner_text(), "expanded source title is missing")
                expected_date = page.evaluate(
                    "value => new Date(value).toLocaleString('zh-CN')", source.get("published")
                )
                require(expected_date in row.inner_text(), f"expanded source date is missing for {source.get('feed_title')}")
                link = row.locator("a").first
                require(link.count() == 1, f"expanded source link is missing for {source.get('feed_title')}")
                require(link.get_attribute("href") == source.get("link"), "expanded source link does not match the original URL")

            toggle = page.locator('button[aria-label="切换重复文章显示方式"]')
            require(toggle.inner_text() == "显示全部文章", "duplicate toggle started in the wrong mode")
            toggle.click()
            require(toggle.inner_text() == "折叠重复文章", "duplicate toggle did not switch to show-all mode")
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles .article').length === expected",
                arg=len(all_articles),
            )
            shown_titles = page.locator("#articles .article h2").all_text_contents()
            require(len(shown_titles) == len(all_articles), "show-all card count does not match fetched records")
            require(shown_titles.count(SHARED_TITLE) == 2, "show-all mode did not show both duplicate records")
            require(shown_titles.count(SAME_TITLE) == 2, "show-all mode changed same-title standalone records")

            expanded_shared_card = page.locator("#articles .article").filter(
                has=page.locator("h2").filter(has_text=SHARED_TITLE)
            ).first
            expanded_shared_card.locator("details.article-detail").nth(1).locator("summary").click()
            page.locator("#articles .duplicate-source").first.wait_for(state="visible")
            page.screenshot(path=str(artifacts / "duplicate-story-cards.png"), full_page=True)

            require(not blocked_external_requests, f"browser attempted external network requests: {blocked_external_requests}")
            require(not any(browser_errors.values()), f"browser reported errors: {browser_errors}")
            require(
                "/rss.xml" in {urlsplit(path).path for path in feed_requests}
                and "/atom.xml" in {urlsplit(path).path for path in feed_requests},
                f"automatic refresh did not fetch both local feed formats: {feed_requests}",
            )
            require(web_process.poll() is None, "Feedloom web process exited before screenshot capture")
            print("PASS: RSS/Atom import, duplicate folding, expansion details, and show-all count.", file=log, flush=True)
    finally:
        try:
            if page is not None and not (artifacts / "duplicate-story-cards.png").exists():
                try:
                    page.screenshot(path=str(artifacts / "duplicate-story-cards.png"), full_page=True)
                except Exception:
                    pass
        finally:
            if context is not None:
                context.close()
            if browser is not None:
                browser.close()
            stop_web(web_process)
            stop_feed_server(feed_server, feed_thread)
            web_log.close()
            write_json(artifacts / "feed-requests.json", feed_requests)
            write_json(artifacts / "browser-errors.json", browser_errors)
            write_json(artifacts / "blocked-external-requests.json", blocked_external_requests)
            save_responses(artifacts / "responses.redacted.json", response_artifacts, base_url)


def artifact_directory() -> Path:
    parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    artifacts = parent / f"feedloom-duplicate-story-cards-{timestamp}-{os.getpid()}"
    artifacts.mkdir(parents=False, exist_ok=False)
    return artifacts


def main() -> int:
    artifacts = artifact_directory()
    command = shlex.join([sys.executable, *sys.argv])
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    exit_code = 0
    error = None
    log_path = artifacts / "run.log"
    with log_path.open("w", encoding="utf-8") as log:
        print(f"Command: {command}", file=log, flush=True)
        try:
            run_smoke(artifacts, log)
        except Exception as exception:
            exit_code = 1
            error = f"{type(exception).__name__}: {exception}"
            traceback.print_exc(file=log)
            print(error, file=sys.stderr, flush=True)
        finally:
            write_json(
                artifacts / "command-status.json",
                {
                    "command": command,
                    "exit_code": exit_code,
                    "started_at": started_at,
                    "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "error": error,
                },
            )
    print(f"{'PASS' if exit_code == 0 else 'FAIL'}: {command}")
    print(f"Artifacts: {artifacts}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
