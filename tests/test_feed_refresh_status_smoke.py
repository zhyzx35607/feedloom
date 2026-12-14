"""用本地 RSS 服务验证抓取结果按订阅源隔离并持久化。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest

from feedloom.feeds import refresh
from feedloom.store import Store

ROOT = Path(__file__).resolve().parents[1]
RSS_DOCUMENT = (ROOT / "examples" / "sample-feed.xml").read_bytes()


class FeedRefreshStatusSmokeTest(unittest.TestCase):
    def test_local_success_and_failure_are_independent_and_persisted(self) -> None:
        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path == "/ok.xml":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                    self.send_header("Content-Length", str(len(RSS_DOCUMENT)))
                    self.end_headers()
                    self.wfile.write(RSS_DOCUMENT)
                    return
                if self.path == "/unavailable.xml":
                    body = b"local source unavailable"
                    self.send_response(503, "Service Unavailable")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_error(404)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        source_base = f"http://127.0.0.1:{source_server.server_port}"

        try:
            with tempfile.TemporaryDirectory(prefix="feedloom-refresh-status-") as directory:
                database = Path(directory) / "feedloom.json"
                store = Store(database)
                success_feed = store.add_feed(f"{source_base}/ok.xml", title="A local success")
                failure_feed = store.add_feed(
                    f"{source_base}/unavailable.xml", title="B local failure"
                )

                result = refresh(store)

                self.assertEqual(result["updated"], 1)
                self.assertEqual(result["articles"], 2)
                self.assertEqual([feed["id"] for feed in result["feeds"]], [success_feed["id"]])
                self.assertEqual([error["id"] for error in result["errors"]], [failure_feed["id"]])

                reopened = Store(database)
                health_by_id = {feed["id"]: feed for feed in reopened.feed_health()}
                self.assertEqual(health_by_id[success_feed["id"]]["status"], "success")
                self.assertEqual(health_by_id[success_feed["id"]]["article_count"], 2)
                self.assertEqual(
                    health_by_id[success_feed["id"]]["last_success_article_count"], 2
                )
                self.assertTrue(health_by_id[success_feed["id"]]["last_success_at"])
                self.assertEqual(health_by_id[success_feed["id"]]["consecutive_failures"], 0)
                self.assertEqual(health_by_id[failure_feed["id"]]["status"], "failure")
                self.assertEqual(health_by_id[failure_feed["id"]]["article_count"], 0)
                self.assertEqual(
                    health_by_id[failure_feed["id"]]["last_success_article_count"], 0
                )
                self.assertFalse(health_by_id[failure_feed["id"]]["last_success_at"])
                self.assertEqual(health_by_id[failure_feed["id"]]["consecutive_failures"], 1)
                self.assertTrue(health_by_id[failure_feed["id"]]["last_error"])
        finally:
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
