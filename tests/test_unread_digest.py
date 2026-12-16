from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store
from feedloom.unread_digest import (
    export_unread_digest_markdown,
    generate_unread_digest,
)


class UnreadDigestTest(unittest.TestCase):
    def test_groups_unread_articles_by_source_and_exports_links_and_dates(self) -> None:
        with TemporaryDirectory(prefix="feedloom-unread-digest-") as directory:
            store = Store(Path(directory) / "feedloom.json")
            engineering = store.add_feed(
                "https://example.com/engineering.xml", "工程观察"
            )
            product = store.add_feed("https://example.net/product.xml", "产品周刊")
            store.save_feed(
                engineering["id"],
                "工程观察",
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
                "产品周刊",
                "https://example.net/",
                [
                    {
                        "title": "未读产品文章",
                        "link": "https://example.net/unread-product",
                        "published": "2026-12-10T09:30:00Z",
                    }
                ],
            )
            articles = {
                article["title"]: article
                for article in store.articles(limit=None)
            }
            self.assertTrue(store.mark_article_read(articles["已读工程文章"]["id"]))

            digest = generate_unread_digest(store)

            self.assertEqual(digest["count"], 2)
            self.assertEqual(digest["source_count"], 2)
            self.assertEqual(
                {group["source"]: group["count"] for group in digest["groups"]},
                {"工程观察": 1, "产品周刊": 1},
            )
            self.assertNotIn(
                "已读工程文章", {article["title"] for article in digest["articles"]}
            )

            markdown = export_unread_digest_markdown(digest)

            self.assertIn("## 工程观察", markdown)
            self.assertIn("## 产品周刊", markdown)
            self.assertIn("### 未读工程文章", markdown)
            self.assertNotIn("已读工程文章", markdown)
            self.assertIn("- 发布时间：2026\\-12\\-12T09:30:00Z", markdown)
            self.assertIn(
                "- 原文链接：[打开原文](<https://example.com/unread-engineering>)",
                markdown,
            )

            output = StringIO()
            with redirect_stdout(output):
                result = main(["--db", str(store.path), "unread"])

            self.assertEqual(result, 0)
            self.assertEqual(output.getvalue(), markdown)


if __name__ == "__main__":
    unittest.main()
