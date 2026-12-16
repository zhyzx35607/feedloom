from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from urllib.request import urlopen

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class UnreadDigestWebTest(unittest.TestCase):
    def _seed_database(self, database: Path) -> dict[str, str]:
        store = Store(database)
        engineering = store.add_feed(
            "https://example.com/engineering.xml", "工程观察"
        )
        product = store.add_feed("https://example.net/product.xml", "产品周刊")
        store.save_feed(
            engineering["id"],
            engineering["title"],
            "https://example.com/",
            [
                {
                    "title": "未读工程文章",
                    "link": "https://example.com/unread-engineering",
                    "published": "2026-12-12T09:30:00Z",
                },
                {
                    "title": "已读工程文章",
                    "link": "https://example.com/read-engineering",
                    "published": "2026-12-11T09:30:00Z",
                },
            ],
        )
        store.save_feed(
            product["id"],
            product["title"],
            "https://example.net/",
            [
                {
                    "title": "未读产品文章",
                    "link": "https://example.net/unread-product",
                    "published": "2026-12-10T09:30:00Z",
                }
            ],
        )
        articles = {article["title"]: article for article in store.articles(limit=None)}
        self.assertTrue(store.mark_article_read(articles["已读工程文章"]["id"]))
        return {"engineering": engineering["id"], "product": product["id"]}

    def _start_server(self, database: Path) -> tuple[str, object]:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = _start_web(database, port)
        _wait_for_web(process, base_url)
        return base_url, process

    def test_api_groups_unread_articles_excludes_read_and_filters_feed(self) -> None:
        with TemporaryDirectory(prefix="feedloom-unread-digest-web-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_ids = self._seed_database(database)
            base_url, process = self._start_server(database)
            try:
                digest = json.loads(_request(base_url + "/api/unread-digest"))

                self.assertEqual(digest["count"], 2)
                self.assertEqual(digest["source_count"], 2)
                self.assertEqual(
                    {group["source"]: group["count"] for group in digest["groups"]},
                    {"工程观察": 1, "产品周刊": 1},
                )
                self.assertEqual(
                    {article["title"] for article in digest["articles"]},
                    {"未读工程文章", "未读产品文章"},
                )
                self.assertNotIn("已读工程文章", str(digest))

                query = urlencode({"feed": feed_ids["engineering"]})
                filtered = json.loads(
                    _request(f"{base_url}/api/unread-digest?{query}")
                )
                self.assertEqual(filtered["count"], 1)
                self.assertEqual(filtered["source_count"], 1)
                self.assertEqual(filtered["feed_id"], feed_ids["engineering"])
                self.assertEqual(
                    [article["title"] for article in filtered["articles"]],
                    ["未读工程文章"],
                )
            finally:
                _stop_web(process)

    def test_markdown_download_includes_attachment_headers_and_feed_filter(self) -> None:
        with TemporaryDirectory(prefix="feedloom-unread-digest-web-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_ids = self._seed_database(database)
            base_url, process = self._start_server(database)
            try:
                with urlopen(base_url + "/unread-digest.md", timeout=5) as response:
                    self.assertEqual(response.headers.get_content_type(), "text/markdown")
                    self.assertEqual(response.headers.get_content_charset(), "utf-8")
                    self.assertEqual(
                        response.headers.get("Content-Disposition"),
                        'attachment; filename="feedloom-unread-digest.md"',
                    )
                    markdown = response.read().decode("utf-8")

                self.assertIn("## 工程观察", markdown)
                self.assertIn("## 产品周刊", markdown)
                self.assertIn("### 未读工程文章", markdown)
                self.assertNotIn("已读工程文章", markdown)

                query = urlencode({"feed": feed_ids["product"]})
                filtered = _request(
                    f"{base_url}/unread-digest.md?{query}"
                ).decode("utf-8")
                self.assertIn("## 产品周刊", filtered)
                self.assertIn("### 未读产品文章", filtered)
                self.assertNotIn("工程观察", filtered)
                self.assertNotIn("未读工程文章", filtered)
            finally:
                _stop_web(process)

    def test_page_exposes_unread_digest_tab_and_routes(self) -> None:
        with TemporaryDirectory(prefix="feedloom-unread-digest-web-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_database(database)
            base_url, process = self._start_server(database)
            try:
                page = _request(base_url).decode("utf-8")

                self.assertIn("function makeUnreadDigestView()", page)
                self.assertIn("tab.textContent='未读清单'", page)
                self.assertIn("/api/unread-digest", page)
                self.assertIn("/unread-digest.md", page)
                self.assertIn("title.textContent=article.title", page)
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
