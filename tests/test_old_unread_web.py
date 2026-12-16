from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


def _json_request(url: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def _post_status(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as response:
        return response.code, json.loads(response.read().decode("utf-8"))


class OldUnreadWebTest(unittest.TestCase):
    def _store_with_articles(
        self, database: Path
    ) -> tuple[Store, dict[str, str], dict[str, str]]:
        store = Store(database)
        first_feed = store.add_feed("https://example.com/first.xml", "来源甲")
        second_feed = store.add_feed("https://example.net/second.xml", "来源乙")
        store.save_feed(
            first_feed["id"],
            "来源甲",
            "https://example.com/",
            [
                {"title": "截止当天", "link": "https://example.com/inclusive", "published": "2026-03-10T23:59:00Z"},
                {"title": "发布优先", "link": "https://example.com/published-first", "published": "2026-03-09", "fetched_at": "2026-03-20"},
                {"title": "抓取回退", "link": "https://example.com/fetched-fallback", "published": "invalid", "fetched_at": "2026-03-08T12:00:00Z"},
                {"title": "发布在后", "link": "https://example.com/published-after", "published": "2026-03-11", "fetched_at": "2026-03-01"},
                {"title": "无有效日期", "link": "https://example.com/no-date", "published": "invalid"},
                {"title": "已读文章", "link": "https://example.com/read", "published": "2026-03-01"},
                {"title": "收藏与队列", "link": "https://example.com/favorite-queued", "published": "2026-03-09"},
            ],
        )
        store.save_feed(
            second_feed["id"],
            "来源乙",
            "https://example.net/",
            [{"title": "其他来源", "link": "https://example.net/other", "published": "2026-03-01"}],
        )
        articles = {
            article["title"]: article["id"]
            for article in store.articles(limit=None)
        }
        store._articles[articles["抓取回退"]]["fetched_at"] = "2026-03-08T12:00:00Z"
        store._articles[articles["无有效日期"]]["fetched_at"] = "not-a-date"
        store._articles[articles["已读文章"]]["read_at"] = "2026-03-02T00:00:00+00:00"
        store._articles[articles["截止当天"]]["fetched_at"] = "2026-03-20T00:00:00+00:00"
        store._articles[articles["发布优先"]]["fetched_at"] = "2026-03-20T00:00:00+00:00"
        store._save()
        return store, articles, {"first": first_feed["id"], "second": second_feed["id"]}

    def test_preview_returns_scoped_inclusive_articles_and_missing_date_count(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-web-") as directory:
            database = Path(directory) / "feedloom.json"
            store, articles, feeds = self._store_with_articles(database)
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = _start_web(database, port)
            try:
                _wait_for_web(process, base_url)

                result = _json_request(
                    base_url + "/api/old-unread/preview",
                    {"feed_id": feeds["first"], "cutoff_date": "2026-03-10"},
                )

                self.assertEqual(
                    {article["id"] for article in result["articles"]},
                    {
                        articles["截止当天"],
                        articles["发布优先"],
                        articles["抓取回退"],
                        articles["收藏与队列"],
                    },
                )
                self.assertEqual(
                    {article["id"]: article["effective_date"] for article in result["articles"]},
                    {
                        articles["截止当天"]: "2026-03-10",
                        articles["发布优先"]: "2026-03-09",
                        articles["抓取回退"]: "2026-03-08",
                        articles["收藏与队列"]: "2026-03-09",
                    },
                )
                self.assertEqual(result["excluded_missing_date_count"], 1)
                self.assertIsInstance(result["unread_count"], int)
                self.assertNotIn(articles["其他来源"], {item["id"] for item in result["articles"]})
                self.assertNotIn(articles["发布在后"], {item["id"] for item in result["articles"]})
                self.assertNotIn(articles["已读文章"], {item["id"] for item in result["articles"]})

                other_feed_result = _json_request(
                    base_url + "/api/old-unread/preview",
                    {"feed_id": feeds["second"], "cutoff_date": "2026-03-10"},
                )
                self.assertEqual(
                    [item["id"] for item in other_feed_result["articles"]],
                    [articles["其他来源"]],
                )
            finally:
                _stop_web(process)

    def test_confirm_rechecks_ids_and_preserves_favorite_queue_and_schedule(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-web-") as directory:
            database = Path(directory) / "feedloom.json"
            store, articles, feeds = self._store_with_articles(database)
            queued_id = articles["收藏与队列"]
            store.set_article_favorite(queued_id, True)
            queue_before = store.add_to_queue(queued_id, topic="稍后阅读", note="保留笔记")
            store.schedule_article(queued_id, "2026-03-12")
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = _start_web(database, port)
            try:
                _wait_for_web(process, base_url)
                preview = _json_request(
                    base_url + "/api/old-unread/preview",
                    {"feed_id": feeds["first"], "cutoff_date": "2026-03-10"},
                )
                self.assertIsInstance(preview["unread_count"], int)

                _json_request(
                    base_url + "/api/digest/read",
                    {"article_id": articles["发布优先"]},
                )
                already_read_at = Store(database).get_article(articles["发布优先"])[
                    "read_at"
                ]

                result = _json_request(
                    base_url + "/api/old-unread/confirm",
                    {
                        "feed_id": feeds["first"],
                        "cutoff_date": "2026-03-10",
                        "article_ids": [
                            articles["截止当天"],
                            queued_id,
                            articles["发布优先"],
                            articles["发布在后"],
                            articles["无有效日期"],
                            articles["其他来源"],
                        ],
                    },
                )

                self.assertEqual(result["updated_count"], 2)
                self.assertIsInstance(result["unread_count"], int)
                saved = Store(database)
                self.assertTrue(saved.get_article(queued_id)["read_at"])
                self.assertTrue(saved.get_article(queued_id)["is_favorite"])
                self.assertEqual(
                    saved.get_article(articles["发布优先"])["read_at"],
                    already_read_at,
                )
                self.assertFalse(saved.get_article(articles["发布在后"])["read_at"])
                self.assertFalse(saved.get_article(articles["无有效日期"])["read_at"])
                self.assertFalse(saved.get_article(articles["其他来源"])["read_at"])
                queue_after = saved.list_queue()
                self.assertEqual([item["id"] for item in queue_after], [queued_id])
                self.assertEqual(queue_after[0]["topic"], queue_before["topic"])
                self.assertEqual(queue_after[0]["note"], queue_before["note"])
                self.assertEqual(queue_after[0]["position"], queue_before["position"])
                self.assertEqual(saved.list_reading_calendar()[0]["scheduled_date"], "2026-03-12")
            finally:
                _stop_web(process)

    def test_preview_and_confirm_reject_invalid_dates_and_unknown_articles(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-web-") as directory:
            database = Path(directory) / "feedloom.json"
            _, _, feeds = self._store_with_articles(database)
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = _start_web(database, port)
            try:
                _wait_for_web(process, base_url)
                for cutoff in ("2026-2-03", "2026-02-30"):
                    with self.subTest(cutoff=cutoff):
                        status, body = _post_status(
                            base_url + "/api/old-unread/preview",
                            {"feed_id": feeds["first"], "cutoff_date": cutoff},
                        )
                        self.assertEqual(status, 400)
                        self.assertIn("error", body)

                status, body = _post_status(
                    base_url + "/api/old-unread/confirm",
                    {
                        "feed_id": feeds["first"],
                        "cutoff_date": "2026-02-30",
                        "article_ids": [],
                    },
                )
                self.assertEqual(status, 400)
                self.assertIn("error", body)

                status, body = _post_status(
                    base_url + "/api/old-unread/confirm",
                    {
                        "feed_id": feeds["first"],
                        "cutoff_date": "2026-03-10",
                        "article_ids": ["missing-article-id"],
                    },
                )
                self.assertIn(status, {400, 404})
                self.assertIn("error", body)
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
