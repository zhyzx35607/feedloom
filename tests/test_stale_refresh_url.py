"""确保地址确认后完成的旧抓取不能覆盖订阅状态。"""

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


class StaleRefreshURLTest(unittest.TestCase):
    def test_old_success_and_failure_do_not_overwrite_confirmed_url(self) -> None:
        gates = {
            "/old-redirect.xml": (threading.Event(), threading.Event()),
            "/old-failure.xml": (threading.Event(), threading.Event()),
        }

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                gate = gates.get(self.path)
                if gate:
                    started, release = gate
                    started.set()
                    release.wait(timeout=5)
                if self.path == "/old-redirect.xml":
                    self.send_response(302)
                    self.send_header("Location", f"{base_url}/candidate.xml")
                    self.end_headers()
                    return
                if self.path == "/old-failure.xml":
                    body = "本地测试源暂不可用".encode("utf-8")
                    self.send_response(503, "Service Unavailable")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path not in {
                    "/candidate.xml",
                    "/current-success.xml",
                    "/current-failure.xml",
                }:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(RSS_DOCUMENT)))
                self.end_headers()
                self.wfile.write(RSS_DOCUMENT)

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"

        try:
            with tempfile.TemporaryDirectory(prefix="feedloom-stale-refresh-") as directory:
                store = Store(Path(directory) / "feedloom.json")
                for old_path, current_path in (
                    ("/old-redirect.xml", "/current-success.xml"),
                    ("/old-failure.xml", "/current-failure.xml"),
                ):
                    old_url = f"{base_url}{old_path}"
                    current_url = f"{base_url}{current_path}"
                    feed = store.add_feed(old_url)
                    result_holder: dict = {}
                    error_holder: list[BaseException] = []

                    def fetch_old_url() -> None:
                        try:
                            result_holder.update(refresh(store, old_url))
                        except BaseException as exc:
                            error_holder.append(exc)

                    worker = threading.Thread(target=fetch_old_url)
                    worker.start()
                    started, release = gates[old_path]
                    self.assertTrue(started.wait(timeout=5))
                    store.update_feed_url(feed["id"], current_url)
                    self.assertEqual(refresh(store, current_url)["errors"], [])
                    prior_candidate = f"{base_url}/previous-candidate.xml"
                    if old_path == "/old-failure.xml":
                        self.assertTrue(
                            store.record_feed_failure(
                                feed["id"],
                                "已发现待确认的新地址",
                                redirect_candidate_url=prior_candidate,
                                expected_url=current_url,
                            )
                        )
                    health_before_stale_result = next(
                        item for item in store.feed_health() if item["id"] == feed["id"]
                    )

                    release.set()
                    worker.join(timeout=5)
                    self.assertFalse(worker.is_alive())
                    self.assertEqual(error_holder, [])
                    self.assertEqual(result_holder.get("updated"), 0)
                    self.assertEqual(result_holder.get("errors"), [])

                    health_after_stale_result = next(
                        item for item in store.feed_health() if item["id"] == feed["id"]
                    )
                    self.assertEqual(health_after_stale_result["url"], current_url)
                    self.assertEqual(
                        health_after_stale_result["last_success_at"],
                        health_before_stale_result["last_success_at"],
                    )
                    if old_path == "/old-failure.xml":
                        self.assertEqual(
                            health_after_stale_result["last_error"], "已发现待确认的新地址"
                        )
                        self.assertEqual(health_after_stale_result["consecutive_failures"], 1)
                        self.assertEqual(
                            health_after_stale_result["redirect_candidate_url"], prior_candidate
                        )
                        self.assertTrue(
                            store.record_feed_failure(
                                feed["id"], "后续普通失败", expected_url=current_url
                            )
                        )
                        cleared_candidate = next(
                            item
                            for item in store.feed_health()
                            if item["id"] == feed["id"]
                        )
                        self.assertEqual(cleared_candidate["redirect_candidate_url"], "")
                    else:
                        self.assertEqual(health_after_stale_result["last_error"], "")
                        self.assertEqual(health_after_stale_result["consecutive_failures"], 0)
                        self.assertEqual(
                            health_after_stale_result["redirect_candidate_url"], ""
                        )
        finally:
            for _started, release in gates.values():
                release.set()
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
