from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class ArticlesCliTest(unittest.TestCase):
    def test_articles_can_filter_unread_before_applying_limit(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {
                        "title": "较新的已读文章",
                        "link": "https://example.com/read",
                        "published": "2026-12-10",
                    },
                    {
                        "title": "较旧的未读文章",
                        "link": "https://example.com/unread",
                        "published": "2026-12-09",
                    },
                ],
            )
            articles = store.articles(limit=None)
            read_article = next(
                item for item in articles if item["title"] == "较新的已读文章"
            )
            self.assertTrue(store.mark_article_read(read_article["id"]))

            output = StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "--db",
                        str(database),
                        "articles",
                        "--status",
                        "unread",
                        "--limit",
                        "1",
                    ]
                )

            self.assertEqual(result, 0)
            self.assertIn("较旧的未读文章（未读）", output.getvalue())
            self.assertNotIn("较新的已读文章", output.getvalue())

    def test_article_commands_mark_read_and_unread(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {
                        "title": "本地文章",
                        "link": "https://example.com/article",
                    }
                ],
            )
            article_id = store.articles(limit=None)[0]["id"]

            output = StringIO()
            with redirect_stdout(output):
                result = main(
                    ["--db", str(database), "article", "read", article_id]
                )
            self.assertEqual(result, 0)
            self.assertIn("标记为已读", output.getvalue())
            self.assertTrue(Store(database).get_article(article_id)["read_at"])

            output = StringIO()
            with redirect_stdout(output):
                result = main(
                    ["--db", str(database), "article", "unread", article_id]
                )
            self.assertEqual(result, 0)
            self.assertIn("标记为未读", output.getvalue())
            self.assertFalse(Store(database).get_article(article_id)["read_at"])

    def test_article_read_command_reports_unknown_id(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            error = StringIO()
            with redirect_stderr(error):
                result = main(
                    ["--db", str(database), "article", "read", "missing-id"]
                )

            self.assertEqual(result, 1)
            self.assertIn("找不到文章：missing-id", error.getvalue())


if __name__ == "__main__":
    unittest.main()
