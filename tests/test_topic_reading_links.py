from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.parse import urlencode

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class TopicReadingLinksTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory(prefix="feedloom-topic-links-")
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "feedloom.json"
        self.store = Store(self.database)
        self.first_feed = self.store.add_feed(
            "https://example.com/systems.xml", "系统设计专栏"
        )
        self.second_feed = self.store.add_feed(
            "https://example.org/weekly.xml", "技术周刊"
        )
        self.store.save_feed(
            self.first_feed["id"],
            self.first_feed["title"],
            "https://example.com/",
            [
                {
                    "title": "分布式系统实践",
                    "link": "https://example.com/systems",
                    "read_at": "2026-03-04T05:06:07+00:00",
                },
                {
                    "title": "缓存实践",
                    "summary": "讨论分布式缓存的可用性。",
                    "link": "https://example.com/cache",
                },
                {
                    "title": "事件流设计",
                    "summary": "消息消费的基础知识。",
                    "content": "<p>订阅正文介绍幂等处理的实现。</p>",
                    "link": "https://example.com/events",
                },
                {
                    "title": "编译器入门",
                    "link": "https://example.com/compiler",
                },
            ],
        )
        self.store.save_feed(
            self.second_feed["id"],
            self.second_feed["title"],
            "https://example.org/",
            [
                {
                    "title": "事务故障恢复",
                    "summary": "介绍分布式事务的恢复流程。",
                    "link": "https://example.org/transactions",
                    "read_at": "2026-02-01T10:20:30+00:00",
                },
                {
                    "title": "长文笔记",
                    "summary": "订阅只提供简短摘要。",
                    "link": "https://example.org/long-read",
                },
                {
                    "title": "园艺记录",
                    "link": "https://example.org/gardening",
                },
            ],
        )
        self.article_ids = {
            article["title"]: article["id"]
            for article in self.store.articles(limit=None)
        }
        self.store.save_fulltext(
            self.article_ids["长文笔记"],
            "长文笔记",
            "<p>离线正文讨论因果一致性。</p>",
            "离线正文讨论因果一致性。",
        )
        self.store.set_article_favorite(self.article_ids["分布式系统实践"], True)
        self.store.set_article_favorite(self.article_ids["园艺记录"], True)
        self.store.add_to_queue(
            self.article_ids["缓存实践"], "系统设计", "下次阅读时比较缓存方案。"
        )
        self.store.add_to_queue(
            self.article_ids["分布式系统实践"], "可靠性", "保留原有阅读笔记。"
        )

    def _start_server(self) -> str:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = _start_web(self.database, port)
        self.addCleanup(_stop_web, process)
        _wait_for_web(process, base_url)
        return base_url

    def _search(self, base_url: str, **parameters: str) -> list[dict]:
        query = urlencode(parameters)
        return json.loads(_request(f"{base_url}/api/articles?{query}"))["articles"]

    def test_chinese_query_spans_feeds_and_combines_with_feed_and_read(self) -> None:
        base_url = self._start_server()
        cases = [
            ({"q": "分布式"}, {"分布式系统实践", "缓存实践", "事务故障恢复"}),
            ({"q": "分布式", "read": "read"}, {"分布式系统实践", "事务故障恢复"}),
            ({"q": "分布式", "read": "unread"}, {"缓存实践"}),
            (
                {"q": "分布式", "feed": self.first_feed["id"]},
                {"分布式系统实践", "缓存实践"},
            ),
            (
                {"q": "分布式", "feed": self.first_feed["id"], "read": "read"},
                {"分布式系统实践"},
            ),
            (
                {"q": "分布式", "feed": self.first_feed["id"], "read": "unread"},
                {"缓存实践"},
            ),
            (
                {"q": "分布式", "feed": self.second_feed["id"], "read": "read"},
                {"事务故障恢复"},
            ),
            (
                {"q": "分布式", "feed": self.second_feed["id"], "read": "unread"},
                set(),
            ),
            ({"q": "不存在的主题"}, set()),
        ]
        for parameters, titles in cases:
            with self.subTest(parameters=parameters):
                articles = self._search(base_url, **parameters)
                self.assertEqual(
                    {article["id"] for article in articles},
                    {self.article_ids[title] for title in titles},
                )

    def test_search_includes_saved_feed_content_and_fulltext(self) -> None:
        base_url = self._start_server()
        for keyword, title in (
            ("幂等处理", "事件流设计"),
            ("因果一致性", "长文笔记"),
        ):
            with self.subTest(keyword=keyword):
                original = self.store.get_article(self.article_ids[title])
                self.assertNotIn(keyword, original["title"])
                self.assertNotIn(keyword, original["summary"])
                articles = self._search(base_url, q=keyword, read="unread")
                self.assertEqual(
                    [article["id"] for article in articles], [self.article_ids[title]]
                )

    def test_search_does_not_fetch_unsaved_remote_fulltext(self) -> None:
        requested_paths: list[str] = []

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requested_paths.append(self.path)
                body = "<html><body><article>远端隐藏主题</article></body></html>".encode(
                    "utf-8"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format_string: str, *arguments: object) -> None:
                pass

        source = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source.serve_forever, daemon=True)
        source_thread.start()
        self.addCleanup(source.server_close)
        self.addCleanup(source_thread.join, 5)
        self.addCleanup(source.shutdown)
        origin = f"http://127.0.0.1:{source.server_port}"
        feed = self.store.add_feed(origin + "/feed.xml", "本地来源")
        self.store.save_feed(
            feed["id"],
            feed["title"],
            origin,
            [
                {
                    "title": "尚未缓存的文章",
                    "summary": "仅保存订阅摘要。",
                    "link": origin + "/article",
                }
            ],
        )
        article_id = self.store.articles(feed_id=feed["id"])[0]["id"]
        original_bytes = self.database.read_bytes()
        base_url = self._start_server()

        for attempt in range(3):
            with self.subTest(attempt=attempt):
                self.assertEqual(
                    self._search(base_url, q="远端隐藏主题", feed=feed["id"]), []
                )
                articles = self._search(
                    base_url, q="尚未缓存", feed=feed["id"], read="unread"
                )
                self.assertEqual([article["id"] for article in articles], [article_id])
                self.assertFalse(articles[0].get("fulltext_text"))
                self.assertEqual(requested_paths, [])
                self.assertEqual(self.database.read_bytes(), original_bytes)
        self.assertNotIn("fulltext_fetched_at", Store(self.database).get_article(article_id))

    def test_repeated_queries_preserve_original_read_favorite_queue_and_store(self) -> None:
        original_bytes = self.database.read_bytes()
        original_articles = json.loads(original_bytes)["articles"]
        original_queue = self.store.list_queue()
        base_url = self._start_server()
        cases = [
            {"q": "分布式"},
            {"q": "分布式", "feed": self.first_feed["id"], "read": "read"},
            {"q": "分布式", "feed": self.first_feed["id"], "read": "unread"},
            {"q": "因果一致性", "feed": self.second_feed["id"]},
            {"q": "园艺记录"},
            {"q": "不存在的主题"},
        ]

        for attempt in range(3):
            for parameters in cases:
                with self.subTest(attempt=attempt, parameters=parameters):
                    for article in self._search(base_url, **parameters):
                        original = original_articles[article["id"]]
                        self.assertEqual(article["read_at"], original.get("read_at", ""))
                        self.assertEqual(article["is_favorite"], original["is_favorite"])
                    self.assertEqual(self.database.read_bytes(), original_bytes)

        restored = Store(self.database)
        self.assertEqual(restored.list_queue(), original_queue)
        self.assertEqual(
            restored.get_article(self.article_ids["分布式系统实践"])["read_at"],
            "2026-03-04T05:06:07+00:00",
        )


if __name__ == "__main__":
    unittest.main()
