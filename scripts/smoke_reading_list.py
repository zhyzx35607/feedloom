#!/usr/bin/env python3
"""Smoke-test saved reading-list articles with a local RSS feed."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import (
    _free_port,
    _start_web,
    _stop_web,
    _wait_for_web,
)
from feedloom.store import Store

TITLES = ("阅读清单冒烟文章一", "阅读清单冒烟文章二")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def run_cli(database: Path, *arguments: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def article_content_snapshot(database: Path) -> dict[str, dict]:
    store = Store(database)
    articles = store.articles(limit=None)
    snapshots = {}
    for article in articles:
        article_id = str(article["id"])
        saved = store.get_article(article_id)
        require(saved is not None, f"找不到已抓取文章：{article_id}")
        snapshots[article_id] = {
            key: value for key, value in saved.items() if key != "is_favorite"
        }
    return snapshots


def favorite_titles(base_url: str) -> list[str]:
    articles = request_json(base_url, "/api/articles?favorite=1").get("articles", [])
    return [str(article.get("title", "")) for article in articles]


def run() -> None:
    web_process: subprocess.Popen | None = None
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            items = "".join(
                f"<item><title>{title}</title>"
                f"<link>{origin}/article/{number}</link>"
                f"<guid>{origin}/article/{number}</guid>"
                f"<description>原始摘要{number}，用于验证内容保持不变。</description>"
                f"<pubDate>Mon, 14 Dec 2026 12:00:00 +0000</pubDate></item>"
                for number, title in enumerate(TITLES, start=1)
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>阅读清单烟测订阅</title>"
                f"<link>{origin}/</link>{items}</channel></rss>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    try:
        feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
        feed_server.daemon_threads = True
        feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
        feed_thread.start()

        with tempfile.TemporaryDirectory(prefix="feedloom-reading-list-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            run_cli(database, "add", feed_url)
            run_cli(database, "update")

            initial_articles = Store(database).articles(limit=None)
            by_title = {article.get("title"): article for article in initial_articles}
            require(set(TITLES).issubset(by_title), "CLI 未抓取本地 RSS 的全部文章")
            article_id = str(by_title[TITLES[0]]["id"])
            original_content = article_content_snapshot(database)
            require(len(original_content) == 2, "本地 RSS 文章数量不正确")

            run_cli(database, "favorite", "add", article_id)
            cli_list = run_cli(database, "favorite", "list")
            require(TITLES[0] in cli_list, "CLI 收藏列表没有显示已加入的文章")
            require(TITLES[1] not in cli_list, "CLI 收藏列表包含未收藏文章")

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            require(favorite_titles(base_url) == [TITLES[0]], "网页收藏筛选结果不正确")

            _stop_web(web_process)
            web_process = None
            reopened = Store(database).get_article(article_id)
            require(reopened is not None and reopened.get("is_favorite") is True,
                    "重新打开 Store 后没有恢复已加入的文章")
            require(article_content_snapshot(database) == original_content,
                    "加入阅读清单后文章原始内容发生变化")

            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            require(favorite_titles(base_url) == [TITLES[0]], "应用重启后收藏筛选未恢复")

            run_cli(database, "favorite", "remove", article_id)
            require(not favorite_titles(base_url), "移除文章后网页收藏筛选仍有结果")
            cli_list = run_cli(database, "favorite", "list")
            require(all(title not in cli_list for title in TITLES),
                    "CLI 移除文章后收藏列表仍有文章")
            removed = Store(database).get_article(article_id)
            require(removed is not None and removed.get("is_favorite") is False,
                    "移除后重新打开 Store 仍读取到已收藏状态")
            require(article_content_snapshot(database) == original_content,
                    "移除阅读清单文章后原始内容发生变化")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print("阅读清单冒烟验证通过：收藏、筛选、重启持久化、移除及文章内容均已核对。")


if __name__ == "__main__":
    run()
