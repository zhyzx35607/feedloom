from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.opml_portability import (
    export_opml,
    import_selected,
    inspect_opml,
    parse_opml,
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

            self.assertEqual(result, {"added": 1, "skipped": 2})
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

            self.assertEqual(result, {"added": 1, "skipped": 0})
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

            self.assertEqual(result, {"added": 2, "skipped": 0})
            self.assertEqual(
                {feed["url"]: feed["category"] for feed in target.feeds()}, expected
            )


if __name__ == "__main__":
    unittest.main()
