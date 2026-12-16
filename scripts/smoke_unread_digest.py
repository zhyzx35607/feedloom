#!/usr/bin/env python3
"""Smoke-test the unread digest CLI with local RSS feeds and a temporary database."""

from __future__ import annotations

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


FEEDS = (
    {
        "path": "/source-a.xml",
        "title": "Unread Digest Source A",
        "articles": (
            ("alpha", "Unread Digest Alpha", "Tue, 15 Dec 2026 12:00:00 +0000"),
            ("gamma", "Unread Digest Gamma", "Mon, 14 Dec 2026 12:00:00 +0000"),
        ),
    },
    {
        "path": "/source-b.xml",
        "title": "Unread Digest Source B",
        "articles": (
            ("beta", "Unread Digest Beta", "Sun, 13 Dec 2026 12:00:00 +0000"),
            ("read-sentinel", "Unread Digest Read Sentinel", "Sat, 12 Dec 2026 12:00:00 +0000"),
        ),
    },
)
UNREAD_ARTICLES = (
    ("Unread Digest Alpha", "2026-12-15", "alpha"),
    ("Unread Digest Gamma", "2026-12-14", "gamma"),
    ("Unread Digest Beta", "2026-12-13", "beta"),
)
READ_SENTINEL = "Unread Digest Read Sentinel"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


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


def article_id_for_title(output: str, title: str) -> str:
    for line in output.splitlines():
        if f"] {title}（未读）" in line:
            return line.split("]", 1)[0].removeprefix("[")
    raise RuntimeError(f"CLI 未列出预期未读文章：{title}")


def run() -> None:
    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            feed = next((item for item in FEEDS if item["path"] == self.path), None)
            if feed is None:
                self.send_error(404)
                return

            origin = f"http://127.0.0.1:{self.server.server_port}"
            items = "".join(
                f"<item><title>{escape(title)}</title>"
                f"<link>{origin}/articles/{slug}</link>"
                f"<description>{escape(title)} smoke-test article.</description>"
                f"<pubDate>{published}</pubDate></item>"
                for slug, title, published in feed["articles"]
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>{escape(feed['title'])}</title>"
                f"<link>{origin}/</link>{items}</channel></rss>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    feed_server.daemon_threads = True
    feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
    feed_thread.start()

    try:
        with tempfile.TemporaryDirectory(prefix="feedloom-unread-digest-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            origin = f"http://127.0.0.1:{feed_server.server_port}"
            for feed in FEEDS:
                run_cli(database, "add", f"{origin}{feed['path']}")
            run_cli(database, "update")

            articles_output = run_cli(database, "articles", "--status", "unread")
            require(READ_SENTINEL in articles_output, "已读哨兵在标记已读前未被抓取")
            sentinel_id = article_id_for_title(articles_output, READ_SENTINEL)
            run_cli(database, "article", "read", sentinel_id)

            terminal_digest = run_cli(database, "unread")
            markdown_path = Path(directory) / "unread-digest.md"
            run_cli(database, "unread", "--output", str(markdown_path))
            exported_digest = markdown_path.read_text(encoding="utf-8")

            require(terminal_digest == exported_digest, "终端摘要与 Markdown 导出内容不一致")
            require("> 共 3 篇 · 2 个来源" in terminal_digest,
                    "未读摘要的文章数或来源数不正确")
            for source_title in (FEEDS[0]["title"], FEEDS[1]["title"]):
                require(terminal_digest.count(f"## {source_title}") == 1,
                        f"摘要没有按来源恰好分组：{source_title}")
            require(READ_SENTINEL not in terminal_digest,
                    "摘要仍包含已标记为已读的哨兵文章")

            for title, published_date, slug in UNREAD_ARTICLES:
                link = f"{origin}/articles/{slug}"
                markdown_date = published_date.replace("-", r"\-")
                require(f"### {title}" in terminal_digest,
                        f"摘要未包含未读文章：{title}")
                require(f"- 发布时间：{markdown_date}" in terminal_digest,
                        f"Markdown 未导出文章发布日期：{title}")
                require(f"- 原文链接：[打开原文](<{link}>)" in terminal_digest,
                        f"Markdown 未导出正确原文链接：{title}")

    finally:
        feed_server.shutdown()
        feed_server.server_close()
        feed_thread.join(timeout=2)

    print("Unread digest smoke passed: source grouping, unread filtering, dates, and links.")


if __name__ == "__main__":
    run()
