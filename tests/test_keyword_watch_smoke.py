from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from functools import partial
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from feedloom.feeds import refresh
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


def _sample_feed_server() -> tuple[ThreadingHTTPServer, threading.Thread]:
    handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "examples"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class MutableFeedHandler(BaseHTTPRequestHandler):
    document = ""

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
        body = type(self).document.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


def _rss(items: list[tuple[str, str, str]]) -> str:
    entries = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        f"<description><![CDATA[{summary}]]></description></item>"
        for title, link, summary in items
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0"><channel><title>本地关键词样例</title>'
        "<link>http://127.0.0.1/</link>"
        f"{entries}</channel></rss>"
    )


def _http_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        base_url + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    with urlopen(request, timeout=2) as response:
        return json.loads(response.read().decode("utf-8"))


class KeywordWatchSmokeTest(unittest.TestCase):
    def test_real_web_rule_refresh_watch_and_read(self) -> None:
        feed_server, feed_thread = _sample_feed_server()

        web_process = None
        try:
            with TemporaryDirectory(dir=ROOT) as directory:
                db_path = Path(directory) / "feedloom.json"
                with socket.socket() as port_socket:
                    port_socket.bind(("127.0.0.1", 0))
                    web_port = port_socket.getsockname()[1]
                base_url = f"http://127.0.0.1:{web_port}"
                web_process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "feedloom",
                        "--db",
                        str(db_path),
                        "web",
                        "--port",
                        str(web_port),
                    ],
                    cwd=ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

                deadline = time.monotonic() + 8
                while True:
                    if web_process.poll() is not None:
                        self.fail(f"Feedloom Web exited with status {web_process.returncode}")
                    try:
                        with urlopen(base_url + "/", timeout=1) as response:
                            self.assertEqual(response.status, 200)
                            page = response.read().decode("utf-8")
                            self.assertIn("关键词关注", page)
                            self.assertIn("关注列表", page)
                            self.assertIn("keywordWatchTab", page)
                            self.assertIn("keywordWatchView", page)
                            self.assertIn("makeFulltextReader(article)", page)
                        break
                    except URLError:
                        if time.monotonic() >= deadline:
                            self.fail("Feedloom Web did not start within 8 seconds")
                        time.sleep(0.05)

                rule_response = _http_json(
                    base_url,
                    "/api/keyword-rules",
                    "POST",
                    {
                        "name": "本地优先",
                        "keyword": "本地优先",
                        "fields": ["summary"],
                        "active": True,
                    },
                )
                rule = rule_response["rule"]
                import_result = _http_json(
                    base_url,
                    "/api/opml/import",
                    "POST",
                    {
                        "feeds": [
                            {
                                "title": "Feedloom 本地示例",
                                "url": f"http://127.0.0.1:{feed_server.server_port}/sample-feed.xml",
                            }
                        ]
                    },
                )
                self.assertEqual(import_result["added"], 1)

                refresh_result = _http_json(base_url, "/api/refresh", "POST", {})
                self.assertEqual(refresh_result["new_articles"], 2)
                self.assertEqual(refresh_result["new_keyword_watch_articles"], 1)
                watched = _http_json(base_url, "/api/keyword-watch")["articles"]
                self.assertEqual(len(watched), 1)
                self.assertEqual(watched[0]["title"], "今天的阅读：让本地软件更简单")
                self.assertEqual(watched[0]["matched_rules"][0]["id"], rule["id"])

                article_id = watched[0]["id"]
                article_data = _http_json(
                    base_url, "/api/articles?" + urlencode({"id": article_id})
                )
                self.assertEqual(article_data["articles"][0]["id"], article_id)
                self.assertIn("本地优先", article_data["articles"][0]["summary"])

                edited = _http_json(
                    base_url,
                    f"/api/keyword-rules/{rule['id']}",
                    "PUT",
                    {"name": "每日信息整理", "keyword": "整理每日信息"},
                )
                self.assertEqual(edited["rule"]["name"], "每日信息整理")
                disabled = _http_json(
                    base_url,
                    f"/api/keyword-rules/{rule['id']}",
                    "PUT",
                    {"active": False},
                )
                self.assertFalse(disabled["rule"]["active"])
                self.assertEqual(
                    len(_http_json(base_url, "/api/keyword-watch")["articles"]), 1
                )
        finally:
            if web_process is not None:
                web_process.terminate()
                try:
                    web_process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    web_process.kill()
                    web_process.wait(timeout=3)
            feed_server.shutdown()
            feed_server.server_close()
            feed_thread.join(timeout=2)

    def test_real_refresh_add_edit_disable_and_duplicate_fetch(self) -> None:
        MutableFeedHandler.document = _rss(
            [
                ("Python 发布了新版本", "http://articles.local/python", "架构说明与版本更新。"),
                ("本周设计周报", "http://articles.local/design", "设计团队分享。"),
            ]
        )
        feed_server = ThreadingHTTPServer(("127.0.0.1", 0), MutableFeedHandler)
        feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
        feed_thread.start()

        try:
            with TemporaryDirectory(dir=ROOT) as directory:
                store = Store(Path(directory) / "feedloom.json")
                feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
                feed = store.add_feed(feed_url, title="本地关键词样例")
                title_rule = store.create_keyword_rule(
                    {"name": "Python 发布", "keyword": "Python 发布"}
                )
                summary_rule = store.create_keyword_rule(
                    {"name": "架构说明", "keyword": "架构说明"}
                )

                first = refresh(store)
                self.assertEqual(first["new_articles"], 2)
                followed = store.keyword_watch_articles()
                self.assertEqual([article["title"] for article in followed], ["Python 发布了新版本"])
                self.assertEqual(
                    {item["id"] for item in followed[0]["matched_rules"]},
                    {title_rule["id"], summary_rule["id"]},
                )
                self.assertEqual(
                    {item["name"] for item in followed[0]["matched_rules"]},
                    {"Python 发布", "架构说明"},
                )

                repeated = refresh(store)
                self.assertEqual(repeated["new_articles"], 0)
                self.assertEqual(len(store.keyword_watch_articles()), 1)

                store.update_keyword_rule(
                    summary_rule["id"], {"name": "星河科技", "keyword": "星河科技"}
                )
                MutableFeedHandler.document = _rss(
                    [
                        ("Python 发布了新版本", "http://articles.local/python", "架构说明与版本更新。"),
                        ("本周设计周报", "http://articles.local/design", "设计团队分享。"),
                        ("季度公告", "http://articles.local/company", "星河科技公布新计划。"),
                    ]
                )
                edited = refresh(store)
                self.assertEqual(edited["new_articles"], 1)
                followed = store.keyword_watch_articles()
                self.assertEqual(
                    {article["title"] for article in followed},
                    {"Python 发布了新版本", "季度公告"},
                )
                python_article = next(
                    article for article in followed if article["title"] == "Python 发布了新版本"
                )
                self.assertEqual(
                    {item["name"] for item in python_article["matched_rules"]},
                    {"Python 发布", "架构说明"},
                )
                company_article = next(
                    article for article in followed if article["title"] == "季度公告"
                )
                self.assertEqual(company_article["matched_rules"][0]["name"], "星河科技")

                store.set_keyword_rule_active(summary_rule["id"], False)
                MutableFeedHandler.document = _rss(
                    [
                        ("Python 发布了新版本", "http://articles.local/python", "架构说明与版本更新。"),
                        ("本周设计周报", "http://articles.local/design", "设计团队分享。"),
                        ("季度公告", "http://articles.local/company", "星河科技公布新计划。"),
                        ("后续公告", "http://articles.local/company-q", "星河科技发布季度数据。"),
                    ]
                )
                stopped = refresh(store)
                self.assertEqual(stopped["new_articles"], 1)
                titles = {article["title"] for article in store.keyword_watch_articles()}
                self.assertEqual(titles, {"Python 发布了新版本", "季度公告"})

                reloaded = Store(Path(directory) / "feedloom.json")
                self.assertEqual(
                    {article["title"] for article in reloaded.keyword_watch_articles()}, titles
                )
                self.assertEqual(reloaded.get_feed(feed["id"])["url"], feed_url)
        finally:
            feed_server.shutdown()
            feed_server.server_close()
            feed_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
