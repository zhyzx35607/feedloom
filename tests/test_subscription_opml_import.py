from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.opml_portability import import_selected, preview_opml_report
from feedloom.store import Store


class SubscriptionOpmlImportTests(unittest.TestCase):
    def test_preview_report_classifies_entries_without_persisting(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")
            existing_url = "https://example.com/existing.xml"
            new_url = "https://example.org/new.xml"
            store.add_feed(existing_url, title="Existing", category="Saved")
            document = f'''<opml version="2.0"><body>
              <outline text="Imported">
                <outline type="rss" text="Existing from file" xmlUrl="{existing_url}" />
                <outline type="rss" text="Duplicate from file" xmlUrl="{existing_url}" />
                <outline type="atom" text="New feed" xmlUrl="{new_url}" />
                <outline type="rss" text="Invalid URL" xmlUrl="file:///tmp/feed.xml" />
                <outline type="rss" />
                <outline text="Not a feed" />
              </outline>
            </body></opml>'''

            report = preview_opml_report(document, store.feeds())

            self.assertEqual((report["duplicates"], report["invalid"]), (1, 2))
            self.assertEqual(
                [(feed["url"], feed["exists"]) for feed in report["feeds"]],
                [(existing_url, True), (new_url, False)],
            )
            entries = report["entries"]
            self.assertEqual(
                [
                    (
                        entry["title"],
                        entry["valid"],
                        entry["duplicate"],
                        entry["exists"],
                        entry["error"],
                    )
                    for entry in entries
                ],
                [
                    ("Existing from file", True, False, True, ""),
                    ("Duplicate from file", True, True, True, ""),
                    ("New feed", True, False, False, ""),
                    (
                        "Invalid URL",
                        False,
                        False,
                        False,
                        "订阅地址无效，仅支持 HTTP 或 HTTPS 地址",
                    ),
                    ("（无标题）", False, False, False, "缺少订阅地址"),
                ],
            )
            self.assertEqual([entry["category"] for entry in entries], ["Imported"] * 5)
            self.assertEqual([feed["url"] for feed in store.feeds()], [existing_url])

    def test_preview_rejects_malformed_or_non_opml_documents(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")

            for document, error in (
                ("<opml><body>", "OPML 文件格式无效"),
                ("<rss><channel /></rss>", "文件不是有效的 OPML"),
                ("<opml><head /></opml>", "OPML 文件缺少订阅清单内容"),
            ):
                with self.subTest(document=document):
                    with self.assertRaisesRegex(ValueError, error):
                        preview_opml_report(document, store.feeds())
            self.assertEqual(store.feeds(), [])

    def test_import_reports_every_entry_and_preserves_original_urls(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "subscriptions.json"
            store = Store(path)
            existing_url = "https://example.com/existing.xml"
            new_url = "HTTPS://Example.org/feed.xml?topic=ai&lang=zh#最新"
            store.add_feed(existing_url, title="Original", category="Saved")
            document = f'''<opml version="2.0"><body>
              <outline text="科技"><outline text="研究">
                <outline type="rss" text="Existing from file" xmlUrl="{existing_url}" />
                <outline type="atom" title="研究 &amp; 阅读"
                  xmlUrl="HTTPS://Example.org/feed.xml?topic=ai&amp;lang=zh#最新" />
                <outline type="atom" text="Duplicate from file"
                  xmlUrl="HTTPS://Example.org/feed.xml?topic=ai&amp;lang=zh#最新" />
                <outline type="rss" text="Invalid URL" xmlUrl="file:///tmp/feed.xml" />
                <outline type="rss" text="Missing URL" />
              </outline></outline>
            </body></opml>'''

            preview = preview_opml_report(document, store.feeds())
            result = import_selected(store, preview["entries"])

            self.assertEqual(
                result,
                {
                    "added": 1,
                    "skipped": 2,
                    "invalid": 2,
                    "entries": [
                        {
                            "status": "existing",
                            "title": "Existing from file",
                            "url": existing_url,
                            "category": "科技 / 研究",
                            "message": "预览时已存在，已跳过",
                        },
                        {
                            "status": "added",
                            "title": "研究 & 阅读",
                            "url": new_url,
                            "category": "科技 / 研究",
                            "message": "已新增订阅",
                        },
                        {
                            "status": "duplicate",
                            "title": "Duplicate from file",
                            "url": new_url,
                            "category": "科技 / 研究",
                            "message": "文件内重复，已跳过",
                        },
                        {
                            "status": "invalid",
                            "title": "Invalid URL",
                            "url": "file:///tmp/feed.xml",
                            "category": "科技 / 研究",
                            "message": "订阅地址无效，仅支持 HTTP 或 HTTPS 地址",
                        },
                        {
                            "status": "invalid",
                            "title": "Missing URL",
                            "url": "",
                            "category": "科技 / 研究",
                            "message": "缺少订阅地址",
                        },
                    ],
                },
            )
            persisted = Store(path)
            self.assertEqual(
                {
                    feed["url"]: (feed["title"], feed["category"])
                    for feed in persisted.feeds()
                },
                {
                    existing_url: ("Original", "Saved"),
                    new_url: ("研究 & 阅读", "科技 / 研究"),
                },
            )
            self.assertEqual(persisted.articles(), [])
            self.assertTrue(all(not feed["last_fetched_at"] for feed in persisted.feeds()))

    def test_raw_invalid_batches_are_rejected_before_writing(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "subscriptions.json"
            store = Store(path)
            store.add_feed("https://example.com/existing.xml", title="Original")
            original_bytes = path.read_bytes()
            original_feeds = store.feeds()

            for invalid_entry in (None, "", {}, {"url": "file:///tmp/feed.xml"}):
                with self.subTest(entry=invalid_entry):
                    with self.assertRaises(ValueError):
                        import_selected(
                            store,
                            [
                                {"url": "https://example.org/partial.xml", "title": "New"},
                                invalid_entry,
                            ],
                        )
                    self.assertEqual(store.feeds(), original_feeds)
                    self.assertEqual(Store(path).feeds(), original_feeds)
                    self.assertEqual(path.read_bytes(), original_bytes)

    def test_confirmation_is_idempotent_and_preserves_existing_reading_state(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")
            existing_url = "https://example.com/existing.xml"
            new_url = "https://example.org/new.xml"
            existing_feed = store.add_feed(existing_url, title="Original title")
            store.save_feed(
                existing_feed["id"],
                "Original title",
                "https://example.com/",
                [
                    {
                        "title": "Saved article",
                        "link": "https://example.com/article",
                        "summary": "Existing article state should survive import.",
                    }
                ],
            )
            article = store.articles()[0]
            article_id = article["id"]
            store.add_to_queue(article_id, topic="OPML migration", note="Keep this note")
            scheduled_date = (date.today() + timedelta(days=30)).isoformat()
            store.schedule_article(article_id, scheduled_date)
            store.toggle_article_favorite(article_id)
            store.mark_article_read(article_id)
            original_article = store.get_article(article_id)
            original_queue = store.list_queue()[0]
            original_calendar = store.list_reading_calendar()[0]

            document = f'''<opml version="2.0"><body>
              <outline type="rss" text="Changed title" xmlUrl="{existing_url}" />
              <outline type="rss" text="New feed" xmlUrl="{new_url}" />
            </body></opml>'''
            preview = preview_opml_report(document, store.feeds())
            imported_feeds = preview["feeds"]

            first_result = import_selected(store, imported_feeds)
            second_result = import_selected(store, imported_feeds)

            self.assertEqual(
                first_result,
                {
                    "added": 1,
                    "skipped": 1,
                    "invalid": 0,
                    "entries": [
                        {
                            "status": "existing",
                            "title": "Changed title",
                            "url": existing_url,
                            "category": "",
                            "message": "预览时已存在，已跳过",
                        },
                        {
                            "status": "added",
                            "title": "New feed",
                            "url": new_url,
                            "category": "",
                            "message": "已新增订阅",
                        },
                    ],
                },
            )
            self.assertEqual(
                second_result,
                {
                    "added": 0,
                    "skipped": 2,
                    "invalid": 0,
                    "entries": [
                        {
                            "status": "existing",
                            "title": "Changed title",
                            "url": existing_url,
                            "category": "",
                            "message": "预览时已存在，已跳过",
                        },
                        {
                            "status": "existing",
                            "title": "New feed",
                            "url": new_url,
                            "category": "",
                            "message": "订阅已存在，已跳过",
                        },
                    ],
                },
            )
            feeds_by_url = {feed["url"]: feed for feed in store.feeds()}
            self.assertEqual(feeds_by_url[existing_url]["title"], "Original title")
            self.assertEqual(feeds_by_url[new_url]["last_fetched_at"], "")
            self.assertEqual(feeds_by_url[new_url]["last_success_at"], "")
            self.assertEqual(
                [item["title"] for item in store.articles()], ["Saved article"]
            )

            current_article = store.get_article(article_id)
            current_queue = store.list_queue()[0]
            current_calendar = store.list_reading_calendar()[0]
            self.assertEqual(current_article["read_at"], original_article["read_at"])
            self.assertTrue(current_article["is_favorite"])
            self.assertEqual(current_queue["topic"], original_queue["topic"])
            self.assertEqual(current_queue["note"], original_queue["note"])
            self.assertEqual(current_queue["read_at"], original_queue["read_at"])
            self.assertEqual(
                current_calendar["scheduled_date"], original_calendar["scheduled_date"]
            )


if __name__ == "__main__":
    unittest.main()
