#!/usr/bin/env python3
"""Exercise a real Feedloom web/CLI OPML round trip.

The script starts Feedloom against temporary JSON stores, imports a grouped OPML
document through the web API, stops and restarts the web process, exports the
subscriptions through the CLI, and imports that export into a second store.
An in-process HTTP server supplies deterministic RSS documents for the local
subscription addresses.  No Feedloom objects are mocked.
"""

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
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from feedloom.opml_portability import inspect_opml, parse_opml  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def make_feed_server() -> tuple[ThreadingHTTPServer, threading.Thread]:
    feeds = {
        "/feeds/ai.xml": ("本地人工智能", "AI article", "AI summary", "/sites/ai"),
        "/feeds/security.xml": (
            "本地安全",
            "Security article",
            "Security summary",
            "/sites/security",
        ),
        "/feeds/research.xml": (
            "本地研究",
            "Research article",
            "Research summary",
            "/sites/research",
        ),
    }

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            feed = feeds.get(self.path)
            if feed is None:
                self.send_error(404)
                return
            title, article_title, summary, site_path = feed
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = title
            ElementTree.SubElement(channel, "link").text = (
                f"http://127.0.0.1:{self.server.server_port}{site_path}"
            )
            item = ElementTree.SubElement(channel, "item")
            ElementTree.SubElement(item, "title").text = article_title
            ElementTree.SubElement(item, "link").text = (
                f"http://127.0.0.1:{self.server.server_port}"
                f"/articles/{self.path.rsplit('/', 1)[-1]}"
            )
            ElementTree.SubElement(item, "description").text = summary
            ElementTree.SubElement(item, "pubDate").text = (
                "Tue, 01 Dec 2026 12:00:00 +0000"
            )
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
    return server, thread


def request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: object | None = None,
) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(
            Request(base_url + path, data=data, headers=headers, method=method),
            timeout=5,
        ) as response:
            return response.read()
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} returned HTTP {error.code}: {body}") from error


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: object | None = None,
) -> dict:
    return json.loads(request(base_url, path, method, payload).decode("utf-8"))


def request_json_failure(
    base_url: str,
    path: str,
    method: str,
    payload: object,
) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        with urlopen(
            Request(
                base_url + path,
                data=data,
                headers={"Content-Type": "application/json"},
                method=method,
            ),
            timeout=5,
        ) as response:
            raise RuntimeError(
                f"{method} {path} unexpectedly returned HTTP {response.status}"
            )
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        return error.code, json.loads(body)


def start_web(database: Path, port: int) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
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
            feeds = request_json(base_url, "/api/feeds")
            require(isinstance(feeds.get("feeds"), list), "web readiness returned invalid feeds")
            return
        except (OSError, URLError, RuntimeError) as error:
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


def run_cli(database: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "feedloom", "--db", str(database), *arguments]
    result = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(
            f"CLI command failed ({result.returncode}): {' '.join(command)}\n{details}"
        )
    return result


def run_cli_result(database: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "feedloom", "--db", str(database), *arguments]
    return subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )


