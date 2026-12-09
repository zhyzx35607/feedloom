from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import Request, urlopen

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class TopicBriefingSmokeTest(unittest.TestCase):
    def test_create_edit_preview_and_download_topic_briefing(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/feed.xml", "产品设计周刊")
            store.save_feed(
                feed["id"],
                "产品设计周刊",
                "https://example.com/",
                [
                    {
                        "title": "让团队文档更易维护",
                        "summary": "从清晰的所有权和短反馈周期开始。",
                        "link": "https://example.com/team-docs",
                    },
                    {
                        "title": "订阅阅读的整理方法",
                        "summary": "把分散的文章整理成可分享的专题。",
                        "link": "https://example.com/reading-workflow",
                    },
                ],
            )
            articles = store.articles()
            self.assertEqual(len(articles), 2)
            articles_by_title = {article["title"]: article for article in articles}
            selected_ids = [
                articles_by_title["让团队文档更易维护"]["id"],
                articles_by_title["订阅阅读的整理方法"]["id"],
            ]

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-m",
                    "feedloom",
                    "--db",
                    str(database),
                    "web",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            base = f"http://127.0.0.1:{port}"

            def request(
                method: str, path: str, payload: dict | None = None
            ) -> tuple[int, bytes]:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload else None
                req = Request(
                    base + path,
                    data=data,
                    headers={"Content-Type": "application/json"} if data else {},
                    method=method,
                )
                with urlopen(req, timeout=3) as response:
                    return response.status, response.read()

            try:
                deadline = time.monotonic() + 5
                while True:
                    if process.poll() is not None:
                        self.fail("网页服务未能启动")
                    try:
                        status, _ = request("GET", "/")
                        if status == 200:
                            break
                    except URLError:
                        if time.monotonic() >= deadline:
                            self.fail("等待网页服务启动超时")
                        time.sleep(0.05)

                status, body = request("GET", "/api/articles")
                self.assertEqual(status, 200)
                listed_ids = {article["id"] for article in json.loads(body)["articles"]}
                self.assertTrue(set(selected_ids).issubset(listed_ids))

                status, body = request(
                    "POST",
                    "/api/topic-briefings",
                    {"title": "产品团队阅读专题", "article_ids": selected_ids},
                )
                self.assertIn(status, (200, 201))
                briefing_id = json.loads(body)["briefing"]["id"]

                status, body = request(
                    "PUT",
                    f"/api/topic-briefings/{briefing_id}",
                    {"title": "产品团队精选文章", "article_ids": selected_ids[:1]},
                )
                self.assertEqual(status, 200)
                status, body = request("GET", f"/api/topic-briefings/{briefing_id}")
                self.assertEqual(status, 200)
                preview = json.loads(body)["briefing"]
                self.assertEqual(preview["title"], "产品团队精选文章")
                self.assertEqual(len(preview["articles"]), 1)
                selected_article = articles_by_title["让团队文档更易维护"]
                self.assertEqual(preview["articles"][0]["title"], selected_article["title"])

                status, page = request("GET", f"/topic-briefings/{briefing_id}")
                self.assertEqual(status, 200)
                self.assertIn(b"<!doctype html>", page.lower())
                rendered_page = page.decode("utf-8")
                self.assertIn("产品团队精选文章", rendered_page)
                self.assertIn("来源：产品设计周刊", rendered_page)
                self.assertIn('href="https://example.com/team-docs"', rendered_page)

                status, markdown = request("GET", f"/topic-briefings/{briefing_id}.md")
                self.assertEqual(status, 200)
                rendered = markdown.decode("utf-8")
                self.assertIn("# 产品团队精选文章", rendered)
                self.assertIn("让团队文档更易维护", rendered)
                self.assertIn("摘要：从清晰的所有权和短反馈周期开始。", rendered)
                self.assertIn("产品设计周刊", rendered)
                self.assertIn("https://example.com/team-docs", rendered)
                self.assertNotIn("https://example.com/reading-workflow", rendered)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
