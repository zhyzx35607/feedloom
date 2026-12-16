from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class SavedArticlesCliTest(unittest.TestCase):
    def test_favorite_add_remove_and_list(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {
                        "title": "本地收藏文章",
                        "summary": "收藏命令的测试文章。",
                        "link": "https://example.com/favorite",
                    },
                    {
                        "title": "未收藏文章",
                        "link": "https://example.com/not-favorite",
                    },
                ],
            )
            articles_by_title = {
                article["title"]: article for article in store.articles(limit=None)
            }
            article_id = articles_by_title["本地收藏文章"]["id"]

            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(["--db", str(database), "favorite", "add", article_id]), 0
                )
            self.assertIn("已收藏文章", output.getvalue())
            self.assertEqual(
                [
                    article["id"]
                    for article in Store(database).articles(
                        favorites_only=True, limit=None
                    )
                ],
                [article_id],
            )
            self.assertEqual(
                [
                    article["id"]
                    for article in Store(database).articles(
                        favorites_only=True,
                        read_status="unread",
                        limit=None,
                    )
                ],
                [article_id],
            )

            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(["--db", str(database), "articles", "--favorite"]), 0
                )
            article_output = output.getvalue()
            self.assertIn("本地收藏文章", article_output)
            self.assertIn("来源：示例订阅", article_output)
            self.assertIn("原文链接：https://example.com/favorite", article_output)
            self.assertNotIn("未收藏文章", article_output)

            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--db", str(database), "favorite", "list"]), 0)
            self.assertIn("本地收藏文章", output.getvalue())
            self.assertIn("示例订阅", output.getvalue())
            self.assertIn("https://example.com/favorite", output.getvalue())

            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(["--db", str(database), "favorite", "remove", article_id]), 0
                )
            self.assertIn("已取消收藏文章", output.getvalue())
            self.assertEqual(
                Store(database).articles(favorites_only=True, limit=None), []
            )
            self.assertIn(
                article_id,
                {
                    article["id"]
                    for article in Store(database).articles(
                        read_status="unread",
                        limit=None,
                    )
                },
            )

    def test_favorite_list_shows_published_and_fetch_dates(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "示例订阅")
            published = "2026-12-14T10:11:12+00:00"
            store.save_feed(
                feed["id"],
                "示例订阅",
                "https://example.com/",
                [
                    {
                        "title": "有发布时间的收藏文章",
                        "link": "https://example.com/published",
                        "published": published,
                    },
                    {
                        "title": "使用抓取时间的收藏文章",
                        "link": "https://example.com/fetched",
                    },
                ],
            )
            articles = {
                article["title"]: article for article in store.articles(limit=None)
            }
            fetched_at = articles["使用抓取时间的收藏文章"]["fetched_at"]

            for article in articles.values():
                with redirect_stdout(StringIO()):
                    self.assertEqual(
                        main(
                            [
                                "--db",
                                str(database),
                                "favorite",
                                "add",
                                article["id"],
                            ]
                        ),
                        0,
                    )

            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--db", str(database), "favorite", "list"]), 0)

            favorite_list = output.getvalue()
            self.assertIn(f"发布时间：{published}", favorite_list)
            self.assertIn(f"抓取时间：{fetched_at}", favorite_list)

    def test_favorite_help_is_complete_and_in_chinese(self) -> None:
        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("favorite", output.getvalue())
        self.assertIn("管理收藏文章", output.getvalue())

        output = StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            main(["favorite", "--help"])
        self.assertEqual(raised.exception.code, 0)
        help_text = output.getvalue()
        self.assertIn("用法：", help_text)
        self.assertIn("add", help_text)
        self.assertIn("remove", help_text)
        self.assertIn("list", help_text)
        self.assertIn("收藏一篇文章", help_text)
        self.assertIn("取消收藏一篇文章", help_text)
        self.assertIn("查看已收藏文章", help_text)

        for command, description in (
            ("add", "收藏一篇文章"),
            ("remove", "取消收藏一篇文章"),
            ("list", "查看已收藏文章"),
        ):
            output = StringIO()
            with redirect_stdout(output), self.assertRaises(SystemExit) as raised:
                main(["favorite", command, "--help"])
            self.assertEqual(raised.exception.code, 0)
            self.assertIn("用法：", output.getvalue())
            self.assertIn(description, output.getvalue())
            if command != "list":
                self.assertIn("文章 ID", output.getvalue())


if __name__ == "__main__":
    unittest.main()