def grouped_opml(feed_base: str, include_invalid: bool = True) -> str:
    feeds = {
        "ai": ("OPML 冲突标题", f"{feed_base}/feeds/ai.xml", f"{feed_base}/sites/ai"),
        "security": (
            "本地安全",
            f"{feed_base}/feeds/security.xml",
            f"{feed_base}/sites/security",
        ),
        "research": (
            "本地研究",
            f"{feed_base}/feeds/research.xml",
            f"{feed_base}/sites/research",
        ),
    }
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "Smoke grouped subscriptions"
    body = ElementTree.SubElement(root, "body")
    weekly = ElementTree.SubElement(body, "outline", {"text": "每周阅读"})
    technology = ElementTree.SubElement(weekly, "outline", {"text": "科技"})
    security = ElementTree.SubElement(technology, "outline", {"text": "安全"})
    for parent, feed in (
        (technology, feeds["ai"]),
        (security, feeds["security"]),
    ):
        title, url, site_url = feed
        ElementTree.SubElement(
            parent,
            "outline",
            {"type": "rss", "text": title, "xmlUrl": url, "htmlUrl": site_url},
        )
    research = ElementTree.SubElement(weekly, "outline", {"text": "研究"})
    title, url, site_url = feeds["research"]
    ElementTree.SubElement(
        research,
        "outline",
        {"type": "rss", "text": title, "xmlUrl": url, "htmlUrl": site_url},
    )
    duplicate_group = ElementTree.SubElement(body, "outline", {"text": "重复项目"})
    ElementTree.SubElement(
        duplicate_group,
        "outline",
        {
            "type": "rss",
            "text": "重复研究标题（应忽略）",
            "xmlUrl": url,
            "htmlUrl": f"{feed_base}/sites/duplicate-research",
        },
    )
    if include_invalid:
        ElementTree.SubElement(
            body,
            "outline",
            {"type": "rss", "text": "无效地址", "xmlUrl": "file:///invalid-feed.xml"},
        )
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def feed_values(feeds: list[dict]) -> dict[str, tuple[str, str, str]]:
    return {
        feed["url"]: tuple(
            str(feed.get(key) or "") for key in ("title", "category", "site_url")
        )
        for feed in feeds
    }


