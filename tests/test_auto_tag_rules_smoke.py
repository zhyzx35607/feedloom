from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class MutableFeedHandler(BaseHTTPRequestHandler):
    document = ""
    request_count = 0

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
        type(self).request_count += 1
        body = self.document.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


def _rss(items: list[tuple[str, str, str]]) -> str:
    entries = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        f"<content:encoded><![CDATA[{content}]]></content:encoded></item>"
        for title, link, content in items
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        "<channel><title>本地招聘与市场周报</title><link>http://127.0.0.1/</link>"
        f"{entries}</channel></rss>"
    )


class AutoTagRulesSmokeTest(unittest.TestCase):
    def test_web_rule_preview_refresh_and_tag_filter(self) -> None:
        initial_items = [
            ("工程师岗位", "http://jobs.local/engineer", "面向应届生的招聘信息。"),
            ("行业市场月报", "http://jobs.local/market", "本月市场与产品动态。"),
        ]
        MutableFeedHandler.document = _rss(initial_items)
        MutableFeedHandler.request_count = 0
        feed_server = ThreadingHTTPServer(("127.0.0.1", 0), MutableFeedHandler)
        feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
        feed_thread.start()

        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            store = Store(database)

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                web_port = sock.getsockname()[1]
            process = subprocess.Popen(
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
                    str(web_port),
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            base = f"http://127.0.0.1:{web_port}"

            def request(method: str, path: str, payload: dict | None = None) -> tuple[int, bytes]:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
                req = Request(
                    base + path,
                    data=data,
                    headers={"Content-Type": "application/json"} if data is not None else {},
                    method=method,
                )
                try:
                    with urlopen(req, timeout=5) as response:
                        return response.status, response.read()
                except HTTPError as error:
                    return error.code, error.read()

            def json_request(method: str, path: str, payload: dict | None = None) -> dict:
                status, body = request(method, path, payload)
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                return json.loads(body)

            try:
                deadline = time.monotonic() + 5
                while True:
                    if process.poll() is not None:
                        self.fail("网页服务未能启动")
                    try:
                        status, page = request("GET", "/")
                        if status == 200:
                            self.assertIn("自动分类".encode(), page)
                            break
                    except URLError:
                        if time.monotonic() >= deadline:
                            self.fail("等待网页服务启动超时")
                        time.sleep(0.05)

                imported = json_request(
                    "POST",
                    "/api/opml/import",
                    {"feeds": [{"url": feed_url, "title": "本地招聘与市场周报"}]},
                )
                self.assertEqual(imported["added"], 1)
                feed = json_request("GET", "/api/feeds")["feeds"][0]
                status, body = request("POST", "/api/refresh", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                self.assertEqual(MutableFeedHandler.request_count, 1)
                articles = json_request("GET", "/api/articles")["articles"]
                by_title = {article["title"]: article for article in articles}
                self.assertEqual(set(by_title), {"工程师岗位", "行业市场月报"})
                self.assertEqual(json_request("GET", "/api/tags")["tags"], [])

                # Seed a pre-existing human label using the Store's persisted article model.
                store.save_feed(
                    feed["id"],
                    feed["title"],
                    feed_url,
                    [
                        {
                            "title": "工程师岗位",
                            "link": "http://jobs.local/engineer",
                            "tags": ["人工精选"],
                        }
                    ],
                )
                rule = {
                    "name": "招聘文章归类",
                    "feed_id": feed["id"],
                    "keyword": "招聘",
                    "fields": ["content"],
                    "tag": "工作机会",
                    "enabled": True,
                    "id": "caller-chosen-id",
                    "created_at": "2000-01-01T00:00:00+00:00",
                }
                preview = json_request("POST", "/api/tag-rules/preview", rule)["articles"]
                self.assertEqual([article["title"] for article in preview], ["工程师岗位"])
                self.assertEqual(preview[0]["tags"], ["人工精选"])

                status, body = request("POST", "/api/tag-rules", rule)
                self.assertEqual(status, 201, body.decode("utf-8", errors="replace"))
                created_rule = json.loads(body)["rule"]
                self.assertNotEqual(created_rule["id"], "caller-chosen-id")
                self.assertNotEqual(created_rule["created_at"], "2000-01-01T00:00:00+00:00")
                rule_id = created_rule["id"]
                applied = json_request("POST", f"/api/tag-rules/{rule_id}/apply")["applied"]
                self.assertEqual(applied, 1)
                self.assertEqual(MutableFeedHandler.request_count, 1)
                self.assertEqual(
                    json_request("GET", "/api/tags")["tags"], ["人工精选", "工作机会"]
                )
                self.assertEqual(
                    json_request("GET", "/api/tags")["tags"], ["人工精选", "工作机会"]
                )

                MutableFeedHandler.document = _rss(
                    initial_items
                    + [("设计师岗位", "http://jobs.local/designer", "这里有一则设计岗位招聘。")]
                )
                status, body = request("POST", "/api/refresh", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                matching = json_request(
                    "GET", "/api/articles?" + urlencode({"tag": "工作机会"})
                )["articles"]
                self.assertEqual(
                    {article["title"] for article in matching}, {"工程师岗位", "设计师岗位"}
                )
                engineer = next(article for article in matching if article["title"] == "工程师岗位")
                self.assertEqual(engineer["tags"], ["人工精选", "工作机会"])

                status, body = request("PUT", f"/api/tag-rules/{rule_id}", {"enabled": False})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                MutableFeedHandler.document = _rss(
                    initial_items
                    + [
                        ("设计师岗位", "http://jobs.local/designer", "这里有一则设计岗位招聘。"),
                        ("运营岗位", "http://jobs.local/operations", "招聘运营专员。"),
                    ]
                )
                status, body = request("POST", "/api/refresh", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                articles = json_request("GET", "/api/articles")["articles"]
                by_title = {article["title"]: article for article in articles}
                self.assertEqual(by_title["运营岗位"]["tags"], [])
                self.assertEqual(by_title["工程师岗位"]["tags"], ["人工精选", "工作机会"])
                filtered = json_request(
                    "GET", "/api/articles?" + urlencode({"tag": "工作机会"})
                )["articles"]
                self.assertEqual(
                    {article["title"] for article in filtered}, {"工程师岗位", "设计师岗位"}
                )
                updated = json_request(
                    "PUT", f"/api/tag-rules/{rule_id}", {"keyword": "市场", "tag": "市场资讯"}
                )["rule"]
                self.assertEqual(updated["keyword"], "市场")
                preview = json_request("GET", f"/api/tag-rules/{rule_id}/preview")["articles"]
                self.assertEqual([article["title"] for article in preview], ["行业市场月报"])
                json_request("DELETE", f"/api/tag-rules/{rule_id}")
                self.assertEqual(json_request("GET", "/api/tag-rules")["rules"], [])
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                feed_server.shutdown()
                feed_server.server_close()
                feed_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
