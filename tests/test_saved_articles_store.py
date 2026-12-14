from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


class SavedArticlesStoreTest(unittest.TestCase):
    def test_favorite_set_is_idempotent_filtered_and_persistent(self) -> None:
        with TemporaryDirectory(prefix="feedloom-saved-articles-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml")
            store.save_feed(
                feed["id"],
                "Example",
                "https://example.com",
                [
                    {"title": "Saved article", "link": "https://example.com/saved"},
                    {"title": "Regular article", "link": "https://example.com/regular"},
                ],
            )
            articles = {article["title"]: article for article in store.articles(limit=None)}
            saved_id = articles["Saved article"]["id"]
            regular_id = articles["Regular article"]["id"]

            self.assertFalse(store.set_article_favorite(regular_id, False))
            self.assertFalse(store.set_article_favorite(regular_id, False))
            self.assertTrue(store.set_article_favorite(saved_id, True))
            self.assertTrue(store.set_article_favorite(saved_id, True))
            self.assertEqual(
                [article["id"] for article in store.articles(limit=None, favorites_only=True)],
                [saved_id],
            )

            reopened = Store(database)
            self.assertTrue(reopened.get_article(saved_id)["is_favorite"])
            self.assertFalse(reopened.get_article(regular_id)["is_favorite"])
            self.assertEqual(
                [article["id"] for article in reopened.articles(limit=None, favorites_only=True)],
                [saved_id],
            )
            self.assertFalse(reopened.set_article_favorite(saved_id, False))
            self.assertFalse(reopened.set_article_favorite(saved_id, False))
            self.assertFalse(Store(database).get_article(saved_id)["is_favorite"])

    def test_set_favorite_raises_for_missing_article(self) -> None:
        with TemporaryDirectory(prefix="feedloom-saved-articles-") as directory:
            store = Store(Path(directory) / "feedloom.json")

            with self.assertRaisesRegex(ValueError, "找不到文章"):
                store.set_article_favorite("missing", True)


if __name__ == "__main__":
    unittest.main()