def main() -> int:
    rss_server, rss_thread = make_feed_server()
    web_process: subprocess.Popen | None = None
    second_web_process: subprocess.Popen | None = None
    try:
        rss_base = f"http://127.0.0.1:{rss_server.server_port}"
        source_xml = grouped_opml(rss_base)
        source_report = inspect_opml(source_xml)
        require(source_report["duplicates"] == 1, "grouped OPML fixture did not report its duplicate")
        require(source_report["invalid"] == 1, "grouped OPML fixture did not report its invalid entry")
        source_records = source_report["feeds"]
        expected_categories = {
            record["url"]: record["category"] for record in source_records
        }
        expected_sites = {record["url"]: record["site_url"] for record in source_records}
        require(
            set(expected_categories.values())
            == {"每周阅读 / 科技", "每周阅读 / 科技 / 安全", "每周阅读 / 研究"},
            "grouped OPML fixture did not produce expected category paths",
        )

        with tempfile.TemporaryDirectory(prefix="feedloom-opml-roundtrip-") as directory:
            root = Path(directory)
            source_database = root / "source" / "feedloom.json"
            second_database = root / "reimported" / "feedloom.json"
            exported_file = root / "exported.opml"

            first_port = free_port()
            first_url = f"http://127.0.0.1:{first_port}"
            web_process = start_web(source_database, first_port)
            wait_for_web(web_process, first_url)

            preview_report = request_json(
                first_url,
                "/api/opml/preview",
                "POST",
                {"xml": source_xml},
            )
            require(
                preview_report.get("duplicates") == 1,
                f"web OPML preview reported unexpected duplicates: {preview_report}",
            )
            require(
                preview_report.get("invalid") == 1,
                f"web OPML preview reported unexpected invalid entries: {preview_report}",
            )
            preview = preview_report["feeds"]
            require(len(preview) == 3, "web OPML preview did not return all grouped feeds")
            require(all(not feed["exists"] for feed in preview), "new feeds were marked as existing")
            require(
                {feed["url"]: feed["category"] for feed in preview} == expected_categories,
                "web OPML preview lost nested category paths",
            )

            invalid_status, invalid_result = request_json_failure(
                first_url,
                "/api/opml/import",
                "POST",
                {
                    "feeds": [
                        *preview,
                        {"url": "file:///invalid-feed.xml", "title": "无效地址"},
                    ]
                },
            )
            require(
                invalid_status == 400 and invalid_result.get("invalid") == 1,
                f"web OPML import did not reject the invalid mixed batch: {invalid_result}",
            )
            require(
                not request_json(first_url, "/api/feeds")["feeds"],
                "invalid mixed OPML import partially persisted valid subscriptions",
            )

            imported = request_json(
                first_url,
                "/api/opml/import",
                "POST",
                {"feeds": preview},
            )
            require(imported == {"added": 3, "skipped": 0}, f"unexpected web import result: {imported}")
            duplicate_import = request_json(
                first_url,
                "/api/opml/import",
                "POST",
                {"feeds": preview},
            )
            require(
                duplicate_import == {"added": 0, "skipped": 3},
                f"unexpected web duplicate-import result: {duplicate_import}",
            )
            listed = request_json(first_url, "/api/feeds")["feeds"]
            require(
                {feed["url"]: feed["category"] for feed in listed} == expected_categories,
                "web import did not persist grouped categories",
            )

            refreshed = request_json(first_url, "/api/refresh", "POST", {})
            require(refreshed.get("updated") == 3, f"unexpected refresh result: {refreshed}")
            require(refreshed.get("new_articles") == 3, f"unexpected article result: {refreshed}")
            require(not refreshed.get("errors"), f"feed refresh returned errors: {refreshed['errors']}")

            # A stop/restart validates persistence in the real web process.
            stop_web(web_process)
            web_process = None
            web_process = start_web(source_database, first_port)
            wait_for_web(web_process, first_url)
            restarted = request_json(first_url, "/api/feeds")["feeds"]
            require(
                {feed["url"]: feed["category"] for feed in restarted} == expected_categories,
                "subscriptions did not survive web restart",
            )

            exported_web = request(first_url, "/subscriptions.opml").decode("utf-8")
            exported_records = parse_opml(exported_web)
            require(
                {feed["url"]: feed["category"] for feed in exported_records}
                == expected_categories,
                "web export changed grouped subscription categories",
            )
            require(
                {feed["url"]: feed["site_url"] for feed in exported_records} == expected_sites,
                "web export changed subscription site URLs",
            )
            grouped_query = urlencode({"group": "每周阅读 / 科技"})
            grouped_export = parse_opml(
                request(first_url, f"/subscriptions.opml?{grouped_query}").decode("utf-8")
            )
            require(
                {feed["url"] for feed in grouped_export}
                == {record["url"] for record in source_records[:2]},
                "grouped export did not include the nested descendants",
            )

            # Exercise the installed CLI entry against the same real database.
            exported_file_result = run_cli(
                source_database,
                "export-opml",
                "--output",
                str(exported_file),
            )
            require(exported_file_result.stdout.strip(), "CLI export produced no status output")
            cli_export_records = parse_opml(exported_file.read_text(encoding="utf-8"))
            require(
                {feed["url"]: feed["category"] for feed in cli_export_records}
                == expected_categories,
                "CLI export changed grouped subscription categories",
            )

            stop_web(web_process)
            web_process = None
            run_cli(second_database, "import-opml", "--yes", str(exported_file))

            second_port = free_port()
            second_url = f"http://127.0.0.1:{second_port}"
            second_web_process = start_web(second_database, second_port)
            wait_for_web(second_web_process, second_url)
            reimported = request_json(second_url, "/api/feeds")["feeds"]
            require(
                {feed["url"]: feed["category"] for feed in reimported} == expected_categories,
                "CLI re-import did not preserve grouped categories",
            )
            require(
                {feed["url"]: feed["site_url"] for feed in reimported} == expected_sites,
                "CLI re-import did not preserve subscription site URLs",
            )

        print(
            "OPML round-trip smoke passed: imported 3 grouped subscriptions through web, "
            "persisted them across restart, validated web and CLI exports, and re-imported "
            "the CLI export into a fresh temporary database."
        )
        return 0
    finally:
        stop_web(web_process)
        stop_web(second_web_process)
        rss_server.shutdown()
        rss_server.server_close()
        rss_thread.join(timeout=5)


if __name__ == "__main__":
    os.chdir(ROOT)
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"OPML round-trip smoke failed: {error}", file=sys.stderr)
        raise
