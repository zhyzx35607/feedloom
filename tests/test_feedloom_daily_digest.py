from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from feedloom.daily_digest import export_digest_markdown, generate_digest
from feedloom.store import Store


class FeedloomDailyDigestTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory(prefix="feedloom-digest-order-")
        self.addCleanup(temporary.cleanup)
        self.enterContext(patch.dict(os.environ, {"FEEDLOOM_SUMMARY_MODEL": ""}))
        self.store = Store(Path(temporary.name) / "feedloom.json")
        alpha = self.store.add_feed("https://alpha.example/feed.xml", "Alpha")
        beta = self.store.add_feed("https://beta.example/feed.xml", "Beta")
        self.store.save_feed(
            alpha["id"],
            alpha["title"],
            "https://alpha.example/",
            [
                {
                    "title": "Alpha older",
                    "link": "https://alpha.example/older",
                    "summary": "较早文章摘要。",
                    "published": "2026-12-12T09:00:00Z",
                },
                {
                    "title": "Alpha newest",
                    "link": "https://alpha.example/newest",
                    "summary": "最新文章摘要。",
                    "published": "2026-12-12T12:00:00Z",
                },
                {
                    "title": "Alpha yesterday",
                    "link": "https://alpha.example/yesterday",
                    "summary": "昨日文章摘要。",
                    "published": "2026-12-11T12:00:00Z",
                },
            ],
        )
        self.store.save_feed(
            beta["id"],
            beta["title"],
            "https://beta.example/",
            [
                {
                    "title": "Beta today",
                    "link": "https://beta.example/today",
                    "summary": "今日文章摘要。",
                    "published": "2026-12-12T10:00:00Z",
                },
                {
                    "title": "Beta earlier",
                    "link": "https://beta.example/earlier",
                    "summary": "较早日期文章摘要。",
                    "published": "2026-12-10T10:00:00Z",
                },
            ],
        )
        self.article_ids = {
            article["title"]: article["id"]
            for article in self.store.articles(limit=None)
        }
        self.assertTrue(self.store.mark_article_read(self.article_ids["Beta today"]))

    def test_dates_and_articles_are_newest_first_and_read_status_is_filtered(self) -> None:
        unread = generate_digest(
            self.store, target_date="2026-12-12", group_by="source"
        )
        all_articles = generate_digest(
            self.store,
            target_date="2026-12-12",
            include_read=True,
            group_by="source",
        )

        self.assertEqual(
            unread["available_dates"], ["2026-12-12", "2026-12-11", "2026-12-10"]
        )
        self.assertEqual(
            [article["title"] for article in unread["articles"]],
            ["Alpha newest", "Alpha older"],
        )
        self.assertEqual(
            [article["title"] for article in all_articles["articles"]],
            ["Alpha newest", "Beta today", "Alpha older"],
        )
        self.assertEqual(
            [group["topic"] for group in all_articles["groups"]], ["Alpha", "Beta"]
        )
        read_article = next(
            article
            for article in all_articles["articles"]
            if article["title"] == "Beta today"
        )
        self.assertTrue(read_article["read_at"])
        self.assertNotIn(
            self.article_ids["Beta today"], {article["id"] for article in unread["articles"]}
        )

    def test_source_markdown_keeps_group_and_article_order(self) -> None:
        digest = generate_digest(
            self.store,
            target_date="2026-12-12",
            include_read=True,
            group_by="source",
        )

        markdown = export_digest_markdown(digest)

        self.assertEqual(
            markdown,
            "# 每日阅读简报 · 2026-12-12\n"
            "\n"
            "> 共 3 篇 · 本地摘录\n"
            "\n"
            "## Alpha\n"
            "\n"
            "### Alpha newest\n"
            "\n"
            "最新文章摘要。\n"
            "- 来源：Alpha\n"
            "- 发布时间：2026-12-12T12:00:00Z\n"
            "- 状态：未读\n"
            "- 原文：<https://alpha.example/newest>\n"
            "\n"
            "### Alpha older\n"
            "\n"
            "较早文章摘要。\n"
            "- 来源：Alpha\n"
            "- 发布时间：2026-12-12T09:00:00Z\n"
            "- 状态：未读\n"
            "- 原文：<https://alpha.example/older>\n"
            "\n"
            "## Beta\n"
            "\n"
            "### Beta today\n"
            "\n"
            "今日文章摘要。\n"
            "- 来源：Beta\n"
            "- 发布时间：2026-12-12T10:00:00Z\n"
            "- 状态：已读\n"
            "- 原文：<https://beta.example/today>\n"
        )

    def test_explicit_read_status_filters_and_reports_article_metadata(self) -> None:
        read_digest = generate_digest(
            self.store, target_date="2026-12-12", read_status="read"
        )
        unread_digest = generate_digest(
            self.store, target_date="2026-12-12", read_status="unread"
        )

        self.assertEqual(read_digest["read_status"], "read")
        self.assertEqual([article["title"] for article in read_digest["articles"]], ["Beta today"])
        self.assertEqual(read_digest["articles"][0]["digest_read_status"], "已读")
        self.assertEqual(read_digest["articles"][0]["digest_time"], "2026-12-12T10:00:00Z")
        self.assertNotIn(
            "Beta today", {article["title"] for article in unread_digest["articles"]}
        )
        self.assertIn("状态：已读", export_digest_markdown(read_digest))

        with self.assertRaisesRegex(ValueError, "阅读状态"):
            generate_digest(self.store, read_status="finished")


if __name__ == "__main__":
    unittest.main()
