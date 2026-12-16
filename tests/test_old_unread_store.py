from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


class OldUnreadStoreTest(unittest.TestCase):
    def _store_with_articles(self, database: Path) -> tuple[Store, dict[str, str], dict[str, str]]:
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

    def test_preview_uses_inclusive_published_date_with_fetched_fallback_and_feed_scope(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-") as directory:
            store, articles, feeds = self._store_with_articles(Path(directory) / "feedloom.json")

            preview = store.preview_old_unread(feeds["first"], "2026-03-10")

            self.assertEqual(
                {item["id"] for item in preview},
                {articles["截止当天"], articles["发布优先"], articles["抓取回退"]},
            )
            self.assertEqual(
                {item["id"]: item["effective_date"] for item in preview},
                {
                    articles["截止当天"]: "2026-03-10",
                    articles["发布优先"]: "2026-03-09",
                    articles["抓取回退"]: "2026-03-08",
                },
            )
            details = store.preview_old_unread_details(feeds["first"], "2026-03-10")
            self.assertEqual(
                [item["id"] for item in details["articles"]],
                [item["id"] for item in preview],
            )
            self.assertEqual(details["excluded_missing_date_count"], 1)
            self.assertEqual(
                [item["id"] for item in store.preview_old_unread("https://example.net/second.xml", "2026-03-10")],
                [articles["其他来源"]],
            )

    def test_marking_preserves_favorite_queue_and_schedule_without_duplicate_spread(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            first_feed = store.add_feed("https://example.com/first.xml", "来源甲")
            second_feed = store.add_feed("https://example.net/second.xml", "来源乙")
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [{"title": "重复文章", "link": "https://example.com/shared", "published": "2026-03-01"}],
            )
            store.save_feed(
                second_feed["id"],
                "来源乙",
                "https://example.net/",
                [{"title": "重复文章", "link": "https://example.com/shared", "published": "2026-03-01"}],
            )
            articles_by_feed = {item["feed_id"]: item for item in store.articles(limit=None)}
            canonical = articles_by_feed[first_feed["id"]]
            absorbed = articles_by_feed[second_feed["id"]]
            store.merge_duplicate_articles([canonical["id"], absorbed["id"]])
            store._articles[canonical["id"]]["published"] = "2026-03-01"
            store._articles[canonical["id"]]["fetched_at"] = "2026-03-01T10:00:00Z"
            store._save()
            store.set_article_favorite(canonical["id"], True)
            queue_before = store.add_to_queue(canonical["id"], topic="稍后阅读", note="保留笔记")
            store.schedule_article(canonical["id"], "2026-03-12")
            preview_ids = [
                item["id"]
                for item in store.preview_old_unread(first_feed["id"], "2026-03-01")
            ]
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [
                    {
                        "title": "预览后新增文章",
                        "link": "https://example.com/added-after-preview",
                        "published": "2026-02-28",
                    }
                ],
            )
            added_article = next(
                item
                for item in store.articles(limit=None)
                if item["title"] == "预览后新增文章"
            )

            marked_ids = store.mark_old_unread_read(
                first_feed["id"],
                "2026-03-01",
                [*preview_ids, *preview_ids],
            )

            self.assertEqual(marked_ids, [canonical["id"]])
            saved = Store(database)
            article = saved.get_article(canonical["id"])
            queue_after = saved.list_queue()
            self.assertTrue(article["read_at"])
            self.assertTrue(article["is_favorite"])
            self.assertEqual([item["id"] for item in queue_after], [canonical["id"]])
            self.assertEqual(queue_after[0]["topic"], queue_before["topic"])
            self.assertEqual(queue_after[0]["note"], queue_before["note"])
            self.assertEqual(queue_after[0]["position"], queue_before["position"])
            self.assertEqual(saved.list_reading_calendar()[0]["scheduled_date"], "2026-03-12")
            self.assertFalse(saved._articles[absorbed["id"]].get("read_at"))
            self.assertFalse(saved.get_article(added_article["id"])["read_at"])

    def test_invalid_cutoff_is_rejected(self) -> None:
        with TemporaryDirectory(prefix="feedloom-old-unread-") as directory:
            store, _, feeds = self._store_with_articles(Path(directory) / "feedloom.json")

            for cutoff in ("2026-2-03", "2026-02-30", "2026/02/03", "", None):
                with self.subTest(cutoff=cutoff), self.assertRaisesRegex(ValueError, "截止日期"):
                    store.preview_old_unread(feeds["first"], cutoff)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
