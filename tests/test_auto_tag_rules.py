from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class AutoTagRulesTest(unittest.TestCase):
    def test_source_title_content_and_saved_fulltext_matching(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            store = Store(Path(directory) / "feedloom.json")
            jobs = store.add_feed("https://example.com/jobs", "招聘订阅")
            other = store.add_feed("https://example.com/other", "其他订阅")
            store.save_feed(
                jobs["id"],
                jobs["title"],
                "",
                [
                    {
                        "title": "HIRING: FeedLoom",
                        "link": "https://example.com/jobs/title",
                    },
                    {
                        "title": "市场概览",
                        "content": "We are HIRING a FeedLoom editor.",
                        "link": "https://example.com/jobs/content",
                    },
                    {
                        "title": "研发动态",
                        "link": "https://example.com/jobs/fulltext",
                    },
                ],
            )
            store.save_feed(
                other["id"],
                other["title"],
                "",
                [
                    {
                        "title": "HIRING: FeedLoom",
                        "link": "https://example.com/other/title",
                    }
                ],
            )
            saved_fulltext = next(
                article
                for article in store.articles()
                if article["title"] == "研发动态"
            )
            store.save_fulltext(
                saved_fulltext["id"],
                saved_fulltext["title"],
                "<p>A cached FULLTEXTTOKEN appears.</p>",
                "A cached FULLTEXTTOKEN appears.",
            )

            title_rule = store.create_tag_rule(
                {
                    "feed_id": jobs["id"],
                    "keyword": "feedloom",
                    "fields": ["title"],
                    "tag": "标题命中",
                }
            )
            content_rule = store.create_tag_rule(
                {
                    "feed_id": jobs["id"],
                    "keyword": "hiring",
                    "fields": ["content"],
                    "tag": "正文命中",
                }
            )
            fulltext_rule = store.create_tag_rule(
                {
                    "feed_id": jobs["id"],
                    "keyword": "fulltexttoken",
                    "fields": ["content"],
                    "tag": "全文命中",
                }
            )

            title_matches = store.preview_tag_rule(title_rule["id"])
            self.assertEqual(len(title_matches), 1)
            self.assertEqual(title_matches[0]["feed_id"], jobs["id"])
            self.assertEqual(title_matches[0]["title"], "HIRING: FeedLoom")
            self.assertEqual(
                [article["title"] for article in store.preview_tag_rule(content_rule["id"])],
                ["市场概览"],
            )
            self.assertEqual(
                [article["title"] for article in store.preview_tag_rule(fulltext_rule["id"])],
                ["研发动态"],
            )

    def test_preview_apply_idempotence_and_legacy_manual_tags(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/jobs", "招聘订阅")
            store.save_feed(
                feed["id"],
                feed["title"],
                "",
                [
                    {
                        "title": "工程师岗位",
                        "content": "面向应届生的招聘信息。",
                        "link": "https://example.com/jobs/engineer",
                        "tags": ["人工精选"],
                    }
                ],
            )

            data = json.loads(database.read_text(encoding="utf-8"))
            del data["tag_rules"]
            database.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            store = Store(database)
            article = store.articles()[0]
            rule = store.create_tag_rule(
                {
                    "feed_id": feed["id"],
                    "keyword": "招聘",
                    "fields": ["content"],
                    "tag": "工作机会",
                }
            )

            preview = store.preview_tag_rule(rule["id"])
            self.assertEqual([item["id"] for item in preview], [article["id"]])
            self.assertEqual(preview[0]["tags"], ["人工精选"])
            self.assertEqual(store.get_article(article["id"])["tags"], ["人工精选"])
            self.assertEqual(store.apply_tag_rule(rule["id"]), 1)
            self.assertEqual(store.apply_tag_rule(rule["id"]), 0)
            self.assertEqual(
                store.get_article(article["id"])["tags"], ["人工精选", "工作机会"]
            )
            self.assertEqual(store.articles(tag="工作机会")[0]["id"], article["id"])
            self.assertEqual(store.tags(), ["人工精选", "工作机会"])

    def test_stale_source_edits_and_create_uses_new_identity(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            store = Store(Path(directory) / "feedloom.json")
            feed = store.add_feed("https://example.com/jobs", "招聘订阅")
            stale_source_id = feed["id"]
            source_rule = store.create_tag_rule(
                {
                    "feed_id": stale_source_id,
                    "keyword": "招聘",
                    "fields": ["title"],
                    "tag": "工作机会",
                }
            )
            self.assertTrue(store.remove_feed(stale_source_id))

            disabled = store.update_tag_rule(source_rule["id"], {"enabled": False})
            self.assertEqual(disabled["feed_id"], stale_source_id)
            enabled = store.update_tag_rule(
                source_rule["id"],
                {"feed_id": stale_source_id, "enabled": True},
            )
            self.assertEqual(enabled["feed_id"], stale_source_id)
            self.assertEqual(store.preview_tag_rule(source_rule["id"]), [])
            self.assertEqual(store.apply_tag_rule(source_rule["id"]), 0)
            with self.assertRaises(ValueError):
                store.update_tag_rule(
                    source_rule["id"], {"feed_id": "unknown-source-id"}
                )

            created = store.create_tag_rule(
                {
                    "id": source_rule["id"],
                    "created_at": "不应沿用的创建时间",
                    "updated_at": "不应沿用的更新时间",
                    "keyword": "发布",
                    "fields": ["title"],
                    "tag": "产品动态",
                }
            )
            self.assertNotEqual(created["id"], source_rule["id"])
            self.assertNotEqual(created["created_at"], "不应沿用的创建时间")
            self.assertNotEqual(created["updated_at"], "不应沿用的更新时间")
            rules_by_id = {rule["id"]: rule for rule in store.tag_rules()}
            self.assertEqual(len(rules_by_id), 2)
            self.assertEqual(rules_by_id[source_rule["id"]]["feed_id"], stale_source_id)


if __name__ == "__main__":
    unittest.main()
