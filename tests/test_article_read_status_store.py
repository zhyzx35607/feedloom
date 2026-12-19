from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


class ArticleReadStatusStoreTest(unittest.TestCase):
    def test_bulk_mark_read_persists_source_only_receipt_and_preserves_other_state(self) -> None:
        with TemporaryDirectory(prefix="feedloom-feed-read-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            first_feed = store.add_feed("https://example.com/first.xml", "来源甲")
            second_feed = store.add_feed("https://example.net/second.xml", "来源乙")
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [
                    {"title": "共享文章", "link": "https://example.com/shared"},
                    {"title": "队列文章", "link": "https://example.com/queued"},
                    {"title": "原已读文章", "link": "https://example.com/already-read"},
                    {"title": "队列已读文章", "link": "https://example.com/queue-read"},
                ],
            )
            store.save_feed(
                second_feed["id"],
                "来源乙",
                "https://example.net/",
                [
                    {"title": "共享文章", "link": "https://example.com/shared"},
                    {"title": "其他来源文章", "link": "https://example.net/other"},
                ],
            )
            articles = {
                (article["feed_id"], article["link"]): article
                for article in store.articles(limit=None)
            }
            shared = articles[(first_feed["id"], "https://example.com/shared")]
            absorbed = articles[(second_feed["id"], "https://example.com/shared")]
            queued = articles[(first_feed["id"], "https://example.com/queued")]
            already_read = articles[
                (first_feed["id"], "https://example.com/already-read")
            ]
            queue_read = articles[
                (first_feed["id"], "https://example.com/queue-read")
            ]
            other_feed = articles[(second_feed["id"], "https://example.net/other")]
            store.merge_duplicate_articles([shared["id"], absorbed["id"]])
            store.mark_article_read(already_read["id"])
            store.set_article_favorite(queued["id"], True)
            queue_before = store.add_to_queue(
                queued["id"], topic="稍后阅读", note="保留原笔记"
            )
            store.schedule_article(queued["id"], "2026-12-20")
            # Model a legacy/inconsistent queue row whose read marker is the only
            # evidence that this article is already read.
            store._reading_queue[queue_read["id"]] = {
                "topic": "稍后阅读",
                "note": "保留此状态",
                "added_at": "2026-12-18T12:00:00+00:00",
                "read_at": "2026-12-18T12:01:00+00:00",
                "position": 2,
            }
            store._save()

            batch = store.mark_feed_unread_read(first_feed["id"])

            self.assertEqual(batch["feed_id"], first_feed["id"])
            self.assertTrue(batch["batch_id"])
            self.assertTrue(batch["read_at"])
            self.assertEqual(batch["article_ids"], [queued["id"]])
            self.assertEqual(batch["updated_count"], 1)
            self.assertFalse(store.get_article(shared["id"])["read_at"])
            self.assertTrue(store._articles[absorbed["id"]]["duplicate_absorbed"])
            self.assertFalse(store.get_article(other_feed["id"])["read_at"])
            self.assertTrue(store.get_article(already_read["id"])["read_at"])
            self.assertEqual(
                store.get_article(queue_read["id"])["read_at"],
                "2026-12-18T12:01:00+00:00",
            )

            saved = Store(database)
            self.assertEqual(
                saved.get_article(queued["id"])["read_at"], batch["read_at"]
            )
            self.assertTrue(saved.get_article(queued["id"])["is_favorite"])
            self.assertEqual(
                saved.list_reading_calendar()[0]["scheduled_date"], "2026-12-20"
            )
            queue_after = saved.list_queue()
            queued_after = next(item for item in queue_after if item["id"] == queued["id"])
            self.assertEqual(queued_after["topic"], queue_before["topic"])
            self.assertEqual(queued_after["note"], queue_before["note"])
            self.assertEqual(queued_after["position"], queue_before["position"])
            self.assertEqual(queued_after["added_at"], queue_before["added_at"])
            self.assertEqual(queued_after["read_at"], batch["read_at"])
            queue_read_after = next(
                item for item in queue_after if item["id"] == queue_read["id"]
            )
            self.assertEqual(
                queue_read_after["read_at"], "2026-12-18T12:01:00+00:00"
            )
            self.assertEqual(
                saved.feed_read_status(first_feed["id"]),
                {
                    "feed_id": first_feed["id"],
                    "unread_count": 0,
                    "undo_available": True,
                    "undo_count": 1,
                    "batch_id": batch["batch_id"],
                },
            )

    def test_undo_consumes_persisted_receipt_and_skips_changed_state(self) -> None:
        with TemporaryDirectory(prefix="feedloom-feed-read-undo-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例来源")
            store.save_feed(
                feed["id"],
                "示例来源",
                "https://example.com/",
                [
                    {"title": "状态未变", "link": "https://example.com/stable"},
                    {"title": "文章状态已变", "link": "https://example.com/article-changed"},
                    {"title": "队列状态已变", "link": "https://example.com/queue-changed"},
                ],
            )
            articles = {
                article["title"]: article["id"]
                for article in store.articles(limit=None)
            }
            stable_id = articles["状态未变"]
            article_changed_id = articles["文章状态已变"]
            queue_changed_id = articles["队列状态已变"]
            queue_before = store.add_to_queue(
                queue_changed_id, topic="待读", note="不要覆盖"
            )

            batch = store.mark_feed_unread_read(feed["id"])
            self.assertEqual(
                set(batch["article_ids"]),
                {stable_id, article_changed_id, queue_changed_id},
            )
            changed_article_read_at = "2026-12-18T12:00:00+00:00"
            changed_queue_read_at = "2026-12-18T12:01:00+00:00"
            store._articles[article_changed_id]["read_at"] = changed_article_read_at
            store._reading_queue[queue_changed_id]["read_at"] = changed_queue_read_at
            store._save()

            reopened = Store(database)
            self.assertEqual(
                reopened.feed_read_status(feed["id"])["undo_count"], 1
            )
            receipt = reopened.undo_feed_mark_read(feed["id"])

            self.assertEqual(receipt["feed_id"], feed["id"])
            self.assertEqual(receipt["batch_id"], batch["batch_id"])
            self.assertEqual(receipt["article_ids"], [stable_id])
            self.assertEqual(receipt["updated_count"], 1)
            self.assertEqual(receipt["read_at"], batch["read_at"])
            saved = Store(database)
            self.assertFalse(saved.get_article(stable_id)["read_at"])
            self.assertEqual(
                saved.get_article(article_changed_id)["read_at"],
                changed_article_read_at,
            )
            self.assertEqual(
                saved.get_article(queue_changed_id)["read_at"], batch["read_at"]
            )
            queue_after = saved.list_queue()
            changed_queue_after = next(
                item for item in queue_after if item["id"] == queue_changed_id
            )
            self.assertEqual(changed_queue_after["read_at"], batch["read_at"])
            self.assertEqual(changed_queue_after["topic"], queue_before["topic"])
            self.assertEqual(changed_queue_after["note"], queue_before["note"])
            self.assertEqual(changed_queue_after["position"], queue_before["position"])
            self.assertEqual(changed_queue_after["added_at"], queue_before["added_at"])
            self.assertEqual(
                saved.feed_read_status(feed["id"])["undo_available"], False
            )
            self.assertEqual(
                saved.undo_feed_mark_read(feed["id"])["updated_count"], 0
            )

    def test_undo_skips_articles_that_became_shared_after_batch(self) -> None:
        with TemporaryDirectory(prefix="feedloom-feed-read-shared-undo-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            first_feed = store.add_feed("https://example.com/first.xml", "来源甲")
            second_feed = store.add_feed("https://example.net/second.xml", "来源乙")
            shared_link = "https://example.com/shared-after-batch"
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [{"title": "共享文章", "link": shared_link}],
            )
            store.save_feed(
                second_feed["id"],
                "来源乙",
                "https://example.net/",
                [{"title": "共享文章", "link": shared_link}],
            )
            articles_by_feed = {
                article["feed_id"]: article for article in store.articles(limit=None)
            }
            first_article = articles_by_feed[first_feed["id"]]
            second_article = articles_by_feed[second_feed["id"]]
            store.mark_article_read(second_article["id"])

            batch = store.mark_feed_unread_read(first_feed["id"])
            self.assertEqual(batch["article_ids"], [first_article["id"]])
            store.merge_duplicate_articles([first_article["id"], second_article["id"]])

            receipt = store.undo_feed_mark_read(first_feed["id"])

            self.assertEqual(receipt["article_ids"], [])
            self.assertEqual(receipt["updated_count"], 0)
            saved = Store(database)
            self.assertEqual(
                saved.get_article(first_article["id"])["read_at"], batch["read_at"]
            )

    def test_bulk_mark_read_empty_batch_and_invalid_feed(self) -> None:
        with TemporaryDirectory(prefix="feedloom-feed-read-empty-") as directory:
            store = Store(Path(directory) / "feedloom.json")
            feed = store.add_feed("https://example.com/feed.xml", "示例来源")
            store.save_feed(
                feed["id"],
                "示例来源",
                "https://example.com/",
                [{"title": "已读文章", "link": "https://example.com/read"}],
            )
            article = store.articles(limit=None)[0]
            store.mark_article_read(article["id"])

            self.assertEqual(store.feed_read_status(feed["id"])["unread_count"], 0)
            empty_batch = store.mark_feed_unread_read(feed["id"])
            self.assertEqual(empty_batch["article_ids"], [])
            self.assertEqual(empty_batch["read_at"], "")
            self.assertEqual(empty_batch["updated_count"], 0)
            self.assertEqual(
                Store(store.path).feed_read_status(feed["id"])["undo_available"], False
            )
            for action in (
                lambda: store.feed_read_status("missing-feed"),
                lambda: store.mark_feed_unread_read("missing-feed"),
                lambda: store.undo_feed_mark_read("missing-feed"),
            ):
                with self.assertRaisesRegex(ValueError, "找不到该订阅源"):
                    action()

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
