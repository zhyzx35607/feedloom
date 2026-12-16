from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class ArticleReadStatusWebTest(unittest.TestCase):
    def test_article_list_exposes_read_controls_and_filters_status_changes(self) -> None:
        with TemporaryDirectory(prefix="feedloom-read-status-web-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {"title": "待读文章", "link": "https://example.com/unread"},
                    {"title": "阅读文章", "link": "https://example.com/read"},
                ],
            )
            article_ids = {
                article["title"]: article["id"] for article in store.articles(limit=None)
            }
            read_id = article_ids["阅读文章"]
            unread_id = article_ids["待读文章"]

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = _start_web(database, port)
            try:
                _wait_for_web(process, base_url)
                page = _request(base_url).decode("utf-8")
                self.assertIn('id="articleReadFilter"', page)
                self.assertIn("readStatusButton.dataset.action='read-status'", page)
                self.assertIn("标记已读", page)
                self.assertIn("标记未读", page)
                self.assertIn("/api/digest/"+"'+action", page)

                all_articles = json.loads(_request(base_url + "/api/articles"))["articles"]
                self.assertEqual(
                    {article["id"] for article in all_articles}, {read_id, unread_id}
                )
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?read=read"))["articles"],
                    [],
                )
                self.assertEqual(
                    {article["id"] for article in json.loads(
                        _request(base_url + "/api/articles?read=unread")
                    )["articles"]},
                    {read_id, unread_id},
                )

                _request(base_url + "/api/digest/read", "POST", {"article_id": read_id})
                self.assertEqual(
                    [article["id"] for article in json.loads(
                        _request(base_url + "/api/articles?read=read")
                    )["articles"]],
                    [read_id],
                )
                _request(base_url)
                self.assertEqual(
                    [article["id"] for article in json.loads(
                        _request(base_url + "/api/articles?read=read")
                    )["articles"]],
                    [read_id],
                )
                self.assertEqual(
                    [article["id"] for article in json.loads(
                        _request(base_url + "/api/articles?read=unread")
                    )["articles"]],
                    [unread_id],
                )

                _request(base_url + "/api/digest/unread", "POST", {"article_id": read_id})
                self.assertEqual(
                    json.loads(_request(base_url + "/api/articles?read=read"))["articles"],
                    [],
                )
                self.assertEqual(
                    {article["id"] for article in json.loads(
                        _request(base_url + "/api/articles?read=unread")
                    )["articles"]},
                    {read_id, unread_id},
                )
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
