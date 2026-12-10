from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import urlencode

from feedloom.smoke import _free_port, _request, _stop_web, _wait_for_web
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class DailyDigestSmokeTest(unittest.TestCase):
    def test_import_generate_filter_open_and_mark_read(self) -> None:
        sample = (ROOT / "examples" / "sample-feed.xml").read_text(encoding="utf-8")
        today = date.today()
        yesterday = today - timedelta(days=1)

        def rss_sample(day: date, title: str) -> str:
            document = sample.replace("Feedloom 本地示例", title)
            for hour in (9, 8):
                old_date = "Tue, 08 Dec 2026 " + f"{hour:02d}:00:00 GMT"
                new_date = format_datetime(
                    datetime.combine(day, time(hour, tzinfo=timezone.utc)), usegmt=True
                )
                document = document.replace(old_date, new_date)
            return document

        atom = f'''<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>今日 Atom 样例</title>
  <link href="https://example.com/" />
  <entry><title>Atom 今日：整理待读文章</title><id>urn:feedloom:atom:1</id>
    <link href="https://example.com/atom-reading" />
    <updated>{today.isoformat()}T09:00:00Z</updated>
    <summary>这篇 Atom 示例用于验证跨订阅源的每日阅读摘要。</summary>
  </entry>
  <entry><title>Atom 今日：保留阅读时间</title><id>urn:feedloom:atom:2</id>
    <link href="https://example.com/atom-time" />
    <updated>{today.isoformat()}T08:00:00Z</updated>
    <summary>另一篇 Atom 示例文章，用于验证来源分组。</summary>
  </entry>
</feed>'''

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                source = f"http://127.0.0.1:{self.server.server_port}"
                if self.path == "/today.atom":
                    document = atom.replace("https://example.com", source)
                    content_type = "application/atom+xml; charset=utf-8"
                elif self.path.endswith(".xml"):
                    if self.path == "/previous.xml":
                        document = rss_sample(yesterday, "昨日 RSS 样例")
                    else:
                        document = rss_sample(today, "今日 RSS 样例")
                    document = document.replace("https://example.com", source)
                    content_type = "application/rss+xml; charset=utf-8"
                else:
                    document = "<html><body><article><h1>可打开的本地原文</h1></article></body></html>"
                    content_type = "text/html; charset=utf-8"
                body = document.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        source = f"http://127.0.0.1:{source_server.server_port}"
        environment = {**os.environ, "FEEDLOOM_SUMMARY_MODEL": ""}
        try:
            with tempfile.TemporaryDirectory(prefix=".feedloom-digest-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                opml = Path(directory) / "subscriptions.opml"
                opml.write_text(
                    '<opml version="2.0"><body><outline text="技术">'
                    f'<outline type="rss" text="今日 RSS 样例" xmlUrl="{source}/sample.xml" />'
                    '</outline><outline text="设计">'
                    f'<outline type="atom" text="今日 Atom 样例" xmlUrl="{source}/today.atom" />'
                    '</outline><outline text="回顾">'
                    f'<outline type="rss" text="昨日样例" xmlUrl="{source}/previous.xml" />'
                    '</outline></body></opml>',
                    encoding="utf-8",
                )

                def run_cli(*arguments: str) -> str:
                    result = subprocess.run(
                        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
                        cwd=ROOT, env=environment, capture_output=True,
                        text=True, encoding="utf-8", timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    return result.stdout

                self.assertIn("已导入 3 个订阅源", run_cli("import-opml", str(opml), "--yes"))
                run_cli("update")
                markdown = run_cli("digest", "--date", today.isoformat())
                self.assertIn("今天的阅读：让本地软件更简单", markdown)
                self.assertIn("本文介绍如何用本地优先的方式整理每日信息", markdown)

                base = f"http://127.0.0.1:{_free_port()}"
                process = subprocess.Popen(
                    [sys.executable, "-m", "feedloom", "--db", str(database), "web",
                     "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1]],
                    cwd=ROOT, env=environment,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                try:
                    _wait_for_web(process, base)
                    page = _request(base).decode("utf-8")
                    for control in ("digestView", "digestDate", "digestFeed", "digestTag", "digestGroupBy"):
                        self.assertIn(f'id="{control}"', page)
                    self.assertIn("data-digest-read", page)
                    self.assertIn("data-digest-queue", page)

                    def api(path: str, method: str = "GET", payload: dict | None = None) -> dict:
                        return json.loads(_request(base + path, method, payload))

                    feeds = {feed["url"]: feed["id"] for feed in api("/api/feeds")["feeds"]}
                    digest = api("/api/digest")
                    self.assertEqual((digest["date"], digest["count"], digest["method"]),
                                     (today.isoformat(), 4, "local"))
                    self.assertEqual(set(digest["available_dates"]), {today.isoformat(), yesterday.isoformat()})
                    self.assertEqual(digest["group_by"], "topic")
                    self.assertTrue(all(article["digest_summary"] for article in digest["articles"]))
                    by_source = api("/api/digest?group_by=source")
                    self.assertEqual({group["topic"] for group in by_source["groups"]},
                                     {"今日 RSS 样例", "今日 Atom 样例"})

                    previous_feed = feeds[source + "/previous.xml"]
                    filtered = api("/api/digest?" + urlencode({"feed": previous_feed}))
                    self.assertEqual((filtered["date"], filtered["count"]), (today.isoformat(), 0))
                    filtered_history = api("/api/digest?" + urlencode({
                        "date": yesterday.isoformat(), "feed": previous_feed,
                    }))
                    self.assertEqual(filtered_history["count"], 2)
                    self.assertTrue(all(article["feed_id"] == previous_feed for article in filtered_history["articles"]))
                    self.assertEqual(api("/api/digest?date=" + yesterday.isoformat())["count"], 2)
                    today_feed = feeds[source + "/sample.xml"]
                    rule = api("/api/tag-rules", "POST", {
                        "name": "样例标签", "feed_id": today_feed, "tag": "样例标签",
                    })["rule"]
                    api(f"/api/tag-rules/{rule['id']}/apply", "POST", {})
                    tagged = api("/api/digest?" + urlencode({"tag": "样例标签"}))
                    self.assertEqual(tagged["count"], 2)
                    self.assertTrue(all("样例标签" in article["tags"] for article in tagged["articles"]))
                    by_tag = api("/api/digest?group_by=tag")
                    self.assertIn("样例标签", {group["topic"] for group in by_tag["groups"]})
                    self.assertEqual(api("/api/digest?" + urlencode({
                        "date": today.isoformat(), "feed": previous_feed,
                    }))["count"], 0)

                    article = digest["articles"][0]
                    self.assertIn("可打开的本地原文", _request(article["link"]).decode("utf-8"))
                    api("/api/queue", "POST", {"article_id": article["id"], "topic": "每日阅读"})
                    self.assertEqual(len(api("/api/queue?unread=1")["articles"]), 1)
                    self.assertTrue(api("/api/digest/read", "POST", {"article_id": article["id"]})["ok"])
                    self.assertEqual(api("/api/queue?unread=1")["articles"], [])
                    regenerated = api("/api/digest", "POST", {"date": today.isoformat()})
                    self.assertEqual(regenerated["count"], 3)
                    self.assertNotIn(article["id"], [item["id"] for item in regenerated["articles"]])
                    api("/api/refresh", "POST", {})
                    self.assertEqual(api("/api/digest?date=" + today.isoformat())["count"], 3)
                finally:
                    _stop_web(process)
                self.assertNotIn(article["title"], run_cli("digest", "--date", today.isoformat()))
                saved_store = Store(database)
                saved_queue = saved_store.list_queue()
                self.assertEqual([item["id"] for item in saved_queue], [article["id"]])
                self.assertTrue(saved_queue[0]["read_at"])
                saved_article = next(item for item in saved_store.articles(limit=None) if item["id"] == article["id"])
                self.assertTrue(saved_article["read_at"])
        finally:
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
