from __future__ import annotations

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from urllib.request import Request, urlopen

from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


def _json_request(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


class ReadingCalendarTest(unittest.TestCase):
    def _store_with_articles(self, database: Path) -> tuple[Store, dict[str, dict]]:
        store = Store(database)
        feed = store.add_feed(
            "https://example.com/feed.xml",
            "示例订阅",
            category="技术",
            site_url="https://example.com/",
        )
        store.save_feed(
            feed["id"],
            "示例订阅",
            "https://example.com/",
            [
                {
                    "title": "事件流设计",
                    "summary": "介绍事件传递。",
                    "link": "https://example.com/event-stream",
                },
                {
                    "title": "本地阅读清单",
                    "summary": "整理待读文章。",
                    "link": "https://example.com/reading-list",
                },
            ],
        )
        return store, {article["title"]: article for article in store.articles()}

    def test_schedule_filter_update_and_persistence(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            database = Path(directory) / "feedloom.json"
            store, articles = self._store_with_articles(database)
            event_article = articles["事件流设计"]
            list_article = articles["本地阅读清单"]

            first = store.schedule_article(event_article["id"], "2026-12-13")
            self.assertEqual(first["scheduled_date"], "2026-12-13")
            self.assertEqual(first["feed_title"], "示例订阅")
            self.assertEqual(first["feed_category"], "技术")
            self.assertEqual(first["feed_url"], "https://example.com/feed.xml")
            self.assertEqual(first["read_at"], "")

            store.schedule_article(event_article["id"], "2026-12-14")
            store.schedule_article(list_article["id"], "2026-12-14")
            self.assertEqual(
                [item["id"] for item in store.list_calendar("2026-12-14")],
                [event_article["id"], list_article["id"]],
            )
            self.assertEqual(store.list_reading_calendar("2026-12-13"), [])

            restored = Store(database)
            scheduled = restored.list_reading_calendar()
            self.assertEqual(
                {item["id"]: item["scheduled_date"] for item in scheduled},
                {
                    event_article["id"]: "2026-12-14",
                    list_article["id"]: "2026-12-14",
                },
            )
            self.assertEqual(
                set(restored._reading_calendar[event_article["id"]]),
                {"scheduled_date"},
            )

    def test_dates_and_missing_articles_are_validated(self) -> None:
        invalid_dates = (
            "2026-2-03",
            "2026-02-30",
            "2026/02/03",
            "2026-02-03T00:00:00",
            " 2026-02-03",
        )
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            store, articles = self._store_with_articles(Path(directory) / "feedloom.json")
            article_id = articles["事件流设计"]["id"]
            for scheduled_date in invalid_dates:
                with self.subTest(scheduled_date=scheduled_date):
                    with self.assertRaises(ValueError):
                        store.schedule_article(article_id, scheduled_date)
            with self.assertRaises(ValueError):
                store.schedule_article("missing-article", "2026-02-03")
            with self.assertRaises(ValueError):
                store.list_calendar("2026-2-03")
            self.assertEqual(store.list_reading_calendar(), [])

    def test_read_articles_cannot_be_added_but_scheduled_reads_remain(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            store, articles = self._store_with_articles(Path(directory) / "feedloom.json")
            scheduled_article = articles["事件流设计"]
            already_read_article = articles["本地阅读清单"]
            store.schedule_article(scheduled_article["id"], "2026-12-15")
            self.assertTrue(store.mark_article_read(scheduled_article["id"]))
            self.assertTrue(store.mark_article_read(already_read_article["id"]))

            with self.assertRaises(ValueError):
                store.schedule_article(already_read_article["id"], "2026-12-15")

            result = store.list_calendar("2026-12-15")
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["id"], scheduled_article["id"])
            self.assertTrue(result[0]["read_at"])

    def test_unschedule_reports_whether_a_record_was_removed(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            store, articles = self._store_with_articles(Path(directory) / "feedloom.json")
            article_id = articles["事件流设计"]["id"]
            self.assertFalse(store.remove_calendar_schedule(article_id))
            store.schedule_article(article_id, "2026-12-16")
            self.assertTrue(store.unschedule_article(article_id))
            self.assertFalse(store.unschedule_article(article_id))
            self.assertEqual(store.list_reading_calendar(), [])

    def test_duplicate_merge_keeps_one_schedule_and_rejects_absorbed_article(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            first_feed = store.add_feed("https://example.com/feed.xml", "来源甲")
            second_feed = store.add_feed("https://example.net/feed.xml", "来源乙")
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [{"title": "重复文章", "link": "https://example.com/shared", "summary": "甲"}],
            )
            store.save_feed(
                second_feed["id"],
                "来源乙",
                "https://example.net/",
                [{"title": "重复文章", "link": "https://example.com/shared", "summary": "乙"}],
            )
            articles = {item["feed_id"]: item for item in store.articles()}
            canonical = articles[first_feed["id"]]
            absorbed = articles[second_feed["id"]]
            store.schedule_article(canonical["id"], "2026-12-18")
            store.schedule_article(absorbed["id"], "2026-12-19")

            store.merge_duplicate_articles([canonical["id"], absorbed["id"]])

            calendar = store.list_reading_calendar()
            self.assertEqual(
                [(item["id"], item["scheduled_date"]) for item in calendar],
                [(canonical["id"], "2026-12-18")],
            )
            with self.assertRaises(ValueError):
                store.schedule_article(absorbed["id"], "2026-12-20")

    def test_duplicate_merge_transfers_schedule_when_canonical_has_none(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            store = Store(Path(directory) / "feedloom.json")
            first_feed = store.add_feed("https://example.com/feed.xml", "来源甲")
            second_feed = store.add_feed("https://example.net/feed.xml", "来源乙")
            store.save_feed(
                first_feed["id"],
                "来源甲",
                "https://example.com/",
                [{"title": "相同标题", "link": "https://example.com/first", "summary": "甲"}],
            )
            store.save_feed(
                second_feed["id"],
                "来源乙",
                "https://example.net/",
                [{"title": "相同标题", "link": "https://example.net/second", "summary": "乙"}],
            )
            articles = {item["feed_id"]: item for item in store.articles()}
            canonical = articles[first_feed["id"]]
            absorbed = articles[second_feed["id"]]
            store.schedule_article(absorbed["id"], "2026-12-21")

            store.merge_duplicate_articles([canonical["id"], absorbed["id"]])

            calendar = store.list_reading_calendar()
            self.assertEqual(len(calendar), 1)
            self.assertEqual(calendar[0]["id"], canonical["id"])
            self.assertEqual(calendar[0]["scheduled_date"], "2026-12-21")

    def test_http_calendar_page_schedule_reschedule_and_read_state(self) -> None:
        web_process: subprocess.Popen | None = None
        with TemporaryDirectory(prefix="feedloom-calendar-web-") as directory:
            database = Path(directory) / "feedloom.json"
            _store, articles = self._store_with_articles(database)
            article = articles["事件流设计"]
            first_date = "2026-12-22"
            second_date = "2026-12-23"
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"

            try:
                web_process = _start_web(database, port)
                _wait_for_web(web_process, base_url)

                _json_request(
                    base_url + "/api/reading-calendar",
                    "POST",
                    {"article_id": article["id"], "scheduled_date": first_date},
                )
                first_calendar = _json_request(
                    base_url + f"/api/reading-calendar?date={first_date}"
                )
                self.assertEqual(first_calendar["date"], first_date)
                self.assertEqual(
                    [item["id"] for item in first_calendar["articles"]],
                    [article["id"]],
                )
                with urlopen(
                    base_url + f"/calendar?date={first_date}", timeout=5
                ) as response:
                    calendar_page = response.read().decode("utf-8")
                self.assertIn("阅读日历", calendar_page)

                _json_request(
                    base_url + "/api/reading-calendar",
                    "POST",
                    {"article_id": article["id"], "scheduled_date": second_date},
                )
                self.assertEqual(
                    _json_request(
                        base_url + f"/api/reading-calendar?date={first_date}"
                    )["articles"],
                    [],
                )
                moved_calendar = _json_request(
                    base_url + f"/api/reading-calendar?date={second_date}"
                )
                self.assertEqual(
                    [
                        (item["id"], item["scheduled_date"])
                        for item in moved_calendar["articles"]
                    ],
                    [(article["id"], second_date)],
                )

                _json_request(
                    base_url + "/api/digest/read",
                    "POST",
                    {"article_id": article["id"]},
                )
                read_calendar = _json_request(
                    base_url + f"/api/reading-calendar?date={second_date}"
                )
                self.assertTrue(read_calendar["articles"][0]["read_at"])
            finally:
                if web_process is not None:
                    _stop_web(web_process)

    def test_invalid_persisted_dates_are_ignored(self) -> None:
        with TemporaryDirectory(prefix="feedloom-calendar-") as directory:
            database = Path(directory) / "feedloom.json"
            store, articles = self._store_with_articles(database)
            article_id = articles["事件流设计"]["id"]
            store._reading_calendar.update(
                {
                    article_id: {"scheduled_date": "2026-02-30"},
                    "orphaned": {"scheduled_date": "2026-12-12"},
                }
            )
            store._save()

            self.assertEqual(store.list_reading_calendar(), [])


if __name__ == "__main__":
    unittest.main()
