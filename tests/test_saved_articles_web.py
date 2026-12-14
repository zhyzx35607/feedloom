from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import quote

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class SavedArticlesWebTest(unittest.TestCase):
    def test_article_list_has_favorite_controls_and_filters_favorites(self) -> None:
        with TemporaryDirectory(prefix="feedloom-saved-articles-web-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {"title": "待收藏文章", "link": "https://example.com/saved"},
                    {"title": "普通文章", "link": "https://example.com/regular"},
                ],
            )
            articles_by_title = {
                article["title"]: article for article in store.articles(limit=None)
            }
            favorite_id = articles_by_title["待收藏文章"]["id"]

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = _start_web(database, port)
            try:
                _wait_for_web(process, base_url)
                page = _request(base_url).decode("utf-8")
                self.assertIn("仅收藏", page)
                self.assertIn("favorite=1", page)
                self.assertIn("article.is_favorite", page)
                self.assertIn("取消收藏", page)

                all_articles = json.loads(_request(base_url + "/api/articles"))["articles"]
                self.assertEqual(
                    {article["title"] for article in all_articles},
                    {"待收藏文章", "普通文章"},
                )
                self.assertTrue(all(not article["is_favorite"] for article in all_articles))
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?favorite=1"))["articles"],
                    [],
                )

                favorite_path = f"/api/articles/{quote(favorite_id, safe='')}/favorite"
                added = json.loads(_request(base_url + favorite_path, "POST", {}))
                self.assertTrue(added["is_favorite"])
                favorites = json.loads(
                    _request(base_url + "/api/articles?favorite=1")
                )["articles"]
                self.assertEqual([article["id"] for article in favorites], [favorite_id])
                self.assertTrue(favorites[0]["is_favorite"])

                removed = json.loads(_request(base_url + favorite_path, "POST", {}))
                self.assertFalse(removed["is_favorite"])
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?favorite=1"))["articles"],
                    [],
                )
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
