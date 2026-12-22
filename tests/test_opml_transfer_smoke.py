"""端到端验证网页 OPML 迁移和本地订阅抓取。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from feedloom.store import Store
from feedloom.subscription_opml import parse_opml


ROOT = Path(__file__).resolve().parent.parent
RSS_DOCUMENT = '''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>本地测试订阅</title><link>http://127.0.0.1/</link>
  <item><title>本地抓取文章</title><link>http://127.0.0.1/article</link>
    <description>由本地 HTTP 服务提供。</description>
    <pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>
  </item>
</channel></rss>'''.encode("utf-8")


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def _request(url: str, method: str = "GET", payload: dict | None = None) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(url, data=data, headers=headers, method=method)
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        error.close()
        raise
    with response:
        return response.read()


def _json_request(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    return json.loads(_request(url, method, payload).decode("utf-8"))


def _rss_handler(document: bytes) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    return Handler


def _start_web(database: Path, port: int) -> subprocess.Popen:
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


def _wait_for_web(process: subprocess.Popen, url: str) -> None:
    deadline = time.monotonic() + 15
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页应用提前退出，状态码：{process.returncode}")
        try:
            _request(url)
            return
        except (OSError, URLError) as exc:
            last_error = exc
        time.sleep(0.1)
    raise RuntimeError(f"网页应用未能启动：{last_error}")


def _stop_web(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


class OpmlTransferSmokeTests(unittest.TestCase):
    def test_legacy_import_ignores_preview_flags_and_validates_entire_batch(self) -> None:
        existing_url = "https://example.com/existing.xml"
        new_urls = [
            "https://example.com/new-valid.xml",
            "https://example.com/new-exists.xml",
            "https://example.com/new-duplicate.xml",
        ]
        with tempfile.TemporaryDirectory(prefix="feedloom-opml-legacy-") as temporary_directory:
            database = Path(temporary_directory) / "feedloom.json"
            Store(database).add_feed(existing_url, title="原有标题", category="原有分组")
            original_database = database.read_bytes()
            port = _free_port()
            process = _start_web(database, port)
            base_url = f"http://127.0.0.1:{port}"
            try:
                _wait_for_web(process, base_url)
                original_feeds = _json_request(f"{base_url}/api/feeds")["feeds"]
                invalid_rows = [
                    {
                        "url": "无效地址",
                        "valid": False,
                        "exists": True,
                        "duplicate": True,
                    },
                    None,
                ]
                for invalid_row in invalid_rows:
                    with self.subTest(invalid_row=invalid_row):
                        with self.assertRaises(HTTPError) as invalid_import:
                            _json_request(
                                f"{base_url}/api/opml/import",
                                "POST",
                                {
                                    "feeds": [
                                        {"url": new_urls[0], "title": "不应部分写入"},
                                        invalid_row,
                                    ]
                                },
                            )
                        self.assertEqual(invalid_import.exception.code, 400)
                        self.assertEqual(database.read_bytes(), original_database)
                        self.assertEqual(
                            _json_request(f"{base_url}/api/feeds")["feeds"], original_feeds
                        )

                imported = _json_request(
                    f"{base_url}/api/opml/import",
                    "POST",
                    {
                        "feeds": [
                            {"url": new_urls[0], "title": "忽略 valid", "valid": False},
                            {"url": new_urls[1], "title": "忽略 exists", "exists": True},
                            {
                                "url": new_urls[2],
                                "title": "忽略 duplicate",
                                "duplicate": True,
                            },
                            {
                                "url": existing_url,
                                "title": "不应覆盖原有标题",
                                "category": "不应覆盖原有分组",
                                "exists": False,
                            },
                            {"url": new_urls[0], "title": "重复地址", "duplicate": False},
                        ]
                    },
                )
                self.assertEqual(imported, {"added": 3, "skipped": 2})
                self.assertEqual(
                    {
                        feed["url"]: feed["title"]
                        for feed in _json_request(f"{base_url}/api/feeds")["feeds"]
                    },
                    {
                        existing_url: "原有标题",
                        new_urls[0]: "忽略 valid",
                        new_urls[1]: "忽略 exists",
                        new_urls[2]: "忽略 duplicate",
                    },
                )
                persisted_feeds = {feed["url"]: feed for feed in Store(database).feeds()}
                self.assertEqual(set(persisted_feeds), {existing_url, *new_urls})
                self.assertEqual(persisted_feeds[existing_url]["category"], "原有分组")
            finally:
                _stop_web(process)

    def test_web_import_refresh_export_and_fresh_store_import(self) -> None:
        rss_server = ThreadingHTTPServer(("127.0.0.1", 0), _rss_handler(RSS_DOCUMENT))
        rss_thread = threading.Thread(target=rss_server.serve_forever, daemon=True)
        rss_thread.start()
        rss_base = f"http://127.0.0.1:{rss_server.server_port}"
        feeds = [
            {
                "url": f"{rss_base}/rss/ai.xml",
                "title": "人工智能动态",
                "category": "每周阅读 / 科技",
                "site_url": f"{rss_base}/sites/ai",
            },
            {
                "url": f"{rss_base}/rss/security.xml",
                "title": "安全动态",
                "category": "每周阅读 / 科技 / 安全",
                "site_url": f"{rss_base}/sites/security",
            },
            {
                "url": f"{rss_base}/rss/research.atom",
                "title": "研究论文",
                "category": "每周阅读 / 研究",
                "site_url": f"{rss_base}/sites/research",
            },
        ]
        expected = {feed["url"]: feed["category"] for feed in feeds}
        opml = f'''<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0"><head><title>迁移样例</title></head><body>
  <outline text="每周阅读">
    <outline text="科技">
      <outline type="rss" text="人工智能动态" xmlUrl="{feeds[0]['url']}" htmlUrl="{feeds[0]['site_url']}" />
      <outline text="安全">
        <outline type="rss" text="安全动态" xmlUrl="{feeds[1]['url']}" htmlUrl="{feeds[1]['site_url']}" />
      </outline>
    </outline>
    <outline text="研究">
      <outline type="rss" text="研究论文" xmlUrl="{feeds[2]['url']}" htmlUrl="{feeds[2]['site_url']}" />
    </outline>
  </outline>
</body></opml>'''

        try:
            with tempfile.TemporaryDirectory(prefix="feedloom-opml-e2e-") as temporary_directory:
                root = Path(temporary_directory)
                first_database = root / "原应用" / "feedloom.json"
                Store(first_database).add_feed(
                    feeds[0]["url"],
                    title=feeds[0]["title"],
                    category=feeds[0]["category"],
                    site_url=feeds[0]["site_url"],
                )

                first_port = _free_port()
                first_process = _start_web(first_database, first_port)
                try:
                    first_url = f"http://127.0.0.1:{first_port}"
                    _wait_for_web(first_process, first_url)
                    with urlopen(first_url, timeout=5) as response:
                        page = response.read().decode("utf-8")
                    self.assertIn("导入 OPML", page)
                    self.assertIn("确认导入所选订阅", page)
                    self.assertIn("导出范围", page)
                    self.assertIn("document.addEventListener('drop'", page)
                    self.assertIn("await previewOpmlFile(file)", page)

                    preview = _json_request(
                        f"{first_url}/api/opml/preview",
                        "POST",
                        {"xml": opml},
                    )["feeds"]
                    self.assertEqual(
                        [(item["url"], item["category"], item["exists"]) for item in preview],
                        [
                            (feeds[0]["url"], feeds[0]["category"], True),
                            (feeds[1]["url"], feeds[1]["category"], False),
                            (feeds[2]["url"], feeds[2]["category"], False),
                        ],
                    )

                    with self.assertRaises(HTTPError) as invalid_import:
                        _json_request(
                            f"{first_url}/api/opml/import",
                            "POST",
                            {
                                "feeds": [
                                    {
                                        "url": f"{rss_base}/rss/partial.xml",
                                        "title": "不应写入",
                                    },
                                    {"url": "无效地址"},
                                ]
                            },
                        )
                    self.assertEqual(invalid_import.exception.code, 400)
                    self.assertEqual(
                        [
                            feed["url"]
                            for feed in _json_request(f"{first_url}/api/feeds")["feeds"]
                        ],
                        [feeds[0]["url"]],
                    )

                    # The request represents the three rows selected in the preview.
                    imported = _json_request(
                        f"{first_url}/api/opml/import",
                        "POST",
                        {"feeds": preview},
                    )
                    self.assertEqual(imported, {"added": 2, "skipped": 1})
                    listed = _json_request(f"{first_url}/api/feeds")["feeds"]
                    self.assertEqual(
                        {feed["url"]: feed["category"] for feed in listed}, expected
                    )
                    self.assertEqual(
                        {feed["url"]: feed["site_url"] for feed in listed},
                        {feed["url"]: feed["site_url"] for feed in feeds},
                    )

                    refreshed = _json_request(f"{first_url}/api/refresh", "POST", {})
                    self.assertEqual(refreshed["updated"], 3)
                    self.assertEqual(refreshed["new_articles"], 3)
                    self.assertEqual(refreshed["errors"], [])
                    articles = _json_request(f"{first_url}/api/articles")["articles"]
                    self.assertEqual(len(articles), 3)
                    self.assertEqual(
                        {article["title"] for article in articles}, {"本地抓取文章"}
                    )

                    refreshed_site_urls = {
                        feed["url"]: feed["site_url"]
                        for feed in _json_request(f"{first_url}/api/feeds")["feeds"]
                    }
                    with urlopen(f"{first_url}/subscriptions.opml", timeout=5) as response:
                        exported_opml = response.read().decode("utf-8")
                    exported = parse_opml(exported_opml)
                    self.assertEqual(
                        {feed["url"]: feed["category"] for feed in exported}, expected
                    )
                    self.assertEqual(
                        {feed["url"]: feed["site_url"] for feed in exported},
                        refreshed_site_urls,
                    )

                    group_query = urlencode({"group": "每周阅读 / 科技"})
                    with urlopen(
                        f"{first_url}/subscriptions.opml?{group_query}", timeout=5
                    ) as response:
                        grouped_export = parse_opml(response.read())
                    self.assertEqual(
                        {feed["url"] for feed in grouped_export},
                        {feeds[0]["url"], feeds[1]["url"]},
                    )
                    self.assertEqual(
                        {feed["url"]: feed["site_url"] for feed in grouped_export},
                        {url: refreshed_site_urls[url] for url in (feeds[0]["url"], feeds[1]["url"])},
                    )
                finally:
                    _stop_web(first_process)

                second_database = root / "新应用" / "feedloom.json"
                second_port = _free_port()
                second_process = _start_web(second_database, second_port)
                try:
                    second_url = f"http://127.0.0.1:{second_port}"
                    _wait_for_web(second_process, second_url)
                    imported_preview = _json_request(
                        f"{second_url}/api/opml/preview",
                        "POST",
                        {"xml": exported_opml},
                    )["feeds"]
                    self.assertTrue(all(not feed["exists"] for feed in imported_preview))
                    self.assertEqual(
                        _json_request(
                            f"{second_url}/api/opml/import",
                            "POST",
                            {"feeds": imported_preview},
                        ),
                        {"added": 3, "skipped": 0},
                    )
                    reimported = _json_request(f"{second_url}/api/feeds")["feeds"]
                    self.assertEqual(
                        {feed["url"]: feed["category"] for feed in reimported}, expected
                    )
                    self.assertEqual(
                        {feed["url"]: feed["site_url"] for feed in reimported},
                        refreshed_site_urls,
                    )
                finally:
                    _stop_web(second_process)
        finally:
            rss_server.shutdown()
            rss_server.server_close()
            rss_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
