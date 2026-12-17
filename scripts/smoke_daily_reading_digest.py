#!/usr/bin/env python3
"""Smoke-test the publication-date reading digest through the real CLI."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from email.utils import format_datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SELECTED_DAY = date.today() - timedelta(days=2)
OTHER_DAY = SELECTED_DAY - timedelta(days=1)
EMPTY_DAY = SELECTED_DAY + timedelta(days=1)
READ_TITLE = "Daily Reading Solar Storage"
OTHER_TITLE = "Daily Reading Earlier River Survey"
FEEDS = (
    {
        "path": "/source-a.xml",
        "title": "Daily Reading Source A",
        "articles": (
            {
                "slug": "solar-storage",
                "title": READ_TITLE,
                "summary": "A neighborhood solar pilot stored daytime electricity for evening use. Its report compares battery capacity and household demand.",
                "day": SELECTED_DAY,
            },
            {
                "slug": "transit-data",
                "title": "Daily Reading Transit Data",
                "summary": "A transit team published bus arrival measurements. The dataset helps riders compare scheduled and actual waiting times.",
                "day": SELECTED_DAY,
            },
        ),
    },
    {
        "path": "/source-b.xml",
        "title": "Daily Reading Source B",
        "articles": (
            {
                "slug": "community-libraries",
                "title": "Daily Reading Community Libraries",
                "summary": "Community libraries extended their evening opening hours. A local survey records how students use the additional study space.",
                "day": SELECTED_DAY,
            },
            {
                "slug": "earlier-river-survey",
                "title": OTHER_TITLE,
                "summary": "An earlier river survey recorded water levels after rainfall. This article belongs to a different publication day.",
                "day": OTHER_DAY,
            },
        ),
    },
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> str:
    environment = os.environ.copy()
    environment.pop("FEEDLOOM_SUMMARY_MODEL", None)
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == 0,
        f"CLI {' '.join(arguments)} 失败，退出码 {result.returncode}\n"
        f"{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result.stdout


def article_id_for_title(output: str, title: str) -> str:
    for line in output.splitlines():
        if f"] {title}（未读）" in line:
            return line.split("]", 1)[0].removeprefix("[")
    raise RuntimeError(f"CLI 未列出预期未读文章：{title}")


def run() -> None:
    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            origin = f"http://127.0.0.1:{self.server.server_port}"
            feed = next((item for item in FEEDS if item["path"] == self.path), None)
            article = next(
                (
                    item
                    for source in FEEDS
                    for item in source["articles"]
                    if self.path == f"/articles/{item['slug']}"
                ),
                None,
            )
            if feed is not None:
                items = "".join(
                    f"<item><title>{escape(item['title'])}</title>"
                    f"<link>{origin}/articles/{item['slug']}</link>"
                    f"<description>{escape(item['summary'])}</description>"
                    f"<pubDate>{format_datetime(datetime.combine(item['day'], time(12), timezone.utc))}</pubDate>"
                    "</item>"
                    for item in feed["articles"]
                )
                body = (
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    f"<rss version='2.0'><channel><title>{escape(feed['title'])}</title>"
                    f"<link>{origin}/</link>{items}</channel></rss>"
                ).encode("utf-8")
                content_type = "application/rss+xml; charset=utf-8"
            elif article is not None:
                body = (
                    "<!doctype html><html><head>"
                    f"<title>{escape(article['title'])}</title></head><body>"
                    f"<h1>{escape(article['title'])}</h1>"
                    f"<p>{escape(article['summary'])}</p></body></html>"
                ).encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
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
        with tempfile.TemporaryDirectory(prefix="feedloom-daily-reading-digest-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            origin = f"http://127.0.0.1:{feed_server.server_port}"
            for feed in FEEDS:
                run_cli(database, "add", f"{origin}{feed['path']}")
            run_cli(database, "update")

            unread_articles = run_cli(database, "articles", "--status", "unread")
            read_id = article_id_for_title(unread_articles, READ_TITLE)
            run_cli(database, "article", "read", read_id)
            article_state = run_cli(database, "articles", "--status", "all")
            require(f"] {READ_TITLE}（已读）" in article_state, "CLI 未将指定文章标记为已读")
            database_state = database.read_bytes()

            arguments = ("digest", "--date", SELECTED_DAY.isoformat(), "--all", "--group-by", "source")
            terminal_digest = run_cli(database, *arguments)
            require(
                f"# 每日阅读简报 · {SELECTED_DAY.isoformat()}\n" in terminal_digest,
                "简报标题或指定发布日期不正确",
            )
            require("> 共 3 篇 · 本地摘录" in terminal_digest, "简报未包含指定日期的三篇文章")
            require(OTHER_TITLE not in terminal_digest, "简报包含了其他发布日期的文章")
            require(terminal_digest.count("\n## ") == 2, "简报没有按两个来源分组")
            for feed in FEEDS:
                heading = f"## {feed['title']}\n"
                require(terminal_digest.count(heading) == 1, f"简报来源分组不正确：{feed['title']}")
                section = terminal_digest.split(heading, 1)[1].split("\n## ", 1)[0]
                for article in feed["articles"]:
                    if article["day"] != SELECTED_DAY:
                        continue
                    title = article["title"]
                    link = f"{origin}/articles/{article['slug']}"
                    require(f"### {title}\n" in section, f"来源分组缺少文章：{title}")
                    require(article["summary"] in section, f"简报缺少有意义的摘要：{title}")
                    require(f"- 原文：<{link}>" in section, f"简报缺少原文链接：{title}")
                    with urlopen(link, timeout=5) as response:
                        require(response.status == 200, f"原文链接无法打开：{link}")
                        require(title in response.read().decode("utf-8"), f"原文链接内容不匹配：{link}")

            unread_digest = run_cli(
                database, "digest", "--date", SELECTED_DAY.isoformat(), "--group-by", "source"
            )
            require(READ_TITLE in terminal_digest, "--all 未包含已读文章")
            require(READ_TITLE not in unread_digest, "普通摘要未排除已读文章")
            require(OTHER_TITLE not in unread_digest, "普通摘要包含了其他发布日期的文章")
            require("> 共 2 篇" in unread_digest, "普通摘要未保留指定日期的两篇未读文章")
            for feed in FEEDS:
                for article in feed["articles"]:
                    if article["day"] == SELECTED_DAY and article["title"] != READ_TITLE:
                        require(article["title"] in unread_digest, "普通摘要遗漏了指定日期的未读文章")

            markdown_path = Path(directory) / "exports" / "daily-reading-digest.md"
            run_cli(database, *arguments, "--output", str(markdown_path))
            require(
                markdown_path.read_text(encoding="utf-8") == terminal_digest,
                "终端简报与 Markdown 导出内容不一致",
            )
            empty_digest = run_cli(
                database, "digest", "--date", EMPTY_DAY.isoformat(), "--all", "--group-by", "source"
            )
            require(
                f"{EMPTY_DAY.isoformat()} 没有符合条件的文章。" in empty_digest,
                "空日期简报没有给出明确的日期与空结果提示",
            )
            require("> 共 0 篇" in empty_digest, "空日期简报的文章数量不为零")
            require(
                run_cli(database, "articles", "--status", "all") == article_state,
                "生成简报改变了文章列表或已读状态",
            )
            require(database.read_bytes() == database_state, "生成简报修改了数据库内容")
    finally:
        feed_server.shutdown()
        feed_server.server_close()
        feed_thread.join(timeout=2)

    print(
        "Daily reading digest smoke passed: publication date, source groups, read/unread inclusion, "
        "summaries, links, Markdown export, and unchanged state."
    )


if __name__ == "__main__":
    run()
