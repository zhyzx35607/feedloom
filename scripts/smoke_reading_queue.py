#!/usr/bin/env python3
"""Smoke-test the reading queue through the real CLI and web application."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import quote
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


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    """Send a JSON request and include a useful response body on HTTP errors."""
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
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            items = "".join(
                f"<item><title>队列文章{number}</title>"
                f"<link>{origin}/article/{number}</link>"
                f"<description>第{number}篇用于连续阅读验证。</description>"
                f"<pubDate>Thu, {number:02d} Dec 2026 12:00:00 +0000</pubDate></item>"
                for number in (1, 2, 3)
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>稍后阅读验证订阅</title>"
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

        temp_root = os.environ.get("TMPDIR") or "/tmp"
        with tempfile.TemporaryDirectory(
            prefix="feedloom-queue-smoke-", dir=temp_root
        ) as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"

            run_cli(database, "add", feed_url)
            run_cli(database, "update")
            listed = run_cli(database, "articles")
            for number in (1, 2, 3):
                require(f"队列文章{number}" in listed, f"CLI 文章列表缺少队列文章{number}")

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            page = _request(base_url).decode("utf-8")
            for label in ("稍后阅读", "加入稍后阅读", "上一篇", "下一篇", "读完并继续"):
                require(label in page, f"网页缺少稍后阅读入口：{label}")
            for reader_option in (
                "articles:window.currentArticles",
                "onNavigate:navigateArticle",
                "queueItems:article.in_queue?queueOrder:[]",
                "onQueueNavigate:navigateQueue",
            ):
                require(reader_option in page, f"网页缺少连续阅读逻辑：{reader_option}")

            articles = request_json(base_url, "/api/articles").get("articles", [])
            by_title = {article.get("title"): article for article in articles}
            ids = []
            for number in (1, 2, 3):
                article = by_title.get(f"队列文章{number}")
                require(article is not None, f"网页文章接口缺少队列文章{number}")
                ids.append(article["id"])

            for article_id in ids:
                response = request_json(
                    base_url,
                    "/api/queue",
                    "POST",
                    {"article_id": article_id, "topic": "连续阅读"},
                )
                require(response.get("article", {}).get("id") == article_id,
                        f"文章未加入阅读清单：{article_id}")

            queue = request_json(base_url, "/api/queue?topic=%E8%BF%9E%E7%BB%AD%E9%98%85%E8%AF%BB")
            require([item.get("id") for item in queue.get("articles", [])] == ids,
                    "主题筛选未返回加入队列的三篇文章")
            unread = request_json(
                base_url, "/api/queue?topic=%E8%BF%9E%E7%BB%AD%E9%98%85%E8%AF%BB&unread=1"
            )
            require(len(unread.get("articles", [])) == 3, "未读筛选未返回三篇文章")

            # Verify removal without changing the final order used by the reading flow.
            remove_path = "/api/queue?article_id=" + quote(ids[1], safe="")
            require(request_json(base_url, remove_path, "DELETE").get("ok") is True,
                    "阅读清单删除接口未确认删除")
            after_remove = request_json(base_url, "/api/queue").get("articles", [])
            require([item.get("id") for item in after_remove] == [ids[0], ids[2]],
                    "删除文章后阅读清单顺序不正确")
            request_json(
                base_url,
                "/api/queue",
                "POST",
                {"article_id": ids[1], "topic": "连续阅读"},
            )

            request_json(
                base_url,
                "/api/queue/reorder",
                "POST",
                {"article_id": ids[2], "position": 1},
            )
            expected_order = [ids[2], ids[0], ids[1]]
            queue = request_json(base_url, "/api/queue").get("articles", [])
            require([item.get("id") for item in queue] == expected_order,
                    "调整阅读顺序后队列顺序不正确")
            require([item.get("position") for item in queue] == [1, 2, 3],
                    "调整阅读顺序后位置编号不连续")

            current_id: str | None = expected_order[0]
            for index, article_id in enumerate(expected_order):
                require(current_id == article_id, "连续阅读没有按队列顺序前进")
                result = request_json(
                    base_url, "/api/queue/read", "POST", {"article_id": current_id}
                )
                next_id = expected_order[index + 1] if index + 1 < len(expected_order) else None
                require(result.get("next_article_id") == next_id,
                        "读完并继续没有返回下一篇文章")
                current_id = next_id
                current = request_json(base_url, "/api/queue").get("articles", [])
                require([item.get("id") for item in current] == expected_order,
                        "阅读后队列顺序发生变化")
                require(
                    [bool(item.get("read_at")) for item in current]
                    == [position <= index for position in range(3)],
                    "连续阅读后的已读状态不正确",
                )

            _stop_web(web_process)
            web_process = None
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            restored = request_json(base_url, "/api/queue").get("articles", [])
            require([item.get("id") for item in restored] == expected_order,
                    "网页重启后没有恢复阅读顺序")
            require(all(item.get("read_at") for item in restored),
                    "网页重启后没有恢复已读状态")

            cli_queue = run_cli(database, "queue", "list")
            positions = [cli_queue.index(f"{index}. [已读]") for index in (1, 2, 3)]
            require(positions == sorted(positions), "CLI 阅读清单输出顺序不正确")
            markdown = _request(base_url + "/queue.md").decode("utf-8")
            require("连续阅读" in markdown and all(f"队列文章{n}" in markdown for n in (1, 2, 3)),
                    "Markdown 阅读清单缺少队列文章")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print("稍后阅读队列冒烟验证通过：加入、删除、排序、连续阅读和重启持久化均已核对。")


if __name__ == "__main__":
    run()
