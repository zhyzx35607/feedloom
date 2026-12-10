from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class ReadingHighlightsTest(unittest.TestCase):
    def test_highlights_persist_edit_delete_and_filter(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "科技周刊")
            store.save_feed(
                feed["id"],
                "科技周刊",
                "https://example.com/",
                [{
                    "title": "河流中的数据",
                    "summary": "一篇关于数据流的文章。",
                    "link": "https://example.com/river-data",
                    "tags": ["工程"],
                }],
            )
            second_feed = store.add_feed(
                "https://example.net/feed.xml", "工程日报"
            )
            store.save_feed(
                second_feed["id"],
                "工程日报",
                "https://example.net/",
                [{
                    "title": "河流中的数据",
                    "summary": "另一来源转载的文章。",
                    "link": "https://example.com/river-data",
                    "tags": ["工程"],
                }],
            )
            articles = store.articles()
            primary = next(item for item in articles if item["feed_id"] == feed["id"])
            secondary = next(
                item for item in articles if item["feed_id"] == second_feed["id"]
            )
            article = store.merge_duplicate_articles([primary["id"], secondary["id"]])
            store.save_fulltext(
                article["id"],
                "河流中的数据",
                "<p>让数据沿着清晰的路径流动。</p>",
                "让数据沿着清晰的路径流动。",
            )
            highlight = store.add_highlight(
                article["id"], "让数据沿着清晰的路径流动。", start_offset=0, end_offset=13
            )
            self.assertEqual(highlight["feed_title"], "科技周刊")

            restored = Store(database)
            for source_id in (feed["id"], second_feed["id"]):
                found = restored.list_highlights(
                    query="清晰的路径", feed_id=source_id, tag="工程"
                )
                self.assertEqual([item["id"] for item in found], [highlight["id"]])
                self.assertEqual(found[0]["start_offset"], 0)
            self.assertEqual(found[0]["end_offset"], len(found[0]["quote"]))

            updated = restored.update_highlight(highlight["id"], "提醒自己检查数据边界")
            self.assertEqual(updated["note"], "提醒自己检查数据边界")
            reopened = Store(database)
            self.assertEqual(
                reopened.list_highlights(query="检查数据边界")[0]["note"],
                "提醒自己检查数据边界",
            )
            self.assertTrue(reopened.delete_highlight(highlight["id"]))
            self.assertEqual(Store(database).list_highlights(), [])


if __name__ == "__main__":
    unittest.main()
