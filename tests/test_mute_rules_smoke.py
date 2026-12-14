from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import quote

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web


ROOT = Path(__file__).resolve().parents[1]


class MuteRulesSmokeTest(unittest.TestCase):
    def test_source_scoped_rule_preview_refresh_restore_and_restart(self) -> None:
        items = {
            "/first.xml": [
                ("甲站限时优惠", "first-offer"),
                ("甲站产品更新", "first-update"),
            ],
            "/second.xml": [
                ("乙站优惠指南", "second-offer"),
                ("乙站社区动态", "second-news"),
            ],
        }

        def rss(title: str, entries: list[tuple[str, str]]) -> str:
            body = "".join(
                "<item><title>" + article_title + "</title>"
                f"<link>http://127.0.0.1:{source_server.server_port}/article/{slug}</link>"
                "<description>来自本地 RSS 服务的样例文章。</description></item>"
                for article_title, slug in entries
            )
            return (
                "<?xml version='1.0' encoding='utf-8'?>"
                "<rss version='2.0'><channel>"
                f"<title>{title}</title><link>http://127.0.0.1:{source_server.server_port}/</link>"
                f"{body}</channel></rss>"
            )

        class LocalFeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path in items:
                    title = "甲站" if self.path == "/first.xml" else "乙站"
                    document = rss(title, items[self.path]).encode("utf-8")
                    content_type = "application/rss+xml; charset=utf-8"
                else:
                    document = f"<html><body>原文 {self.path}</body></html>".encode("utf-8")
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
            with tempfile.TemporaryDirectory(prefix=".feedloom-mute-", dir=ROOT) as directory:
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
                    f'<outline type="rss" text="甲站" xmlUrl="http://127.0.0.1:{source_server.server_port}/first.xml" />'
                    f'<outline type="rss" text="乙站" xmlUrl="http://127.0.0.1:{source_server.server_port}/second.xml" />'
                    "</body></opml>"
                )
                imported = api("/api/opml/preview", "POST", {"xml": opml})
                self.assertEqual(len(imported["feeds"]), 2)
                self.assertEqual(
                    api("/api/opml/import", "POST", {"feeds": imported["feeds"]})["added"], 2
                )
                feeds = {feed["title"]: feed for feed in api("/api/feeds")["feeds"]}
                first_feed = feeds["甲站"]["id"]
                second_feed = feeds["乙站"]["id"]
                self.assertEqual(api("/api/refresh", "POST", {})["new_articles"], 4)

                candidate = {"name": "隐藏甲站优惠", "keyword": "优惠", "feed_id": first_feed}
                preview = api("/api/mute-rules/preview", "POST", candidate)["articles"]
                self.assertEqual([article["title"] for article in preview], ["甲站限时优惠"])
                created = api("/api/mute-rules", "POST", {**candidate, "enabled": True})["rule"]
                rule_id = created["id"]
                self.assertEqual(
                    next(rule for rule in api("/api/mute-rules")["rules"] if rule["id"] == rule_id)["hidden_count"],
                    1,
                )

                def titles(path: str = "/api/articles") -> set[str]:
                    return {article["title"] for article in api(path)["articles"]}

                self.assertEqual(
                    titles(), {"甲站产品更新", "乙站优惠指南", "乙站社区动态"}
                )
                self.assertEqual(
                    titles("/api/articles?feed=" + quote(second_feed)),
                    {"乙站优惠指南", "乙站社区动态"},
                )
                hidden = api("/api/muted-articles")["articles"]
                self.assertEqual([article["title"] for article in hidden], ["甲站限时优惠"])
                self.assertEqual(hidden[0]["muted_by"][0]["id"], rule_id)
                self.assertEqual(hidden[0]["muted_by"][0]["keyword"], "优惠")

                items["/first.xml"].append(("甲站周末优惠", "first-weekend-offer"))
                items["/second.xml"].append(("乙站新品优惠", "second-new-offer"))
                refresh = api("/api/refresh", "POST", {})
                self.assertEqual((refresh["new_articles"], refresh["errors"]), (2, []))
                self.assertNotIn("甲站周末优惠", titles())
                self.assertIn("乙站新品优惠", titles())
                hidden = api("/api/muted-articles")["articles"]
                self.assertEqual(
                    {article["title"] for article in hidden}, {"甲站限时优惠", "甲站周末优惠"}
                )
                self.assertTrue(all(article["muted_by"][0]["id"] == rule_id for article in hidden))
                self.assertEqual(
                    next(rule for rule in api("/api/mute-rules")["rules"] if rule["id"] == rule_id)["hidden_count"],
                    2,
                )

                first_article = next(
                    article for article in hidden if article["title"] == "甲站限时优惠"
                )
                api(f"/api/articles/{quote(first_article['id'], safe='')}/restore", "POST", {})
                self.assertIn("甲站限时优惠", titles())
                self.assertEqual(
                    {article["title"] for article in api("/api/muted-articles")["articles"]},
                    {"甲站周末优惠"},
                )
                self.assertEqual(
                    next(rule for rule in api("/api/mute-rules")["rules"] if rule["id"] == rule_id)["hidden_count"],
                    1,
                )
                preview_after_restore = api(
                    "/api/mute-rules/preview", "POST", {**candidate, "id": rule_id}
                )["articles"]
                self.assertEqual(
                    [article["title"] for article in preview_after_restore],
                    ["甲站周末优惠"],
                )

                api(f"/api/mute-rules/{quote(rule_id, safe='')}/enabled", "PUT", {"enabled": False})
                _stop_web(web_process)
                web_process = start_web()
                rules = api("/api/mute-rules")["rules"]
                self.assertFalse(next(rule for rule in rules if rule["id"] == rule_id)["enabled"])
                self.assertEqual(next(rule for rule in rules if rule["id"] == rule_id)["hidden_count"], 0)
                all_articles = api("/api/articles")["articles"]
                self.assertEqual(len(all_articles), 6)
                self.assertEqual(api("/api/muted-articles")["articles"], [])
                original = next(article for article in all_articles if article["title"] == "甲站限时优惠")
                self.assertIn("原文", _request(original["link"]).decode("utf-8"))

                api(f"/api/mute-rules/{quote(rule_id, safe='')}/enabled", "PUT", {"enabled": True})
                hidden_article = next(
                    article
                    for article in api("/api/muted-articles")["articles"]
                    if article["title"] == "甲站周末优惠"
                )
                hidden_article_id = quote(hidden_article["id"], safe="")
                api("/api/digest/read", "POST", {"article_id": hidden_article["id"]})
                api(f"/api/articles/{hidden_article_id}/favorite", "POST", {})

                api(f"/api/mute-rules/{quote(rule_id, safe='')}", "DELETE")
                self.assertEqual(api("/api/muted-articles")["articles"], [])
                deleted_rule_articles = api("/api/articles")["articles"]
                self.assertEqual(len(deleted_rule_articles), 6)
                restored_article = next(
                    article
                    for article in deleted_rule_articles
                    if article["id"] == hidden_article["id"]
                )
                self.assertTrue(restored_article["read_at"])
                self.assertTrue(restored_article["is_favorite"])
                saved_data = json.loads(database.read_text(encoding="utf-8"))
                self.assertNotIn(
                    rule_id,
                    [
                        exception
                        for exceptions in saved_data["mute_exceptions"].values()
                        for exception in exceptions
                    ],
                )
                with self.assertRaises(HTTPError) as missing_rule:
                    _request(f"{base}/api/mute-rules/{quote(rule_id, safe='')}", "DELETE")
                self.assertEqual(missing_rule.exception.code, 404)
                self.assertEqual(
                    json.loads(missing_rule.exception.read().decode("utf-8"))["error"],
                    "找不到关键词屏蔽规则",
                )
        finally:
            if web_process is not None:
                _stop_web(web_process)
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
