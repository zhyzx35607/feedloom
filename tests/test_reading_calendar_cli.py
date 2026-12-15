from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class ReadingCalendarCliTest(unittest.TestCase):
    def _run_cli(self, database: Path, *arguments: str) -> tuple[int, str, str]:
        output = StringIO()
        error = StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            result = main(["--db", str(database), *arguments])
        return result, output.getvalue(), error.getvalue()

    def _seed_articles(self, database: Path) -> dict[str, str]:
        store = Store(database)
        feed = store.add_feed("https://example.com/calendar.xml", "阅读计划测试")
        store.save_feed(
            feed["id"],
            feed["title"],
            "https://example.com/",
            [
                {
                    "title": "今天阅读",
                    "link": "https://example.com/today",
                    "published": "2026-12-14T08:30:00+00:00",
                },
                {
                    "title": "其他日期阅读",
                    "link": "https://example.com/another-day",
                    "published": "2026-12-13T09:45:00+00:00",
                },
            ],
        )
        return {
            article["title"]: article["id"]
            for article in store.articles(limit=None)
        }

    def test_today_defaults_date_filter_and_removal(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-cli-") as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_articles(database)
            today = date.today().isoformat()

            result, output, error = self._run_cli(
                database, "calendar", "add", article_ids["今天阅读"]
            )
            self.assertEqual(result, 0, error)
            self.assertIn(f"加入 {today} 的阅读计划", output)

            other_date = "2099-12-31"
            result, output, error = self._run_cli(
                database,
                "calendar",
                "add",
                article_ids["其他日期阅读"],
                "--date",
                other_date,
            )
            self.assertEqual(result, 0, error)
            self.assertIn(other_date, output)

            result, output, error = self._run_cli(database, "calendar", "list")
            self.assertEqual(result, 0, error)
            self.assertIn("今天阅读", output)
            self.assertNotIn("其他日期阅读", output)
            self.assertIn("发布时间：2026-12-14T08:30:00+00:00", output)
            self.assertIn("https://example.com/today", output)

            result, output, error = self._run_cli(
                database, "calendar", "list", "--date", other_date
            )
            self.assertEqual(result, 0, error)
            self.assertIn("其他日期阅读", output)
            self.assertNotIn("今天阅读", output)

            result, output, error = self._run_cli(
                database, "calendar", "remove", article_ids["今天阅读"]
            )
            self.assertEqual(result, 0, error)
            self.assertIn("已从阅读计划移除", output)
            self.assertEqual(
                [entry["id"] for entry in Store(database).list_reading_calendar(today)],
                [],
            )

    def test_invalid_dates_and_missing_schedules_report_errors(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-cli-") as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_articles(database)

            result, _, error = self._run_cli(
                database,
                "calendar",
                "add",
                article_ids["今天阅读"],
                "--date",
                "2026-02-30",
            )
            self.assertEqual(result, 1)
            self.assertIn("有效日期", error)

            result, _, error = self._run_cli(
                database, "calendar", "remove", article_ids["今天阅读"]
            )
            self.assertEqual(result, 1)
            self.assertIn("阅读计划中没有文章", error)


if __name__ == "__main__":
    unittest.main()
