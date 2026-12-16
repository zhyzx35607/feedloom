from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class MuteRulesCliTest(unittest.TestCase):
    def test_remove_deletes_rule_and_shows_its_hidden_articles_again(self) -> None:
        with TemporaryDirectory(dir=os.environ.get("TMPDIR")) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                feed["title"],
                "https://example.com/",
                [{"title": "优惠活动", "link": "https://example.com/offer"}],
            )
            rule = store.create_mute_rule({"keyword": "优惠"})
            self.assertEqual(store.articles(limit=None), [])

            output = StringIO()
            error = StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                result = main(
                    ["--db", str(database), "mute", "remove", rule["id"]]
                )

            self.assertEqual(result, 0, error.getvalue())
            self.assertIn("已删除关键词屏蔽规则", output.getvalue())
            self.assertIn("优惠", output.getvalue())
            self.assertEqual(Store(database).mute_rules(), [])
            self.assertEqual(
                [article["title"] for article in Store(database).articles(limit=None)],
                ["优惠活动"],
            )

    def test_remove_unknown_rule_reports_chinese_error(self) -> None:
        with TemporaryDirectory(dir=os.environ.get("TMPDIR")) as directory:
            database = Path(directory) / "feedloom.json"
            output = StringIO()
            error = StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                result = main(
                    ["--db", str(database), "mute", "remove", "missing-rule"]
                )

            self.assertEqual(result, 1)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("没有找到关键词屏蔽规则：missing-rule", error.getvalue())
            self.assertNotIn("Traceback", output.getvalue() + error.getvalue())

    def test_remove_help_is_described_in_chinese(self) -> None:
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["mute", "remove", "--help"])

        self.assertEqual(raised.exception.code, 0)
        self.assertIn("永久删除关键词屏蔽规则", output.getvalue())
        self.assertIn("规则 ID", output.getvalue())


if __name__ == "__main__":
    unittest.main()
