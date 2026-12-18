from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


class ArticleReadStatusStoreTest(unittest.TestCase):
    def test_mark_feed_unread_read_skips_shared_and_preserves_queue_metadata(self) -> None:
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
            articles_by_feed_and_link = {
                (article["feed_id"], article["link"]): article
                for article in store.articles(limit=None)
            }
            shared = articles_by_feed_and_link[
                (first_feed["id"], "https://example.com/shared")
            ]
            queued = articles_by_feed_and_link[
                (first_feed["id"], "https://example.com/queued")
            ]
            already_read = articles_by_feed_and_link[
                (first_feed["id"], "https://example.com/already-read")
            ]
            other_feed = articles_by_feed_and_link[
                (second_feed["id"], "https://example.net/other")
            ]
            store.merge_duplicate_articles([shared["id"], articles_by_feed_and_link[
                (second_feed["id"], "https://example.com/shared")
            ]["id"]])
            store.mark_article_read(already_read["id"])
            store.set_article_favorite(queued["id"], True)
            queue_before = store.add_to_queue(
                queued["id"], topic="稍后阅读", note="保留原笔记"
            )
            store.schedule_article(queued["id"], "2026-12-20")

            batch = store.mark_feed_unread_read(first_feed["id"])

            self.assertEqual(batch["feed_id"], first_feed["id"])
            self.assertTrue(batch["read_at"])
            self.assertEqual(batch["article_ids"], [queued["id"]])
            self.assertFalse(store.get_article(shared["id"])["read_at"])
            self.assertFalse(store.get_article(other_feed["id"])["read_at"])
            self.assertTrue(store.get_article(already_read["id"])["read_at"])

            saved = Store(database)
            self.assertEqual(saved.get_article(queued["id"])["read_at"], batch["read_at"])
            self.assertTrue(saved.get_article(queued["id"])["is_favorite"])
            self.assertEqual(
                saved.list_reading_calendar()[0]["scheduled_date"], "2026-12-20"
            )
            queue_after = saved.list_queue()
            self.assertEqual([item["id"] for item in queue_after], [queued["id"]])
            self.assertEqual(queue_after[0]["topic"], queue_before["topic"])
            self.assertEqual(queue_after[0]["note"], queue_before["note"])
            self.assertEqual(queue_after[0]["position"], queue_before["position"])
            self.assertEqual(queue_after[0]["added_at"], queue_before["added_at"])
            self.assertEqual(queue_after[0]["read_at"], batch["read_at"])

    def test_undo_feed_mark_read_only_reverts_unchanged_batch_members(self) -> None:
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

            reverted_ids = store.undo_feed_mark_read(
                batch["feed_id"], batch["read_at"], batch["article_ids"]
            )

            self.assertEqual(reverted_ids, [stable_id])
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
            self.assertEqual(queue_after[0]["read_at"], batch["read_at"])
            self.assertEqual(queue_after[0]["topic"], queue_before["topic"])
            self.assertEqual(queue_after[0]["note"], queue_before["note"])
            self.assertEqual(queue_after[0]["position"], queue_before["position"])
            self.assertEqual(queue_after[0]["added_at"], queue_before["added_at"])

    def test_undo_feed_mark_read_skips_articles_that_became_shared(self) -> None:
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

            reverted_ids = store.undo_feed_mark_read(
                batch["feed_id"], batch["read_at"], batch["article_ids"]
            )

            self.assertEqual(reverted_ids, [])
            saved = Store(database)
            self.assertEqual(
                saved.get_article(first_article["id"])["read_at"], batch["read_at"]
            )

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
