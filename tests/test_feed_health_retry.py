"""Manual source retries keep prior article reading and favorite state."""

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
from urllib.request import Request, urlopen

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def _rss_document(existing_title: str, existing_summary: str, include_new: bool) -> bytes:
    new_item = """
      <item>
        <title>Newly discovered article</title>
        <link>https://articles.example.test/new</link>
        <guid>https://articles.example.test/new</guid>
        <description>Added by a successful retry.</description>
      </item>
    """ if include_new else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <title>Retry feed</title>
      <link>https://articles.example.test/</link>
      <item>
        <title>{existing_title}</title>
        <link>https://articles.example.test/existing</link>
        <guid>https://articles.example.test/existing</guid>
        <description>{existing_summary}</description>
      </item>
      {new_item}
    </channel></rss>""".encode("utf-8")


def _json_request(base_url: str, path: str, method: str = "GET") -> dict:
    request = Request(
        base_url + path,
        data=b"{}" if method == "POST" else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


class FeedHealthRetryTest(unittest.TestCase):
    def test_web_retry_preserves_read_and_favorite_states_on_failure_and_success(self) -> None:
        source_state = {"available": False, "hits": 0}
        successful_document = _rss_document(
            "Updated existing article", "Changed during retry.", include_new=True
        )

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                source_state["hits"] += 1
                if not source_state["available"]:
                    body = b"temporary source failure"
                    self.send_response(503, "Service Unavailable")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(successful_document)))
                self.end_headers()
                self.wfile.write(successful_document)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_server.daemon_threads = True
        self.addCleanup(source_server.server_close)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        self.addCleanup(source_thread.join, timeout=2)
        self.addCleanup(source_server.shutdown)
        source_url = f"http://127.0.0.1:{source_server.server_port}/feed.xml"
        web_process: subprocess.Popen | None = None

        try:
            with tempfile.TemporaryDirectory(prefix="feedloom-health-retry-") as directory:
                database = Path(directory) / "feedloom.json"
                store = Store(database)
                feed = store.add_feed(source_url, "Retry feed")
                store.save_feed(
                    feed["id"],
                    "Retry feed",
                    "https://articles.example.test/",
                    [
                        {
                            "title": "Original article",
                            "link": "https://articles.example.test/existing",
                            "summary": "Original summary.",
                        }
                    ],
                )
                article = store.articles(limit=None)[0]
                article_id = article["id"]
                self.assertTrue(store.mark_article_read(article_id))
                self.assertTrue(store.set_article_favorite(article_id, True))
                read_at = Store(database).get_article(article_id)["read_at"]
                self.assertTrue(
                    Store(database).record_feed_failure(feed["id"], "prior failure")
                )
                other_feed = store.add_feed(
                    source_url.replace("/feed.xml", "/untouched.xml"), "Untouched feed"
                )
                store.save_feed(
                    other_feed["id"],
                    "Untouched feed",
                    "https://untouched.example.test/",
                    [
                        {
                            "title": "Unchanged article",
                            "link": "https://untouched.example.test/existing",
                            "summary": "Not part of this retry.",
                        }
                    ],
                )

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
                        with urlopen(base_url, timeout=1):
                            break
                    except (OSError, URLError) as exc:
                        last_error = exc
                        time.sleep(0.1)
                else:
                    self.fail(f"网页应用未能启动：{last_error}")

                initial_health = {
                    item["id"]: item
                    for item in _json_request(base_url, "/api/feed-health")["feeds"]
                }
                self.assertEqual(set(initial_health), {feed["id"], other_feed["id"]})
                self.assertEqual(initial_health[feed["id"]]["status"], "failure")
                self.assertEqual(initial_health[feed["id"]]["error_summary"], "prior failure")
                self.assertTrue(initial_health[feed["id"]]["retry_pending"])
                self.assertEqual(initial_health[other_feed["id"]]["status"], "success")
                self.assertEqual(
                    [item["id"] for item in _json_request(
                        base_url, "/api/feed-health?anomalies=1"
                    )["feeds"]],
                    [feed["id"]],
                )

                retry_path = f"/api/feeds/{feed['id']}/retry"
                failed = _json_request(base_url, retry_path, "POST")
                self.assertEqual(len(failed["result"]["errors"]), 1)
                self.assertIn("503", failed["result"]["errors"][0]["error"])
                self.assertEqual(failed["result"]["new_articles"], 0)
                self.assertEqual(failed["feed"]["status"], "failure")
                self.assertTrue(failed["feed"]["retry_pending"])
                self.assertEqual(failed["feed"]["consecutive_failures"], 2)
                self.assertEqual(failed["feed"]["last_success_at"], article["fetched_at"])
                self.assertTrue(failed["feed"]["last_fetched_at"])
                self.assertIn("503", failed["feed"]["error_summary"])
                self.assertEqual(failed["feed"]["article_count"], 1)
                self.assertEqual(failed["feed"]["last_success_article_count"], 1)
                self.assertTrue(failed["articles_are_retained"])
                self.assertEqual(len(failed["articles"]), 1)
                self.assertEqual(failed["articles"][0]["id"], article_id)
                self.assertEqual(failed["articles"][0]["read_at"], read_at)
                self.assertTrue(failed["articles"][0]["is_favorite"])

                failed_health = {
                    item["id"]: item
                    for item in _json_request(base_url, "/api/feed-health")["feeds"]
                }
                self.assertEqual(failed_health[feed["id"]], failed["feed"])
                self.assertEqual(
                    failed_health[other_feed["id"]], initial_health[other_feed["id"]]
                )
                listed_feeds = {
                    item["id"]: item
                    for item in _json_request(base_url, "/api/feeds")["feeds"]
                }
                self.assertEqual(listed_feeds[feed["id"]], failed["feed"])

                after_failure = Store(database).get_article(article_id)
                self.assertEqual(after_failure["read_at"], read_at)
                self.assertTrue(after_failure["is_favorite"])
                self.assertEqual(after_failure["title"], "Original article")
                self.assertEqual(after_failure["summary"], "Original summary.")

                source_state["available"] = True
                succeeded = _json_request(base_url, retry_path, "POST")
                self.assertEqual(succeeded["result"]["errors"], [])
                self.assertEqual(succeeded["result"]["new_articles"], 1)
                self.assertEqual(succeeded["feed"]["status"], "success")
                self.assertFalse(succeeded["feed"]["retry_pending"])
                self.assertEqual(succeeded["feed"]["consecutive_failures"], 0)
                self.assertEqual(succeeded["feed"]["last_error"], "")
                self.assertEqual(succeeded["feed"]["error_summary"], "")
                self.assertEqual(succeeded["feed"]["article_count"], 2)
                self.assertEqual(succeeded["feed"]["last_success_article_count"], 2)
                self.assertFalse(succeeded["articles_are_retained"])
                self.assertEqual(len(succeeded["articles"]), 1)
                self.assertEqual(succeeded["articles"][0]["title"], "Newly discovered article")

                recovered_health = {
                    item["id"]: item
                    for item in _json_request(base_url, "/api/feed-health")["feeds"]
                }
                self.assertEqual(recovered_health[feed["id"]], succeeded["feed"])
                self.assertEqual(
                    recovered_health[other_feed["id"]], initial_health[other_feed["id"]]
                )
                self.assertEqual(
                    _json_request(base_url, "/api/feed-health?anomalies=1")["feeds"], []
                )
                recovered_articles = {
                    item["id"]: item
                    for item in _json_request(
                        base_url, f"/api/articles?feed={feed['id']}"
                    )["articles"]
                }
                self.assertEqual(len(recovered_articles), 2)
                self.assertEqual(recovered_articles[article_id]["title"], "Updated existing article")
                self.assertEqual(recovered_articles[article_id]["read_at"], read_at)
                self.assertTrue(recovered_articles[article_id]["is_favorite"])

                after_success = Store(database).get_article(article_id)
                self.assertEqual(after_success["title"], "Updated existing article")
                self.assertEqual(after_success["summary"], "Changed during retry.")
                self.assertEqual(after_success["read_at"], read_at)
                self.assertTrue(after_success["is_favorite"])

                repeated_success = _json_request(base_url, retry_path, "POST")
                self.assertEqual(repeated_success["result"]["errors"], [])
                self.assertEqual(repeated_success["result"]["new_articles"], 0)
                self.assertFalse(repeated_success["articles_are_retained"])
                self.assertEqual(repeated_success["articles"], [])
                self.assertEqual(repeated_success["feed"]["status"], "success")
                self.assertEqual(source_state["hits"], 3)
        finally:
            if web_process is not None and web_process.poll() is None:
                web_process.terminate()
                try:
                    web_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    web_process.kill()
                    web_process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
