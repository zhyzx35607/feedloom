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
from urllib.error import HTTPError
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


def _download_request(url: str, payload: dict) -> tuple[bytes, str, str]:
    request = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return (
            response.read(),
            response.headers.get_content_type(),
            response.headers.get("Content-Disposition", ""),
        )


def _json_error_request(url: str, payload: dict) -> tuple[int, dict]:
    try:
        _json_request(url, "POST", payload)
    except HTTPError as error:
        with error:
            return error.code, json.loads(error.read().decode("utf-8"))
    raise AssertionError("expected an HTTP error response")


class NewsletterExportSmokeTest(unittest.TestCase):
    def test_real_web_filters_articles_previews_and_downloads_newsletter(self) -> None:
        today = date.today()
        feed_data = {
            "/weekly.xml": (
                "本周来源",
                [
                    ("晚间简报精选", "摘要乙：晚间产品更新。", datetime.combine(today, time(18), timezone.utc)),
                    ("已读文章", "这篇已经读过。", datetime.combine(today, time(12), timezone.utc)),
                    ("上午简报精选", "摘要甲：上午产品更新。", datetime.combine(today, time(9), timezone.utc)),
                    (
                        "更早文章",
                        "这篇不在所选日期。",
                        datetime.combine(today - timedelta(days=1), time(12), timezone.utc),
                    ),
                ],
            ),
            "/other.xml": (
                "其他来源",
                [("其他来源文章", "不应进入这份简报。", datetime.combine(today, time(13), timezone.utc))],
            ),
        }
        feed_server: ThreadingHTTPServer | None = None
        feed_thread: threading.Thread | None = None
        web_process: subprocess.Popen | None = None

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
                    f"<title>{name}</title><link>{origin}/article/{name}</link>"
                    f"<description>{summary}</description>"
                    f"<pubDate>{format_datetime(published)}</pubDate>"
                    "</item>"
                    for name, summary, published in entries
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

        def run_cli(database: Path, *args: str) -> None:
            subprocess.run(
                [sys.executable, "-m", "feedloom", "--db", str(database), *args],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        try:
            feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
            feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
            feed_thread.start()

            with tempfile.TemporaryDirectory(prefix=".feedloom-newsletter-smoke-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                origin = f"http://127.0.0.1:{feed_server.server_port}"
                run_cli(database, "add", origin + "/weekly.xml")
                run_cli(database, "add", origin + "/other.xml")
                run_cli(database, "update")

                base_url = f"http://127.0.0.1:{_free_port()}"
                web_process = _start_web(database, int(base_url.rsplit(":", 1)[1]))
                _wait_for_web(web_process, base_url)
                with urlopen(base_url, timeout=5) as response:
                    page = response.read().decode("utf-8")
                self.assertIn('id="articlesTab"', page)
                self.assertIn('id="articleView"', page)
                self.assertIn('id="articleSort"', page)
                self.assertIn("最早优先", page)
                self.assertIn("加入邮件简报", page)
                self.assertIn('id="newsletterHtmlPreview"', page)
                self.assertIn('id="newsletterTextPreview"', page)
                self.assertIn('id="downloadNewsletterHtml"', page)
                self.assertIn('id="downloadNewsletterText"', page)
                self.assertIn('id=\'downloadReadingSummaryBtn\'', page)
                self.assertIn("selectedReadingDigestTitle.id='selectedReadingDigestTitle'", page)
                self.assertIn("selectedReadingDigestButton.id='previewSelectedReadingDigestBtn'", page)
                self.assertIn('id=\'downloadSelectedReadingDigestBtn\'', page)
                self.assertIn("new Blob", page)

                feeds = _json_request(base_url + "/api/feeds")["feeds"]
                weekly_id = next(feed["id"] for feed in feeds if feed["title"] == "本周来源")
                all_articles = _json_request(base_url + "/api/articles")["articles"]
                by_title = {article["title"]: article for article in all_articles}
                self.assertEqual(
                    set(by_title), {name for _, entries in feed_data.values() for name, _, _ in entries}
                )
                read_id = by_title["已读文章"]["id"]
                _json_request(base_url + "/api/queue", "POST", {
                    "article_id": read_id, "topic": "简报筛选验证",
                })
                _json_request(base_url + "/api/queue/read", "POST", {"article_id": read_id})

                selected = _json_request(
                    base_url + "/api/articles?" + urlencode({
                        "feed": weekly_id, "date": today.isoformat(), "read": "unread",
                    })
                )["articles"]
                self.assertEqual(
                    {article["title"] for article in selected},
                    {"上午简报精选", "晚间简报精选"},
                )
                # The real page's oldest-first selection sends IDs in this order.
                selected_oldest_first = sorted(selected, key=lambda article: article["published"])
                selected_titles = [article["title"] for article in selected_oldest_first]
                self.assertEqual(selected_titles, ["上午简报精选", "晚间简报精选"])
                selected_ids = [article["id"] for article in selected_oldest_first]
                _json_request(base_url + "/api/digest/read", "POST", {
                    "article_id": selected_ids[0],
                })
                _json_request(
                    base_url + f"/api/articles/{selected_ids[1]}/favorite", "POST"
                )
                selected_state_url = base_url + "/api/articles?" + urlencode(
                    [("id", article_id) for article_id in selected_ids]
                )

                def selected_reading_states() -> dict[str, tuple[str, bool]]:
                    articles = _json_request(selected_state_url)["articles"]
                    return {
                        article["id"]: (
                            article.get("read_at") or "",
                            bool(article.get("is_favorite")),
                        )
                        for article in articles
                    }

                states_before_summary = selected_reading_states()
                self.assertTrue(states_before_summary[selected_ids[0]][0])
                self.assertTrue(states_before_summary[selected_ids[1]][1])
                requested_ids = list(reversed(selected_ids))
                reading_summary = _json_request(
                    base_url + "/api/reading-summary",
                    "POST",
                    {"article_ids": requested_ids, "sort": "oldest"},
                )
                self.assertEqual(reading_summary["article_count"], 2)
                self.assertEqual(reading_summary["article_ids"], selected_ids)
                self.assertTrue(reading_summary["markdown"].startswith("# 阅读摘要\n"))
                self.assertLess(
                    reading_summary["markdown"].index("上午简报精选"),
                    reading_summary["markdown"].index("晚间简报精选"),
                )
                self.assertNotIn("更早文章", reading_summary["markdown"])
                self.assertNotIn("已读文章", reading_summary["markdown"])
                self.assertNotIn("其他来源文章", reading_summary["markdown"])
                self.assertEqual(selected_reading_states(), states_before_summary)
                for payload, expected_status in (
                    ({"article_ids": []}, 400),
                    ({"article_ids": [selected_ids[0], selected_ids[0]]}, 400),
                    ({"article_ids": ["missing-article"]}, 404),
                    ({"article_ids": selected_ids, "sort": "unsupported"}, 400),
                ):
                    with self.subTest(reading_summary_payload=payload):
                        status, error = _json_error_request(
                            base_url + "/api/reading-summary", payload
                        )
                        self.assertEqual(status, expected_status)
                        self.assertTrue(error["error"])

                selected_digest = _json_request(
                    base_url + "/api/selected-reading-digest",
                    "POST",
                    {"article_ids": selected_ids, "title": "本周选读"},
                )
                self.assertEqual(selected_digest["article_count"], 2)
                self.assertEqual(selected_digest["article_ids"], selected_ids)
                self.assertTrue(selected_digest["markdown"].startswith("# 本周选读\n"))
                self.assertLess(
                    selected_digest["markdown"].index("上午简报精选"),
                    selected_digest["markdown"].index("晚间简报精选"),
                )
                self.assertIn("摘要甲：上午产品更新。", selected_digest["markdown"])
                self.assertIn("摘要乙：晚间产品更新。", selected_digest["markdown"])
                self.assertIn("- 来源：本周来源", selected_digest["markdown"])
                for payload, expected_status in (
                    ({"article_ids": []}, 400),
                    ({"article_ids": [selected_ids[0], selected_ids[0]]}, 400),
                    ({"article_ids": ["missing-article"]}, 404),
                ):
                    with self.subTest(selected_digest_payload=payload):
                        status, error = _json_error_request(
                            base_url + "/api/selected-reading-digest", payload
                        )
                        self.assertEqual(status, expected_status)
                        self.assertTrue(error["error"])

                result = _json_request(base_url + "/api/newsletter", "POST", {
                    "title": "本周订阅简报",
                    "article_ids": list(reversed(selected_ids)),
                    "sort": "oldest",
                })

                self.assertEqual(result["article_count"], 2)
                self.assertEqual(result["article_ids"], selected_ids)
                self.assertIn("本周订阅简报", result["html"])
                self.assertIn("上午简报精选", result["html"])
                self.assertIn("摘要甲：上午产品更新。", result["html"])
                self.assertIn("/article/上午简报精选", result["html"])
                self.assertIn("晚间简报精选", result["text"])
                self.assertIn("摘要乙：晚间产品更新。", result["text"])
                self.assertIn("/article/晚间简报精选", result["text"])
                self.assertLess(result["text"].index("上午简报精选"), result["text"].index("晚间简报精选"))
                self.assertNotIn("已读文章", result["text"])

                html_bytes, html_type, html_disposition = _download_request(
                    base_url + "/api/newsletter/download",
                    {
                        "title": "本周订阅简报",
                        "article_ids": list(reversed(selected_ids)),
                        "sort": "oldest",
                        "format": "html",
                    },
                )
                text_bytes, text_type, text_disposition = _download_request(
                    base_url + "/api/newsletter/download",
                    {
                        "title": "本周订阅简报",
                        "article_ids": list(reversed(selected_ids)),
                        "sort": "oldest",
                        "format": "text",
                    },
                )
                self.assertEqual(html_type, "text/html")
                self.assertEqual(text_type, "text/plain")
                self.assertIn('filename="feedloom-newsletter.html"', html_disposition)
                self.assertIn('filename="feedloom-newsletter.txt"', text_disposition)
                self.assertEqual(html_bytes.decode("utf-8"), result["html"])
                self.assertEqual(text_bytes.decode("utf-8"), result["text"])
                html_download = Path(directory) / "邮件简报.html"
                text_download = Path(directory) / "邮件简报.txt"
                html_download.write_bytes(html_bytes)
                text_download.write_bytes(text_bytes)
                downloaded_html = html_download.read_text(encoding="utf-8")
                downloaded_text = text_download.read_text(encoding="utf-8")
                self.assertIn("上午简报精选", downloaded_html)
                self.assertLess(downloaded_text.index("上午简报精选"), downloaded_text.index("晚间简报精选"))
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
