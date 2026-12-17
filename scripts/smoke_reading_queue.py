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
    try:
        result = subprocess.run(
            [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            f"CLI 命令失败：{' '.join(arguments)}\n{error.stderr.strip()}"
        ) from error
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

            cli_added = run_cli(
                database, "queue", "add", ids[0], "--topic", "命令行验证"
            )
            require("已加入稍后阅读" in cli_added, "CLI 没有确认加入稍后阅读")
            cli_queue = run_cli(database, "queue", "list", "--topic", "命令行验证")
            require("队列文章1" in cli_queue, "CLI 阅读清单缺少刚加入的文章")
            require(
                f"{feed_url.rsplit('/', 1)[0]}/article/1" in cli_queue,
                "CLI 阅读清单没有显示原文链接",
            )
            cli_removed = run_cli(database, "queue", "remove", ids[0])
            require("已从阅读清单移除文章" in cli_removed, "CLI 没有确认移除文章")
            cli_queue = run_cli(database, "queue", "list")
            require("阅读清单为空" in cli_queue, "CLI 移除后清单仍包含文章")

            for article_id in ids:
                response = request_json(
                    base_url,
                    "/api/queue",
                    "POST",
                    {"article_id": article_id, "topic": "连续阅读"},
                )
                require(response.get("article", {}).get("id") == article_id,
                        f"文章未加入阅读清单：{article_id}")

            topic_query = quote("连续阅读", safe="")
            filtered_page = _request(
                base_url + f"/queue?topic={topic_query}&unread=1"
            ).decode("utf-8")
            require("共 3 篇" in filtered_page, "网页主题和未读筛选的文章数量不正确")
            require(
                'id="topic" name="topic" value="连续阅读"' in filtered_page,
                "网页主题筛选没有保留当前主题",
            )
            require(
                'name="unread" value="1" checked' in filtered_page,
                "网页未读筛选没有保持勾选状态",
            )
            require(
                ">移出稍后阅读</button>" in filtered_page,
                "网页清单没有显示移除按钮",
            )
            for number in (1, 2, 3):
                require(
                    f"队列文章{number}" in filtered_page,
                    f"网页筛选结果缺少队列文章{number}",
                )
                article_id = ids[number - 1]
                original_link = (
                    f"http://127.0.0.1:{feed_server.server_port}/article/{number}"
                )
                require(
                    "来源：稍后阅读验证订阅" in filtered_page,
                    f"网页清单没有显示队列文章{number}的来源",
                )
                require(
                    f'href="{original_link}"' in filtered_page,
                    f"网页清单没有显示队列文章{number}的原文链接",
                )
                require(
                    f'class="remove" data-article-id="{article_id}"' in filtered_page,
                    f"网页清单缺少队列文章{number}的移除入口",
                )
            empty_page = _request(
                base_url + f"/queue?topic={quote('不存在主题', safe='')}"
            ).decode("utf-8")
            require("当前没有符合条件的文章。" in empty_page,
                    "网页无结果主题筛选没有显示空状态")

            queue = request_json(base_url, f"/api/queue?topic={topic_query}")
            require([item.get("id") for item in queue.get("articles", [])] == ids,
                    "主题筛选未返回加入队列的三篇文章")
            unread = request_json(
                base_url, f"/api/queue?topic={topic_query}&unread=1"
            )
            require(len(unread.get("articles", [])) == 3, "未读筛选未返回三篇文章")

            markdown_path = Path(directory) / "queue-export.md"
            export_output = run_cli(
                database,
                "queue",
                "export",
                "--topic",
                "连续阅读",
                "--output",
                str(markdown_path),
            )
            require(markdown_path.is_file(), "CLI 阅读清单导出没有创建 Markdown 文件")
            exported_markdown = markdown_path.read_text(encoding="utf-8")
            require("阅读清单已导出" in export_output,
                    "CLI 阅读清单导出没有返回成功提示")
            require("## 连续阅读" in exported_markdown,
                    "CLI 导出的 Markdown 缺少阅读清单主题")
            for number in (1, 2, 3):
                require(f"### 队列文章{number}" in exported_markdown,
                        f"CLI 导出的 Markdown 缺少队列文章{number}")
                require(
                    f"第{number}篇用于连续阅读验证。" in exported_markdown,
                    f"CLI 导出的 Markdown 缺少队列文章{number}摘要",
                )
                require(
                    f"/article/{number}>" in exported_markdown,
                    f"CLI 导出的 Markdown 缺少队列文章{number}链接",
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

            remove_path = "/api/queue?article_id=" + quote(ids[1], safe="")
            require(request_json(base_url, remove_path, "DELETE").get("ok") is True,
                    "阅读清单删除接口未确认删除")
            after_remove = request_json(base_url, "/api/queue").get("articles", [])
            require([item.get("id") for item in after_remove] == [ids[2], ids[0]],
                    "重启后删除文章未从阅读清单移除或顺序不正确")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print(
        "稍后阅读队列冒烟验证通过：加入、筛选、Markdown 导出、删除、排序、"
        "连续阅读和重启持久化均已核对。"
    )


if __name__ == "__main__":
    run()
