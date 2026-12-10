from __future__ import annotations

import unittest

from feedloom.newsletter_export import generate_newsletter


class NewsletterExportTest(unittest.TestCase):
    def test_generates_html_and_plain_text_from_articles(self) -> None:
        result = generate_newsletter(
            [
                {
                    "title": "Today <AI>",
                    "feed_title": "Local & safe",
                    "link": "https://example.com/article?a=1&b=2",
                    "published": "2026-12-08",
                }
            ],
            "Weekly <brief>",
        )

        self.assertIn("<title>Weekly &lt;brief&gt;</title>", result["html"])
        self.assertIn(
            '<a href="https://example.com/article?a=1&amp;b=2">Today &lt;AI&gt;</a>',
            result["html"],
        )
        self.assertIn("来源：Local &amp; safe", result["html"])
        self.assertIn("1. Today <AI>", result["text"])
        self.assertIn("来源：Local & safe", result["text"])
        self.assertIn("链接：https://example.com/article?a=1&b=2", result["text"])

    def test_empty_export_has_an_empty_state(self) -> None:
        result = generate_newsletter([])

        self.assertIn("当前没有选中的文章。", result["html"])
        self.assertIn("当前没有选中的文章。", result["text"])


if __name__ == "__main__":
    unittest.main()
