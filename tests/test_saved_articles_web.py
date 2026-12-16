from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import quote

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright
except ImportError:
    PlaywrightError = Exception
    sync_playwright = None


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
                    {
                        "title": "待收藏文章",
                        "link": "https://example.com/saved",
                    },
                    {
                        "title": "普通文章",
                        "link": "https://example.com/regular",
                        "published": "2026-12-14T09:00:00+00:00",
                    },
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

                all_result = json.loads(_request(base_url + "/api/articles"))
                all_articles = all_result["articles"]
                unread_articles = json.loads(
                    _request(base_url + "/api/articles?read=unread")
                )["articles"]
                self.assertEqual(
                    {article["title"] for article in all_articles},
                    {"待收藏文章", "普通文章"},
                )
                self.assertTrue(all(not article["is_favorite"] for article in all_articles))
                self.assertEqual(
                    {article["id"] for article in unread_articles},
                    {article["id"] for article in all_articles},
                )
                favorite_article = next(
                    article for article in all_articles if article["id"] == favorite_id
                )
                self.assertEqual(favorite_article["read_at"], "")
                favorite_date = favorite_article["fetched_at"][:10]
                self.assertIn(favorite_date, all_result["available_dates"])
                self.assertIn("2026-12-14", all_result["available_dates"])
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?favorite=1"))["articles"],
                    [],
                )

                favorite_path = f"/api/articles/{quote(favorite_id, safe='')}/favorite"
                added = json.loads(_request(base_url + favorite_path, "POST", {}))
                self.assertTrue(added["is_favorite"])
                favorites = json.loads(
                    _request(base_url + "/api/articles?favorite=1")
                )
                self.assertEqual(favorites["available_dates"], [favorite_date])
                favorites = favorites["articles"]
                self.assertEqual([article["id"] for article in favorites], [favorite_id])
                self.assertTrue(favorites[0]["is_favorite"])
                self.assertEqual(favorites[0]["read_at"], "")
                self.assertEqual(favorites[0]["title"], "待收藏文章")
                self.assertEqual(favorites[0]["feed_title"], "示例订阅")
                self.assertFalse(favorites[0].get("published"))
                self.assertEqual(favorites[0]["fetched_at"][:10], favorite_date)
                self.assertEqual(favorites[0]["link"], "https://example.com/saved")
                favorite_unread_articles = json.loads(
                    _request(base_url + "/api/articles?favorite=1&read=unread")
                )["articles"]
                self.assertEqual(
                    [article["id"] for article in favorite_unread_articles],
                    [favorite_id],
                )

                removed = json.loads(_request(base_url + favorite_path, "POST", {}))
                self.assertFalse(removed["is_favorite"])
                remaining_unread_articles = json.loads(
                    _request(base_url + "/api/articles?read=unread")
                )["articles"]
                self.assertEqual(
                    {article["id"] for article in remaining_unread_articles},
                    {article["id"] for article in all_articles},
                )
                favorite_after_remove = next(
                    article
                    for article in json.loads(_request(base_url + "/api/articles"))[
                        "articles"
                    ]
                    if article["id"] == favorite_id
                )
                self.assertEqual(favorite_after_remove["read_at"], "")
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?favorite=1"))["articles"],
                    [],
                )

                if sync_playwright is None:
                    self.skipTest("Playwright is required for the reader interaction check")
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except PlaywrightError as error:
                        self.skipTest(f"Chromium is unavailable for the reader interaction check: {error}")
                    try:
                        page = browser.new_page()
                        page.set_default_timeout(5000)
                        page.set_default_navigation_timeout(15000)
                        page.goto(base_url, wait_until="domcontentloaded")
                        page.get_by_role("button", name="订阅文章").click()
                        card = page.locator("#articles .article").filter(has_text="待收藏文章")
                        card.wait_for()
                        self.assertEqual(
                            card.locator("h2 a").get_attribute("href"),
                            "https://example.com/saved",
                        )
                        self.assertEqual(card.locator("h2 a").get_attribute("target"), "_blank")
                        self.assertIn(
                            "noopener noreferrer",
                            card.locator("h2 a").get_attribute("rel") or "",
                        )
                        self.assertIn("示例订阅", card.locator(".meta").inner_text())
                        self.assertIn(favorite_date, card.locator(".meta").inner_text())
                        published_article = next(
                            article
                            for article in all_articles
                            if article["title"] == "普通文章"
                        )
                        published_card = page.locator("#articles .article").filter(
                            has_text="普通文章"
                        )
                        self.assertIn(
                            published_article["published"],
                            published_card.locator(".meta").inner_text(),
                        )
                        card.locator("details").evaluate_all(
                            "details => details.forEach(item => { item.open = true; })"
                        )
                        reader_favorite = card.locator(".reader-favorite-toggle")
                        list_favorite = card.locator('button[data-action="favorite"]')
                        self.assertEqual(reader_favorite.inner_text(), "收藏")
                        self.assertEqual(reader_favorite.get_attribute("aria-pressed"), "false")
                        self.assertEqual(list_favorite.inner_text(), "收藏")
                        self.assertEqual(list_favorite.get_attribute("aria-pressed"), "false")

                        reader_favorite.click()
                        page.wait_for_function(
                            "articleId => [...document.querySelectorAll('.reader-favorite-toggle')].some(button => button.dataset.articleId === articleId && button.getAttribute('aria-pressed') === 'true')",
                            arg=favorite_id,
                        )
                        self.assertEqual(reader_favorite.inner_text(), "取消收藏")
                        self.assertEqual(list_favorite.inner_text(), "取消收藏")
                        self.assertEqual(list_favorite.get_attribute("aria-pressed"), "true")
                        api_articles = page.request.get(base_url + "/api/articles").json()["articles"]
                        self.assertTrue(
                            next(article for article in api_articles if article["id"] == favorite_id)[
                                "is_favorite"
                            ]
                        )

                        reader_favorite.click()
                        page.wait_for_function(
                            "articleId => [...document.querySelectorAll('.reader-favorite-toggle')].some(button => button.dataset.articleId === articleId && button.getAttribute('aria-pressed') === 'false')",
                            arg=favorite_id,
                        )
                        self.assertEqual(reader_favorite.inner_text(), "收藏")
                        self.assertEqual(list_favorite.inner_text(), "收藏")
                        self.assertEqual(list_favorite.get_attribute("aria-pressed"), "false")
                        api_articles = page.request.get(base_url + "/api/articles").json()["articles"]
                        self.assertFalse(
                            next(article for article in api_articles if article["id"] == favorite_id)[
                                "is_favorite"
                            ]
                        )

                        list_favorite.click()
                        page.wait_for_function(
                            "articleId => [...document.querySelectorAll('button[data-action=\"favorite\"]')].some(button => button.dataset.articleId === articleId && button.getAttribute('aria-pressed') === 'true')",
                            arg=favorite_id,
                        )
                        page.locator("#articleFavoriteFilter").select_option("favorite=1")
                        page.wait_for_function(
                            "articleId => window.currentArticles?.length === 1 && window.currentArticles[0].id === articleId",
                            arg=favorite_id,
                        )
                        filtered_card = page.locator("#articles .article").filter(
                            has_text="待收藏文章"
                        )
                        filtered_card.wait_for()
                        filtered_card.locator("details").evaluate_all(
                            "details => details.forEach(item => { item.open = true; })"
                        )
                        filtered_card.locator(".reader-favorite-toggle").click()
                        page.wait_for_function(
                            "articleId => ![...document.querySelectorAll('#articles .article')].some(card => card.querySelector('button[data-action=\"favorite\"]')?.dataset.articleId === articleId)",
                            arg=favorite_id,
                        )
                        api_articles = page.request.get(base_url + "/api/articles").json()["articles"]
                        self.assertFalse(
                            next(article for article in api_articles if article["id"] == favorite_id)[
                                "is_favorite"
                            ]
                        )
                    finally:
                        browser.close()
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
