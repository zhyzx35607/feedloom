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
from urllib.parse import urlencode

from feedloom.smoke import _free_port, _request, _stop_web, _wait_for_web


ROOT = Path(__file__).resolve().parents[1]


class ReadingDigestSmokeTest(unittest.TestCase):
    def test_import_generate_filter_open_and_mark_read(self) -> None:
        sample = (ROOT / "examples" / "sample-feed.xml").read_text(encoding="utf-8")

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                source = f"http://127.0.0.1:{self.server.server_port}"
                if self.path.endswith(".xml"):
                    document = sample.replace("https://example.com", source)
                    if self.path == "/previous.xml":
                        document = document.replace("Tue, 08 Dec", "Mon, 07 Dec")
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
                    f'<outline type="rss" text="今日样例" xmlUrl="{source}/sample.xml" />'
                    '</outline><outline text="设计">'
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

                self.assertIn("已导入 2 个订阅源", run_cli("import-opml", str(opml), "--yes"))
                run_cli("update")
                markdown = run_cli("digest", "--date", "2026-12-08")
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
                    for control in ("digestView", "digestDate", "digestFeed", "digestTag"):
                        self.assertIn(f'id="{control}"', page)

                    def api(path: str, method: str = "GET", payload: dict | None = None) -> dict:
                        return json.loads(_request(base + path, method, payload))

                    feeds = {feed["url"]: feed["id"] for feed in api("/api/feeds")["feeds"]}
                    digest = api("/api/digest")
                    self.assertEqual((digest["date"], digest["count"], digest["method"]),
                                     ("2026-12-08", 2, "local"))
                    self.assertEqual(set(digest["available_dates"]), {"2026-12-08", "2026-12-07"})
                    self.assertEqual([group["topic"] for group in digest["groups"]], ["技术"])
                    self.assertTrue(all(article["digest_summary"] for article in digest["articles"]))

                    previous_feed = feeds[source + "/previous.xml"]
                    filtered = api("/api/digest?" + urlencode({"feed": previous_feed}))
                    self.assertEqual((filtered["date"], filtered["count"]), ("2026-12-07", 2))
                    self.assertTrue(all(article["feed_id"] == previous_feed for article in filtered["articles"]))
                    self.assertEqual(api("/api/digest?date=2026-12-07")["count"], 2)
                    today_feed = feeds[source + "/sample.xml"]
                    rule = api("/api/tag-rules", "POST", {
                        "name": "样例标签", "feed_id": today_feed, "tag": "样例标签",
                    })["rule"]
                    api(f"/api/tag-rules/{rule['id']}/apply", "POST", {})
                    tagged = api("/api/digest?" + urlencode({"tag": "样例标签"}))
                    self.assertEqual(tagged["count"], 2)
                    self.assertTrue(all("样例标签" in article["tags"] for article in tagged["articles"]))
                    self.assertEqual(api("/api/digest?" + urlencode({
                        "date": "2026-12-08", "feed": previous_feed,
                    }))["count"], 0)

                    article = digest["articles"][0]
                    self.assertIn("可打开的本地原文", _request(article["link"]).decode("utf-8"))
                    api("/api/queue", "POST", {"article_id": article["id"], "topic": "每日阅读"})
                    self.assertTrue(api("/api/digest/read", "POST", {"article_id": article["id"]})["ok"])
                    self.assertEqual(api("/api/queue?unread=1")["articles"], [])
                    regenerated = api("/api/digest", "POST", {"date": "2026-12-08"})
                    self.assertEqual(regenerated["count"], 1)
                    self.assertNotIn(article["id"], [item["id"] for item in regenerated["articles"]])
                    api("/api/refresh", "POST", {})
                    self.assertEqual(api("/api/digest?date=2026-12-08")["count"], 1)
                finally:
                    _stop_web(process)
                self.assertNotIn(article["title"], run_cli("digest", "--date", "2026-12-08"))
        finally:
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
