#!/usr/bin/env python3
"""Smoke-test date-filtered Markdown reading-list exports via CLI and web."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import (  # noqa: E402
    _free_port,
    _start_web,
    _stop_web,
    _wait_for_web,
)


DATE_FROM = "2026-12-10"
DATE_TO = "2026-12-12"
TOPIC = "日期范围验证"
FEED_TITLE = "阅读清单 Markdown 本地订阅"
ARTICLES = (
    ("范围外较早文章", "2026-12-09", "范围外较早摘要。", "outside-before"),
    ("范围起始文章", "2026-12-10", "起始日期文章摘要。", "range-start"),
    ("范围中间文章", "2026-12-11", "中间日期文章摘要。", "range-middle"),
    ("范围结束文章", "2026-12-12", "结束日期文章摘要。", "range-end"),
    ("范围外较晚文章", "2026-12-13", "范围外较晚摘要。", "outside-after"),
)
EXPECTED_ORDER = ("范围结束文章", "范围起始文章", "范围中间文章")
FULL_QUEUE_ORDER = (
    "范围结束文章",
    "范围外较早文章",
    "范围起始文章",
    "范围中间文章",
    "范围外较晚文章",
)
EXPECTED_STATUS = {
    title: "已读" if title == "范围起始文章" else "未读"
    for title, _published, _summary, _slug in ARTICLES
}
ARTICLE_BY_TITLE = {title: (published, summary, slug) for title, published, summary, slug in ARTICLES}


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


def request_markdown(url: str, context: str) -> str:
    try:
        with urlopen(url, timeout=5) as response:
            require(
                response.headers.get_content_type() == "text/markdown",
                f"{context} Content-Type 不正确：{response.headers.get('Content-Type')}",
            )
            require(
                response.headers.get_content_charset() == "utf-8",
                f"{context} 未声明 UTF-8 编码",
            )
            require(
                response.headers.get("Content-Disposition")
                == 'attachment; filename="feedloom-reading-queue.md"',
                f"{context}下载文件名响应头不正确：{response.headers.get('Content-Disposition')}",
            )
            return response.read().decode("utf-8")
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {url} 返回 HTTP {error.code}：{body}") from error


def configure_browser_tmpdir() -> None:
    if sys.platform not in {"linux", "darwin"}:
        return
    current_tmpdir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    if len(os.fsencode(current_tmpdir)) <= 48:
        return
    short_tmpdir = Path("/tmp")
    if not short_tmpdir.is_dir() or not os.access(short_tmpdir, os.W_OK):
        raise RuntimeError(
            f"Chromium 需要比 {current_tmpdir} 更短的临时路径；请设置 TMPDIR 为可写的短路径。"
        )
    os.environ["TMPDIR"] = str(short_tmpdir)
    tempfile.tempdir = None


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


def queue_snapshot(
    base_url: str, database: Path
) -> tuple[list[str], dict[str, str], bytes]:
    articles = request_json(base_url, "/api/queue").get("articles", [])
    return (
        [str(article.get("id")) for article in articles],
        {str(article.get("id")): str(article.get("read_at") or "") for article in articles},
        database.read_bytes(),
    )


def assert_markdown(
    markdown: str,
    origin: str,
    context: str,
    expected_order: tuple[str, ...] = EXPECTED_ORDER,
) -> None:
    require("# 阅读清单" in markdown, f"{context}缺少 Markdown 阅读清单标题")
    require(
        "原文链接未联网验证，如已失效，可按标题和来源查找。" in markdown,
        f"{context}缺少原文链接失效时的可读提示",
    )
    require(f"## {TOPIC}" in markdown, f"{context}缺少主题标题")
    heading_positions = []
    for title in expected_order:
        heading = f"### {title}"
        require(heading in markdown, f"{context}缺少范围内文章：{title}")
        heading_positions.append(markdown.index(heading))
        published, summary, slug = ARTICLE_BY_TITLE[title]
        section_start = markdown.index(heading)
        following_heading = re.search(r"\n#{2,3} ", markdown[section_start + len(heading) :])
        section_end = (
            section_start + len(heading) + following_heading.start()
            if following_heading
            else len(markdown)
        )
        section = markdown[section_start:section_end]
        require(f"- 来源：{FEED_TITLE}" in section, f"{context}的 {title} 缺少订阅来源")
        escaped_published = published.replace("-", r"\-")
        require(f"- 发布日期：{escaped_published}" in section,
                f"{context}的 {title} 缺少发布日期")
        require(f"- 摘要：{summary}" in section, f"{context}的 {title} 缺少摘要")
        require(
            f"- 原文链接：<{origin}/articles/{slug}>" in section,
            f"{context}的 {title} 缺少原文链接",
        )
        require(
            f"- 状态：{EXPECTED_STATUS[title]}" in section,
            f"{context}的 {title} 阅读状态不正确",
        )
    require(heading_positions == sorted(heading_positions), f"{context}未保留队列重排顺序")
    for title, _published, _summary, _slug in ARTICLES:
        if title not in expected_order:
            require(f"### {title}" not in markdown, f"{context}错误包含日期范围外文章：{title}")


def assert_empty_markdown(markdown: str, context: str) -> None:
    require("# 阅读清单" in markdown, f"{context}缺少 Markdown 标题")
    require("目前没有符合条件的文章。" in markdown, f"{context}没有说明无符合条件的文章")
    require("### " not in markdown, f"{context}不应包含文章")


def run() -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包及 Chromium。") from error
    configure_browser_tmpdir()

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
                f"<link>{origin}/articles/{slug}</link>"
                f"<description>{summary}</description>"
                f"<pubDate>{format_datetime(datetime.fromisoformat(published).replace(tzinfo=timezone.utc))}</pubDate></item>"
                for title, published, summary, slug in ARTICLES
            )
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>{FEED_TITLE}</title>"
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

        temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
        with tempfile.TemporaryDirectory(
            prefix="feedloom-reading-list-markdown-smoke-", dir=temp_root
        ) as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            run_cli(database, "add", feed_url)
            run_cli(database, "update")
            listed = run_cli(database, "articles")
            for title, _published, _summary, _slug in ARTICLES:
                require(title in listed, f"CLI 未抓取本地 RSS 文章：{title}")

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            api_articles = request_json(base_url, "/api/articles").get("articles", [])
            by_title = {article.get("title"): article for article in api_articles}
            ids: dict[str, str] = {}
            for title, _published, _summary, _slug in ARTICLES:
                article = by_title.get(title)
                require(article is not None, f"网页文章接口缺少本地 RSS 文章：{title}")
                ids[title] = article["id"]
                added = request_json(
                    base_url,
                    "/api/queue",
                    "POST",
                    {"article_id": article["id"], "topic": TOPIC},
                )
                require(
                    added.get("article", {}).get("id") == article["id"],
                    f"网页未能将文章加入阅读清单：{title}",
                )

            run_cli(database, "queue", "read", ids["范围起始文章"])
            expected_queue_order = [ids[title] for title in FULL_QUEUE_ORDER]
            reordered = request_json(
                base_url,
                "/api/queue/reorder",
                "POST",
                {"article_id": ids["范围结束文章"], "position": 1},
            )
            require(
                [article.get("id") for article in reordered.get("articles", [])]
                == expected_queue_order,
                "网页阅读清单未能调整文章顺序",
            )

            initial_queue = request_json(base_url, "/api/queue").get("articles", [])
            require(
                [article.get("id") for article in initial_queue] == expected_queue_order,
                "网页阅读清单没有保留重排后的完整队列顺序",
            )
            state_before_export = queue_snapshot(base_url, database)

            markdown_path = Path(directory) / "reading-list.md"
            cli_output = run_cli(
                database,
                "queue",
                "export",
                "--topic",
                TOPIC,
                "--date-from",
                DATE_FROM,
                "--date-to",
                DATE_TO,
                "--output",
                str(markdown_path),
            )
            require("阅读清单已导出" in cli_output, "CLI 导出没有返回成功提示")
            require(markdown_path.is_file(), "CLI 导出没有创建 Markdown 文件")
            cli_markdown = markdown_path.read_text(encoding="utf-8")
            origin = f"http://127.0.0.1:{feed_server.server_port}"
            assert_markdown(cli_markdown, origin, "CLI 导出")
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "CLI Markdown 导出改变了队列顺序、文章已读状态或数据库内容",
            )

            web_query = urlencode(
                {"topic": TOPIC, "date_from": DATE_FROM, "date_to": DATE_TO}
            )
            web_markdown = request_markdown(f"{base_url}/queue.md?{web_query}", "网页导出")
            assert_markdown(web_markdown, origin, "网页导出")
            require(web_markdown == cli_markdown, "CLI 与网页日期范围导出结果不一致")
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "网页 Markdown 导出改变了队列顺序、文章已读状态或数据库内容",
            )

            browser_markdown_path = Path(directory) / "browser-reading-list.md"
            with sync_playwright() as playwright:
                executable = Path(
                    os.environ.get(
                        "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                        playwright.chromium.executable_path,
                    )
                )
                require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
                browser = playwright.chromium.launch(
                    headless=True,
                    executable_path=str(executable),
                )
                try:
                    context = browser.new_context(accept_downloads=True)
                    page = context.new_page()
                    page.route(
                        base_url + "/favicon.ico",
                        lambda route: route.fulfill(status=204, body=""),
                    )
                    page.goto(base_url + "/", wait_until="networkidle")
                    page.locator("#queueTab").click()
                    page.wait_for_function(
                        "topic => Array.from(document.querySelector('#queueTopic').options)"
                        ".some(option => option.value === topic)",
                        arg=TOPIC,
                    )
                    page.locator("#queueTopic").select_option(TOPIC)
                    page.locator("#queueDateFrom").fill(DATE_FROM)
                    page.locator("#queueDateTo").fill(DATE_TO)
                    expected_browser_href = f"/queue.md?{web_query}"
                    page.wait_for_function(
                        "expected => document.querySelector('#queueExport').getAttribute('href') === expected",
                        arg=expected_browser_href,
                    )
                    with page.expect_download() as download_info:
                        page.locator("#queueExport").click()
                    download = download_info.value
                    require(
                        download.suggested_filename == "feedloom-reading-queue.md",
                        f"浏览器 Markdown 下载文件名错误：{download.suggested_filename}",
                    )
                    download.save_as(browser_markdown_path)
                    require(download.failure() is None, "浏览器 Markdown 下载失败")
                    browser_markdown = browser_markdown_path.read_text(encoding="utf-8")
                    assert_markdown(browser_markdown, origin, "浏览器导出")
                    require(
                        browser_markdown == cli_markdown,
                        "浏览器下载的 Markdown 与 CLI 日期范围导出结果不一致",
                    )
                    context.close()
                finally:
                    browser.close()
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "浏览器 Markdown 下载改变了队列顺序、文章已读状态或数据库内容",
            )

            full_markdown_path = Path(directory) / "full-reading-list.md"
            run_cli(database, "queue", "export", "--output", str(full_markdown_path))
            full_markdown = full_markdown_path.read_text(encoding="utf-8")
            assert_markdown(full_markdown, origin, "CLI 默认导出", FULL_QUEUE_ORDER)
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "CLI 默认导出改变了队列顺序、文章已读状态或数据库内容",
            )
            default_web_markdown = request_markdown(f"{base_url}/queue.md", "网页默认导出")
            assert_markdown(default_web_markdown, origin, "网页默认导出", FULL_QUEUE_ORDER)
            require(default_web_markdown == full_markdown, "CLI 与网页默认导出结果不一致")
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "网页默认导出改变了队列顺序、文章已读状态或数据库内容",
            )

            empty_path = Path(directory) / "empty-reading-list.md"
            run_cli(
                database,
                "queue",
                "export",
                "--date-from",
                "2030-01-01",
                "--date-to",
                "2030-01-02",
                "--output",
                str(empty_path),
            )
            empty_markdown = empty_path.read_text(encoding="utf-8")
            assert_empty_markdown(empty_markdown, "日期无匹配导出")
            require(
                queue_snapshot(base_url, database) == state_before_export,
                "空结果 Markdown 导出改变了队列顺序、文章已读状态或数据库内容",
            )

            for article_id in expected_queue_order:
                run_cli(database, "queue", "remove", article_id)
            empty_state = queue_snapshot(base_url, database)
            require(not empty_state[0], "清空阅读清单后网页仍然返回队列文章")
            empty_queue_path = Path(directory) / "empty-queue.md"
            run_cli(database, "queue", "export", "--output", str(empty_queue_path))
            empty_queue_markdown = empty_queue_path.read_text(encoding="utf-8")
            assert_empty_markdown(empty_queue_markdown, "CLI 空阅读清单导出")
            require(
                queue_snapshot(base_url, database) == empty_state,
                "CLI 空阅读清单导出改变了数据库内容",
            )
            empty_web_markdown = request_markdown(f"{base_url}/queue.md", "网页空阅读清单导出")
            assert_empty_markdown(empty_web_markdown, "网页空阅读清单导出")
            require(
                empty_web_markdown == empty_queue_markdown,
                "CLI 与网页空阅读清单导出结果不一致",
            )
            require(
                queue_snapshot(base_url, database) == empty_state,
                "网页空阅读清单导出改变了数据库内容",
            )
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print(
        "Markdown 阅读清单冒烟验证通过：本地 RSS、队列重排、CLI/网页默认与日期范围导出、"
        "真实浏览器下载、HTTP 响应头、文件回读、文章元数据与状态、数据库字节不变、"
        "日期无匹配及真正空清单均已核对。"
    )


if __name__ == "__main__":
    run()
