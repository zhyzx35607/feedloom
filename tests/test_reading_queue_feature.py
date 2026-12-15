from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from feedloom.cli import main
from feedloom.store import Store


class ReadingQueueFeatureTest(unittest.TestCase):
    def _seed_database(
        self, database: Path, articles: list[dict]
    ) -> dict[str, str]:
        store = Store(database)
        feed = store.add_feed("https://example.com/queue.xml", "阅读清单测试")
        store.save_feed(feed["id"], feed["title"], "https://example.com/", articles)
        return {
            article["title"]: article["id"]
            for article in store.articles(limit=None)
        }

    def _run_cli(
        self, database: Path, *arguments: str
    ) -> tuple[int, str, str]:
        output = StringIO()
        error = StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            result = main(["--db", str(database), *arguments])
        return result, output.getvalue(), error.getvalue()

    def test_cli_queue_commands_update_order_status_and_topics(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_database(
                database,
                [
                    {
                        "title": "文章一",
                        "link": "https://example.com/one",
                        "published": "2026-12-12",
                    },
                    {
                        "title": "文章二",
                        "link": "https://example.com/two",
                        "published": "2026-12-11",
                    },
                ],
            )

            result, output, error = self._run_cli(
                database, "queue", "add", article_ids["文章一"], "--topic", "主题一"
            )
            self.assertEqual(result, 0)
            self.assertIn("已加入稍后阅读", output)
            self.assertEqual(error, "")

            result, output, _ = self._run_cli(
                database, "queue", "add", article_ids["文章二"]
            )
            self.assertEqual(result, 0)
            self.assertIn("未分类", output)

            result, output, _ = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["文章一"],
                "--topic",
                "主题二",
            )
            self.assertEqual(result, 0)
            self.assertIn("主题二", output)
            queue = Store(database).list_queue()
            self.assertEqual(
                [entry["id"] for entry in queue],
                [article_ids["文章一"], article_ids["文章二"]],
            )
            self.assertEqual(queue[0]["topic"], "主题二")
            self.assertEqual([entry["position"] for entry in queue], [1, 2])

            result, output, _ = self._run_cli(
                database, "queue", "move", article_ids["文章二"], "1"
            )
            self.assertEqual(result, 0)
            self.assertIn("调整到第 1 位", output)
            listed = Store(database).list_queue()
            self.assertEqual(
                [entry["id"] for entry in listed],
                [article_ids["文章二"], article_ids["文章一"]],
            )

            result, output, _ = self._run_cli(
                database, "queue", "read", article_ids["文章二"]
            )
            self.assertEqual(result, 0)
            self.assertIn("标记文章", output)
            self.assertTrue(Store(database).get_article(article_ids["文章二"])["read_at"])

            result, output, _ = self._run_cli(
                database, "queue", "list", "--topic", "主题二", "--unread-only"
            )
            self.assertEqual(result, 0)
            self.assertIn("文章一", output)
            self.assertNotIn("文章二", output)

            result, output, _ = self._run_cli(
                database, "queue", "remove", article_ids["文章一"]
            )
            self.assertEqual(result, 0)
            self.assertIn("移除文章", output)
            self.assertEqual(
                [entry["id"] for entry in Store(database).list_queue()],
                [article_ids["文章二"]],
            )

            result, _, error = self._run_cli(
                database, "queue", "read", "missing-article"
            )
            self.assertEqual(result, 1)
            self.assertIn("阅读清单中没有文章：missing-article", error)

    def test_queue_notes_and_export_metadata_keep_queue_order(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_database(
                database,
                [
                    {
                        "title": "文章一",
                        "link": "https://example.com/one",
                        "published": "2026-12-12",
                    },
                    {
                        "title": "文章二",
                        "link": "https://example.com/two",
                        "published": "2026-12-11",
                    },
                    {
                        "title": "文章三",
                        "link": "https://example.com/three",
                        "published": "2026-12-10",
                    },
                ],
            )

            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["文章一"],
                "--topic",
                "主题一",
                "--note",
                "初始笔记",
            )
            self.assertEqual(result, 0, error)
            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["文章一"],
                "--topic",
                "主题一",
            )
            self.assertEqual(result, 0, error)
            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["文章二"],
                "--topic",
                "主题二",
                "--note",
                "第二条注记",
            )
            self.assertEqual(result, 0, error)
            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["文章三"],
                "--topic",
                "主题一",
                "--note",
                "将被清除",
            )
            self.assertEqual(result, 0, error)

            result, _, error = self._run_cli(
                database,
                "queue",
                "note",
                article_ids["文章一"],
                "更新后的 *笔记*",
            )
            self.assertEqual(result, 0, error)
            result, output, error = self._run_cli(
                database, "queue", "note", article_ids["文章三"], ""
            )
            self.assertEqual(result, 0, error)
            self.assertIn("已清除", output)

            result, output, error = self._run_cli(database, "queue", "list")
            self.assertEqual(result, 0, error)
            self.assertIn("笔记：更新后的 *笔记*", output)
            self.assertIn("笔记：第二条注记", output)
            self.assertNotIn("将被清除", output)

            result, _, error = self._run_cli(
                database, "queue", "move", article_ids["文章二"], "1"
            )
            self.assertEqual(result, 0, error)
            markdown = Store(database).export_markdown()
            self.assertLess(markdown.index("### 文章二"), markdown.index("### 文章一"))
            self.assertLess(markdown.index("### 文章一"), markdown.index("### 文章三"))
            self.assertIn("## 主题二", markdown)
            self.assertIn("## 主题一", markdown)
            self.assertIn("- 来源：阅读清单测试", markdown)
            self.assertIn("- 发布日期：2026\\-12\\-11", markdown)
            self.assertIn("- 原文链接：<https://example.com/two>", markdown)
            self.assertIn("- 笔记：更新后的 \\*笔记\\*", markdown)
            self.assertIn("- 笔记：第二条注记", markdown)
            self.assertNotIn("将被清除", markdown)

    def test_queue_export_filters_unread_articles_and_handles_empty_results(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_database(
                database,
                [
                    {
                        "title": "待读文章",
                        "link": "https://example.com/unread",
                        "summary": "待读摘要",
                        "published": "2026-12-12",
                    },
                    {
                        "title": "已读文章",
                        "link": "https://example.com/read",
                        "summary": "已读摘要",
                        "published": "2026-12-11",
                    },
                    {
                        "title": "其他主题文章",
                        "link": "https://example.com/other",
                        "summary": "其他摘要",
                        "published": "2026-12-10",
                    },
                ],
            )
            for title in ("待读文章", "已读文章"):
                result, _, error = self._run_cli(
                    database,
                    "queue",
                    "add",
                    article_ids[title],
                    "--topic",
                    "重点阅读",
                )
                self.assertEqual(result, 0, error)
            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids["其他主题文章"],
                "--topic",
                "其他主题",
            )
            self.assertEqual(result, 0, error)
            result, _, error = self._run_cli(
                database, "queue", "read", article_ids["已读文章"]
            )
            self.assertEqual(result, 0, error)

            output_path = Path(directory) / "queue.md"
            result, output, error = self._run_cli(
                database,
                "queue",
                "export",
                "--topic",
                "重点阅读",
                "--unread-only",
                "--output",
                str(output_path),
            )
            self.assertEqual(result, 0, error)
            self.assertIn("阅读清单已导出", output)
            markdown = output_path.read_text(encoding="utf-8")
            self.assertIn("## 重点阅读", markdown)
            self.assertIn("### 待读文章", markdown)
            self.assertIn("- 状态：未读", markdown)
            self.assertNotIn("已读文章", markdown)
            self.assertNotIn("其他主题文章", markdown)

            result, output, error = self._run_cli(
                database, "queue", "export", "--topic", "不存在的主题"
            )
            self.assertEqual(result, 0, error)
            self.assertIn("# 阅读清单", output)
            self.assertIn("目前没有符合条件的文章。", output)
            self.assertNotIn("待读文章", output)

    def test_queue_export_escapes_markdown_and_truncates_long_summary(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            title = "# 标题 *"
            summary = "# " + "长" * 400
            article_ids = self._seed_database(
                database,
                [
                    {
                        "title": title,
                        "link": "https://example.com/测试 space?q=1&x=2",
                        "summary": summary,
                    }
                ],
            )
            result, _, error = self._run_cli(
                database,
                "queue",
                "add",
                article_ids[title],
                "--topic",
                "主题 # []",
            )
            self.assertEqual(result, 0, error)

            result, markdown, error = self._run_cli(database, "queue", "export")
            self.assertEqual(result, 0, error)
            self.assertIn("## 主题 \\# \\[\\]", markdown)
            self.assertIn("### \\# 标题 \\*", markdown)
            self.assertIn(
                "https://example.com/%E6%B5%8B%E8%AF%95%20space?q=1&x=2", markdown
            )
            self.assertIn("- 摘要：\\# 长", markdown)
            self.assertIn("…", markdown)
            self.assertNotIn("长" * 380, markdown)

    def test_queue_move_rejects_invalid_positions_without_changing_order(self) -> None:
        with TemporaryDirectory() as directory:
            database = Path(directory) / "feedloom.json"
            article_ids = self._seed_database(
                database,
                [
                    {"title": "文章一", "link": "https://example.com/one"},
                    {"title": "文章二", "link": "https://example.com/two"},
                ],
            )
            for title in ("文章一", "文章二"):
                result, _, error = self._run_cli(
                    database, "queue", "add", article_ids[title]
                )
                self.assertEqual(result, 0, error)

            original_order = [
                article["id"] for article in Store(database).list_queue()
            ]
            for position, expected in (
                ("0", "队列位置必须在 1 到 2 之间"),
                ("3", "队列位置必须在 1 到 2 之间"),
            ):
                result, _, error = self._run_cli(
                    database, "queue", "move", article_ids["文章一"], position
                )
                self.assertEqual(result, 1)
                self.assertIn(expected, error)
                self.assertEqual(
                    [article["id"] for article in Store(database).list_queue()],
                    original_order,
                )

            result, _, error = self._run_cli(
                database, "queue", "move", "missing-article", "1"
            )
            self.assertEqual(result, 1)
            self.assertIn("文章不在稍后阅读队列中: missing-article", error)

            with self.assertRaises(SystemExit) as raised:
                self._run_cli(database, "queue", "move", article_ids["文章一"], "not-a-number")
            self.assertEqual(raised.exception.code, 2)

            store = Store(database)
            with self.assertRaisesRegex(ValueError, "队列位置必须是正整数"):
                store.reorder_queue(article_ids["文章一"], True)
            with self.assertRaisesRegex(ValueError, "队列位置必须是正整数"):
                store.reorder_queue(article_ids["文章一"], "1")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
