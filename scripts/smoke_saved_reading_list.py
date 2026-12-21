#!/usr/bin/env python3
"""Smoke-test that favorites preserve article read state in the CLI and web UI."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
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
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
MAX_BROWSER_TMPDIR_BYTES = 48
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web  # noqa: E402
from feedloom.store import Store  # noqa: E402


FEED_TITLE = "已读收藏冒烟订阅"
READ_TITLE = "已读收藏冒烟文章"
UNREAD_TITLE = "普通未读冒烟文章"
ARTICLE_TITLES = {READ_TITLE, UNREAD_TITLE}
PUBLISHED_AT = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def configure_browser_tmpdir() -> tuple[int | None, str]:
    current_tmpdir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    if sys.platform != "linux" or len(os.fsencode(current_tmpdir)) <= MAX_BROWSER_TMPDIR_BYTES:
        return None, str(current_tmpdir)

    descriptor = os.open(current_tmpdir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    alias = f"/proc/{os.getpid()}/fd/{descriptor}"
    if len(os.fsencode(alias)) > MAX_BROWSER_TMPDIR_BYTES or not Path(alias).is_dir():
        os.close(descriptor)
        raise RuntimeError("无法为 Chromium 创建指向 TMPDIR 的短路径别名。")
    return descriptor, alias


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


def article_map(base_url: str, query: str = "") -> dict[str, dict]:
    suffix = f"?{query}" if query else ""
    articles = request_json(base_url, f"/api/articles{suffix}").get("articles", [])
    return {str(article.get("id", "")): article for article in articles}


def verify_read_filters(
    base_url: str,
    read_id: str,
    unread_id: str,
    original_read_at: str,
    phase: str,
) -> None:
    all_articles = article_map(base_url)
    require(set(all_articles) == {read_id, unread_id}, f"{phase}文章集合不正确")
    require(
        all_articles[read_id].get("read_at") == original_read_at,
        f"{phase}已读文章的 read_at 发生变化",
    )
    require(not all_articles[unread_id].get("read_at"), f"{phase}未读文章意外变为已读")

    read_articles = article_map(base_url, "read=read")
    unread_articles = article_map(base_url, "read=unread")
    require(set(read_articles) == {read_id}, f"{phase}?read=read 结果不正确")
    require(set(unread_articles) == {unread_id}, f"{phase}?read=unread 结果不正确")
    require(
        read_articles[read_id].get("read_at") == original_read_at,
        f"{phase}?read=read 未保留原 read_at",
    )
    require(
        not unread_articles[unread_id].get("read_at"),
        f"{phase}?read=unread 包含带 read_at 的文章",
    )


def wait_for_card_ids(page, expected_ids: set[str]) -> None:
    page.wait_for_function(
        "expected => JSON.stringify([...document.querySelectorAll('#articles .article')]"
        ".map(card => card.dataset.articleId).sort()) === JSON.stringify([...expected].sort())",
        arg=sorted(expected_ids),
    )


def verify_browser_filters(base_url: str, read_id: str, unread_id: str) -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False

    browser_tmpdir_fd, browser_tmpdir = configure_browser_tmpdir()
    try:
        with sync_playwright() as playwright_context:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                    playwright_context.chromium.executable_path,
                )
            )
            if not executable.is_file():
                return False
            browser = playwright_context.chromium.launch(
                headless=True,
                executable_path=str(executable),
                env={**os.environ, "TMPDIR": browser_tmpdir},
            )

            try:
                page = browser.new_page(viewport={"width": 1365, "height": 1000})
                page.goto(base_url + "/", wait_until="domcontentloaded")
                page.locator("#articlesTab").click()
                wait_for_card_ids(page, {read_id, unread_id})

                page.locator("#articleReadFilter").select_option("read")
                wait_for_card_ids(page, {read_id})
                read_card = page.locator(f'#articles .article[data-article-id="{read_id}"]')
                require(read_card.locator(".article-read-status").inner_text() == "已读",
                        "浏览器已读筛选卡片状态不正确")

                page.locator("#articleFavoriteFilter").select_option("favorite=1")
                wait_for_card_ids(page, {read_id})
                require(
                    read_card.locator('button[data-action="favorite"]').get_attribute(
                        "aria-pressed"
                    )
                    == "true",
                    "浏览器收藏筛选没有显示收藏状态",
                )

                page.locator("#articleReadFilter").select_option("unread")
                wait_for_card_ids(page, set())

                page.locator("#articleFavoriteFilter").select_option("")
                page.locator("#articleReadFilter").select_option("unread")
                wait_for_card_ids(page, {unread_id})
                unread_card = page.locator(f'#articles .article[data-article-id="{unread_id}"]')
                require(unread_card.locator(".article-read-status").inner_text() == "未读",
                        "浏览器未读筛选卡片状态不正确")
            finally:
                browser.close()
    finally:
        if browser_tmpdir_fd is not None:
            os.close(browser_tmpdir_fd)
    return True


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
            rss = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(rss, "channel")
            ElementTree.SubElement(channel, "title").text = FEED_TITLE
            ElementTree.SubElement(channel, "link").text = origin + "/"
            for number, title in enumerate((READ_TITLE, UNREAD_TITLE), start=1):
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = title
                link = f"{origin}/articles/{number}"
                ElementTree.SubElement(item, "link").text = link
                ElementTree.SubElement(item, "guid").text = link
                ElementTree.SubElement(item, "description").text = (
                    f"本地 RSS 烟测文章摘要 {number}。"
                )
                if number == 1:
                    ElementTree.SubElement(item, "pubDate").text = format_datetime(
                        PUBLISHED_AT
                    )

            body = ElementTree.tostring(rss, encoding="utf-8", xml_declaration=True)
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

        with tempfile.TemporaryDirectory(prefix="feedloom-saved-reading-list-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            run_cli(database, "add", feed_url)
            run_cli(database, "update")

            store = Store(database)
            articles = {article["title"]: article for article in store.articles(limit=None)}
            require(set(articles) == ARTICLE_TITLES, "CLI 未抓取本地 RSS 的全部文章")
            read_id = str(articles[READ_TITLE]["id"])
            unread_id = str(articles[UNREAD_TITLE]["id"])
            run_cli(database, "article", "read", read_id)

            read_at = Store(database).get_article(read_id)["read_at"]
            require(bool(read_at), "CLI article read 未写入 read_at")
            require(
                not Store(database).get_article(unread_id)["read_at"],
                "另一篇文章不应预先标记为已读",
            )

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            verify_read_filters(base_url, read_id, unread_id, read_at, "收藏前")

            run_cli(database, "favorite", "add", read_id)
            favorite_output = run_cli(database, "favorite", "list")
            saved_favorites = article_map(base_url, "favorite=1")
            require(set(saved_favorites) == {read_id}, "收藏 API 返回了错误的文章")
            favorite = saved_favorites[read_id]
            expected_link = articles[READ_TITLE]["link"]
            require(favorite.get("feed_title") == FEED_TITLE, "收藏 API 来源字段不正确")
            require(favorite.get("title") == READ_TITLE, "收藏 API 标题字段不正确")
            require(bool(favorite.get("published")), "收藏 API 缺少发布时间字段")
            require(favorite.get("link") == expected_link, "收藏 API 原文链接字段不正确")
            require(
                f"发布时间：{favorite['published']}" in favorite_output,
                "CLI 收藏列表没有显示文章发布时间",
            )
            require(f"来源：{FEED_TITLE}" in favorite_output,
                    "CLI 收藏列表没有显示文章来源")
            require(READ_TITLE in favorite_output, "CLI 收藏列表没有显示收藏文章标题")
            require(f"原文链接：{expected_link}" in favorite_output,
                    "CLI 收藏列表没有显示原文链接")
            require(UNREAD_TITLE not in favorite_output,
                    "CLI 收藏列表包含未收藏文章")

            verify_read_filters(base_url, read_id, unread_id, read_at, "收藏后")
            require(
                set(article_map(base_url, "favorite=1&read=read")) == {read_id},
                "收藏文章与已读筛选组合结果不正确",
            )
            require(
                not article_map(base_url, "favorite=1&read=unread"),
                "收藏文章与未读筛选组合结果不正确",
            )
            browser_verified = verify_browser_filters(base_url, read_id, unread_id)

            run_cli(database, "favorite", "remove", read_id)
            verify_read_filters(base_url, read_id, unread_id, read_at, "取消收藏后")
            require(not article_map(base_url, "favorite=1"), "取消收藏后 API 仍返回收藏文章")
            favorite_output = run_cli(database, "favorite", "list")
            require(READ_TITLE not in favorite_output,
                    "取消收藏后 CLI 收藏列表仍包含该文章")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    browser_result = (
        "Playwright 浏览器文章筛选均已核对。"
        if browser_verified
        else "Playwright 不可用，已通过真实 HTTP 请求核对网页文章筛选。"
    )
    print(
        "已读收藏烟测通过：CLI 收藏操作、read_at 持久性、API 状态筛选及 "
        f"{browser_result}"
    )


if __name__ == "__main__":
    run()
