#!/usr/bin/env python3
"""Exercise saved topic views through the Feedloom browser UI."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
MAX_BROWSER_TMPDIR_BYTES = 48
sys.path.insert(0, str(ROOT))

FEED_A_TITLE = "主题视图烟测来源 A"
FEED_B_TITLE = "主题视图烟测来源 B"
TOPIC_VIEW_NAME = "来源 A 的太阳能"
KEYWORD = "太阳能"
INITIAL_MATCH_TITLE = "太阳能板项目进展"
INITIAL_MATCH_CONTENT = "本地区新能源板项目正在扩大。"
INITIAL_SOURCE_MISMATCH_TITLE = "太阳能社区报告"
INITIAL_KEYWORD_MISMATCH_TITLE = "天气预报"
INITIAL_NEITHER_MATCH_TITLE = "社区活动日历"
NEW_MATCH_TITLE = "风电行业简讯"
NEW_SOURCE_MISMATCH_TITLE = "来源 B 的太阳能停电通知"
NEW_KEYWORD_MISMATCH_TITLE = "地下水水质更新"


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


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"截图未保存：{path}")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def make_feed_server(feed_title: str, entries: list[tuple[str, str, str]]):
    state = {"entries": list(entries)}

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = feed_title
            ElementTree.SubElement(channel, "link").text = origin + "/site"
            published = format_datetime(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
            for slug, title, summary in state["entries"]:
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = title
                ElementTree.SubElement(item, "link").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "guid").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "description").text = summary
                ElementTree.SubElement(item, "pubDate").text = published
            document = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, state


def write_opml(path: Path, feed_a_url: str, feed_b_url: str) -> None:
    root = ElementTree.Element("opml", {"version": "2.0"})
    body = ElementTree.SubElement(root, "body")
    ElementTree.SubElement(
        body,
        "outline",
        {"type": "rss", "text": FEED_A_TITLE, "xmlUrl": feed_a_url},
    )
    ElementTree.SubElement(
        body,
        "outline",
        {"type": "rss", "text": FEED_B_TITLE, "xmlUrl": feed_b_url},
    )
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def request_json(base_url: str, path: str) -> dict:
    try:
        with urlopen(base_url + path, timeout=5) as response:
            require(response.status == 200, f"GET {path} 返回 HTTP {response.status}")
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} 返回 HTTP {error.code}：{body}") from error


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
    last_error: OSError | URLError | RuntimeError | None = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom 网页进程已退出，状态码 {process.returncode}")
        try:
            result = request_json(base_url, "/api/feeds")
            require(isinstance(result.get("feeds"), list), "Feedloom 就绪响应无效")
            return
        except (OSError, URLError, RuntimeError) as error:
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


def article_titles(page) -> list[str]:
    return [title.strip() for title in page.locator("#articles .article h2").all_text_contents()]


def require_article_titles(page, expected: set[str], message: str) -> None:
    page.wait_for_function(
        "expected => { const titles = [...document.querySelectorAll('#articles .article h2')]"
        ".map(node => node.textContent.trim()).sort(); return JSON.stringify(titles) === "
        "JSON.stringify([...expected].sort()); }",
        arg=sorted(expected),
    )
    actual = set(article_titles(page))
    require(actual == expected, f"{message}：预期 {sorted(expected)}，实际 {sorted(actual)}")


def saved_views_text(page) -> str:
    control = page.locator("#topicViews")
    return control.evaluate(
        "element => element.tagName === 'SELECT' "
        "? [...element.options].map(option => option.textContent).join(' ') "
        ": (element.innerText || element.textContent || '')"
    )


def select_topic_view(page, name: str) -> None:
    control = page.locator("#topicViews")
    control.wait_for(state="visible")
    tag_name = control.evaluate("element => element.tagName")
    if tag_name == "SELECT":
        control.select_option(label=name)
    else:
        named_control = control.get_by_text(name, exact=True)
        if named_control.count():
            named_control.first.click()
        else:
            page.get_by_text(name, exact=True).click()
    page.locator("#applyTopicView").click()
    page.wait_for_function(
        "name => { const element = document.querySelector('#topicViewStatus'); "
        "if (!element) return false; const text = element.value || element.innerText || "
        "element.textContent || ''; return text.includes(name); }",
        arg=name,
    )


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "此烟测需要 Playwright Python 包和 Chromium；请安装 Playwright，必要时将 "
            "PLAYWRIGHT_CHROMIUM_EXECUTABLE 设置为已安装浏览器的路径。"
        ) from error

    print(f"测试产物：{artifacts}", flush=True)
    database = artifacts / "feedloom.json"
    opml_path = artifacts / "topic-view-feeds.opml"
    log_path = artifacts / "web.log"
    web_log = log_path.open("a", encoding="utf-8")
    feed_servers = []
    web_process = None
    web_processes: list[subprocess.Popen] = []
    page = None
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    browser_requests: list[str] = []
    browser_tmpdir_fd, browser_tmpdir = configure_browser_tmpdir()

    try:
        server_a, thread_a, feed_a_state = make_feed_server(
            FEED_A_TITLE,
            [
                ("initial-match", INITIAL_MATCH_TITLE, INITIAL_MATCH_CONTENT),
                ("weather-outlook", INITIAL_KEYWORD_MISMATCH_TITLE, "一则不含所选关键词的天气报告。"),
            ],
        )
        server_b, thread_b, feed_b_state = make_feed_server(
            FEED_B_TITLE,
            [
                ("community-report", INITIAL_SOURCE_MISMATCH_TITLE, "来自其他来源的太阳能报告。"),
                ("calendar", INITIAL_NEITHER_MATCH_TITLE, "社区活动与日期安排。"),
            ],
        )
        feed_servers.extend([(server_a, thread_a), (server_b, thread_b)])
        feed_a_url = f"http://127.0.0.1:{server_a.server_port}/feed.xml"
        feed_b_url = f"http://127.0.0.1:{server_b.server_port}/feed.xml"
        write_opml(opml_path, feed_a_url, feed_b_url)

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"

        def boot_web() -> subprocess.Popen:
            process = start_web(database, port, web_log)
            web_processes.append(process)
            wait_for_web(process, base_url, log_path)
            return process

        web_process = boot_web()

        with sync_playwright() as playwright:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path
                )
            )
            require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
            browser_home = artifacts / "browser-home"
            browser_home.mkdir(parents=True, exist_ok=True)
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(executable),
                env={
                    **os.environ,
                    "TMPDIR": browser_tmpdir,
                    "HOME": str(browser_home),
                    "XDG_CONFIG_HOME": str(browser_home / ".config"),
                },
            )
            try:
                context = browser.new_context(viewport={"width": 1365, "height": 1000})
                page = context.new_page()
                capture_browser_errors(page, browser_errors)
                page.on("request", lambda request: browser_requests.append(request.url))
                page.goto(base_url + "/", wait_until="networkidle")

                page.locator("#opmlImportBtn").click()
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/opml/preview"
                    and response.request.method == "POST"
                ) as preview_response:
                    page.locator("#opmlFile").set_input_files(str(opml_path))
                require(preview_response.value.status == 200, "OPML 预览应返回 HTTP 200")
                page.locator("#opmlPanel").wait_for(state="visible")
                require("2 个可新增" in page.locator("#opmlSummary").inner_text(), "OPML 预览应显示两个本地来源")
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/opml/import"
                    and response.request.method == "POST"
                ) as import_response:
                    page.locator("#opmlConfirm").click()
                require(import_response.value.status == 200, "OPML 导入应返回 HTTP 200")
                page.wait_for_function(
                    "() => document.querySelector('#notice')?.textContent.includes('成功新增 2 个')"
                )
                require(request_json(base_url, "/api/feeds").get("feeds") and not request_json(
                    base_url, "/api/articles"
                ).get("articles"), "导入来源后应在刷新前保持文章列表为空")
                capture_screenshot(page, artifacts / "topic-view-after-import.png")

                with page.expect_response(
                    lambda response: response.url == base_url + "/api/refresh"
                    and response.request.method == "POST"
                ) as initial_refresh:
                    page.locator("#refreshBtn").click()
                require(initial_refresh.value.status == 200, "首次来源刷新应返回 HTTP 200")
                initial_result = initial_refresh.value.json()
                require(
                    initial_result.get("updated") == 2
                    and initial_result.get("new_articles") == 4
                    and not initial_result.get("errors"),
                    f"首次刷新应导入四篇本地文章：{initial_result}",
                )
                page.locator("#articlesTab").click()
                require_article_titles(
                    page,
                    {
                        INITIAL_MATCH_TITLE,
                        INITIAL_SOURCE_MISMATCH_TITLE,
                        INITIAL_KEYWORD_MISMATCH_TITLE,
                        INITIAL_NEITHER_MATCH_TITLE,
                    },
                    "未筛选的文章列表应包含两个已导入来源的文章",
                )

                page.locator("#feeds .feed").filter(has_text=FEED_A_TITLE).first.click()
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE, INITIAL_KEYWORD_MISMATCH_TITLE},
                    "选择来源 A 后应按来源筛选文章列表",
                )
                page.locator("#search").fill(KEYWORD)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "来源和关键词条件应进一步缩小文章列表范围",
                )
                page.locator("#topicViewName").fill(TOPIC_VIEW_NAME)
                page.locator("#saveTopicView").click()
                page.wait_for_function(
                    "name => document.querySelector('#topicViews') && "
                    "(document.querySelector('#topicViews').innerText || "
                    "document.querySelector('#topicViews').textContent || "
                    "[...document.querySelector('#topicViews').options || []].map(option => option.textContent).join(' ')).includes(name)",
                    arg=TOPIC_VIEW_NAME,
                )
                capture_screenshot(page, artifacts / "topic-view-saved.png")

                page.locator("#feeds .feed").filter(has_text=FEED_B_TITLE).first.click()
                page.locator("#search").fill("")
                require_article_titles(
                    page,
                    {INITIAL_SOURCE_MISMATCH_TITLE, INITIAL_NEITHER_MATCH_TITLE},
                    "应用主题视图前应切换到来源 B 且清空关键词",
                )
                select_topic_view(page, TOPIC_VIEW_NAME)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "应用已保存的主题视图后应显示当前匹配文章",
                )
                article = page.locator("#articles .article").filter(has_text=INITIAL_MATCH_TITLE).first
                article.locator(":scope > details.article-detail > summary").click()
                article.locator(":scope > details.article-detail[open]").wait_for(state="visible")
                require(
                    INITIAL_MATCH_CONTENT in article.locator(".full-content").inner_text(),
                    "已保存主题视图中的文章详情未显示预期 RSS 正文",
                )
                capture_screenshot(page, artifacts / "topic-view-article-detail.png")

                stop_web(web_process)
                web_process = boot_web()
                page.reload(wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "name => { const control = document.querySelector('#topicViews'); "
                    "if (!control) return false; const text = control.tagName === 'SELECT' "
                    "? [...control.options].map(option => option.textContent).join(' ') "
                    ": (control.innerText || control.textContent || ''); return text.includes(name); }",
                    arg=TOPIC_VIEW_NAME,
                )
                require(TOPIC_VIEW_NAME in saved_views_text(page), "网页进程重启后未保留已保存的主题视图名称")
                page.locator("#feeds .feed").filter(has_text=FEED_B_TITLE).first.click()
                page.locator("#search").fill("")
                require_article_titles(
                    page,
                    {INITIAL_SOURCE_MISMATCH_TITLE, INITIAL_NEITHER_MATCH_TITLE},
                    "网页进程重启后应可先切换到来源 B 的两篇文章",
                )
                select_topic_view(page, TOPIC_VIEW_NAME)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "网页进程重启后应能重新打开已保存的两个筛选条件",
                )
                capture_screenshot(page, artifacts / "topic-view-after-restart.png")

                page.locator("#exitTopicView").click()
                require_article_titles(
                    page,
                    {INITIAL_SOURCE_MISMATCH_TITLE, INITIAL_NEITHER_MATCH_TITLE},
                    "退出主题视图后应恢复进入前的来源 B 筛选快照",
                )
                capture_screenshot(page, artifacts / "topic-view-exited.png")

                select_topic_view(page, TOPIC_VIEW_NAME)
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE},
                    "再次应用主题视图后应恢复来源 A 和关键词条件",
                )

                feed_a_state["entries"].extend(
                    [
                        ("new-match", NEW_MATCH_TITLE, "来源 A 发布了一则太阳能行业新报告。"),
                        ("new-keyword-mismatch", NEW_KEYWORD_MISMATCH_TITLE, "一则新的水质报告。"),
                    ]
                )
                feed_b_state["entries"].append(
                    ("new-source-mismatch", NEW_SOURCE_MISMATCH_TITLE, "来源 B 发布了一则太阳能停电报告。")
                )
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/refresh"
                    and response.request.method == "POST"
                ) as next_refresh:
                    page.locator("#refreshBtn").click()
                require(next_refresh.value.status == 200, "重启后的来源刷新应返回 HTTP 200")
                refreshed = next_refresh.value.json()
                require(
                    refreshed.get("updated") == 2
                    and refreshed.get("new_articles") == 3
                    and not refreshed.get("errors"),
                    f"重启后的刷新应从本地来源新增三篇文章：{refreshed}",
                )
                require_article_titles(
                    page,
                    {INITIAL_MATCH_TITLE, NEW_MATCH_TITLE},
                    "刷新后，已启用的主题视图应仅显示来源 A 中标题或摘要匹配关键词的文章",
                )
                capture_screenshot(page, artifacts / "topic-view-after-refresh.png")

                page.locator("#exitTopicView").click()
                require_article_titles(
                    page,
                    {
                        INITIAL_SOURCE_MISMATCH_TITLE,
                        INITIAL_NEITHER_MATCH_TITLE,
                        NEW_SOURCE_MISMATCH_TITLE,
                    },
                    "刷新后退出主题视图应恢复来源 B 筛选快照并包含新文章",
                )
                capture_screenshot(page, artifacts / "topic-view-exited-after-refresh.png")

                require(
                    all(
                        urlsplit(request_url).netloc == urlsplit(base_url).netloc
                        for request_url in browser_requests
                        if urlsplit(request_url).scheme in {"http", "https"}
                    ),
                    f"浏览器访问了外部地址：{browser_requests}",
                )
                write_json(
                    artifacts / "browser-evidence.json",
                    {"browser_requests": browser_requests, "browser_errors": browser_errors},
                )
                require_browser_clean(browser_errors)
                context.close()
            finally:
                if browser.is_connected():
                    browser.close()

        print("通过：已通过浏览器界面导入并刷新本地 RSS 来源。", flush=True)
        print("通过：已保存来源和关键词条件；网页进程重启后仍可从列表重新应用。", flush=True)
        print("通过：刷新后主题视图仅保留匹配文章；退出后恢复来源 B 的筛选快照。", flush=True)
        print(f"截图、数据库和日志：{artifacts}", flush=True)
        print(f"应用日志：{log_path}", flush=True)
    except Exception:
        try:
            if page is not None and not page.is_closed():
                page.screenshot(path=str(artifacts / "topic-view-failure.png"), full_page=True)
        except Exception:
            pass
        raise
    finally:
        try:
            for process in web_processes:
                stop_web(process)
        finally:
            try:
                write_json(
                    artifacts / "web-processes.json",
                    {
                        "processes": [
                            {"pid": process.pid, "returncode": process.poll()}
                            for process in web_processes
                        ]
                    },
                )
            finally:
                for server, thread in feed_servers:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)
                web_log.close()
                if browser_tmpdir_fd is not None:
                    os.close(browser_tmpdir_fd)


def main() -> int:
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="feedloom-saved-topic-view-", dir=temporary_root))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
