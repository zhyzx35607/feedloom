from __future__ import annotations

from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from feedloom.daily_digest import export_digest_markdown, generate_digest
from feedloom.store import Store


class DailyReadingDigestTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory(
            prefix="feedloom-daily-reading-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(temporary.cleanup)
        self.enterContext(patch.dict(os.environ, {"FEEDLOOM_SUMMARY_MODEL": ""}))
        self.store = Store(Path(temporary.name) / "feedloom.json")
        self.engineering = self.store.add_feed(
            "https://engineering.example/feed.xml", "工程观察"
        )
        self.product = self.store.add_feed(
            "https://product.example/feed.xml", "产品周刊"
        )
        self.target_date = "2026-12-12"
        with patch("feedloom.store._now", return_value="2026-12-12T12:00:00Z"):
            self.store.save_feed(
                self.engineering["id"],
                self.engineering["title"],
                "https://engineering.example/",
                [
                    {
                        "title": "本地工程实践",
                        "link": "https://engineering.example/local",
                        "summary": "本地处理保留数据。按需整理阅读资料。",
                        "published": "2026-12-12T09:00:00Z",
                    },
                    {
                        "title": "已读架构笔记",
                        "link": "https://engineering.example/architecture",
                        "summary": "架构选择需要权衡。保留方案背后的原因。",
                        "published": "2026-12-12T10:00:00Z",
                        "tags": ["精选"],
                    },
                    {
                        "title": "昨日工程回顾",
                        "link": "https://engineering.example/previous",
                        "summary": "前一天的项目进展。",
                        "published": "2026-12-11T11:00:00Z",
                        "tags": ["精选"],
                    },
                    {
                        "title": "无发布日期文章",
                        "link": "https://engineering.example/undated",
                        "summary": "使用抓取日期归入当天简报。",
                    },
                ],
            )
            self.store.save_feed(
                self.product["id"],
                self.product["title"],
                "https://product.example/",
                [
                    {
                        "title": "设计流程改进",
                        "link": "https://product.example/workflow",
                        "content": "正文可作为摘要后备。改进设计交接流程。",
                        "published": "2026-12-12T08:00:00Z",
                        "tags": ["精选"],
                    }
                ],
            )
        self.articles = {
            article["title"]: article for article in self.store.articles(limit=None)
        }
        self.read_article_id = self.articles["已读架构笔记"]["id"]
        self.assertTrue(self.store.mark_article_read(self.read_article_id))

    def test_all_includes_read_articles_while_default_remains_unread(self) -> None:
        unread = generate_digest(self.store, target_date=self.target_date)
        digest = generate_digest(
            self.store, target_date=self.target_date, include_read=True
        )

        self.assertEqual(unread["count"], 3)
        self.assertFalse(unread.get("include_read", False))
        self.assertNotIn(
            self.read_article_id, {article["id"] for article in unread["articles"]}
        )
        self.assertTrue(all(not article.get("read_at") for article in unread["articles"]))
        self.assertEqual(digest["count"], 4)
        self.assertIs(digest["include_read"], True)
        self.assertEqual(
            {article["title"] for article in digest["articles"]},
            {"本地工程实践", "已读架构笔记", "无发布日期文章", "设计流程改进"},
        )
        read_article = next(
            article for article in digest["articles"]
            if article["id"] == self.read_article_id
        )
        self.assertEqual(
            read_article["read_at"], self.store.get_article(self.read_article_id)["read_at"]
        )

    def test_uses_publication_date_before_falling_back_to_fetch_date(self) -> None:
        digest = generate_digest(
            self.store, target_date=date(2026, 12, 12), include_read=True
        )
        self.assertEqual(digest["date"], self.target_date)
        self.assertTrue(
            all(article["digest_date"] == self.target_date for article in digest["articles"])
        )
        self.assertIn(
            self.articles["无发布日期文章"]["id"],
            {article["id"] for article in digest["articles"]},
        )

        previous = generate_digest(
            self.store, target_date="2026-12-11", include_read=True
        )
        self.assertEqual(previous["count"], 1)
        self.assertEqual(previous["articles"][0]["title"], "昨日工程回顾")
        self.assertEqual(previous["articles"][0]["digest_date"], "2026-12-11")

    def test_groups_all_articles_by_source_and_exports_reading_markdown(self) -> None:
        digest = generate_digest(
            self.store,
            target_date=self.target_date,
            include_read=True,
            group_by="source",
        )

        self.assertEqual(digest["group_by"], "source")
        self.assertEqual(
            {group["topic"]: len(group["articles"]) for group in digest["groups"]},
            {"工程观察": 3, "产品周刊": 1},
        )
        for group in digest["groups"]:
            self.assertTrue(
                all(article["feed_title"] == group["topic"] for article in group["articles"])
            )

        markdown = export_digest_markdown(digest)

        self.assertTrue(markdown.startswith("# 每日阅读简报 · 2026-12-12\n"))
        self.assertIn("> 共 4 篇 · 本地摘录", markdown)
        self.assertIn("## 工程观察\n", markdown)
        self.assertIn("## 产品周刊\n", markdown)
        for article in digest["articles"]:
            with self.subTest(article=article["title"]):
                self.assertIn(f"### {article['title']}\n", markdown)
                self.assertIn(article.get("summary") or article["content"], markdown)
                self.assertIn(f"- 来源：{article['feed_title']}", markdown)
                self.assertIn(f"- 原文：<{article['link']}>", markdown)
        self.assertNotIn("昨日工程回顾", markdown)

    def test_combines_date_source_and_tag_filters_in_all_mode(self) -> None:
        digest = generate_digest(
            self.store,
            target_date=self.target_date,
            feed_id=self.engineering["id"],
            tag="精选",
            include_read=True,
            group_by="source",
        )

        self.assertEqual(digest["count"], 1)
        self.assertEqual(digest["feed_id"], self.engineering["id"])
        self.assertEqual(digest["tag"], "精选")
        self.assertEqual(digest["articles"][0]["id"], self.read_article_id)
        self.assertTrue(digest["articles"][0]["read_at"])
        self.assertEqual([group["topic"] for group in digest["groups"]], ["工程观察"])

    def test_empty_all_digest_names_the_selected_date_without_unread_wording(self) -> None:
        digest = generate_digest(
            self.store, target_date="2026-12-13", include_read=True
        )

        self.assertEqual(digest["count"], 0)
        self.assertEqual(digest["articles"], [])
        self.assertEqual(digest["groups"], [])
        markdown = export_digest_markdown(digest)
        self.assertIn("# 每日阅读简报 · 2026-12-13", markdown)
        self.assertIn("2026-12-13 没有符合条件的文章。", markdown)
        self.assertNotIn("未读", markdown)

        unread_markdown = export_digest_markdown(
            generate_digest(self.store, target_date="2026-12-13")
        )
        self.assertIn("# 每日阅读摘要 · 2026-12-13", unread_markdown)
        self.assertIn("2026-12-13 没有符合条件的未读文章。", unread_markdown)

    def test_generating_and_exporting_preserve_article_and_queue_read_state(self) -> None:
        self.store.add_to_queue(self.read_article_id, topic="每日阅读")
        self.store.add_to_queue(self.articles["本地工程实践"]["id"], topic="每日阅读")
        saved_data = self.store.path.read_bytes()
        queued_articles = self.store.list_queue()

        for include_read in (False, True):
            digest = generate_digest(
                self.store,
                target_date=self.target_date,
                include_read=include_read,
                group_by="source",
            )
            export_digest_markdown(digest)

        self.assertEqual(self.store.path.read_bytes(), saved_data)
        self.assertEqual(Store(self.store.path).list_queue(), queued_articles)

    def test_rejects_invalid_dates_in_both_reading_modes(self) -> None:
        for target_date in ("", "2026-02-30", "20261212", "2026-12-12T00:00:00Z"):
            for include_read in (False, True):
                with self.subTest(target_date=target_date, include_read=include_read):
                    with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                        generate_digest(
                            self.store,
                            target_date=target_date,
                            include_read=include_read,
                        )


if __name__ == "__main__":
    unittest.main()
