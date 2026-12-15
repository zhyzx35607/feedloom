#!/usr/bin/env python3
"""Smoke-test article read filters against a local RSS feed and real app."""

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


TITLES = ("未读筛选文章甲", "未读筛选文章乙", "未读筛选文章丙")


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


def filtered_titles(base_url: str, status: str) -> set[str]:
    articles = request_json(base_url, f"/api/articles?read={status}").get("articles", [])
    return {article.get("title", "") for article in articles}


def cli_titles(database: Path, status: str) -> set[str]:
    output = run_cli(database, "articles", "--status", status)
    return {title for title in TITLES if f"] {title}（" in output}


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
                f"<item><title>{title}</title>"
                f"<link>{origin}/article/{index}</link>"
                f"<description>用于已读和未读筛选验证。</description>"
                f"<pubDate>Tue, 15 Dec 2026 12:00:00 +0000</pubDate></item>"
                for index, title in enumerate(TITLES, 1)
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>未读筛选验证订阅</title>"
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
            prefix="feedloom-unread-articles-smoke-", dir=temp_root
        ) as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            run_cli(database, "add", feed_url)
            run_cli(database, "update")
            fetched = run_cli(database, "articles")
            for title in TITLES:
                require(title in fetched, f"真实 CLI 未抓取本地 RSS 文章：{title}")
            require(cli_titles(database, "read") == set(),
                    "初始 CLI 已读筛选应为空")
            require(cli_titles(database, "unread") == set(TITLES),
                    "初始 CLI 未读筛选未返回全部文章")

            articles = run_cli(database, "articles", "--status", "unread")
            article_ids = {
                title: next(
                    line.split("]", 1)[0][1:]
                    for line in articles.splitlines()
                    if f"] {title}（未读）" in line
                )
                for title in TITLES
            }
            first_id = article_ids[TITLES[0]]
            run_cli(database, "article", "read", first_id)
            require(cli_titles(database, "read") == {TITLES[0]},
                    "CLI 标记已读后筛选结果不正确")
            require(cli_titles(database, "unread") == set(TITLES[1:]),
                    "CLI 标记已读后未读筛选结果不正确")
            run_cli(database, "article", "unread", first_id)
            require(cli_titles(database, "read") == set(),
                    "CLI 标记未读后已读筛选仍包含文章")
            require(cli_titles(database, "unread") == set(TITLES),
                    "CLI 标记未读后未读筛选未恢复全部文章")

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            page = _request(base_url).decode("utf-8")
            require('id="articleReadFilter"' in page,
                    "网页文章列表缺少阅读状态筛选控件")
            require('value="unread"' in page and 'params.set(\'read\',readFilter)' in page,
                    "网页文章列表未连接未读筛选查询")

            all_articles = request_json(base_url, "/api/articles").get("articles", [])
            by_title = {article.get("title"): article for article in all_articles}
            require(set(TITLES).issubset(by_title), "网页文章接口未返回全部本地 RSS 文章")
            article_ids = {title: by_title[title]["id"] for title in TITLES}
            require(filtered_titles(base_url, "read") == set(), "初始已读筛选应为空")
            require(filtered_titles(base_url, "unread") == set(TITLES),
                    "初始未读筛选未返回全部文章")

            first_id = article_ids[TITLES[0]]
            second_id = article_ids[TITLES[1]]
            for article_id in (first_id,):
                result = request_json(
                    base_url, "/api/digest/read", "POST", {"article_id": article_id}
                )
                require(result.get("ok") is True, "网页标记已读操作未生效")
            require(filtered_titles(base_url, "read") == {TITLES[0]},
                    "已读筛选未只返回刚标记已读的文章")
            require(filtered_titles(base_url, "unread") == set(TITLES[1:]),
                    "标记已读后未读筛选结果不正确")

            result = request_json(
                base_url, "/api/digest/unread", "POST", {"article_id": first_id}
            )
            require(result.get("ok") is True, "网页标记未读操作未生效")
            require(filtered_titles(base_url, "read") == set(),
                    "标记未读后已读筛选仍包含文章")
            require(filtered_titles(base_url, "unread") == set(TITLES),
                    "标记未读后未读筛选未恢复全部文章")

            for article_id in (first_id, second_id):
                result = request_json(
                    base_url, "/api/digest/read", "POST", {"article_id": article_id}
                )
                require(result.get("ok") is True, "网页标记已读操作未生效")
            result = request_json(
                base_url, "/api/digest/unread", "POST", {"article_id": second_id}
            )
            require(result.get("ok") is True, "网页标记未读操作未生效")
            require(filtered_titles(base_url, "read") == {TITLES[0]},
                    "最终已读筛选结果不正确")
            require(filtered_titles(base_url, "unread") == set(TITLES[1:]),
                    "最终未读筛选结果不正确")

            _stop_web(web_process)
            web_process = None
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            require(filtered_titles(base_url, "read") == {TITLES[0]},
                    "网页应用重启后已读状态未持久化")
            require(filtered_titles(base_url, "unread") == set(TITLES[1:]),
                    "网页应用重启后未读状态未持久化")

            require(cli_titles(database, "read") == {TITLES[0]},
                    "重启后 CLI 已读筛选结果不正确")
            require(cli_titles(database, "unread") == set(TITLES[1:]),
                    "重启后 CLI 未读筛选结果不正确")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print(
        "未读文章冒烟验证通过：本地 RSS 抓取、网页已读/未读操作与筛选、"
        "重启持久化及 CLI 状态筛选均已核对。"
    )


if __name__ == "__main__":
    run()
