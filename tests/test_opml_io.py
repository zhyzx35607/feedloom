from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.opml_portability import (
    export_opml,
    export_opml_report,
    import_selected,
    inspect_opml,
    parse_opml,
    to_opml,
)
from feedloom.store import Store


class OpmlIoTests(unittest.TestCase):
    def test_parses_feed_details_and_nested_category(self) -> None:
        document = '''<opml version="2.0"><body>
          <outline text="Technology">
            <outline type="rss" text="Example feed"
              xmlUrl="https://example.com/feed.xml"
              htmlUrl="https://example.com" />
          </outline>
        </body></opml>'''

        self.assertEqual(
            parse_opml(document),
            [
                {
                    "url": "https://example.com/feed.xml",
                    "title": "Example feed",
                    "category": "Technology",
                    "site_url": "https://example.com",
                    "type": "rss",
                }
            ],
        )

    def test_rejects_invalid_feed_url(self) -> None:
        document = '''<opml version="2.0"><body>
          <outline type="rss" text="Not a feed" xmlUrl="file:///tmp/feed.xml" />
        </body></opml>'''

        with self.assertRaisesRegex(ValueError, "无效订阅项目"):
            parse_opml(document)

    def test_inspects_mixed_entries_and_keeps_first_valid_feed(self) -> None:
        document = '''<opml version="2.0"><body>
          <outline text="News">
            <outline type="rss" text="First title" xmlUrl="https://example.com/feed.xml" />
            <outline type="rss" text="Duplicate title" xmlUrl="https://example.com/feed.xml" />
            <outline type="rss" text="Invalid URL" xmlUrl="file:///tmp/feed.xml" />
          </outline>
        </body></opml>'''

        report = inspect_opml(document)

        self.assertEqual(
            report,
            {
                "feeds": [
                    {
                        "url": "https://example.com/feed.xml",
                        "title": "First title",
                        "category": "News",
                        "site_url": "",
                        "type": "rss",
                    }
                ],
                "duplicates": 1,
                "invalid": 1,
            },
        )

    def test_inspects_feed_without_url_as_invalid(self) -> None:
        document = '''<opml version="2.0"><body>
          <outline type="rss" text="Missing URL" />
        </body></opml>'''

        self.assertEqual(
            inspect_opml(document),
            {"feeds": [], "duplicates": 0, "invalid": 1},
        )

    def test_import_skips_existing_and_repeated_subscriptions(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")
            existing_url = "https://example.com/existing.xml"
            repeated_url = "https://example.org/repeated.xml"
            store.add_feed(existing_url, title="Existing", category="Original")

            result = import_selected(
                store,
                [
                    {"url": existing_url, "title": "Replacement", "category": "Changed"},
                    {"url": repeated_url, "title": "Repeated", "category": "News"},
                    {"url": repeated_url, "title": "Repeated again", "category": "Other"},
                ],
            )

            self.assertEqual(
                result,
                {
                    "added": 1,
                    "skipped": 2,
                    "invalid": 0,
                    "entries": [
                        {
                            "status": "existing",
                            "title": "Replacement",
                            "url": existing_url,
                            "category": "Changed",
                            "message": "订阅已存在，已跳过",
                        },
                        {
                            "status": "added",
                            "title": "Repeated",
                            "url": repeated_url,
                            "category": "News",
                            "message": "已新增订阅",
                        },
                        {
                            "status": "duplicate",
                            "title": "Repeated again",
                            "url": repeated_url,
                            "category": "Other",
                            "message": "文件内重复，已跳过",
                        },
                    ],
                },
            )
            feeds = {feed["url"]: feed for feed in store.feeds()}
            self.assertEqual(set(feeds), {existing_url, repeated_url})
            self.assertEqual(feeds[existing_url]["category"], "Original")
            self.assertEqual(feeds[repeated_url]["category"], "News")

    def test_keeps_empty_category_when_importing(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")

            result = import_selected(
                store,
                [{"url": "https://example.com/uncategorized.xml", "title": "No category"}],
            )

            self.assertEqual(
                result,
                {
                    "added": 1,
                    "skipped": 0,
                    "invalid": 0,
                    "entries": [
                        {
                            "status": "added",
                            "title": "No category",
                            "url": "https://example.com/uncategorized.xml",
                            "category": "",
                            "message": "已新增订阅",
                        }
                    ],
                },
            )
            self.assertEqual(store.feeds()[0]["category"], "")

    def test_export_then_import_preserves_addresses_and_categories(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = Store(root / "source.json")
            target = Store(root / "target.json")
            expected = {
                "HTTPS://Example.com/weekly.xml": "Technology / AI",
                "https://example.org/uncategorized.xml": "",
            }
            source.add_feed(
                "HTTPS://Example.com/weekly.xml",
                title="Weekly AI",
                category="Technology / AI",
            )
            source.add_feed(
                "https://example.org/uncategorized.xml",
                title="Uncategorized",
            )

            exported = export_opml(source)
            parsed = parse_opml(exported)
            result = import_selected(target, parsed)

            self.assertEqual(
                result,
                {
                    "added": 2,
                    "skipped": 0,
                    "invalid": 0,
                    "entries": [
                        {
                            "status": "added",
                            "title": "Uncategorized",
                            "url": "https://example.org/uncategorized.xml",
                            "category": "",
                            "message": "已新增订阅",
                        },
                        {
                            "status": "added",
                            "title": "Weekly AI",
                            "url": "HTTPS://Example.com/weekly.xml",
                            "category": "Technology / AI",
                            "message": "已新增订阅",
                        },
                    ],
                },
            )
            self.assertEqual(
                {feed["url"]: feed["category"] for feed in target.feeds()}, expected
            )

    def test_inspect_preserves_query_fragment_and_legacy_userinfo_url(self) -> None:
        document = '''<opml version="2.0"><body>
          <outline type="rss" text="With query" xmlUrl="https://example.com/feed.xml?topic=ai&amp;lang=zh#latest" />
          <outline type="rss" text="Credentials" xmlUrl="https://reader:secret@example.net/private.xml" />
        </body></opml>'''

        report = inspect_opml(document)

        self.assertEqual(report["invalid"], 0)
        self.assertEqual(report["duplicates"], 0)
        self.assertEqual(report["feeds"], [
            {
                "url": "https://example.com/feed.xml?topic=ai&lang=zh#latest",
                "title": "With query",
                "category": "",
                "site_url": "",
                "type": "rss",
            },
            {
                "url": "https://reader:secret@example.net/private.xml",
                "title": "Credentials",
                "category": "",
                "site_url": "",
                "type": "rss",
            },
        ])

    def test_to_opml_escapes_xml_text_and_keeps_nested_chinese_groups(self) -> None:
        feed = {
            "url": "https://example.com/feed.xml?topic=ai&lang=zh#最新",
            "title": "新闻 & <每日>",
            "category": "中文 & 分类 / 子组 <二>",
            "site_url": "https://example.com/home?a=1&b=2",
            "type": "rss",
        }

        exported = to_opml([feed], title="订阅清单 & <测试>")
        root = ET.fromstring(exported)

        self.assertEqual(root.findtext("head/title"), "订阅清单 & <测试>")
        self.assertIn("&amp;", exported)
        self.assertIn("&lt;每日&gt;", exported)
        self.assertEqual(parse_opml(exported), [feed])

        body = root.find("body")
        self.assertIsNotNone(body)
        self.assertEqual(
            [node.get("text") for node in body.iter("outline")],
            ["中文 & 分类", "子组 <二>", "新闻 & <每日>"],
        )

    def test_empty_export_is_valid_opml(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")

            exported = export_opml(store)
            root = ET.fromstring(exported)

            self.assertEqual(root.tag, "opml")
            self.assertIsNotNone(root.find("body"))
            self.assertEqual(parse_opml(exported), [])
            self.assertEqual(inspect_opml(exported), {"feeds": [], "duplicates": 0, "invalid": 0})

    def test_group_export_includes_all_descendant_categories(self) -> None:
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "subscriptions.json")
            store.add_feed("https://example.com/root.xml", category="Technology")
            store.add_feed("https://example.com/ai.xml", category="Technology / AI")
            store.add_feed(
                "https://example.com/research.xml",
                category="Technology / AI / Research",
            )
            store.add_feed("https://example.com/news.xml", category="Technology / News")
            store.add_feed("https://example.com/other.xml", category="Other / Technology")

            exported = export_opml(store, group=" technology / ai ")
            selected_urls = [
                node.attrib["xmlUrl"] for node in ET.fromstring(exported).iter() if node.get("xmlUrl")
            ]

            self.assertEqual(
                selected_urls,
                ["https://example.com/ai.xml", "https://example.com/research.xml"],
            )

    def test_export_does_not_mutate_store_records_or_file(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "subscriptions.json"
            store = Store(path)
            store.add_feed(
                "https://example.com/feed.xml?edition=weekly#top",
                title="Weekly",
                category="News / Weekly",
            )
            before_feeds = store.feeds()
            before_file = path.read_bytes()
            before_json = json.loads(before_file)

            export_opml(store)

            self.assertEqual(store.feeds(), before_feeds)
            self.assertEqual(path.read_bytes(), before_file)
            self.assertEqual(json.loads(path.read_bytes()), before_json)

    def test_export_report_excludes_credentials_with_a_reason(self) -> None:
        class FeedStore:
            def feeds(self):
                return [
                    {
                        "url": "https://example.com/feed.xml?edition=weekly#top",
                        "title": "Weekly",
                        "category": "News",
                        "site_url": "",
                        "type": "rss",
                    },
                    {
                        "url": "https://reader:secret@example.net/private.xml",
                        "title": "Private",
                        "category": "News",
                        "site_url": "",
                        "type": "rss",
                    },
                    {
                        "url": "https://example.net/token.xml?access_token=secret-token",
                        "title": "Tokenized",
                        "category": "News",
                        "site_url": "",
                        "type": "rss",
                    },
                ]

        report = export_opml_report(FeedStore())

        self.assertEqual(report["included_count"], 1)
        self.assertEqual(report["excluded_credentials_count"], 2)
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["exported"], 1)
        self.assertEqual(report["excluded_invalid"], 2)
        self.assertEqual(
            {entry["url"] for entry in report["excluded_credentials"]},
            {
                "https://reader:secret@example.net/private.xml",
                "https://example.net/token.xml?access_token=secret-token",
            },
        )
        self.assertTrue(all(entry["reason"] for entry in report["excluded_credentials"]))
        self.assertEqual(parse_opml(report["xml"]), [
            {
                "url": "https://example.com/feed.xml?edition=weekly#top",
                "title": "Weekly",
                "category": "News",
                "site_url": "",
                "type": "rss",
            }
        ])

    def test_empty_export_report_contains_valid_empty_opml(self) -> None:
        class EmptyStore:
            def feeds(self):
                return []

        report = export_opml_report(EmptyStore())

        self.assertTrue(report["empty"])
        self.assertEqual(report["included_count"], 0)
        self.assertEqual(report["excluded_credentials_count"], 0)
        self.assertEqual(report["total"], 0)
        self.assertEqual(report["exported"], 0)
        self.assertEqual(parse_opml(report["xml"]), [])
        self.assertIsNotNone(ET.fromstring(report["xml"].encode("utf-8")).find("body"))


if __name__ == "__main__":
    unittest.main()
