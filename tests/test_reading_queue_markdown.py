from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from feedloom.store import Store


class ReadingQueueMarkdownTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory(prefix="feedloom-queue-markdown-store-")
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "feedloom.json"
        self.store = Store(self.database)

    def _seed_articles(self, articles: list[dict], feed_url: str = "https://example.com/feed.xml") -> dict:
        feed = self.store.add_feed(feed_url, "中文来源")
        self.store.save_feed(feed["id"], feed["title"], "https://example.com/", articles)
        saved_articles = json.loads(self.database.read_text(encoding="utf-8"))["articles"]
        return {
            article.get("title"): article["id"]
            for article in saved_articles.values()
            if article.get("feed_id") == feed["id"]
        }

    def test_inclusive_dates_preserve_queue_order_and_compose_with_filters(self) -> None:
        article_ids = self._seed_articles(
            [
                {"title": "开始边界", "published": "2026-05-02T00:00:00+00:00"},
                {"title": "结束边界", "published": "2026-05-04T23:59:59Z"},
                {"title": "范围内已读", "published": "2026-05-03"},
                {"title": "其他主题", "published": "2026-05-03T08:00:00+00:00"},
                {"title": "较早文章", "published": "2026-05-01T23:59:59+00:00"},
                {"title": "较晚文章", "published": "2026-05-05T00:00:00+00:00"},
            ]
        )
        for title in ("结束边界", "较晚文章", "范围内已读", "开始边界", "较早文章"):
            self.store.add_to_queue(article_ids[title], topic="重点主题")
        self.store.add_to_queue(article_ids["其他主题"], topic="其他主题")
        self.store.mark_read(article_ids["范围内已读"])

        markdown = self.store.export_markdown(
            topic="重点主题", unread_only=True, date_from="2026-05-02", date_to="2026-05-04"
        )

        self.assertLess(markdown.index("### 结束边界"), markdown.index("### 开始边界"))
        for title in ("范围内已读", "其他主题", "较早文章", "较晚文章"):
            self.assertNotIn(title, markdown)
        self.assertEqual(markdown.count("- 状态：未读"), 2)

    def test_one_sided_and_single_day_ranges_are_inclusive(self) -> None:
        article_ids = self._seed_articles(
            [
                {"title": "较早文章", "published": "2026-05-01"},
                {"title": "当天文章", "published": "2026-05-02T12:00:00+00:00"},
                {"title": "较晚文章", "published": "2026-05-03"},
            ]
        )
        for article_id in article_ids.values():
            self.store.add_to_queue(article_id)

        for filters, included, excluded in (
            ({"date_from": "2026-05-02"}, ("当天文章", "较晚文章"), ("较早文章",)),
            ({"date_to": "2026-05-02"}, ("较早文章", "当天文章"), ("较晚文章",)),
            (
                {"date_from": "2026-05-02", "date_to": "2026-05-02"},
                ("当天文章",),
                ("较早文章", "较晚文章"),
            ),
        ):
            with self.subTest(filters=filters):
                markdown = self.store.export_markdown(**filters)
                for title in included:
                    self.assertIn(f"### {title}", markdown)
                for title in excluded:
                    self.assertNotIn(title, markdown)

    def test_invalid_bounds_and_reversed_ranges_fail_even_on_an_empty_queue(self) -> None:
        for field in ("date_from", "date_to"):
            for value in (
                "", "2026-5-02", "20260502", "2026-W18-6", "2026-02-30",
                "2026-05-02T00:00:00Z", " 2026-05-02", "2026-05-02 ", "0000-01-01", 20260502,
            ):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, "日期.*YYYY-MM-DD"):
                        self.store.export_markdown(**{field: value})
        with self.assertRaisesRegex(ValueError, "开始日期不能晚于结束日期"):
            self.store.export_markdown(date_from="2026-05-04", date_to="2026-05-02")

    def test_date_filters_exclude_missing_and_malformed_publication_values(self) -> None:
        article_ids = self._seed_articles(
            [
                {"title": "有效日期", "published": "2026-05-02T12:30:00+00:00"},
                {"title": "缺失日期"},
                {"title": "空值日期", "published": None},
                {"title": "不可解析日期", "published": "未知"},
                {"title": "无效时间", "published": "2026-05-02T99:00:00Z"},
                {"title": "带无效后缀", "published": "2026-05-02-not-a-date"},
                {"title": "不存在日期", "published": "2026-02-30"},
                {"title": "数值日期", "published": 20260502},
            ]
        )
        for article_id in article_ids.values():
            self.store.add_to_queue(article_id)

        unfiltered = self.store.export_markdown()
        self.assertEqual(unfiltered.count("### "), len(article_ids))
        for filters in ({"date_from": "2026-01-01"}, {"date_to": "2026-12-31"}):
            with self.subTest(filters=filters):
                markdown = self.store.export_markdown(**filters)
                self.assertIn("### 有效日期", markdown)
                self.assertEqual(markdown.count("### "), 1)

    def test_missing_fields_have_readable_fallbacks_and_saved_content_is_used(self) -> None:
        article_ids = self._seed_articles(
            [
                {"title": None, "feed_title": None, "published": None, "summary": None, "link": None},
                {"title": "正文回退", "summary": "  ", "content": "已保存的正文内容。"},
            ]
        )
        self.store.add_to_queue(article_ids[None])
        self.store.add_to_queue(article_ids["正文回退"])

        markdown = self.store.export_markdown()

        self.assertIn("## 未分类", markdown)
        self.assertIn("### （无标题）", markdown)
        self.assertIn("- 来源：未知", markdown)
        self.assertIn("- 发布日期：未知", markdown)
        self.assertIn("- 摘要：暂无已保存摘要。", markdown)
        self.assertIn("- 摘要：已保存的正文内容。", markdown)
        self.assertIn("- 原文链接：不可用（源数据未提供链接）。", markdown)
        self.assertNotIn("- 笔记：", markdown)

    def test_unusable_links_are_visible_as_escaped_text_without_network_access(self) -> None:
        links = (
            "javascript:alert(1)",
            "https://",
            "https://example.com:invalid/article",
            "https://bad host.example/article",
            "https://[invalid/article",
            "<script>alert('bad')</script>",
            "https://example.com/line\nbreak",
        )
        article_ids = self._seed_articles(
            [{"title": f"无效链接文章{index}", "link": link} for index, link in enumerate(links)]
        )
        for article_id in article_ids.values():
            self.store.add_to_queue(article_id)

        with patch("urllib.request.urlopen", side_effect=AssertionError("导出不应联网")):
            markdown = self.store.export_markdown()

        self.assertEqual(markdown.count("（链接格式无效，无法直接打开）。"), len(links))
        self.assertIn("javascript:alert\\(1\\)", markdown)
        self.assertIn("\\<script\\>alert", markdown)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("- 原文链接：<https://", markdown)

    def test_valid_unicode_links_and_markdown_fields_are_escaped(self) -> None:
        article_ids = self._seed_articles(
            [
                {
                    "title": "# 中文 <标题>",
                    "link": "https://example.com/测试 space?q=1&x=2",
                    "feed_title": "*中文来源*",
                    "summary": "[摘要] <script> " + "长" * 400,
                }
            ]
        )
        self.store.add_to_queue(
            article_ids["# 中文 <标题>"], topic="主题 [一]", note="阅读 *笔记*\n第二行"
        )

        markdown = self.store.export_markdown()

        self.assertIn("## 主题 \\[一\\]", markdown)
        self.assertIn("### \\# 中文 \\<标题\\>", markdown)
        self.assertIn("- 来源：\\*中文来源\\*", markdown)
        self.assertIn("- 笔记：阅读 \\*笔记\\* 第二行", markdown)
        self.assertIn("- 原文链接：<https://example.com/%E6%B5%8B%E8%AF%95%20space?q=1&x=2>", markdown)
        self.assertIn("原文链接未联网验证，如已失效，可按标题和来源查找。", markdown)
        self.assertIn("- 摘要：\\[摘要\\] \\<script\\>", markdown)
        self.assertIn("…", markdown)
        self.assertNotIn("长" * 380, markdown)

    def test_duplicate_and_merged_articles_include_chinese_notices(self) -> None:
        first_ids = self._seed_articles(
            [{"title": "中文重复文章", "link": "https://example.com/shared"}]
        )
        second_ids = self._seed_articles(
            [{"title": "中文重复文章", "link": "https://example.com/shared?utm_source=other"}],
            feed_url="https://other.example.com/feed.xml",
        )
        first_id = first_ids["中文重复文章"]
        second_id = second_ids["中文重复文章"]
        self.store.add_to_queue(first_id)
        self.store.add_to_queue(second_id)

        markdown = self.store.export_markdown()

        self.assertEqual(markdown.count("### 中文重复文章"), 2)
        self.assertEqual(markdown.count("- 重复提示：检测到重复文章（2 个订阅来源）。"), 2)

        self.store.merge_duplicate_articles([first_id, second_id])
        merged = self.store.export_markdown()

        self.assertEqual(merged.count("### 中文重复文章"), 1)
        self.assertIn("- 重复提示：已归并重复文章（2 个订阅来源）。", merged)

    def test_export_does_not_save_or_mutate_queue_order_notes_or_read_state(self) -> None:
        article_ids = self._seed_articles(
            [
                {"title": "文章一", "published": "2026-05-02"},
                {"title": "文章二", "published": "2026-05-03"},
                {"title": "文章三", "published": "2026-05-04"},
            ]
        )
        for title, topic in (("文章一", "主题一"), ("文章二", "主题二"), ("文章三", "主题一")):
            self.store.add_to_queue(article_ids[title], topic=topic, note=f"{title}笔记")
        self.store.mark_read(article_ids["文章二"])
        self.store.reorder_queue(article_ids["文章三"], 1)
        before_bytes = self.database.read_bytes()
        before_queue = self.store.list_queue()

        with patch.object(self.store, "_save", side_effect=AssertionError("导出不应保存")):
            markdown = self.store.export_markdown()
            self.store.export_markdown(topic="主题一", unread_only=True, date_from="2026-05-02")
            empty = self.store.export_markdown(date_to="2026-01-01")

        self.assertLess(markdown.index("### 文章三"), markdown.index("### 文章一"))
        self.assertLess(markdown.index("### 文章一"), markdown.index("### 文章二"))
        self.assertIn("- 状态：已读", markdown)
        self.assertIn("目前没有符合条件的文章。", empty)
        self.assertEqual(self.database.read_bytes(), before_bytes)
        self.assertEqual(self.store.list_queue(), before_queue)
        self.assertEqual(Store(self.database).list_queue(), before_queue)


if __name__ == "__main__":
    unittest.main()
