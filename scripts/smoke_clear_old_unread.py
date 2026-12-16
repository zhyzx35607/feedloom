#!/usr/bin/env python3
"""用真实本地 RSS、网页和 Chromium 验证清理旧未读文章。"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FEED_A_TITLE = "清理旧未读烟测 · 来源 A"
FEED_B_TITLE = "清理旧未读烟测 · 来源 B"
OLD_UNREAD_A = "清理旧未读烟测：来源 A 旧未读"
ON_CUTOFF_A = "清理旧未读烟测：截止日未读"
AFTER_CUTOFF_A = "清理旧未读烟测：截止日后未读"
UNDATED_A = "清理旧未读烟测：无有效日期未读"
OLD_READ = "清理旧未读烟测：原已读旧文章"
OLD_FAVORITE_B = "清理旧未读烟测：来源 B 收藏旧未读"
RECENT_A = "清理旧未读烟测：来源 A 较新未读"
RECENT_B = "清理旧未读烟测：来源 B 较新未读"
RECENT_LAST = "清理旧未读烟测：最新未读"
EXPECTED_TITLES = {
    OLD_UNREAD_A,
    ON_CUTOFF_A,
    AFTER_CUTOFF_A,
    UNDATED_A,
    OLD_READ,
    OLD_FAVORITE_B,
    RECENT_A,
    RECENT_B,
    RECENT_LAST,
}
OLD_UNREAD_TITLES = {OLD_UNREAD_A, ON_CUTOFF_A}
TARGET_OLD_UNREAD_TITLES = OLD_UNREAD_TITLES
OTHER_OLD_UNREAD_TITLES = {OLD_FAVORITE_B}
FAVORITE_TITLES = {OLD_FAVORITE_B, RECENT_B}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"截图未成功保存：{path}")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def make_feed_server(
    filename: str, title: str, entries: list[dict], artifacts: Path
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    fixture = artifacts / filename

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            document = fixture.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    root = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(root, "channel")
    ElementTree.SubElement(channel, "title").text = title
    ElementTree.SubElement(channel, "link").text = origin + "/"
    for entry in entries:
        item = ElementTree.SubElement(channel, "item")
        ElementTree.SubElement(item, "title").text = entry["title"]
        ElementTree.SubElement(item, "link").text = f"{origin}/article/{entry['slug']}"
        ElementTree.SubElement(item, "guid").text = f"{origin}/article/{entry['slug']}"
        if entry.get("published") is not None:
            ElementTree.SubElement(item, "pubDate").text = format_datetime(entry["published"])
        ElementTree.SubElement(item, "description").text = entry["description"]
    fixture.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def start_web(database: Path, port: int, log) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "feedloom",
            "--db",
            str(database),
            "web",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def wait_for_web(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom 网页进程已退出，状态码为 {process.returncode}")
        try:
            require(isinstance(request_json(base_url, "/api/feeds").get("feeds"), list), "网页就绪检查响应无效")
            return
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom 网页启动失败：{last_error}；请查看 {log_path}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def article_snapshot(articles: list[dict]) -> dict[str, dict]:
    return {
        article["title"]: {
            "read_at": article.get("read_at", ""),
            "is_favorite": bool(article.get("is_favorite", False)),
            "feed_id": article.get("feed_id", ""),
        }
        for article in articles
    }


def browser_snapshot(base_url: str) -> dict[str, dict]:
    articles = request_json(base_url, "/api/articles").get("articles", [])
    return article_snapshot(articles)


def queue_snapshot(base_url: str) -> list[dict]:
    articles = request_json(base_url, "/api/queue").get("articles", [])
    return [
        {
            key: article.get(key, "")
            for key in (
                "id",
                "feed_id",
                "topic",
                "note",
                "added_at",
                "read_at",
                "position",
            )
        }
        for article in articles
    ]


def article_card(page, title: str):
    return page.locator("#articles .article").filter(has_text=title)


def clear_old_button(page, feed_title: str):
    feed_row = page.locator("#feeds .feed").filter(has_text=feed_title)
    require(feed_row.count() == 1, f"找不到唯一的订阅源行：{feed_title}")
    button = feed_row.get_by_role(
        "button", name=f"清理旧未读：{feed_title}", exact=True
    )
    require(button.count() == 1, f"订阅源缺少唯一的清理旧未读入口：{feed_title}")
    return button


def old_unread_container(page):
    dialog = page.locator("#oldUnreadDialog")
    return dialog if dialog.count() == 1 and dialog.is_visible() else None


def preview_old_unread(page, base_url: str, feed_title: str, cutoff_date: str):
    container = old_unread_container(page)
    if container is None:
        clear_old_button(page, feed_title).click()
        container = old_unread_container(page)
    require(container is not None, "清理旧未读入口没有打开可访问的操作面板")

    cutoff = container.locator('input[type="date"]')
    require(cutoff.count() == 1, "清理旧未读面板应有唯一的截止日期输入框")
    require(
        container.locator("#oldUnreadTitle").inner_text().endswith(feed_title),
        f"清理旧未读对话框未绑定目标来源：{feed_title}",
    )
    cutoff.fill(cutoff_date)
    preview = container.locator("#oldUnreadPreview")
    require(preview.count() == 1, "清理旧未读面板应有唯一的预览按钮")
    with page.expect_response(
        lambda response: response.url == base_url + "/api/old-unread/preview"
        and response.request.method == "POST"
    ) as pending_response:
        preview.click()
    response = pending_response.value
    require(response.status == 200, f"旧未读预览 API 返回 HTTP {response.status}")
    payload = response.request.post_data_json
    result_payload = response.json()
    require(
        isinstance(payload, dict)
        and payload.get("feed_id")
        and payload.get("cutoff_date") == cutoff_date,
        f"网页预览发送了错误的 API 参数：{payload}",
    )

    page.wait_for_function(
        "() => { const summary = document.querySelector('#oldUnreadSummary'); "
        "return summary && !summary.hidden && summary.textContent.includes('因缺少有效日期跳过'); }"
    )
    result = container
    require(result.is_visible(), "预览后未显示结果")
    confirm = result.locator("#oldUnreadConfirm")
    cancel = result.locator("#oldUnreadClose")
    require(confirm.count() == 1, "预览结果应提供唯一的显式确认按钮")
    require(cancel.count() == 1, "预览结果应提供唯一的关闭按钮")
    summary_text = result.locator("#oldUnreadSummary").inner_text()
    require("当前未读 6 篇" in summary_text, f"预览未显示正确的未读数量：{summary_text}")
    require("因缺少有效日期跳过 1 篇" in summary_text, f"预览未显示缺失日期提示：{summary_text}")
    require(
        result.locator("#oldUnreadList").get_by_text(UNDATED_A, exact=True).count() == 0,
        "缺少有效日期的文章不应出现在预览列表中",
    )
    return result, payload, result_payload


def require_preview_articles(preview, included: set[str], excluded: set[str]) -> None:
    articles = preview.locator("#oldUnreadList .old-unread-item")
    for title in included:
        require(
            articles.filter(has_text=title).count() == 1,
            f"预览结果应包含目标文章：{title}",
        )
    for title in excluded:
        require(
            articles.filter(has_text=title).count() == 0,
            f"预览结果不应包含非目标文章：{title}",
        )


def require_old_unread_preview(
    request_payload: dict,
    result_payload: dict,
    feed_id: str,
    cutoff_date: str,
) -> None:
    require(
        request_payload.get("feed_id") == feed_id
        and request_payload.get("cutoff_date") == cutoff_date,
        f"预览请求使用了错误的来源或截止日期：{request_payload}",
    )
    articles = result_payload.get("articles")
    require(isinstance(articles, list), f"预览 API 未返回文章列表：{result_payload}")
    require(
        {article.get("title") for article in articles if isinstance(article, dict)}
        == TARGET_OLD_UNREAD_TITLES,
        f"预览 API 返回了错误的文章集合：{articles}",
    )
    require(
        result_payload.get("excluded_missing_date_count") == 1,
        f"预览 API 未报告唯一一篇无有效日期文章：{result_payload}",
    )
    require(
        result_payload.get("unread_count") == 6,
        f"预览 API 未返回正确的未读数量：{result_payload}",
    )
    effective_dates = {
        article.get("title"): article.get("effective_date")
        for article in articles
        if isinstance(article, dict)
    }
    require(
        effective_dates.get(ON_CUTOFF_A) == cutoff_date,
        f"预览没有将截止当天视为符合条件：{effective_dates}",
    )


def cancel_preview(preview) -> None:
    cancel = preview.locator("#oldUnreadClose")
    require(cancel.count() == 1, "预览结果应提供唯一的关闭按钮")
    cancel.click()


def confirm_preview(page, base_url: str, preview):
    confirm = preview.locator("#oldUnreadConfirm")
    require(confirm.count() == 1, "预览结果应提供唯一的显式确认按钮")
    with page.expect_response(
        lambda response: response.url == base_url + "/api/old-unread/confirm"
        and response.request.method == "POST"
    ) as pending_response:
        confirm.click()
    response = pending_response.value
    require(response.status == 200, f"旧未读确认 API 返回 HTTP {response.status}")
    return response.request.post_data_json, response.json()


def capture_browser_errors(page, errors: dict[str, list[str]]) -> None:
    page.on("pageerror", lambda error: errors["pageerror"].append(str(error)))
    page.on(
        "console",
        lambda message: errors["console.error"].append(message.text)
        if message.type == "error"
        else None,
    )
    page.on(
        "response",
        lambda response: errors["http_5xx"].append(f"HTTP {response.status} {response.url}")
        if response.status >= 500
        else None,
    )


def require_browser_clean(errors: dict[str, list[str]]) -> None:
    captured = {phase: values for phase, values in errors.items() if values}
    require(not captured, f"浏览器报告错误：{captured}")


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包并配置已有 Chromium。") from error

    from feedloom.store import Store

    web_process = None
    feed_servers: list[tuple[ThreadingHTTPServer, threading.Thread]] = []
    log_path = artifacts / "web.log"
    log = log_path.open("a", encoding="utf-8")
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    print(f"产物保留在：{artifacts}", flush=True)

    try:
        now = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)

        def published(days_ago: int | None) -> datetime | None:
            return now - timedelta(days=days_ago) if days_ago is not None else None

        cutoff_date = (now.date() - timedelta(days=30)).isoformat()

        feed_specs = (
            (
                "source-a.xml",
                FEED_A_TITLE,
                [
                    ("old-unread-a", OLD_UNREAD_A, 180),
                    ("on-cutoff", ON_CUTOFF_A, 30),
                    ("after-cutoff", AFTER_CUTOFF_A, 29),
                    ("undated", UNDATED_A, None),
                    ("old-read", OLD_READ, 150),
                    ("recent-a", RECENT_A, 4),
                    ("recent-last", RECENT_LAST, 1),
                ],
            ),
            (
                "source-b.xml",
                FEED_B_TITLE,
                [
                    ("old-favorite", OLD_FAVORITE_B, 120),
                    ("recent-b", RECENT_B, 2),
                ],
            ),
        )
        feeds = []
        for filename, title, entries in feed_specs:
            server, thread = make_feed_server(
                filename,
                title,
                [
                    {
                        "slug": slug,
                        "title": article_title,
                        "published": published(days),
                        "description": f"用于验证清理旧未读的本地文章：{article_title}。",
                    }
                    for slug, article_title, days in entries
                ],
                artifacts,
            )
            feed_servers.append((server, thread))
            feeds.append((title, server))

        database = artifacts / "feedloom.json"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)

        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        for index, (title, server) in enumerate(feeds, start=1):
            ElementTree.SubElement(
                body,
                "outline",
                {
                    "type": "rss",
                    "text": f"清理旧未读本地来源 {index}",
                    "title": title,
                    "xmlUrl": f"http://127.0.0.1:{server.server_port}/feed.xml",
                },
            )
        opml_xml = ElementTree.tostring(opml, encoding="unicode")
        preview = request_json(base_url, "/api/opml/preview", "POST", {"xml": opml_xml})
        require(len(preview.get("feeds", [])) == 2, f"OPML 预览未返回两个订阅源：{preview}")
        imported = request_json(
            base_url, "/api/opml/import", "POST", {"feeds": preview["feeds"]}
        )
        require(imported.get("added") == 2, f"OPML 导入未添加两个订阅源：{imported}")
        refreshed = request_json(base_url, "/api/refresh", "POST", {})
        require(
            refreshed.get("new_articles") == len(EXPECTED_TITLES) and not refreshed.get("errors"),
            f"刷新未获取全部本地 RSS 测试文章：{refreshed}",
        )

        store = Store(database)
        by_title = {article["title"]: article for article in store.articles(limit=None)}
        require(set(by_title) == EXPECTED_TITLES, f"本地文章样本不符合预期：{sorted(by_title)}")
        undated_article = store._articles[by_title[UNDATED_A]["id"]]
        undated_article["published"] = "not-a-date"
        undated_article["fetched_at"] = "not-a-date"
        store._save()
        require(store.mark_article_read(by_title[OLD_READ]["id"]), "无法预置原已读文章")
        for title in FAVORITE_TITLES:
            require(store.toggle_article_favorite(by_title[title]["id"]), f"无法预置收藏文章：{title}")
        store.add_to_queue(by_title[OLD_FAVORITE_B]["id"], topic="清理旧未读烟测", note="保留队列状态")

        initial = article_snapshot(Store(database).articles(limit=None))
        queue_before = queue_snapshot(base_url)
        require(initial[OLD_READ]["read_at"], "原已读文章没有预置为已读")
        for title in EXPECTED_TITLES - {OLD_READ}:
            require(not initial[title]["read_at"], f"测试文章应初始未读：{title}")
        require(
            undated_article["published"] == "not-a-date"
            and undated_article["fetched_at"] == "not-a-date",
            "无日期测试文章必须同时缺少有效发布日期与抓取日期",
        )
        require(
            [item["id"] for item in queue_before] == [by_title[OLD_FAVORITE_B]["id"]],
            "来源 B 的旧未读文章未正确加入阅读队列",
        )
        require(
            {title for title, state in initial.items() if state["is_favorite"]} == FAVORITE_TITLES,
            "收藏测试状态没有正确预置",
        )
        write_json(artifacts / "states-before.json", initial)
        write_json(artifacts / "queue-before.json", queue_before)

        stop_web(web_process)
        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)

        with sync_playwright() as playwright:
            executable = Path(
                os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path)
            )
            require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
            browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
            try:
                context = browser.new_context(viewport={"width": 1365, "height": 1000})
                page = context.new_page()
                capture_browser_errors(page, browser_errors)
                page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
                page.goto(base_url + "/", wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=len(EXPECTED_TITLES),
                )
                capture_screenshot(page, artifacts / "clear-old-unread-before.png")

                expected_ids = {
                    by_title[title]["id"] for title in TARGET_OLD_UNREAD_TITLES
                }
                selected_feed_id = initial[OLD_UNREAD_A]["feed_id"]
                preview, preview_request, preview_result = preview_old_unread(
                    page, base_url, FEED_A_TITLE, cutoff_date
                )
                require_old_unread_preview(
                    preview_request,
                    preview_result,
                    selected_feed_id,
                    cutoff_date,
                )
                require_preview_articles(
                    preview,
                    TARGET_OLD_UNREAD_TITLES,
                    EXPECTED_TITLES - TARGET_OLD_UNREAD_TITLES,
                )
                preview_state = browser_snapshot(base_url)
                require(preview_state == initial, "预览阶段改动了文章阅读或收藏状态")
                preview_queue = queue_snapshot(base_url)
                require(preview_queue == queue_before, "预览阶段改动了阅读清单")
                cancel_preview(preview)
                cancelled = browser_snapshot(base_url)
                require(cancelled == initial, "取消清理后文章阅读或收藏状态发生变化")
                queue_after_cancel = queue_snapshot(base_url)
                require(queue_after_cancel == queue_before, "取消清理后阅读队列状态发生变化")
                write_json(artifacts / "states-after-cancel.json", cancelled)
                write_json(artifacts / "queue-after-cancel.json", queue_after_cancel)
                capture_screenshot(page, artifacts / "clear-old-unread-cancelled.png")

                preview, preview_request, preview_result = preview_old_unread(
                    page, base_url, FEED_A_TITLE, cutoff_date
                )
                require_old_unread_preview(
                    preview_request,
                    preview_result,
                    selected_feed_id,
                    cutoff_date,
                )
                require_preview_articles(
                    preview,
                    TARGET_OLD_UNREAD_TITLES,
                    EXPECTED_TITLES - TARGET_OLD_UNREAD_TITLES,
                )
                confirm_request, confirm_result = confirm_preview(page, base_url, preview)
                require(
                    isinstance(confirm_request, dict)
                    and confirm_request.get("feed_id") == selected_feed_id
                    and confirm_request.get("cutoff_date") == cutoff_date,
                    f"确认请求使用了错误的来源或截止日期：{confirm_request}",
                )
                confirm_ids = confirm_request.get("article_ids")
                require(
                    isinstance(confirm_ids, list)
                    and len(confirm_ids) == len(expected_ids)
                    and set(confirm_ids) == expected_ids,
                    f"确认请求文章 ID 与预览目标不一致：{confirm_ids}",
                )
                require(
                    confirm_result.get("updated_count") == len(expected_ids),
                    f"确认响应更新数量错误：{confirm_result}",
                )
                require(
                    confirm_result.get("unread_count") == 4,
                    f"确认响应未返回正确的剩余未读数量：{confirm_result}",
                )
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    confirmed = browser_snapshot(base_url)
                    if all(confirmed[title]["read_at"] for title in TARGET_OLD_UNREAD_TITLES):
                        break
                    time.sleep(0.1)

                require(
                    set(confirmed) == EXPECTED_TITLES,
                    f"确认后文章集合发生变化：{sorted(confirmed)}",
                )
                for title in TARGET_OLD_UNREAD_TITLES:
                    require(confirmed[title]["read_at"], f"旧未读文章未被标记为已读：{title}")
                for title in EXPECTED_TITLES - TARGET_OLD_UNREAD_TITLES:
                    require(
                        confirmed[title]["read_at"] == initial[title]["read_at"],
                        f"清理操作改变了非目标文章的已读状态：{title}",
                    )
                selected_feed_unread = {
                    title
                    for title, state in confirmed.items()
                    if state["feed_id"] == selected_feed_id and not state["read_at"]
                }
                expected_selected_feed_unread = {
                    AFTER_CUTOFF_A,
                    UNDATED_A,
                    RECENT_A,
                    RECENT_LAST,
                }
                require(
                    selected_feed_unread == expected_selected_feed_unread
                    and len(selected_feed_unread) == 4,
                    f"确认后来源 A 未读文章集合或数量错误：{selected_feed_unread}",
                )
                require(
                    {title for title, state in confirmed.items() if state["is_favorite"]}
                    == FAVORITE_TITLES,
                    "清理操作改变了收藏集合",
                )
                for title in EXPECTED_TITLES:
                    require(
                        confirmed[title]["feed_id"] == initial[title]["feed_id"],
                        f"清理操作改变了文章来源：{title}",
                    )
                queue_after_confirm = queue_snapshot(base_url)
                require(
                    queue_after_confirm == queue_before,
                    "确认清理改变了另一订阅源的阅读队列状态",
                )
                write_json(artifacts / "states-after-confirm.json", confirmed)
                write_json(artifacts / "queue-after-confirm.json", queue_after_confirm)
                page.wait_for_timeout(300)
                capture_screenshot(page, artifacts / "clear-old-unread-confirmed.png")

                stop_web(web_process)
                web_process = start_web(database, port, log)
                wait_for_web(web_process, base_url, log_path)
                restored = browser_snapshot(base_url)
                require(restored == confirmed, "网页服务重启后阅读或收藏状态没有持久化")
                queue_after_restart = queue_snapshot(base_url)
                require(
                    queue_after_restart == queue_after_confirm,
                    "网页服务重启后阅读队列状态没有持久化",
                )
                write_json(artifacts / "queue-after-restart.json", queue_after_restart)

                page.goto(base_url + "/", wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=len(EXPECTED_TITLES),
                )
                page.locator("#articleSort").select_option("oldest")
                page.wait_for_function(
                    "expected => {"
                    "const articles = window.currentArticles || [];"
                    "const titles = articles.map(article => article.title);"
                    "const start = titles.indexOf(expected[0]);"
                    "const rendered = [...document.querySelectorAll('#articles .article h2')]"
                    ".map(node => node.textContent.trim());"
                    "return document.querySelector('#articleSort').value === 'oldest' && "
                    "start >= 0 && "
                    "titles.slice(start, start + expected.length).join('\\n') === expected.join('\\n') && "
                    "rendered.join('\\n') === titles.join('\\n');"
                    "}",
                    arg=[RECENT_A, RECENT_B, RECENT_LAST],
                )
                first_recent = article_card(page, RECENT_A)
                first_recent.locator("details.article-detail > summary").click()
                first_recent.locator("button", has_text="标为已读并读下一篇").click()
                page.wait_for_function(
                    "title => [...document.querySelectorAll('#articles .article')].some(card => "
                    "card.querySelector('h2')?.textContent?.trim() === title && "
                    "card.querySelector('details.article-detail')?.open)",
                    arg=RECENT_B,
                )
                require(
                    not browser_snapshot(base_url)[RECENT_B]["read_at"],
                    "继续阅读时下一篇较新的未读文章不应提前标记为已读",
                )
                capture_screenshot(page, artifacts / "clear-old-unread-continue-reading.png")
                final = browser_snapshot(base_url)
                require(final[RECENT_A]["read_at"], "继续阅读操作没有标记当前文章为已读")
                require(final[RECENT_B]["read_at"] == confirmed[RECENT_B]["read_at"], "继续阅读误改了下一篇状态")
                require_browser_clean(browser_errors)
                write_json(artifacts / "states-after-continue-reading.json", final)
                context.close()
            finally:
                if browser.is_connected():
                    browser.close()

        print("通过：两条本地订阅源跨日期生成文章并完成真实网页导入。", flush=True)
        print("通过：取消不改状态；确认只清理旧未读，保留较新文章与收藏。", flush=True)
        print("通过：服务重启后状态持久化，继续阅读仍前进到下一篇较新未读。", flush=True)
        print(f"截图及状态快照：{artifacts}", flush=True)
        print(f"应用日志：{log_path}")
    except Exception:
        try:
            if "page" in locals() and not page.is_closed():
                page.screenshot(path=str(artifacts / "clear-old-unread-failure.png"), full_page=True)
        except Exception:
            pass
        raise
    finally:
        stop_web(web_process)
        for server, thread in feed_servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        log.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="用真实 RSS、网页和 Chromium 烟测清理旧未读文章。"
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="临时数据库、日志、截图和状态快照目录。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-clear-old-unread-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
