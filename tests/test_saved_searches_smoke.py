from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import quote

from feedloom.saved_searches import match_evidence, matches, normalize
from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class SavedSearchesSmokeTest(unittest.TestCase):
    def test_match_scope_limits_topic_search_to_title_and_summary(self) -> None:
        title_summary_search = normalize(
            {
                "name": "标题和摘要",
                "keywords": ["标题词", "摘要词"],
                "keyword_mode": "all",
                "match_scope": "title_summary",
            }
        )
        self.assertEqual(title_summary_search["match_scope"], "title_summary")
        matching_article = {
            "title": "包含标题词",
            "summary": "摘要里有摘要词",
            "content": "正文词",
            "fulltext_text": "全文词",
        }
        self.assertTrue(matches(title_summary_search, matching_article))
        self.assertEqual(
            match_evidence(title_summary_search, matching_article),
            [
                {"keyword": "标题词", "locations": ["title"]},
                {"keyword": "摘要词", "locations": ["summary"]},
            ],
        )

        for field, keyword in (("content", "正文词"), ("fulltext_text", "全文词")):
            with self.subTest(field=field):
                scoped_search = normalize(
                    {
                        "name": "标题和摘要",
                        "keywords": [keyword],
                        "match_scope": "title_summary",
                    }
                )
                article = {field: keyword}
                self.assertFalse(matches(scoped_search, article))
                self.assertEqual(match_evidence(scoped_search, article), [])

    def test_legacy_searches_keep_all_text_matching_by_default(self) -> None:
        default_search = normalize({"name": "兼容旧搜索", "keywords": ["正文词"]})
        self.assertEqual(default_search["match_scope"], "all_text")

        legacy_search = {"keywords": ["正文词"], "keyword_mode": "any"}
        for field in ("content", "fulltext_text"):
            with self.subTest(field=field):
                article = {field: "文章包含正文词"}
                self.assertTrue(matches(legacy_search, article))
                self.assertEqual(
                    match_evidence(legacy_search, article),
                    [{"keyword": "正文词", "locations": [field]}],
                )

    def test_refresh_preserves_article_read_and_favorite_state(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".feedloom-saved-search-state-") as directory:
            store = Store(Path(directory) / "feedloom.json")
            feed = store.add_feed("https://example.com/feed.xml")
            entry = {
                "title": "主题文章",
                "link": "https://example.com/articles/topic",
                "summary": "更新后的摘要",
            }

            first_result = store.save_feed_with_result(
                feed["id"], "Example", "https://example.com", [entry]
            )
            article_id = first_result["new_article_ids"][0]
            self.assertTrue(store.mark_article_read(article_id))
            self.assertTrue(store.toggle_article_favorite(article_id))
            saved_article = store.get_article(article_id)
            saved_read_at = saved_article["read_at"]

            entry.update(read_at="", is_favorite=False)
            store.save_feed_with_result(
                feed["id"], "Example", "https://example.com", [entry]
            )
            refreshed_article = store.get_article(article_id)
            self.assertEqual(refreshed_article["read_at"], saved_read_at)
            self.assertTrue(refreshed_article["is_favorite"])

            self.assertTrue(store.mark_article_unread(article_id))
            self.assertFalse(store.toggle_article_favorite(article_id))
            entry.update(read_at="feed-provided-read-state", is_favorite=True)
            store.save_feed_with_result(
                feed["id"], "Example", "https://example.com", [entry]
            )
            refreshed_article = store.get_article(article_id)
            self.assertFalse(refreshed_article["read_at"])
            self.assertFalse(refreshed_article["is_favorite"])

    def test_filter_articles_edit_open_read_restart_and_delete(self) -> None:
        items = [
            ("Python 入门指南", "beginner", "Python 基础内容"),
            ("Python 进阶指南", "advanced", "Python 进阶内容"),
            ("Python 实战记录", "practice", "Python 实战内容"),
        ]
        other_items = [("SQL 基础手册", "sql-basics", "数据库入门内容")]

        def rss(feed_items: list[tuple[str, str, str]], title: str) -> bytes:
            entries = "".join(
                "<item><title>" + title + "</title>"
                f"<link>http://127.0.0.1:{source_server.server_port}/article/{slug}</link>"
                f"<description>{summary}</description></item>"
                for title, slug, summary in feed_items
            )
            return (
                "<?xml version='1.0' encoding='utf-8'?>"
                f"<rss version='2.0'><channel><title>{title}</title>"
                f"<link>http://127.0.0.1:{source_server.server_port}/</link>"
                f"{entries}</channel></rss>"
            ).encode("utf-8")

        class LocalFeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path == "/feed.xml":
                    document = rss(items, "本地技术站")
                    content_type = "application/rss+xml; charset=utf-8"
                elif self.path == "/other-feed.xml":
                    document = rss(other_items, "本地数据库站")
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
            with tempfile.TemporaryDirectory(prefix=".feedloom-saved-searches-") as directory:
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
                    f'<outline type="rss" text="本地数据库站" xmlUrl="http://127.0.0.1:{source_server.server_port}/other-feed.xml" />'
                    "</body></opml>"
                )
                imported = api("/api/opml/preview", "POST", {"xml": opml})
                self.assertEqual(len(imported["feeds"]), 2)
                self.assertEqual(api("/api/opml/import", "POST", {"feeds": imported["feeds"]})["added"], 2)
                feeds = api("/api/feeds")["feeds"]
                feed_by_title = {feed["title"]: feed for feed in feeds}
                feed = feed_by_title["本地技术站"]
                other_feed = feed_by_title["本地数据库站"]
                self.assertEqual(api("/api/refresh", "POST", {})["new_articles"], 4)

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
                self.assertEqual(
                    results[0]["match_evidence"],
                    [{"keyword": "指南", "locations": ["title"]}],
                )

                topic = api(
                    "/api/saved-searches",
                    "POST",
                    {
                        "name": "Python 入门主题",
                        "keywords": ["指南", "基础"],
                        "keyword_mode": "all",
                        "feed_ids": [feed["id"]],
                    },
                )["search"]
                self.assertEqual(topic["keywords"], ["指南", "基础"])
                self.assertEqual(topic["keyword_mode"], "all")
                self.assertEqual(topic["feed_ids"], [feed["id"]])
                topic_path = f"/api/saved-searches/{quote(topic['id'], safe='')}/articles"
                topic_results = api(topic_path)["articles"]
                self.assertEqual([article["title"] for article in topic_results], ["Python 入门指南"])
                self.assertEqual(
                    topic_results[0]["match_evidence"],
                    [
                        {"keyword": "指南", "locations": ["title"]},
                        {"keyword": "基础", "locations": ["summary"]},
                    ],
                )

                any_topic = api(
                    "/api/saved-searches",
                    "POST",
                    {
                        "name": "Python 指南或基础主题",
                        "keywords": ["指南", "基础"],
                        "keyword_mode": "any",
                        "feed_ids": [feed["id"]],
                    },
                )["search"]
                any_topic_path = f"/api/saved-searches/{quote(any_topic['id'], safe='')}/articles"
                any_topic_results = api(any_topic_path)["articles"]
                any_topic_titles = {article["title"] for article in any_topic_results}
                self.assertEqual(any_topic_titles, {"Python 入门指南", "Python 进阶指南"})
                advanced = next(article for article in any_topic_results if article["title"] == "Python 进阶指南")
                self.assertEqual(
                    advanced["match_evidence"],
                    [{"keyword": "指南", "locations": ["title"]}],
                )

                other_topic = api(
                    "/api/saved-searches",
                    "POST",
                    {
                        "name": "数据库基础主题",
                        "keywords": ["基础"],
                        "keyword_mode": "any",
                        "feed_ids": [other_feed["id"]],
                    },
                )["search"]
                other_topic_path = f"/api/saved-searches/{quote(other_topic['id'], safe='')}/articles"
                self.assertEqual(
                    [article["title"] for article in api(other_topic_path)["articles"]],
                    ["SQL 基础手册"],
                )

                items.extend(
                    [
                        ("Python 发布指南", "release-guide", "Python 最新发布内容"),
                        ("Python 基础指南专题", "basics-guide", "Python 专题内容"),
                    ]
                )
                self.assertEqual(api("/api/refresh", "POST", {})["new_articles"], 2)
                refreshed_any_titles = {article["title"] for article in api(any_topic_path)["articles"]}
                self.assertEqual(
                    refreshed_any_titles,
                    {"Python 入门指南", "Python 进阶指南", "Python 发布指南", "Python 基础指南专题"},
                )
                refreshed_all_titles = {article["title"] for article in api(topic_path)["articles"]}
                self.assertEqual(
                    refreshed_all_titles,
                    {"Python 入门指南", "Python 基础指南专题"},
                )

                opened = _request(results[0]["link"]).decode("utf-8")
                self.assertIn("本地原文", opened)
                read_article = next(article for article in results if article["title"] == "Python 入门指南")
                topic_article_id = read_article["id"]
                api(f"/api/articles/{quote(topic_article_id, safe='')}/favorite", "POST", {})
                api("/api/digest/read", "POST", {"article_id": read_article["id"]})
                updated_topic_article = next(
                    article for article in api(topic_path)["articles"] if article["id"] == topic_article_id
                )
                self.assertTrue(updated_topic_article["read_at"])
                self.assertTrue(updated_topic_article["is_favorite"])
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {
                        "Python 进阶指南",
                        "Python 发布指南",
                        "Python 基础指南专题",
                    },
                )

                api("/api/digest/unread", "POST", {"article_id": read_article["id"]})
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {
                        "Python 入门指南",
                        "Python 进阶指南",
                        "Python 发布指南",
                        "Python 基础指南专题",
                    },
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
                persisted_topic = next(search for search in persisted if search["id"] == topic["id"])
                self.assertEqual(persisted_topic["keywords"], ["指南", "基础"])
                self.assertEqual(persisted_topic["keyword_mode"], "all")
                self.assertEqual(persisted_topic["feed_ids"], [feed["id"]])
                restarted_topic_article = next(
                    article for article in api(topic_path)["articles"] if article["id"] == topic_article_id
                )
                self.assertTrue(restarted_topic_article["read_at"])
                self.assertTrue(restarted_topic_article["is_favorite"])
                self.assertEqual(
                    {article["title"] for article in api(result_path)["articles"]},
                    {read_article["title"]},
                )

                api(f"/api/saved-searches/{quote(topic['id'], safe='')}", "DELETE")
                api(f"/api/saved-searches/{quote(any_topic['id'], safe='')}", "DELETE")
                api(f"/api/saved-searches/{quote(other_topic['id'], safe='')}", "DELETE")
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
