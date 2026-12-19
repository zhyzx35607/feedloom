from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.parse import quote
import unittest

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.duplicate_articles import (
    annotate_duplicate_articles,
    find_duplicate_groups,
    normalize_link,
)
from feedloom.store import Store


class DuplicateArticlesSmokeTest(unittest.TestCase):
    def test_link_matching_ignores_tracking_parameters(self) -> None:
        articles = [
            {
                "id": "first",
                "feed_id": "feed-a",
                "title": "一篇文章（甲方标题）",
                "link": "https://example.com/story?utm_source=feed-a&gclid=click-a",
            },
            {
                "id": "second",
                "feed_id": "feed-b",
                "title": "转载文章（乙方标题）",
                "link": "https://example.com/story?utm_source=feed-b&gclid=click-b",
            },
        ]

        self.assertEqual(len(find_duplicate_groups(articles)), 1)

    def test_same_title_with_different_urls_does_not_match(self) -> None:
        articles = [
            {
                "id": "first",
                "feed_id": "feed-a",
                "title": "Same title",
                "link": "https://example.com/story/one",
            },
            {
                "id": "second",
                "feed_id": "feed-b",
                "title": "Same title",
                "link": "https://example.com/story/two",
            },
        ]

        self.assertEqual(find_duplicate_groups(articles), [])

    def test_non_tracking_query_parameters_distinguish_urls(self) -> None:
        articles = [
            {
                "id": "first",
                "feed_id": "feed-a",
                "title": "Same title",
                "link": "https://example.com/story?edition=morning",
            },
            {
                "id": "second",
                "feed_id": "feed-b",
                "title": "Same title",
                "link": "https://example.com/story?edition=evening",
            },
        ]

        self.assertEqual(find_duplicate_groups(articles), [])

    def test_unknown_utm_query_parameter_is_preserved(self) -> None:
        self.assertEqual(
            normalize_link("https://example.com/story?utm_custom=value"),
            "https://example.com/story?utm_custom=value",
        )

    def test_generic_query_parameters_are_preserved(self) -> None:
        self.assertEqual(
            normalize_link("https://example.com/story?ref=chapter&source=local"),
            "https://example.com/story?ref=chapter&source=local",
        )
        articles = [
            {
                "id": "first",
                "feed_id": "feed-a",
                "title": "Same title",
                "link": "https://example.com/story?ref=chapter",
            },
            {
                "id": "second",
                "feed_id": "feed-b",
                "title": "Same title",
                "link": "https://example.com/story?ref=homepage",
            },
        ]

        self.assertEqual(find_duplicate_groups(articles), [])

    def test_annotation_preserves_source_links_and_read_status(self) -> None:
        articles = [
            {
                "id": "first",
                "feed_id": "feed-a",
                "title": "Original title",
                "link": "https://example.com/story?utm_source=feed-a",
                "read_at": "2026-12-18T09:00:00Z",
            },
            {
                "id": "second",
                "feed_id": "feed-b",
                "title": "Alternate title",
                "link": "https://example.com/story?utm_source=feed-b",
                "read_at": "",
            },
        ]

        annotated = annotate_duplicate_articles(articles)
        sources = annotated[0]["duplicate_sources"]

        self.assertEqual(
            {source["link"] for source in sources},
            {article["link"] for article in articles},
        )
        self.assertEqual(
            {source["article_id"]: source["read_at"] for source in sources},
            {article["id"]: article["read_at"] for article in articles},
        )
        self.assertNotIn("duplicate_sources", articles[0])

    def test_read_status_changes_keep_duplicate_sources_independent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="feedloom-duplicate-status-") as directory:
            store = Store(Path(directory) / "feedloom.json")
            first_feed = store.add_feed("https://example.com/first.xml", "甲来源")
            second_feed = store.add_feed("https://example.com/second.xml", "乙来源")
            store.save_feed(
                first_feed["id"],
                "甲来源",
                "https://example.com/",
                [{"title": "同一文章", "link": "https://example.com/story?utm_source=a"}],
            )
            store.save_feed(
                second_feed["id"],
                "乙来源",
                "https://example.com/",
                [{"title": "同一文章", "link": "https://example.com/story?utm_source=b"}],
            )
            article_ids = {
                article["feed_id"]: article["id"] for article in store.articles(limit=None)
            }
            first_id = article_ids[first_feed["id"]]
            second_id = article_ids[second_feed["id"]]

            self.assertTrue(store.mark_article_read(first_id))
            articles = {article["id"]: article for article in store.articles(limit=None)}
            self.assertTrue(articles[first_id]["read_at"])
            self.assertFalse(articles[second_id]["read_at"])
            source_statuses = {
                source["article_id"]: source["read_at"]
                for source in articles[first_id]["duplicate_sources"]
            }
            self.assertTrue(source_statuses[first_id])
            self.assertFalse(source_statuses[second_id])

            self.assertTrue(store.mark_article_read(second_id))
            self.assertTrue(store.mark_article_unread(first_id))
            articles = {article["id"]: article for article in store.articles(limit=None)}
            self.assertFalse(articles[first_id]["read_at"])
            self.assertTrue(articles[second_id]["read_at"])

    def test_import_refresh_list_merge_and_reopen_sources(self) -> None:
        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path.endswith(".xml"):
                    source_name, suffix = {
                        "/first.xml": ("甲来源", "first"),
                        "/second.xml": ("乙来源", "second"),
                        "/third.xml": ("丙来源", "third"),
                    }[self.path]
                    article_title = {
                        "first": "本地重复文章标题",
                        "second": "乙来源备用标题",
                        "third": "丙来源备用标题",
                    }[suffix]
                    document = (
                        "<?xml version='1.0'?><rss version='2.0'><channel>"
                        f"<title>{source_name}</title><link>http://127.0.0.1:{self.server.server_port}</link>"
                        f"<item><title>{article_title}</title>"
                        f"<link>http://127.0.0.1:{self.server.server_port}/article?utm_source={suffix}</link>"
                        "<description>来自本地订阅的文章</description>"
                        "<pubDate>Tue, 08 Dec 2026 09:00:00 GMT</pubDate>"
                        "</item></channel></rss>"
                    )
                    content_type = "application/rss+xml; charset=utf-8"
                else:
                    document = f"<html><body>原文 {self.path}</body></html>"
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
        web_process: subprocess.Popen | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="feedloom-duplicates-") as directory:
                database = Path(directory) / "feedloom.json"
                base = f"http://127.0.0.1:{_free_port()}"
                web_process = _start_web(database, int(base.rsplit(":", 1)[1]))
                try:
                    _wait_for_web(web_process, base)

                    def api(path: str, method: str = "GET", payload: dict | None = None) -> dict:
                        return json.loads(_request(base + path, method, payload))

                    opml = (
                        '<opml version="2.0"><body>'
                        f'<outline type="rss" text="甲来源" xmlUrl="{source}/first.xml" />'
                        f'<outline type="rss" text="乙来源" xmlUrl="{source}/second.xml" />'
                        "</body></opml>"
                    )
                    preview = api("/api/opml/preview", "POST", {"xml": opml})
                    self.assertEqual(len(preview["feeds"]), 2)
                    self.assertEqual(api("/api/opml/import", "POST", {"feeds": preview["feeds"]})["added"], 2)
                    refreshed = api("/api/refresh", "POST", {})
                    self.assertEqual((refreshed["updated"], refreshed["new_articles"], refreshed["errors"]),
                                     (2, 2, []))

                    page = _request(base).decode("utf-8")
                    for page_hook in (
                        "文章详情",
                        "重复文章 · ${count} 个订阅来源",
                        "link.textContent='打开原文'",
                        "merge.dataset.action='merge-duplicates'",
                        "articlesNode.addEventListener('click'",
                        "if(duplicate)detail.append(duplicate)",
                    ):
                        self.assertIn(page_hook, page)
                    merge_handler = page.split(
                        "async function mergeDuplicateArticle(button){", 1
                    )[1].split("\n}", 1)[0]
                    self.assertIn("api('/api/articles/merge'", merge_handler)
                    self.assertIn("await loadArticles()", merge_handler)
                    self.assertIn("await loadQueue()", merge_handler)
                    articles = api("/api/articles")["articles"]
                    self.assertEqual(len(articles), 2)
                    self.assertTrue(all(article["duplicate_count"] == 2 for article in articles))
                    self.assertEqual(len({article["duplicate_group_id"] for article in articles}), 1)
                    article_ids = [
                        article["id"]
                        for article in sorted(
                            articles,
                            key=lambda article: article.get("feed_title") != "甲来源",
                        )
                    ]
                    for article_id in article_ids:
                        api("/api/queue", "POST", {"article_id": article_id, "topic": "稍后阅读"})
                    api("/api/queue/read", "POST", {"article_id": article_ids[0]})

                    merged = api("/api/articles/merge", "POST", {"article_ids": article_ids})["article"]
                    self.assertEqual(len(merged["duplicate_sources"]), 2)
                    self.assertEqual({item["link"] for item in merged["duplicate_sources"]}, {
                        source + "/article?utm_source=first", source + "/article?utm_source=second",
                    })
                    self.assertEqual(merged["title"], "本地重复文章标题")

                    # Restart the actual web process against the same database so the
                    # following checks prove the merged article and its read state survive.
                    assert web_process is not None
                    _stop_web(web_process)
                    web_process = _start_web(database, int(base.rsplit(":", 1)[1]))
                    _wait_for_web(web_process, base)

                    queue = api("/api/queue?unread=1")["articles"]
                    self.assertEqual(len(queue), 1)
                    self.assertEqual(queue[0]["id"], merged["id"])
                    self.assertFalse(queue[0]["read_at"])
                    alternate_title_matches = api(
                        "/api/articles?q=" + quote("乙来源备用标题")
                    )["articles"]
                    self.assertEqual([item["id"] for item in alternate_title_matches], [merged["id"]])

                    third_opml = (
                        '<opml version="2.0"><body>'
                        f'<outline type="rss" text="丙来源" xmlUrl="{source}/third.xml" />'
                        "</body></opml>"
                    )
                    third_preview = api("/api/opml/preview", "POST", {"xml": third_opml})
                    self.assertEqual(len(third_preview["feeds"]), 1)
                    self.assertEqual(
                        api("/api/opml/import", "POST", {"feeds": third_preview["feeds"]})["added"],
                        1,
                    )
                    third_refresh = api("/api/refresh", "POST", {})
                    self.assertEqual(
                        (third_refresh["updated"], third_refresh["new_articles"], third_refresh["errors"]),
                        (3, 1, []),
                    )
                    listing = api("/api/articles")["articles"]
                    self.assertEqual(len(listing), 2)
                    self.assertTrue(all(item["duplicate_count"] == 3 for item in listing))
                    self.assertEqual(len({item["duplicate_group_id"] for item in listing}), 1)
                    third_article = next(item for item in listing if item["id"] != merged["id"])
                    merged = api(
                        "/api/articles/merge",
                        "POST",
                        {"article_ids": [merged["id"], third_article["id"]]},
                    )["article"]
                    self.assertEqual(len(merged["duplicate_sources"]), 3)

                    _stop_web(web_process)
                    web_process = _start_web(database, int(base.rsplit(":", 1)[1]))
                    _wait_for_web(web_process, base)

                    queue = api("/api/queue?unread=1")["articles"]
                    self.assertEqual(len(queue), 1)
                    self.assertEqual(queue[0]["id"], merged["id"])
                    self.assertFalse(queue[0]["read_at"])
                    listing = api("/api/articles")["articles"]
                    self.assertEqual(len(listing), 1)
                    self.assertEqual(listing[0]["duplicate_count"], 3)
                    for item in listing[0]["duplicate_sources"]:
                        original = _request(item["link"]).decode("utf-8")
                        self.assertIn("原文", original)
                finally:
                    _stop_web(web_process)
        finally:
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
