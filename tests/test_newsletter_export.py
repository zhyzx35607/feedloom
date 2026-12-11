from __future__ import annotations

import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from feedloom.cli import main
from feedloom.newsletter_export import generate_newsletter
from feedloom.store import Store


class NewsletterExportTest(unittest.TestCase):
    def test_generates_html_and_plain_text_from_articles(self) -> None:
        result = generate_newsletter(
            [
                {
                    "title": "Today <AI>",
                    "feed_title": "Local & safe",
                    "summary": "A short <summary> & detail.",
                    "link": "https://example.com/article?a=1&b=2",
                    "published": "2026-12-08",
                }
            ],
            "Weekly <brief>",
        )

        self.assertIn("<title>Weekly &lt;brief&gt;</title>", result["html"])
        self.assertIn(
            '<a href="https://example.com/article?a=1&amp;b=2" style="color:#155eef;text-decoration:underline">Today &lt;AI&gt;</a>',
            result["html"],
        )
        self.assertIn("来源：Local &amp; safe", result["html"])
        self.assertIn(
            '<p class="summary" style="white-space:pre-wrap;overflow-wrap:anywhere;margin:.5rem 0 0">'
            "A short &lt;summary&gt; &amp; detail.</p>",
            result["html"],
        )
        self.assertIn('<main style="max-width:680px;', result["html"])
        self.assertIn("1. Today <AI>", result["text"])
        self.assertIn("来源：Local & safe", result["text"])
        self.assertIn("摘要：A short <summary> & detail.", result["text"])
        self.assertIn("链接：https://example.com/article?a=1&b=2", result["text"])

    def test_caps_long_content_fallback_at_320_characters(self) -> None:
        result = generate_newsletter([{"title": "长正文", "content": "内容" * 200}])

        summary = result["text"].split("摘要：", 1)[1].splitlines()[0]
        self.assertEqual(len(summary), 320)
        self.assertTrue(summary.endswith("…"))
        self.assertNotIn("内容" * 161, summary)

    def test_empty_export_has_an_empty_state(self) -> None:
        result = generate_newsletter([])

        self.assertIn("当前没有选中的文章。", result["html"])
        self.assertIn("当前没有选中的文章。", result["text"])

    def test_cli_filters_and_exports_selected_articles_as_html_and_text(self) -> None:
        with TemporaryDirectory() as directory:
            db = Path(directory) / "local.json"
            output = Path(directory) / "weekly"
            store = Store(db)
            feed = store.add_feed("https://example.com/feed.xml", title="本地订阅")
            store.save_feed(
                feed["id"],
                "本地订阅",
                "https://example.com/",
                [
                    {
                        "title": "较新的已读文章",
                        "summary": "不应导出",
                        "link": "https://example.com/read",
                        "published": "2026-12-09",
                    },
                    {
                        "title": "第二篇未读",
                        "summary": "本地摘要二",
                        "link": "https://example.com/second",
                        "published": "2026-12-08T17:00:00+00:00",
                    },
                    {
                        "title": "第一篇未读",
                        "summary": "本地摘要一",
                        "link": "https://example.com/first",
                        "published": "2026-12-08T08:00:00+00:00",
                    },
                ],
            )
            other_feed = store.add_feed("https://other.example.com/feed.xml", title="其他订阅")
            store.save_feed(
                other_feed["id"],
                "其他订阅",
                "https://other.example.com/",
                [
                    {
                        "title": "其他来源文章",
                        "summary": "不应导出",
                        "link": "https://other.example.com/article",
                        "published": "2026-12-08",
                    }
                ],
            )
            read_article = next(
                article for article in store.articles(limit=None)
                if article["title"] == "较新的已读文章"
            )
            store.mark_article_read(read_article["id"])

            with redirect_stdout(StringIO()):
                result = main([
                    "--db", str(db), "newsletter", "--from-date", "2026-12-07",
                    "--to-date", "2026-12-09", "--feed", feed["id"], "--status", "unread",
                    "--sort", "oldest",
                    "--output", str(output),
                ])

            self.assertEqual(result, 0)
            html = output.with_suffix(".html").read_text(encoding="utf-8")
            text = output.with_suffix(".txt").read_text(encoding="utf-8")
            self.assertLess(text.index("第一篇未读"), text.index("第二篇未读"))
            self.assertIn("本地摘要一", html)
            self.assertIn("https://example.com/second", text)
            self.assertNotIn("较新的已读文章", text)
            self.assertNotIn("其他来源文章", text)

            newest_output = Path(directory) / "newest"
            with redirect_stdout(StringIO()):
                result = main([
                    "--db", str(db), "newsletter", "--from-date", "2026-12-08",
                    "--to-date", "2026-12-08", "--feed", feed["id"], "--status", "unread",
                    "--sort", "newest", "--output", str(newest_output),
                ])

            self.assertEqual(result, 0)
            newest_text = newest_output.with_suffix(".txt").read_text(encoding="utf-8")
            self.assertLess(newest_text.index("第二篇未读"), newest_text.index("第一篇未读"))


if __name__ == "__main__":
    unittest.main()
