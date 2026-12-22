#!/usr/bin/env python3
"""Exercise article search, combined filters, and excerpts in Feedloom's web UI."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "article_search"
sys.path.insert(0, str(ROOT))

from feedloom.feeds import refresh  # noqa: E402
from feedloom.smoke import (  # noqa: E402
    _free_port,
    _start_web,
    _stop_web,
    _wait_for_web,
)
from feedloom.store import Store  # noqa: E402


SEARCH_TERM = "SearchToken"
SEARCH_TITLES = {
    "Alpha queued unread",
    "Alpha unqueued unread",
    "Alpha queued read",
    "Beta unqueued unread",
}
QUEUED_UNREAD_TITLE = "Alpha queued unread"
QUEUED_READ_TITLE = "Alpha queued read"
UNQUEUED_UNREAD_TITLES = {"Alpha unqueued unread", "Beta unqueued unread"}
ORIGINAL_LINKS = {
    "Alpha queued unread": "https://example.com/alpha/queued-unread",
    "Alpha unqueued unread": "https://example.com/alpha/unqueued-unread",
    "Alpha queued read": "https://example.com/alpha/queued-read",
    "Beta unqueued unread": "https://example.com/beta/unqueued-unread",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(base_url: str, path: str) -> dict:
    request = Request(base_url + path, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} 返回 HTTP {error.code}：{body}") from error


def article_titles(payload: dict) -> set[str]:
    return {str(article.get("title", "")) for article in payload.get("articles", [])}


def filtered_path(**filters: str) -> str:
    return "/api/articles?" + urlencode(filters)


def verify_api(base_url: str, expected_ids: dict[str, str], alpha_feed_id: str) -> None:
    search = request_json(base_url, filtered_path(q=SEARCH_TERM))
    require(
        article_titles(search) == SEARCH_TITLES,
        f"搜索应返回四篇包含 {SEARCH_TERM} 的文章，实际为 {article_titles(search)!r}",
    )
    for article in search.get("articles", []):
        snippet = article.get("matched_snippet")
        require(
            isinstance(snippet, str) and SEARCH_TERM.casefold() in snippet.casefold(),
            f"搜索结果缺少包含搜索词的安全摘要片段：{article.get('title')!r}",
        )

    alpha_search = request_json(
        base_url, filtered_path(q=SEARCH_TERM, feed=alpha_feed_id)
    )
    require(
        article_titles(alpha_search)
        == {"Alpha queued unread", "Alpha unqueued unread", "Alpha queued read"},
        "来源筛选与搜索组合未只返回 Alpha 中匹配的文章",
    )

    unread_queued = request_json(
        base_url,
        filtered_path(
            q=SEARCH_TERM,
            feed=alpha_feed_id,
            read="unread",
            queue="queued",
        ),
    )
    require(
        article_titles(unread_queued) == {QUEUED_UNREAD_TITLE},
        "来源、未读和已排队筛选组合结果不正确",
    )

    read_queued = request_json(
        base_url,
        filtered_path(
            q=SEARCH_TERM,
            feed=alpha_feed_id,
            read="read",
            queue="queued",
        ),
    )
    require(
        article_titles(read_queued) == {QUEUED_READ_TITLE},
        "来源、已读和已排队筛选组合结果不正确",
    )

    unread_not_queued = request_json(
        base_url,
        filtered_path(q=SEARCH_TERM, read="unread", queue="not-queued"),
    )
    require(
        article_titles(unread_not_queued) == UNQUEUED_UNREAD_TITLES,
        "未读且未排队筛选结果不正确",
    )

    no_match = request_json(
        base_url,
        filtered_path(q="NoSuchArticleSearchToken"),
    )
    require(not no_match.get("articles"), "无匹配搜索词的 API 结果应为空")


def verify_browser(base_url: str, expected_ids: dict[str, str]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "运行此烟测需要安装 Playwright Python 包并配置已有 Chromium。"
        ) from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        executable = Path(
            os.environ.get(
                "PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path
            )
        )
        require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
        browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
        try:
            page = browser.new_page(viewport={"width": 1365, "height": 1000})
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.goto(base_url + "/", wait_until="networkidle")
            page.locator("#articlesTab").click()
            page.locator("#search").fill(SEARCH_TERM)
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles .article[data-article-id]').length === expected",
                arg=len(SEARCH_TITLES),
            )

            visible_cards = page.locator("#articles .article[data-article-id]")
            cards_by_id = {
                visible_cards.nth(index).get_attribute("data-article-id"): visible_cards.nth(index)
                for index in range(visible_cards.count())
            }
            require(
                set(cards_by_id) == {expected_ids[title] for title in SEARCH_TITLES},
                "网页搜索结果文章 ID 与 API 结果不一致",
            )
            for title in SEARCH_TITLES:
                card = cards_by_id[expected_ids[title]]
                require(title in card.inner_text(), f"网页结果未显示文章标题：{title}")
                snippet = card.locator(".search-snippet")
                require(snippet.count() == 1, f"网页文章缺少搜索摘要片段：{title}")
                require(
                    SEARCH_TERM.casefold() in snippet.inner_text().casefold(),
                    f"网页摘要片段没有显示搜索词：{title}",
                )
                require(
                    snippet.locator("mark.search-match").count() > 0,
                    f"网页摘要片段没有高亮搜索词：{title}",
                )
                require(
                    card.locator(f'a[href="{ORIGINAL_LINKS[title]}"]').count() > 0,
                    f"网页文章没有显示原文链接：{title}",
                )

            page.locator("#articleReadFilter").select_option("unread")
            page.locator("#articleQueueFilter").select_option("queued")
            page.wait_for_function(
                "expected => [...document.querySelectorAll('#articles .article[data-article-id]')]"
                ".map(card => card.dataset.articleId).join(',') === expected",
                arg=expected_ids[QUEUED_UNREAD_TITLE],
            )

            page.locator("#search").fill("NoSuchArticleSearchToken")
            page.wait_for_function(
                "document.querySelectorAll('#articles .article[data-article-id]').length === 0"
            )
            empty_message = page.locator("#articles .empty")
            require(empty_message.count() == 1, "无匹配搜索词时网页缺少空结果提示")
            require(bool(empty_message.inner_text().strip()), "网页空结果提示没有文字")
            require(not browser_errors, f"网页发生 JavaScript 错误：{browser_errors!r}")
        finally:
            browser.close()


def run() -> None:
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None
    web_process = None

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            fixture_name = self.path.split("?", 1)[0].lstrip("/")
            if fixture_name not in {"alpha.xml", "beta.xml"}:
                self.send_error(404)
                return
            body = (FIXTURES / fixture_name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    feed_server.daemon_threads = True
    feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
    feed_thread.start()

    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temp_root.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(
            prefix="feedloom-article-search-", dir=temp_root
        ) as directory:
            database = Path(directory) / "feedloom.json"
            feed_origin = f"http://127.0.0.1:{feed_server.server_port}"
            store = Store(database)
            alpha_feed = store.add_feed(feed_origin + "/alpha.xml")
            beta_feed = store.add_feed(feed_origin + "/beta.xml")
            refresh_result = refresh(store)
            require(
                refresh_result.get("updated") == 2
                and refresh_result.get("new_articles") == 5
                and not refresh_result.get("errors"),
                f"本地 RSS fixture 抓取结果不正确：{refresh_result!r}",
            )

            articles = Store(database).articles(limit=None, include_muted=True)
            by_title = {article.get("title"): article for article in articles}
            require(
                set(by_title) == SEARCH_TITLES | {"Alpha ordinary article"},
                f"fixture 文章标题集合不正确：{set(by_title)!r}",
            )
            expected_ids = {title: article["id"] for title, article in by_title.items()}
            require(
                all(by_title[title].get("feed_id") == alpha_feed["id"] for title in (
                    "Alpha queued unread",
                    "Alpha unqueued unread",
                    "Alpha queued read",
                    "Alpha ordinary article",
                )),
                "Alpha fixture 文章来源 ID 不正确",
            )
            require(
                by_title["Beta unqueued unread"].get("feed_id") == beta_feed["id"],
                "Beta fixture 文章来源 ID 不正确",
            )

            store = Store(database)
            store.add_to_queue(expected_ids[QUEUED_UNREAD_TITLE])
            store.add_to_queue(expected_ids[QUEUED_READ_TITLE])
            require(
                store.mark_article_read(expected_ids[QUEUED_READ_TITLE]),
                "无法将 Alpha queued read 标记为已读",
            )

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            feeds_payload = request_json(base_url, "/api/feeds")
            feeds_by_title = {
                feed.get("title"): feed for feed in feeds_payload.get("feeds", [])
            }
            require(
                feeds_by_title.get("Article Search Alpha", {}).get("id")
                == alpha_feed["id"],
                "/api/feeds 未返回 Alpha feed ID",
            )
            require(
                feeds_by_title.get("Article Search Beta", {}).get("id")
                == beta_feed["id"],
                "/api/feeds 未返回 Beta feed ID",
            )
            verify_api(base_url, expected_ids, alpha_feed["id"])
            verify_browser(base_url, expected_ids)

            print(
                "Feedloom 文章搜索冒烟验证通过：两份 RSS fixture 可抓取，"
                "来源、已读状态和阅读队列筛选可组合，搜索片段及网页高亮、原文链接和空结果均正常。"
            )
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=2)


if __name__ == "__main__":
    run()
