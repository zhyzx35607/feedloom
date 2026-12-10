"""用本地 HTTP 源验证抓取失败、重试和状态持久化。"""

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
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from feedloom.store import Store

ROOT = Path(__file__).resolve().parents[1]


RSS_DOCUMENT = '''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>本地健康检查订阅源</title><link>http://127.0.0.1/</link>
  <item><title>重试后抓取的新文章</title>
    <link>http://127.0.0.1/article-after-retry</link>
    <description>此文章由本地 RSS 服务提供。</description>
    <pubDate>Tue, 08 Dec 2026 09:00:00 GMT</pubDate>
  </item>
</channel></rss>'''.encode("utf-8")


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def _request(
    base_url: str,
    path: str = "/",
    method: str = "GET",
    payload: dict | None = None,
) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    with urlopen(request, timeout=5) as response:
        return response.read()


def _json_request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    return json.loads(_request(base_url, path, method, payload).decode("utf-8"))


class SourceHealthSmokeTest(unittest.TestCase):
    def test_failed_fetch_can_be_retried_and_persists_new_article(self) -> None:
        source_state = {"available": False}

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if not source_state["available"]:
                    self.send_response(503, "Service Unavailable")
                    body = "本地示例源暂不可用".encode("utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(RSS_DOCUMENT)))
                self.end_headers()
                self.wfile.write(RSS_DOCUMENT)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        source_url = f"http://127.0.0.1:{source_server.server_port}/feed.xml"
        web_process: subprocess.Popen | None = None
        try:
            with tempfile.TemporaryDirectory(
                prefix=".feedloom-source-health-", dir=ROOT
            ) as directory:
                database = Path(directory) / "feedloom.json"
                store = Store(database)
                feed = store.add_feed(source_url, title="本地健康检查订阅源")
                port = _free_port()
                base_url = f"http://127.0.0.1:{port}"
                web_process = subprocess.Popen(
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
                deadline = time.monotonic() + 15
                last_error: OSError | URLError | None = None
                while time.monotonic() < deadline:
                    if web_process.poll() is not None:
                        self.fail(f"网页应用提前退出，状态码：{web_process.returncode}")
                    try:
                        _request(base_url)
                        break
                    except (OSError, URLError) as exc:
                        last_error = exc
                        time.sleep(0.1)
                else:
                    self.fail(f"网页应用未能启动：{last_error}")

                initial_health = _json_request(base_url, "/api/feed-health")
                self.assertEqual(initial_health["feeds"][0]["status"], "pending")

                retry_path = f"/api/feeds/{feed['id']}/retry"
                failed = _json_request(base_url, retry_path, "POST", {})
                self.assertEqual(len(failed["result"]["errors"]), 1)
                self.assertIn("503", failed["result"]["errors"][0]["error"])
                self.assertEqual(failed["feed"]["status"], "failure")
                self.assertIn("503", failed["feed"]["error_summary"])
                self.assertEqual(failed["feed"]["article_count"], 0)

                source_state["available"] = True
                retried = _json_request(base_url, retry_path, "POST", {})
                self.assertEqual(retried["result"]["errors"], [])
                self.assertEqual(retried["result"]["new_articles"], 1)
                self.assertEqual(len(retried["result"]["new_article_ids"]), 1)
                self.assertEqual(
                    retried["articles"][0]["id"],
                    retried["result"]["new_article_ids"][0],
                )
                self.assertEqual(retried["feed"]["status"], "success")
                self.assertEqual(retried["articles"][0]["title"], "重试后抓取的新文章")
                self.assertEqual(
                    len(_json_request(
                        base_url,
                        "/api/articles?" + urlencode({"feed": feed["id"]}),
                    )["articles"]),
                    1,
                )
                article_path = "/api/articles?" + urlencode(
                    {"feed": feed["id"], "id": retried["articles"][0]["id"]}
                )
                selected_articles = _json_request(base_url, article_path)["articles"]
                self.assertEqual(
                    [article["id"] for article in selected_articles],
                    retried["result"]["new_article_ids"],
                )

                reopened = Store(database)
                succeeded_health = next(
                    item for item in reopened.feed_health() if item["id"] == feed["id"]
                )
                self.assertEqual(succeeded_health["status"], "success")
                self.assertEqual(succeeded_health["article_count"], 1)
                self.assertTrue(succeeded_health["last_fetched_at"])
                saved_articles = reopened.articles(feed_id=feed["id"])
                self.assertEqual(
                    saved_articles[0]["id"], retried["result"]["new_article_ids"][0]
                )
        finally:
            if web_process is not None and web_process.poll() is None:
                web_process.terminate()
                try:
                    web_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    web_process.kill()
                    web_process.wait(timeout=5)
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
