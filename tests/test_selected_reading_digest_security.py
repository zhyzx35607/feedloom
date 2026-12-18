from __future__ import annotations

import unittest

from feedloom.selected_reading_digest import render_markdown


class SelectedReadingDigestSecurityTest(unittest.TestCase):
    def test_credentialed_links_are_not_exported(self) -> None:
        markdown = render_markdown(
            "选读",
            [
                {
                    "title": "文章",
                    "feed_title": "来源",
                    "published": "2026-12-18",
                    "link": "https://reader:private-password@example.com/item?token=private-token",
                }
            ],
        )

        for secret in ("reader", "private-password", "private-token", "@example.com"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, markdown)

    def test_restored_private_summary_assertion_and_omits_private_article_fields(self) -> None:
        markdown = render_markdown(
            "选读",
            [
                {
                    "title": "# 标题\n## 注入标题",
                    "feed_title": "private-source-marker",
                    "published": "private-date-marker\n## 注入日期",
                    "link": "javascript:alert(1)",
                    "summary": "private-summary-marker",
                    "content": "private-content-marker",
                    "fulltext_text": "private-fulltext-marker",
                    "fulltext_html": "<script>private-html-marker</script>",
                    "article_summary": {"text": "private-generated-summary-marker"},
                    "note": "private-note-marker",
                    "is_favorite": True,
                    "read_at": "private-read-state-marker",
                }
            ],
        )

        self.assertIn("## \\# 标题 \\#\\# 注入标题", markdown)
        for private_value in (
            "private-summary-marker",
            "private-source-marker",
            "private-date-marker",
            "private-content-marker",
            "private-fulltext-marker",
            "private-html-marker",
            "private-generated-summary-marker",
            "private-note-marker",
            "private-read-state-marker",
        ):
            with self.subTest(private_value=private_value):
                self.assertNotIn(private_value, markdown)
        self.assertNotIn("<script>", markdown)
        self.assertNotIn("javascript:", markdown)
        self.assertNotIn("注入日期", markdown)


if __name__ == "__main__":
    unittest.main()
