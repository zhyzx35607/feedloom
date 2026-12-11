from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import quote

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web


ROOT = Path(__file__).resolve().parents[1]


class SavedSearchesSmokeTest(unittest.TestCase):
    def test_filter_articles_edit_open_read_restart_and_delete(self) -> None:
        items = [
            ("Python 入门指南", "beginner", "Python 基础内容"),
            ("Python 进阶指南", "advanced", "Python 进阶内容"),
            ("Python 实战记录", "practice", "Python 实战内容"),
        ]

        def rss() -> bytes:
            entries = "".join(
                "<item><title>" + title + "</title>"
                f"<link>http://127.0.0.1:{source_server.server_port}/article/{slug}</link>"
                f"<description>{summary}</description></item>"
                for title, slug, summary in items
            )
            return (
                "<?xml version='1.0' encoding='utf-8'?>"
                "<rss version='2.0'><channel><title>本地技术站</title>"
                f"<link>http://127.0.0.1:{source_server.server_port}/</link>"
                f"{entries}</channel></rss>"
            ).encode("utf-8")

        class LocalFeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path == "/feed.xml":
                    document = rss()
                    content_type = "application/rss+xml; charset=utf-8"
                else:
                    document = f"<html><body>本地原文：{self.path}</body></html>".encode("utf-8")
                    content_type = "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(document)))
                self.end_headers()
                self.wfile.write(document)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), LocalFeedHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        web_process: subprocess.Popen | None = None
        try:
            with tempfile.TemporaryDirectory(prefix=".feedloom-saved-searches-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                port = _free_port()
                base = f"http://127.0.0.1:{port}"

                def start_web() -> subprocess.Popen:
                    process = _start_web(database, port)
                    _wait_for_web(process, base)
                    return process

                def api(path: str, method: str = "GET", payload: dict | None = None) -> dict:
                    return json.loads(_request(base + path, method, payload))

                web_process = start_web()
                opml = (
                    '<opml version="2.0"><body>'
                    f'<outline type="rss" text="本地技术站" xmlUrl="http://127.0.0.1:{source_server.server_port}/feed.xml" />'
                    "</body></opml>"
                )
                imported = api("/api/opml/preview", "POST", {"xml": opml})
                self.assertEqual(len(imported["feeds"]), 1)
                self.assertEqual(api("/api/opml/import", "POST", {"feeds": imported["feeds"]})["added"], 1)
                feed = api("/api/feeds")["feeds"][0]
                self.assertEqual(api("/api/refresh", "POST", {})["new_articles"], 3)

                tag_rule = api(
                    "/api/tag-rules",
                    "POST",
                    {
                        "name": "Python 文章",
                        "feed_id": feed["id"],
                        "keyword": "Python",
                        "fields": ["title"],
                        "tag": "学习",
                        "enabled": True,
                    },
                )["rule"]
                self.assertEqual(api(f"/api/tag-rules/{tag_rule['id']}/apply", "POST")["applied"], 3)

                saved = api(
                    "/api/saved-searches",
                    "POST",
                    {
                        "name": "未读 Python 指南",
                        "query": "指南",
                        "feed_ids": [feed["id"]],
                        "tags": ["学习"],
                        "read_status": "unread",
                    },
                )["search"]
                search_id = saved["id"]
                self.assertEqual(api("/api/saved-searches")["searches"], [saved])
                result_path = f"/api/saved-searches/{quote(search_id, safe='')}/articles"
                results = api(result_path)["articles"]
                self.assertEqual({article["title"] for article in results}, {"Python 入门指南", "Python 进阶指南"})
                self.assertEqual(results[0]["tags"], ["学习"])

                opened = _request(results[0]["link"]).decode("utf-8")
                self.assertIn("本地原文", opened)
                read_article = results[0]
                api("/api/digest/read", "POST", {"article_id": read_article["id"]})
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {"Python 进阶指南" if read_article["title"] == "Python 入门指南" else "Python 入门指南"},
                )

                api("/api/digest/unread", "POST", {"article_id": read_article["id"]})
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {"Python 入门指南", "Python 进阶指南"},
                )

                edited = api(
                    f"/api/saved-searches/{quote(search_id, safe='')}",
                    "PUT",
                    {"name": "已读 Python 指南", "read_status": "read"},
                )["search"]
                self.assertEqual((edited["name"], edited["read_status"]), ("已读 Python 指南", "read"))
                self.assertEqual(api(result_path)["articles"], [])
                api("/api/digest/read", "POST", {"article_id": read_article["id"]})
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {read_article["title"]},
                )

                _stop_web(web_process)
                web_process = start_web()
                persisted = api("/api/saved-searches")["searches"]
                self.assertEqual(persisted[0]["name"], "已读 Python 指南")
                self.assertEqual(persisted[0]["feed_ids"], [feed["id"]])
                self.assertEqual(persisted[0]["tags"], ["学习"])
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {read_article["title"]},
                )

                api(f"/api/saved-searches/{quote(search_id, safe='')}", "DELETE")
                self.assertEqual(api("/api/saved-searches")["searches"], [])
        finally:
            if web_process is not None:
                _stop_web(web_process)
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
