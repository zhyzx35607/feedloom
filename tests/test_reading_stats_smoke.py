"""端到端验证真实订阅数据的每周阅读统计和文章筛选。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlencode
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


class ReadingStatsSmokeTest(unittest.TestCase):
    def test_import_read_switch_week_and_filter_matching_articles(self) -> None:
        now = datetime.now(timezone.utc)
        current_monday = now.date() - timedelta(days=now.weekday())
        previous_monday = current_monday - timedelta(days=7)
        feed_data = {
            "/source-a.xml": (
                "统计来源甲",
                [("本周甲一", current_monday), ("本周甲二", current_monday + timedelta(days=1))],
            ),
            "/source-b.xml": (
                "统计来源乙",
                [("本周乙一", current_monday + timedelta(days=2)), ("上周乙一", previous_monday + timedelta(days=2))],
            ),
        }
        web_process: subprocess.Popen | None = None
        feed_server: ThreadingHTTPServer | None = None
        feed_thread: threading.Thread | None = None

        class FeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                data = feed_data.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                title, entries = data
                origin = f"http://127.0.0.1:{self.server.server_port}"
                items = "".join(
                    "<item>"
                    f"<title>{article_title}</title>"
                    f"<link>{origin}/article/{article_title}</link>"
                    f"<description>{article_title} 的订阅文章内容。</description>"
                    f"<pubDate>{format_datetime(datetime.combine(published, time(12), timezone.utc))}</pubDate>"
                    "</item>"
                    for article_title, published in entries
                )
                body = (
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    f"<rss version='2.0'><channel><title>{title}</title>"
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

            with tempfile.TemporaryDirectory(prefix=".feedloom-reading-stats-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                origin = f"http://127.0.0.1:{feed_server.server_port}"
                for path in feed_data:
                    run_cli(database, "add", origin + path)
                run_cli(database, "update")

                port = _free_port()
                base_url = f"http://127.0.0.1:{port}"
                web_process = _start_web(database, port)
                _wait_for_web(web_process, base_url)
                with urlopen(base_url, timeout=5) as response:
                    page = response.read().decode("utf-8")
                self.assertIn("阅读统计", page)
                self.assertIn("readingStatsView", page)

                articles = _json_request(base_url + "/api/articles")["articles"]
                by_title = {article["title"]: article for article in articles}
                self.assertEqual(set(by_title), {title for _, entries in feed_data.values() for title, _ in entries})
                feed_ids = {
                    feed["title"]: feed["id"]
                    for feed in _json_request(base_url + "/api/feeds")["feeds"]
                }

                article_id = by_title["本周甲一"]["id"]
                _json_request(base_url + "/api/queue", "POST", {
                    "article_id": article_id,
                    "topic": "每周统计验证",
                })
                _json_request(base_url + "/api/queue/read", "POST", {"article_id": article_id})

                this_week = _json_request(
                    base_url + "/api/reading-stats?" + urlencode({"week": current_monday.isoformat()})
                )
                self.assertEqual(this_week["week_start"], current_monday.isoformat())
                self.assertEqual(this_week["read_count"], 1)
                self.assertEqual(this_week["unread_count"], 3)
                self.assertEqual(this_week["previous_read_count"], 0)
                self.assertEqual(this_week["change"], 1)
                source_counts = {
                    source["feed_title"]: (source["read_count"], source["unread_count"])
                    for source in this_week["sources"]
                }
                self.assertEqual(source_counts, {"统计来源甲": (1, 1), "统计来源乙": (0, 2)})

                last_week = _json_request(
                    base_url + "/api/reading-stats?" + urlencode({"week": previous_monday.isoformat()})
                )
                self.assertEqual(last_week["week_start"], previous_monday.isoformat())
                self.assertEqual(last_week["read_count"], 0)
                self.assertEqual(last_week["unread_count"], 3)

                read_articles = _json_request(
                    base_url + "/api/articles?" + urlencode({
                        "read": "read", "week_start": current_monday.isoformat(),
                    })
                )["articles"]
                self.assertEqual([article["id"] for article in read_articles], [article_id])
                source_a_unread = _json_request(
                    base_url + "/api/articles?" + urlencode({
                        "read": "unread",
                        "feed": feed_ids["统计来源甲"],
                    })
                )["articles"]
                self.assertEqual([article["title"] for article in source_a_unread], ["本周甲二"])
                unread_articles = _json_request(
                    base_url + "/api/articles?" + urlencode({
                        "read": "unread",
                    })
                )["articles"]
                self.assertEqual(
                    {article["title"] for article in unread_articles},
                    {"本周甲二", "本周乙一", "上周乙一"},
                )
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
