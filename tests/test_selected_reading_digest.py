from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from feedloom.selected_reading_digest import render_markdown
from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


class SelectedReadingDigestTest(unittest.TestCase):
    def test_renders_only_selected_titles_and_safe_links_in_input_order(self) -> None:
        markdown = render_markdown(
            "本周选读",
            [
                {
                    "title": "第一篇：人工智能",
                    "feed_title": "科技 & 产品",
                    "link": "https://example.com/第一 篇?a=1&b=2",
                    "summary": "这是已有的纯文本摘要。",
                },
                {
                    "title": "第二篇",
                    "source": "备用来源",
                    "link": "https://example.com/second",
                },
            ],
        )

        self.assertTrue(markdown.startswith("# 本周选读\n"))
        self.assertLess(markdown.index("第一篇：人工智能"), markdown.index("第二篇"))
        self.assertIn(
            "- 原文链接：[打开原文](<https://example.com/%E7%AC%AC%E4%B8%80%20%E7%AF%87?a=1&b=2>)",
            markdown,
        )
        self.assertIn("- 原文链接：[打开原文](<https://example.com/second>)", markdown)
        for private_value in ("科技 & 产品", "备用来源", "这是已有的纯文本摘要。"):
            with self.subTest(private_value=private_value):
                self.assertNotIn(private_value, markdown)

    def test_escapes_markdown_text_and_omits_unsafe_link(self) -> None:
        markdown = render_markdown(
            "# 标题",
            [
                {
                    "title": "标题\n## 注入标题",
                    "feed_title": "来源 *名称*",
                    "link": "javascript:alert(1)",
                    "summary": "摘要\n# 不应成为标题",
                }
            ],
        )

        self.assertIn("# \\# 标题", markdown)
        self.assertIn("## 标题 \\#\\# 注入标题", markdown)
        self.assertNotIn("来源 \\*名称\\*", markdown)
        self.assertNotIn("来源：", markdown)
        self.assertNotIn("原文链接", markdown)
        self.assertNotIn("javascript:", markdown)
        self.assertNotIn("摘要 \\# 不应成为标题", markdown)

    def test_uses_default_title_and_missing_article_values(self) -> None:
        markdown = render_markdown("  ", [{}])

        self.assertIn("# 选中文章阅读摘要", markdown)
        self.assertIn("## （无标题）", markdown)
        self.assertNotIn("来源：", markdown)
        self.assertNotIn("原文链接", markdown)
        self.assertNotIn("暂无摘要", markdown)


class SelectedReadingDigestApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory(prefix="feedloom-selected-digest-")
        self.addCleanup(self.temp_directory.cleanup)
        self.database = Path(self.temp_directory.name) / "feedloom.json"
        store = Store(self.database)
        feed = store.add_feed("https://example.com/feed.xml", title="选读测试来源")
        store.save_feed(
            feed["id"],
            feed["title"],
            "https://example.com/",
            [
                {
                    "title": "有摘要文章",
                    "link": "https://example.com/with-summary",
                    "summary": "已有的纯文本摘要。",
                },
                {
                    "title": "已读无摘要文章",
                    "link": "https://example.com/without-summary",
                },
            ],
        )
        articles = {article["title"]: article for article in store.articles(limit=None)}
        self.summary_article_id = articles["有摘要文章"]["id"]
        self.read_article_id = articles["已读无摘要文章"]["id"]
        self.assertTrue(store.mark_article_read(self.read_article_id))
        self.assertTrue(store.set_article_favorite(self.summary_article_id, True))
        self.article_states_before = {
            article["id"]: {
                "read_at": article.get("read_at", ""),
                "is_favorite": article.get("is_favorite", False),
            }
            for article in Store(self.database).articles(limit=None)
        }

        self.base_url = f"http://127.0.0.1:{_free_port()}"
        self.web_process = _start_web(self.database, int(self.base_url.rsplit(":", 1)[1]))
        self.addCleanup(_stop_web, self.web_process)
        _wait_for_web(self.web_process, self.base_url)

    def _post(self, payload: dict) -> tuple[int, dict]:
        request = Request(
            f"{self.base_url}/api/selected-reading-digest",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def test_uses_custom_title_when_provided(self) -> None:
        status, result = self._post(
            {"article_ids": [self.summary_article_id], "title": "本周精选"}
        )

        self.assertEqual(status, 200)
        self.assertTrue(result["markdown"].startswith("# 本周精选\n"))

    def test_preserves_selected_order_omits_missing_summary_and_read_state(self) -> None:
        selected_ids = [self.read_article_id, self.summary_article_id]
        status, result = self._post({"article_ids": selected_ids})

        self.assertEqual(status, 200)
        self.assertEqual(result["article_count"], 2)
        self.assertEqual(result["article_ids"], selected_ids)
        markdown = result["markdown"]
        self.assertLess(markdown.index("## 已读无摘要文章"), markdown.index("## 有摘要文章"))
        self.assertIn("https://example.com/without-summary", markdown)
        self.assertIn("https://example.com/with-summary", markdown)
        for private_value in ("已有的纯文本摘要。", "选读测试来源", "read_at"):
            with self.subTest(private_value=private_value):
                self.assertNotIn(private_value, markdown)

        article_states_after = {
            article["id"]: {
                "read_at": article.get("read_at", ""),
                "is_favorite": article.get("is_favorite", False),
            }
            for article in Store(self.database).articles(limit=None)
        }
        self.assertEqual(article_states_after, self.article_states_before)

    def test_rejects_invalid_selection_parameters(self) -> None:
        invalid_requests = (
            ({}, 400),
            ({"article_ids": []}, 400),
            ({"article_ids": [self.summary_article_id, self.summary_article_id]}, 400),
            ({"article_ids": [" "]}, 400),
            ({"article_ids": [123]}, 400),
            ({"article_ids": [self.summary_article_id], "title": ""}, 400),
            ({"article_ids": [self.summary_article_id], "title": " \n "}, 400),
            ({"article_ids": [self.summary_article_id], "title": 123}, 400),
            ({"article_ids": ["missing-article-id"]}, 404),
        )
        for payload, expected_status in invalid_requests:
            with self.subTest(payload=payload):
                status, result = self._post(payload)
                self.assertEqual(status, expected_status)
                self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
