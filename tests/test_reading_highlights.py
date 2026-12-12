from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import unquote
from urllib.request import Request, urlopen

from feedloom.smoke import _free_port, _stop_web, _wait_for_web
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class ReadingHighlightsTest(unittest.TestCase):
    def test_highlights_persist_edit_delete_and_filter(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "科技周刊")
            store.save_feed(
                feed["id"],
                "科技周刊",
                "https://example.com/",
                [{
                    "title": "河流中的数据",
                    "summary": "一篇关于数据流的文章。",
                    "link": "https://example.com/river-data",
                    "tags": ["工程"],
                }],
            )
            second_feed = store.add_feed(
                "https://example.net/feed.xml", "工程日报"
            )
            store.save_feed(
                second_feed["id"],
                "工程日报",
                "https://example.net/",
                [{
                    "title": "河流中的数据",
                    "summary": "另一来源转载的文章。",
                    "link": "https://example.com/river-data",
                    "tags": ["工程"],
                }],
            )
            articles = store.articles()
            primary = next(item for item in articles if item["feed_id"] == feed["id"])
            secondary = next(
                item for item in articles if item["feed_id"] == second_feed["id"]
            )
            article = store.merge_duplicate_articles([primary["id"], secondary["id"]])
            store.save_fulltext(
                article["id"],
                "河流中的数据",
                "<p>让数据沿着清晰的路径流动。</p>",
                "让数据沿着清晰的路径流动。",
            )
            highlight = store.add_highlight(
                article["id"], "让数据沿着清晰的路径流动。", start_offset=0, end_offset=13,
                context_before="先看这段", context_after="再检查结果", source="fulltext",
            )
            self.assertEqual(highlight["feed_title"], "科技周刊")

            restored = Store(database)
            for source_id in (feed["id"], second_feed["id"]):
                found = restored.list_highlights(
                    query="清晰的路径", feed_id=source_id, tag="工程"
                )
                self.assertEqual([item["id"] for item in found], [highlight["id"]])
                self.assertEqual(found[0]["start_offset"], 0)
                self.assertEqual(found[0]["context_before"], "先看这段")
                self.assertEqual(found[0]["context_after"], "再检查结果")
                self.assertEqual(found[0]["source"], "fulltext")
            self.assertEqual(found[0]["end_offset"], len(found[0]["quote"]))

            updated = restored.update_highlight(highlight["id"], "提醒自己检查数据边界")
            self.assertEqual(updated["note"], "提醒自己检查数据边界")
            reopened = Store(database)
            self.assertEqual(
                reopened.list_highlights(query="检查数据边界")[0]["note"],
                "提醒自己检查数据边界",
            )
            reopened.save_fulltext(
                article["id"], "河流中的数据", "<p>更正后的正文已不包含原句。</p>",
                "更正后的正文已不包含原句。",
            )
            self.assertEqual(
                reopened.list_highlights(article_id=article["id"])[0]["quote"],
                "让数据沿着清晰的路径流动。",
            )
            self.assertTrue(reopened.delete_highlight(highlight["id"]))
            self.assertEqual(Store(database).list_highlights(), [])

    def test_real_web_highlights_edit_delete_and_selected_markdown_survive_restart(self) -> None:
        with TemporaryDirectory(prefix=".feedloom-highlights-web-", dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/highlights.xml", "阅读摘录测试")
            store.save_feed(feed["id"], "阅读摘录测试", "https://example.com/", [
                {"title": "河流中的数据", "link": "https://example.com/river", "summary": "摘要甲"},
                {"title": "山谷中的信号", "link": "https://example.com/signal", "summary": "摘要乙"},
            ])
            articles = {item["title"]: item for item in store.articles()}
            first, second = articles["河流中的数据"], articles["山谷中的信号"]
            for article, text in (
                (first, "让📚沿清晰路径流动。"),
                (second, "信号要经过反复校验。"),
            ):
                store.save_fulltext(article["id"], article["title"], f"<p>{text}</p>", text)
                store.add_to_queue(article["id"], "笔记状态回归")
                store.mark_article_read(article["id"])

            def saved_reading_state() -> dict:
                data = json.loads(database.read_text(encoding="utf-8"))
                return {
                    "articles": {
                        article["id"]: data["articles"][article["id"]]
                        for article in (first, second)
                    },
                    "reading_queue": {
                        article["id"]: data["reading_queue"][article["id"]]
                        for article in (first, second)
                    },
                }

            original_reading_state = saved_reading_state()

            def start_web() -> tuple[subprocess.Popen, str]:
                port = _free_port()
                base = f"http://127.0.0.1:{port}"
                process = subprocess.Popen(
                    [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web",
                     "--host", "127.0.0.1", "--port", str(port)],
                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                _wait_for_web(process, base)
                return process, base

            def post_json(base: str, path: str, payload: dict, method: str = "POST") -> dict:
                request = Request(
                    base + path,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method=method,
                )
                with urlopen(request, timeout=5) as response:
                    return json.loads(response.read().decode("utf-8"))

            process, base = start_web()
            try:
                first_result = post_json(base, f"/api/articles/{first['id']}/highlights", {
                    "quote": "让📚沿清晰路径流动。", "note": "检查数据边界", "start_offset": 0,
                    "end_offset": len("让📚沿清晰路径流动。".encode("utf-16-le")) // 2,
                })
                second_result = post_json(base, f"/api/articles/{second['id']}/highlights", {
                    "quote": "信号要经过反复校验。", "note": "另一篇的批注",
                })
                first_highlight = first_result["highlight"]
                second_highlight = second_result["highlight"]
                self.assertEqual(saved_reading_state(), original_reading_state)

                request = Request(
                    base + "/api/highlights/export",
                    data=json.dumps({"highlight_ids": [first_highlight["id"]]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request, timeout=5) as response:
                    markdown = response.read().decode("utf-8")
                    self.assertIn("text/markdown", response.headers.get("Content-Type", ""))
                    self.assertIn("摘录.md", unquote(response.headers.get("Content-Disposition", "")))
                for value in ("河流中的数据", "https://example.com/river", "让📚沿清晰路径流动。", "检查数据边界"):
                    self.assertIn(value, markdown)
                self.assertNotIn("山谷中的信号", markdown)
                self.assertNotIn("另一篇的批注", markdown)

                updated = post_json(base, f"/api/highlights/{first_highlight['id']}",
                                    {"note": "刷新后仍能看到的批注"}, method="PUT")
                self.assertEqual(updated["highlight"]["note"], "刷新后仍能看到的批注")
                self.assertEqual(saved_reading_state(), original_reading_state)
                request = Request(base + f"/api/highlights/{second_highlight['id']}", method="DELETE")
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(json.loads(response.read()), {"ok": True})
                self.assertEqual(saved_reading_state(), original_reading_state)
            finally:
                _stop_web(process)

            process, base = start_web()
            try:
                with urlopen(base + "/api/highlights", timeout=5) as response:
                    highlights = json.loads(response.read().decode("utf-8"))["highlights"]
                self.assertEqual([item["id"] for item in highlights], [first_highlight["id"]])
                self.assertEqual(highlights[0]["note"], "刷新后仍能看到的批注")
                self.assertEqual(highlights[0]["link"], "https://example.com/river")
                self.assertEqual(saved_reading_state(), original_reading_state)
                request = Request(
                    base + "/api/highlights/export",
                    data=json.dumps({"highlight_ids": [first_highlight["id"]]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request, timeout=5) as response:
                    downloaded = response.read().decode("utf-8")
                self.assertIn("刷新后仍能看到的批注", downloaded)
                self.assertIn("https://example.com/river", downloaded)
            finally:
                _stop_web(process)


if __name__ == "__main__":
    unittest.main()
