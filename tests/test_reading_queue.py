from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class ReadingQueueTest(unittest.TestCase):
    def test_topic_unread_persistence_remove_and_markdown_export(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {
                        "title": "事件流设计",
                        "summary": "介绍可靠事件传递的基本方法。",
                        "link": "https://example.com/event-stream",
                    },
                    {
                        "title": "本地阅读清单",
                        "summary": "按主题整理待读文章。",
                        "link": "https://example.com/reading-list",
                    },
                ],
            )
            articles = {item["title"]: item for item in store.articles()}
            read_article = articles["事件流设计"]
            unread_article = articles["本地阅读清单"]

            default_topic = store.add_to_queue(read_article["id"])
            self.assertEqual(default_topic["topic"], "未分类")
            store.add_to_queue(read_article["id"], "系统设计")
            store.add_to_queue(unread_article["id"], "系统设计")
            self.assertTrue(store.mark_read(read_article["id"]))
            repeated = store.add_to_queue(read_article["id"])
            self.assertEqual(repeated["topic"], "系统设计")
            self.assertTrue(repeated["read_at"])

            restored = Store(database)
            unread = restored.list_queue(topic="系统设计", unread_only=True)
            self.assertEqual([item["id"] for item in unread], [unread_article["id"]])

            markdown = restored.export_markdown(topic="系统设计")
            self.assertIn("系统设计", markdown)
            self.assertIn("事件流设计", markdown)
            self.assertIn("介绍可靠事件传递的基本方法。", markdown)
            self.assertIn("https://example.com/event-stream", markdown)
            self.assertIn("本地阅读清单", markdown)

            self.assertTrue(restored.remove_from_queue(unread_article["id"]))
            self.assertEqual(
                [item["id"] for item in Store(database).list_queue(topic="系统设计")],
                [read_article["id"]],
            )


if __name__ == "__main__":
    unittest.main()
