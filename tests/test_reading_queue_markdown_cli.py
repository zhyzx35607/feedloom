from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class ReadingQueueMarkdownCliTest(unittest.TestCase):
    def _seed_queue(self, database: Path) -> None:
        store = Store(database)
        feed = store.add_feed("https://example.com/feed.xml", "阅读清单测试")
        store.save_feed(
            feed["id"],
            feed["title"],
            "https://example.com/",
            [
                {
                    "title": "范围外较早文章",
                    "link": "https://example.com/before",
                    "published": "2026-05-01T09:00:00+00:00",
                },
                {
                    "title": "起始边界文章",
                    "link": "https://example.com/start",
                    "published": "2026-05-02T09:00:00+00:00",
                },
                {
                    "title": "范围内已读文章",
                    "link": "https://example.com/read",
                    "published": "2026-05-03T09:00:00+00:00",
                },
                {
                    "title": "主题外文章",
                    "link": "https://example.com/other-topic",
                    "published": "2026-05-03T10:00:00+00:00",
                },
                {
                    "title": "结束边界文章",
                    "link": "https://example.com/end",
                    "published": "2026-05-04T09:00:00+00:00",
                },
                {
                    "title": "范围外较晚文章",
                    "link": "https://example.com/after",
                    "published": "2026-05-05T09:00:00+00:00",
                },
            ],
        )
        articles = {article["title"]: article for article in store.articles(limit=None)}
        for title in (
            "范围外较早文章",
            "起始边界文章",
            "范围内已读文章",
            "结束边界文章",
            "范围外较晚文章",
        ):
            store.add_to_queue(articles[title]["id"], topic="系统设计")
        store.add_to_queue(articles["主题外文章"]["id"], topic="其他主题")
        store.mark_read(articles["范围内已读文章"]["id"])

    def _run_cli(self, database: Path, *arguments: str) -> tuple[int, str, str]:
        output = StringIO()
        error = StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            result = main(["--db", str(database), *arguments])
        return result, output.getvalue(), error.getvalue()

    def test_export_applies_inclusive_dates_and_existing_filters(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)

            result, output, error = self._run_cli(
                database,
                "queue",
                "export",
                "--topic",
                "系统设计",
                "--unread-only",
                "--date-from",
                "2026-05-02",
                "--date-to",
                "2026-05-04",
            )

            self.assertEqual(result, 0, error)
            self.assertIn("起始边界文章", output)
            self.assertIn("结束边界文章", output)
            self.assertNotIn("范围外较早文章", output)
            self.assertNotIn("范围外较晚文章", output)
            self.assertNotIn("范围内已读文章", output)
            self.assertNotIn("主题外文章", output)

    def test_export_writes_markdown_to_requested_file(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            destination = Path(directory) / "nested" / "queue.md"

            result, output, error = self._run_cli(
                database, "queue", "export", "--output", str(destination)
            )

            self.assertEqual(result, 0, error)
            self.assertIn("阅读清单已导出", output)
            self.assertIn("# 阅读清单", destination.read_text(encoding="utf-8"))

    def test_invalid_date_and_range_report_errors_without_tracebacks(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)

            for arguments in (
                ("--date-from", "2026-02-30"),
                ("--date-from", "2026-05-04", "--date-to", "2026-05-02"),
            ):
                with self.subTest(arguments=arguments):
                    result, output, error = self._run_cli(
                        database, "queue", "export", *arguments
                    )

                    self.assertEqual(result, 1)
                    self.assertIn("无法导出阅读清单", error)
                    self.assertNotIn("Traceback", output + error)

    def test_output_write_error_is_reported_without_traceback(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            destination = Path(directory) / "is-a-directory"
            destination.mkdir()

            result, output, error = self._run_cli(
                database, "queue", "export", "--output", str(destination)
            )

            self.assertEqual(result, 1)
            self.assertIn("无法导出阅读清单", error)
            self.assertNotIn("Traceback", output + error)

    def test_help_describes_inclusive_date_options_in_chinese(self) -> None:
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["queue", "export", "--help"])

        self.assertEqual(raised.exception.code, 0)
        help_text = output.getvalue()
        self.assertIn("--date-from", help_text)
        self.assertIn("--date-to", help_text)
        self.assertIn("发布日期", help_text)
        self.assertIn("含当天", help_text)


if __name__ == "__main__":
    unittest.main()
