"""端到端验证稍后阅读顺序、连续阅读状态及本地持久化。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web


ROOT = Path(__file__).resolve().parents[1]


def _json_request(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


class ReadingQueueSmokeTest(unittest.TestCase):
    def test_real_cli_and_web_queue_order_continuous_reading_and_restart(self) -> None:
        web_process: subprocess.Popen | None = None
        feed_server: ThreadingHTTPServer | None = None
        feed_thread: threading.Thread | None = None

        class FeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path != "/feed.xml":
                    self.send_error(404)
                    return
                origin = f"http://127.0.0.1:{self.server.server_port}"
                items = "".join(
                    f"<item><title>队列文章{number}</title><link>{origin}/article/{number}</link>"
                    f"<description>第{number}篇用于连续阅读验证。</description>"
                    f"<pubDate>Thu, {number:02d} Dec 2026 12:00:00 +0000</pubDate></item>"
                    for number in (1, 2, 3)
                )
                body = (
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    f"<rss version='2.0'><channel><title>稍后阅读验证订阅</title>"
                    f"<link>{origin}/</link>{items}</channel></rss>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format: str, *_args: object) -> None:
                pass

        def run_cli(database: Path, *args: str) -> str:
            result = subprocess.run(
                [sys.executable, "-m", "feedloom", "--db", str(database), *args],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            return result.stdout

        try:
            feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
            feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
            feed_thread.start()

            with tempfile.TemporaryDirectory(prefix=".feedloom-queue-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
                run_cli(database, "add", feed_url)
                run_cli(database, "update")
                listed = run_cli(database, "articles")
                for number in (1, 2, 3):
                    self.assertIn(f"队列文章{number}", listed)

                port = _free_port()
                base_url = f"http://127.0.0.1:{port}"
                web_process = _start_web(database, port)
                _wait_for_web(web_process, base_url)

                with urlopen(base_url, timeout=5) as response:
                    page = response.read().decode("utf-8")
                for label in ("稍后阅读", "加入稍后阅读", "上一篇", "下一篇", "读完并继续"):
                    self.assertIn(label, page)
                for reader_option in (
                    "articles:window.currentArticles",
                    "onNavigate:navigateArticle",
                    "queueItems:article.in_queue?queueOrder:[]",
                    "onQueueNavigate:navigateQueue",
                ):
                    self.assertIn(reader_option, page)

                articles = _json_request(base_url + "/api/articles")["articles"]
                by_title = {article["title"]: article for article in articles}
                ids = [by_title[f"队列文章{number}"]["id"] for number in (1, 2, 3)]
                for article_id in ids:
                    _json_request(base_url + "/api/queue", "POST", {
                        "article_id": article_id,
                        "topic": "连续阅读",
                    })

                # 在阅读清单页面使用的接口里把第三篇移到首位。
                _json_request(base_url + "/api/queue/reorder", "POST", {
                    "article_id": ids[2],
                    "position": 1,
                })
                queue = _json_request(base_url + "/api/queue")["articles"]
                expected_order = [ids[2], ids[0], ids[1]]
                self.assertEqual([item["id"] for item in queue], expected_order)
                self.assertEqual([item["position"] for item in queue], [1, 2, 3])

                # 逐篇使用阅读器“读完并继续”调用的 API 响应前进，末篇应没有下一篇。
                current_id = expected_order[0]
                for index, article_id in enumerate(expected_order):
                    self.assertEqual(current_id, article_id)
                    result = _json_request(
                        base_url + "/api/queue/read", "POST", {"article_id": current_id}
                    )
                    next_id = expected_order[index + 1] if index + 1 < len(expected_order) else None
                    self.assertEqual(result["next_article_id"], next_id)
                    current_id = next_id
                    current = _json_request(base_url + "/api/queue")["articles"]
                    self.assertEqual([item["id"] for item in current], expected_order)
                    self.assertEqual(
                        [bool(item["read_at"]) for item in current],
                        [position <= index for position in range(3)],
                    )

                _stop_web(web_process)
                web_process = None
                web_process = _start_web(database, port)
                _wait_for_web(web_process, base_url)
                restored = _json_request(base_url + "/api/queue")["articles"]
                self.assertEqual([item["id"] for item in restored], expected_order)
                self.assertTrue(all(item["read_at"] for item in restored))
                cli_queue = run_cli(database, "queue", "list")
                self.assertLess(cli_queue.index("1. [已读]"), cli_queue.index("2. [已读]"))
                self.assertLess(cli_queue.index("2. [已读]"), cli_queue.index("3. [已读]"))
        finally:
            if web_process is not None:
                _stop_web(web_process)
            if feed_server is not None:
                feed_server.shutdown()
                feed_server.server_close()
            if feed_thread is not None:
                feed_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
