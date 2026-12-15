from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


class ArticleReadStatusStoreTest(unittest.TestCase):
    def test_read_status_filter_and_mutations_survive_restart(self) -> None:
        with TemporaryDirectory(prefix="feedloom-read-status-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "Example")
            store.save_feed(
                feed["id"],
                "Example",
                "https://example.com",
                [
                    {"title": "Read article", "link": "https://example.com/read"},
                    {"title": "Unread article", "link": "https://example.com/unread"},
                ],
            )
            articles = {
                article["title"]: article for article in store.articles(limit=None)
            }
            read_id = articles["Read article"]["id"]
            unread_id = articles["Unread article"]["id"]

            self.assertTrue(store.mark_article_read(read_id))
            self.assertTrue(store.mark_article_read(unread_id))
            self.assertTrue(store.mark_article_unread(unread_id))
            self.assertEqual(
                [article["id"] for article in store.articles(limit=None, read_status="unread")],
                [unread_id],
            )

            reopened = Store(database)
            self.assertTrue(reopened.get_article(read_id)["read_at"])
            self.assertFalse(reopened.get_article(unread_id)["read_at"])
            self.assertEqual(
                [article["id"] for article in reopened.articles(limit=None, read_status="read")],
                [read_id],
            )
            self.assertEqual(
                [article["id"] for article in reopened.articles(limit=None, read_status="unread")],
                [unread_id],
            )

    def test_read_status_filter_rejects_unknown_values(self) -> None:
        with TemporaryDirectory(prefix="feedloom-read-status-") as directory:
            store = Store(Path(directory) / "feedloom.json")

            with self.assertRaisesRegex(ValueError, "阅读状态"):
                store.articles(read_status="later")


if __name__ == "__main__":
    unittest.main()
