from __future__ import annotations

import unittest

from feedloom.selected_reading_digest import render_markdown


class SelectedReadingDigestTest(unittest.TestCase):
    def test_renders_articles_in_input_order_with_chinese_fields_and_safe_links(self) -> None:
        markdown = render_markdown(
            "本周选读",
            [
                {
                    "title": "第一篇：人工智能",
                    "feed_title": "科技 & 产品",
                    "link": "https://example.com/第一 篇?a=1&b=2",
                    "summary": "这是已有的纯文本摘要。",
                },
                {
                    "title": "第二篇",
                    "source": "备用来源",
                    "link": "https://example.com/second",
                },
            ],
        )

        self.assertTrue(markdown.startswith("# 本周选读\n"))
        self.assertLess(markdown.index("第一篇：人工智能"), markdown.index("第二篇"))
        self.assertIn("- 来源：科技 & 产品", markdown)
        self.assertIn("- 来源：备用来源", markdown)
        self.assertIn(
            "- 原文链接：[打开原文](<https://example.com/%E7%AC%AC%E4%B8%80%20%E7%AF%87?a=1&b=2>)",
            markdown,
        )
        self.assertIn("这是已有的纯文本摘要。", markdown)
        self.assertNotIn("摘要：\n", markdown)
        self.assertIn("- 原文链接：[打开原文](<https://example.com/second>)", markdown)

    def test_escapes_markdown_text_and_omits_unsafe_link(self) -> None:
        markdown = render_markdown(
            "# 标题",
            [
                {
                    "title": "标题\n## 注入标题",
                    "feed_title": "来源 *名称*",
                    "link": "javascript:alert(1)",
                    "summary": "摘要\n# 不应成为标题",
                }
            ],
        )

        self.assertIn("# \\# 标题", markdown)
        self.assertIn("## 标题 \\#\\# 注入标题", markdown)
        self.assertIn("来源 \\*名称\\*", markdown)
        self.assertIn("- 原文链接：（无）", markdown)
        self.assertNotIn("javascript:", markdown)
        self.assertIn("摘要 \\# 不应成为标题", markdown)

    def test_uses_default_title_and_missing_article_values(self) -> None:
        markdown = render_markdown("  ", [{}])

        self.assertIn("# 选中文章阅读摘要", markdown)
        self.assertIn("## （无标题）", markdown)
        self.assertIn("- 来源：未知来源", markdown)
        self.assertIn("- 原文链接：（无）", markdown)
        self.assertNotIn("暂无摘要", markdown)


if __name__ == "__main__":
    unittest.main()
