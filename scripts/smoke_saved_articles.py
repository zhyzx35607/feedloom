#!/usr/bin/env python3
"""Smoke-test saved articles through a local RSS fixture, CLI, and web app."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import (  # noqa: E402
    _free_port,
    _request,
    _start_web,
    _stop_web,
    _wait_for_web,
)
from feedloom.store import Store  # noqa: E402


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


def run() -> None:
    web_process: subprocess.Popen | None = None
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            items = "".join(
                f"<item><title>收藏测试文章{number}</title>"
                f"<link>{origin}/article/{number}</link>"
                f"<description>用于收藏冒烟验证的文章{number}。</description>"
                f"<pubDate>Mon, 14 Dec 2026 12:00:00 +0000</pubDate></item>"
                for number in (1, 2, 3)
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>收藏冒烟验证订阅</title>"
                f"<link>{origin}/</link>{items}</channel></rss>"
            ).encode("utf-8")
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

        with tempfile.TemporaryDirectory(prefix="feedloom-saved-articles-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            run_cli(database, "add", feed_url)
            run_cli(database, "update")
            fetched = run_cli(database, "articles")
            for number in (1, 2, 3):
                require(
                    f"收藏测试文章{number}" in fetched,
                    f"真实 CLI 未抓取本地 RSS 文章{number}",
                )

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            page = _request(base_url).decode("utf-8")
            require("收藏" in page and "is_favorite" in page,
                    "网页文章列表缺少收藏控件")
            require("favorite=1" in page and "仅收藏" in page,
                    "网页文章列表缺少仅收藏筛选入口")

            articles = request_json(base_url, "/api/articles").get("articles", [])
            by_title = {article.get("title"): article for article in articles}
            titles = [f"收藏测试文章{number}" for number in (1, 2, 3)]
            require(set(titles).issubset(by_title), "网页文章接口未返回全部本地 RSS 文章")
            article_id = by_title[titles[0]]["id"]

            initial_favorites = request_json(base_url, "/api/articles?favorite=1").get("articles", [])
            require(not initial_favorites, "尚未收藏时仅收藏筛选应为空")
            added = request_json(
                base_url, f"/api/articles/{article_id}/favorite", "POST", {}
            )
            require(added.get("is_favorite") is True, "网页列表收藏操作未生效")
            favorites = request_json(base_url, "/api/articles?favorite=1").get("articles", [])
            require([article.get("id") for article in favorites] == [article_id],
                    "仅收藏筛选没有只返回已收藏文章")

            removed = request_json(
                base_url, f"/api/articles/{article_id}/favorite", "POST", {}
            )
            require(removed.get("is_favorite") is False, "网页列表取消收藏操作未生效")
            require(
                not request_json(base_url, "/api/articles?favorite=1").get("articles", []),
                "取消收藏后仅收藏筛选仍返回文章",
            )

            run_cli(database, "favorite", "add", article_id)
            cli_favorites = run_cli(database, "favorite", "list")
            require(titles[0] in cli_favorites, "CLI 收藏列表缺少已收藏文章")
            require(all(title not in cli_favorites for title in titles[1:]),
                    "CLI 收藏列表包含未收藏文章")
            run_cli(database, "favorite", "remove", article_id)
            cli_favorites = run_cli(database, "favorite", "list")
            require(all(title not in cli_favorites for title in titles),
                    "CLI 取消收藏后列表仍包含文章")

            run_cli(database, "favorite", "add", article_id)
            _stop_web(web_process)
            web_process = None

            reopened = Store(database).get_article(article_id)
            require(reopened is not None and reopened.get("is_favorite") is True,
                    "重新打开数据库后没有读取到收藏状态")

            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            restored = request_json(base_url, "/api/articles?favorite=1").get("articles", [])
            require([article.get("id") for article in restored] == [article_id],
                    "应用重启后网页没有恢复收藏文章")
            cli_favorites = run_cli(database, "favorite", "list")
            require(titles[0] in cli_favorites,
                    "应用重启后 CLI 没有读取到已持久化收藏")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print("收藏文章冒烟验证通过：本地 RSS 抓取、网页与 CLI 收藏/取消、筛选和重启持久化均已核对。")


if __name__ == "__main__":
    run()
