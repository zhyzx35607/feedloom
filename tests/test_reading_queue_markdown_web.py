from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class _QueueExportFormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attributes: dict[str, str | None] = {}
        self.inputs: dict[str, dict[str, str | None]] = {}
        self.text: list[str] = []
        self.in_export_form = False

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        values = dict(attributes)
        if tag == "form":
            self.in_export_form = values.get("action") == "/queue.md"
            if self.in_export_form:
                self.attributes = values
        elif self.in_export_form and tag == "input" and values.get("name"):
            self.inputs[values["name"]] = values

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.in_export_form = False

    def handle_data(self, data: str) -> None:
        if self.in_export_form:
            self.text.append(data)


class ReadingQueueMarkdownWebTest(unittest.TestCase):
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

    def _start_server(self, database: Path) -> tuple[str, subprocess.Popen]:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = _start_web(database, port)
        _wait_for_web(process, base_url)
        return base_url, process

    def test_page_exposes_export_date_controls_and_query_keys(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-web-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            base_url, process = self._start_server(database)
            try:
                page = _request(base_url).decode("utf-8")

                self.assertIn("queueDateFrom", page)
                self.assertIn("queueDateTo", page)
                self.assertIn("input.type='date'", page)
                self.assertIn("开始日期", page)
                self.assertIn("结束日期", page)
                self.assertIn("params.set('date_from',queueDateFrom.value)", page)
                self.assertIn("params.set('date_to',queueDateTo.value)", page)
                self.assertIn("function queueParams()", page)
                self.assertIn("if(document.querySelector('#unreadOnly').checked)", page)
                queue_parameters = page.split("function queueParams()", 1)[1].split(
                    "function updateExportLink()", 1
                )[0]
                self.assertNotIn("date_from", queue_parameters)
                self.assertNotIn("date_to", queue_parameters)
            finally:
                _stop_web(process)

    def test_standalone_queue_pages_expose_filtered_export_forms(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-web-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            base_url, process = self._start_server(database)
            try:
                query = urlencode(
                    {
                        "topic": "系统设计",
                        "unread": "1",
                        "date_from": "2026-05-02",
                        "date_to": "2026-05-04",
                    }
                )
                for route in ("/queue", "/reading-queue"):
                    with self.subTest(route=route):
                        page = _request(f"{base_url}{route}?{query}").decode("utf-8")
                        form = _QueueExportFormParser()
                        form.feed(page)

                        self.assertEqual(form.attributes.get("method"), "get")
                        self.assertEqual(form.inputs["date_from"].get("type"), "date")
                        self.assertEqual(form.inputs["date_to"].get("type"), "date")
                        self.assertEqual(form.inputs["topic"].get("type"), "hidden")
                        self.assertEqual(form.inputs["topic"].get("value"), "系统设计")
                        self.assertEqual(form.inputs["unread"].get("type"), "hidden")
                        self.assertEqual(form.inputs["unread"].get("value"), "1")
                        self.assertIn("导出 Markdown", "".join(form.text))
                        self.assertIn("范围外较早文章", page)
                        self.assertIn("范围外较晚文章", page)
                        self.assertNotIn("范围内已读文章", page)
                        self.assertNotIn("主题外文章", page)
            finally:
                _stop_web(process)

    def test_export_applies_inclusive_dates_with_topic_and_unread_filters(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-web-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            base_url, process = self._start_server(database)
            try:
                query = urlencode(
                    {
                        "topic": "系统设计",
                        "unread": "1",
                        "date_from": "2026-05-02",
                        "date_to": "2026-05-04",
                    }
                )
                with urlopen(f"{base_url}/queue.md?{query}", timeout=5) as response:
                    self.assertEqual(response.headers.get_content_type(), "text/markdown")
                    self.assertEqual(response.headers.get_content_charset(), "utf-8")
                    self.assertEqual(
                        response.headers.get("Content-Disposition"),
                        'attachment; filename="feedloom-reading-queue.md"',
                    )
                    markdown = response.read().decode("utf-8")

                self.assertIn("起始边界文章", markdown)
                self.assertIn("结束边界文章", markdown)
                self.assertNotIn("范围外较早文章", markdown)
                self.assertNotIn("范围外较晚文章", markdown)
                self.assertNotIn("范围内已读文章", markdown)
                self.assertNotIn("主题外文章", markdown)
            finally:
                _stop_web(process)

    def test_invalid_date_filters_return_http_400(self) -> None:
        with TemporaryDirectory(prefix="feedloom-queue-markdown-web-") as directory:
            database = Path(directory) / "feedloom.json"
            self._seed_queue(database)
            base_url, process = self._start_server(database)
            try:
                for filters in (
                    {"date_from": "2026-02-30"},
                    {"date_from": "2026-05-04", "date_to": "2026-05-02"},
                ):
                    with self.subTest(filters=filters):
                        with self.assertRaises(HTTPError) as raised:
                            urlopen(
                                f"{base_url}/queue.md?{urlencode(filters)}", timeout=5
                            )
                        self.assertEqual(raised.exception.code, 400)
                        self.assertIn("日期", raised.exception.read().decode("utf-8"))
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
