from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from feedloom.reading_summary import generate_reading_summary
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class ReadingSummaryTest(unittest.TestCase):
    def test_formats_title_article_fields_and_original_link(self) -> None:
        markdown = generate_reading_summary(
            [
                {
                    "title": "阅读队列设计",
                    "feed_title": "工程观察",
                    "published": "2026-12-12",
                    "fetched_at": "2026-12-13T00:00:00Z",
                    "link": "https://example.com/reading-queue",
                }
            ]
        )

        self.assertTrue(markdown.startswith("# 阅读摘要\n"))
        self.assertIn("## 阅读队列设计", markdown)
        self.assertIn("- 来源：工程观察", markdown)
        self.assertIn("- 日期：2026\\-12\\-12", markdown)
        self.assertIn("https://example.com/reading-queue", markdown)

    def test_uses_source_alias_without_substituting_fetch_time_for_date(self) -> None:
        markdown = generate_reading_summary(
            [
                {
                    "title": "备份策略",
                    "source": "运维笔记",
                    "published": " ",
                    "fetched_at": "2026-12-10T09:30:00Z",
                    "link": "https://example.com/backups",
                }
            ],
            title="本周待读",
        )

        self.assertTrue(markdown.startswith("# 本周待读\n"))
        self.assertIn("- 来源：运维笔记", markdown)
        self.assertIn("- 日期：（无）", markdown)
        self.assertNotIn("2026-12-10T09:30:00Z", markdown)

    def test_escapes_markdown_in_published_date(self) -> None:
        markdown = generate_reading_summary(
            [{"title": "文章", "published": "2026-12-12 *特别版*"}]
        )

        self.assertIn("- 日期：2026\\-12\\-12 \\*特别版\\*", markdown)

    def test_marks_missing_fields_and_escapes_markdown_text(self) -> None:
        markdown = generate_reading_summary([{"title": "A *title*"}])

        self.assertIn("## A \\*title\\*", markdown)
        self.assertIn("- 来源：未知来源", markdown)
        self.assertIn("- 日期：（无）", markdown)
        self.assertIn("- 原文链接：（无）", markdown)

    def test_rejects_empty_list_with_chinese_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "文章列表不能为空"):
            generate_reading_summary([])

    def test_accepts_http_and_https_links(self) -> None:
        for link in ("http://example.com/article", "https://example.com/article"):
            with self.subTest(link=link):
                markdown = generate_reading_summary([{"link": link}])

                self.assertIn(f"[打开原文](<{link}>)", markdown)

    def test_omits_unsafe_original_links(self) -> None:
        invalid_links = (
            "https://user:password@example.com/article",
            "https://example.com:abc/article",
            "https://example.com:99999/article",
            "ftp://example.com/article",
            "https:///article",
        )
        for link in invalid_links:
            with self.subTest(link=link):
                markdown = generate_reading_summary([{"link": link}])

                self.assertIn("- 原文链接：（无）", markdown)
                self.assertNotIn("[打开原文]", markdown)


class ReadingSummaryCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory(prefix="feedloom-reading-summary-")
        self.addCleanup(self.temp_directory.cleanup)
        self.directory = Path(self.temp_directory.name)
        self.database = self.directory / "feedloom.json"
        store = Store(self.database)
        feed = store.add_feed("https://example.com/feed.xml", title="示例来源")
        store.save_feed(
            feed["id"],
            feed["title"],
            "https://example.com/",
            [
                {
                    "title": "示例文章",
                    "link": "https://example.com/article",
                    "published": "2026-12-12",
                }
            ],
        )
        self.article_id = store.articles()[0]["id"]

    def _run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "feedloom", "--db", str(self.database), *arguments],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_reports_empty_selection_in_chinese(self) -> None:
        result = self._run_cli("reading-summary", "--output", str(self.directory / "summary.md"))

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("请先选择至少一篇文章", result.stderr)

    def test_reports_unwritable_output_path_in_chinese(self) -> None:
        blocker = self.directory / "not-a-directory"
        blocker.write_text("阻止创建目录", encoding="utf-8")
        output_path = blocker / "summary.md"
        result = self._run_cli(
            "reading-summary", self.article_id, "--output", str(output_path)
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("无法写入阅读摘要", result.stderr)


if __name__ == "__main__":
    unittest.main()
