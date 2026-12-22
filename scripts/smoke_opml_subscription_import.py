#!/usr/bin/env python3
"""Exercise subscription OPML import in a real Feedloom browser session."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.utils import format_datetime
import hashlib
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
sys.path.insert(0, str(ROOT))

EXISTING_FEED_TITLE = "本地既有订阅"
EXISTING_ARTICLE_TITLE = "OPML 导入烟测：既有已读文章"
NEW_FEED_A_TITLE = "本地新订阅 A"
NEW_FEED_B_TITLE = "本地新订阅 B"
IMPORTED_ARTICLE_TITLE = "OPML 导入烟测：新订阅文章"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"截图未成功保存：{path}")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def make_feed_server(artifacts: Path):
    specifications = {
        "/feeds/existing.xml": (
            EXISTING_FEED_TITLE,
            [("existing-article", EXISTING_ARTICLE_TITLE, "既有文章应在 OPML 迁移中保留已读状态。")],
            "rss",
        ),
        "/feeds/new-a.xml": (
            NEW_FEED_A_TITLE,
            [("imported-article", IMPORTED_ARTICLE_TITLE, "通过真实本地 RSS 抓取的新文章。")],
            "rss",
        ),
        "/feeds/new-b.xml": (
            NEW_FEED_B_TITLE,
            [("second-imported-article", "OPML 导入烟测：第二条来源文章", "第二个新订阅源的文章。")],
            "atom",
        ),
    }
    request_log: list[str] = []

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            request_log.append(self.path)
            name = self.path.rsplit("/", 1)[-1]
            fixture = next(
                (artifacts / f"{name}.{kind}.xml" for kind in ("rss", "atom")
                 if (artifacts / f"{name}.{kind}.xml").is_file()),
                None,
            )
            if not self.path.startswith("/feeds/") or fixture is None:
                self.send_error(404)
                return
            document = fixture.read_bytes()
            self.send_response(200)
            feed_type = "atom" if fixture.name.endswith(".atom.xml") else "rss"
            content_type = "application/atom+xml" if feed_type == "atom" else "application/rss+xml"
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    published = format_datetime(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
    atom_namespace = "http://www.w3.org/2005/Atom"
    ElementTree.register_namespace("", atom_namespace)
    for path, (title, entries, feed_type) in specifications.items():
        if feed_type == "atom":
            root = ElementTree.Element(f"{{{atom_namespace}}}feed")
            ElementTree.SubElement(root, f"{{{atom_namespace}}}id").text = origin + path
            ElementTree.SubElement(root, f"{{{atom_namespace}}}title").text = title
            ElementTree.SubElement(root, f"{{{atom_namespace}}}updated").text = "2026-12-20T12:00:00Z"
            ElementTree.SubElement(
                root,
                f"{{{atom_namespace}}}link",
                {"rel": "alternate", "href": origin + "/sites/" + path.rsplit("/", 1)[-1]},
            )
            for slug, article_title, summary in entries:
                item = ElementTree.SubElement(root, f"{{{atom_namespace}}}entry")
                ElementTree.SubElement(item, f"{{{atom_namespace}}}id").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, f"{{{atom_namespace}}}title").text = article_title
                ElementTree.SubElement(
                    item,
                    f"{{{atom_namespace}}}link",
                    {"rel": "alternate", "href": f"{origin}/articles/{slug}"},
                )
                ElementTree.SubElement(item, f"{{{atom_namespace}}}summary").text = summary
                ElementTree.SubElement(item, f"{{{atom_namespace}}}published").text = "2026-12-20T12:00:00Z"
        else:
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = title
            ElementTree.SubElement(channel, "link").text = origin + "/sites/" + path.rsplit("/", 1)[-1]
            for slug, article_title, summary in entries:
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = article_title
                ElementTree.SubElement(item, "link").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "guid").text = f"{origin}/articles/{slug}"
                ElementTree.SubElement(item, "description").text = summary
                ElementTree.SubElement(item, "pubDate").text = published
        fixture = artifacts / (path.rsplit("/", 1)[-1] + f".{feed_type}.xml")
        fixture.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, origin, request_log


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(
            Request(base_url + path, data=data, headers=headers, method=method),
            timeout=10,
        ) as response:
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
    last_error: OSError | URLError | RuntimeError | None = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom 网页进程已退出，状态码为 {process.returncode}")
        try:
            result = request_json(base_url, "/api/feeds")
            require(isinstance(result.get("feeds"), list), "网页就绪检查响应无效")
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


def state_snapshot(base_url: str) -> dict:
    feeds = request_json(base_url, "/api/feeds").get("feeds", [])
    articles = request_json(base_url, "/api/articles").get("articles", [])
    return {
        "feeds": {
            feed["url"]: {
                "id": feed["id"],
                "title": feed.get("title", ""),
                "category": feed.get("category", ""),
            }
            for feed in feeds
        },
        "articles": {
            article["id"]: {
                "title": article.get("title", ""),
                "feed_id": article.get("feed_id", ""),
                "read_at": article.get("read_at", ""),
                "is_favorite": bool(article.get("is_favorite", False)),
            }
            for article in articles
        },
    }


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


def write_opml(path: Path, origin: str) -> None:
    root = ElementTree.Element("opml", {"version": "2.0"})
    body = ElementTree.SubElement(root, "body")
    technology = ElementTree.SubElement(body, "outline", {"text": "科技"})
    nested = ElementTree.SubElement(technology, "outline", {"text": "人工智能"})
    ElementTree.SubElement(
        nested,
        "outline",
        {
            "type": "rss",
            "text": "已有来源（文件标题不应覆盖原订阅）",
            "xmlUrl": origin + "/feeds/existing.xml",
        },
    )
    ElementTree.SubElement(
        nested,
        "outline",
        {"type": "rss", "text": "新来源 A", "xmlUrl": origin + "/feeds/new-a.xml"},
    )
    culture = ElementTree.SubElement(body, "outline", {"text": "文化"})
    ElementTree.SubElement(
        culture,
        "outline",
        {"type": "atom", "text": "新来源 B", "xmlUrl": origin + "/feeds/new-b.xml"},
    )
    ElementTree.SubElement(
        culture,
        "outline",
        {"type": "rss", "text": "文件内重复来源 A", "xmlUrl": origin + "/feeds/new-a.xml"},
    )
    ElementTree.SubElement(
        culture,
        "outline",
        {"type": "rss", "text": "无效本地地址", "xmlUrl": "file:///tmp/not-a-feed.xml"},
    )
    ElementTree.SubElement(culture, "outline", {"type": "rss", "text": "缺少订阅地址"})
    ElementTree.SubElement(body, "outline", {"text": "只有分组的非订阅项目"})
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "运行此烟测需要 Playwright Python 包及可用的 Chromium；"
            "请安装 Playwright，并通过 PLAYWRIGHT_CHROMIUM_EXECUTABLE 指定已安装的浏览器路径。"
        ) from error

    from feedloom.store import Store

    print(f"产物保留在：{artifacts}", flush=True)
    database = artifacts / "feedloom.json"
    opml_path = artifacts / "subscription-import.opml"
    log_path = artifacts / "web.log"
    web_log = log_path.open("a", encoding="utf-8")
    feed_server = None
    web_process = None
    page = None
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    browser_requests: list[str] = []
    feed_request_evidence: dict[str, list[str]] = {}
    database_sha256_evidence: dict[str, str] = {}

    try:
        feed_server, feed_thread, feed_origin, feed_requests = make_feed_server(artifacts)
        existing_url = feed_origin + "/feeds/existing.xml"
        store = Store(database)
        existing_feed = store.add_feed(existing_url, title=EXISTING_FEED_TITLE, category="原有订阅")
        store.save_feed(
            existing_feed["id"],
            EXISTING_FEED_TITLE,
            feed_origin + "/sites/existing.xml",
            [
                {
                    "title": EXISTING_ARTICLE_TITLE,
                    "link": feed_origin + "/articles/existing-article",
                    "summary": "这篇文章在 OPML 导入前已经标记为已读。",
                    "published": "Sun, 20 Dec 2026 12:00:00 +0000",
                }
            ],
        )
        existing_article = store.articles(limit=None)[0]
        require(store.mark_article_read(existing_article["id"]), "无法预置既有已读文章")
        read_at_before = Store(database).get_article(existing_article["id"])["read_at"]
        require(read_at_before, "既有文章未成功预置为已读")
        write_opml(opml_path, feed_origin)

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port, web_log)
        wait_for_web(web_process, base_url, log_path)
        before_cancel = state_snapshot(base_url)
        require(len(before_cancel["feeds"]) == 1, "初始状态应只有既有订阅")
        require(len(before_cancel["articles"]) == 1, "初始状态应只有既有文章")
        write_json(artifacts / "state-before-cancel.json", before_cancel)
        (artifacts / "database-before-preview.json").write_bytes(database.read_bytes())
        require(not feed_requests, f"刷新前不应访问订阅源：{feed_requests}")
        feed_request_evidence["before_import"] = list(feed_requests)
        database_sha256_evidence["before_preview"] = file_sha256(database)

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
                write_json(artifacts / "opml-preview-result.json", preview_response.value.json())
                panel = page.locator("#opmlPanel")
                panel.wait_for(state="visible")
                summary = page.locator("#opmlSummary")
                summary_text = summary.inner_text()
                for expected in ("2 个可新增", "1 个已存在", "1 个文件内重复", "2 个无法导入"):
                    require(expected in summary_text, f"OPML 预览缺少预期分类 {expected!r}：{summary_text}")
                require(page.locator("#opmlList input[type=checkbox]").count() == 2, "预览应仅勾选两个新订阅")
                capture_screenshot(page, artifacts / "opml-preview-before-cancel.png")
                require(not feed_requests, f"OPML 预览阶段访问了订阅源：{feed_requests}")
                preview_database_sha256 = file_sha256(database)
                require(
                    preview_database_sha256 == database_sha256_evidence["before_preview"],
                    "OPML 预览不应写入数据库",
                )
                database_sha256_evidence["after_preview"] = preview_database_sha256
                feed_request_evidence["after_preview"] = list(feed_requests)

                page.locator("#opmlCancel").click()
                panel.wait_for(state="hidden")
                require("已取消 OPML 导入" in page.locator("#notice").inner_text(), "取消操作未显示成功提示")
                after_cancel = state_snapshot(base_url)
                write_json(artifacts / "state-after-cancel.json", after_cancel)
                (artifacts / "database-after-cancel.json").write_bytes(database.read_bytes())
                require(after_cancel == before_cancel, "取消 OPML 预览不应修改订阅或文章状态")
                cancelled_database_sha256 = file_sha256(database)
                require(
                    cancelled_database_sha256 == preview_database_sha256,
                    "取消 OPML 预览不应写入数据库",
                )
                require(not feed_requests, f"取消预览阶段访问了订阅源：{feed_requests}")
                database_sha256_evidence["after_cancel"] = cancelled_database_sha256
                feed_request_evidence["after_cancel"] = list(feed_requests)
                capture_screenshot(page, artifacts / "opml-after-cancel.png")

                page.locator("#opmlImportBtn").click()
                page.locator("#opmlFile").set_input_files(str(opml_path))
                panel.wait_for(state="visible")
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/opml/import"
                    and response.request.method == "POST"
                ) as import_response:
                    page.locator("#opmlConfirm").click()
                response = import_response.value
                require(response.status == 200, f"OPML 确认导入返回 HTTP {response.status}")
                imported = response.json()
                require(
                    imported.get("added") == 2
                    and imported.get("skipped") == 2
                    and imported.get("invalid") == 2,
                    f"确认导入应新增两个、跳过两个并报告两个无效项目：{imported}",
                )
                require(
                    [
                        (entry.get("url"), entry.get("status"))
                        for entry in imported.get("entries", [])
                    ]
                    == [
                        (existing_url, "existing"),
                        (feed_origin + "/feeds/new-a.xml", "added"),
                        (feed_origin + "/feeds/new-b.xml", "added"),
                        (feed_origin + "/feeds/new-a.xml", "duplicate"),
                        ("file:///tmp/not-a-feed.xml", "invalid"),
                        ("", "invalid"),
                    ],
                    f"确认导入应逐条报告全部六个项目的最终状态：{imported}",
                )
                require(not feed_requests, f"确认导入阶段访问了订阅源：{feed_requests}")
                feed_request_evidence["after_confirm"] = list(feed_requests)
                write_json(
                    artifacts / "opml-import-result.json",
                    {"http_status": response.status, **imported},
                )
                panel.wait_for(state="hidden")
                after_import = state_snapshot(base_url)
                write_json(artifacts / "state-after-import.json", after_import)
                (artifacts / "database-after-import.json").write_bytes(database.read_bytes())
                database_sha256_evidence["after_confirm"] = file_sha256(database)
                require(
                    database_sha256_evidence["after_confirm"] != cancelled_database_sha256,
                    "确认导入应将所选新订阅写入数据库",
                )
                require(len(after_import["feeds"]) == 3, "确认后应保留一个既有并新增两个订阅")
                require(
                    after_import["feeds"][existing_url]["title"] == EXISTING_FEED_TITLE
                    and after_import["feeds"][existing_url]["category"] == "原有订阅",
                    "确认导入不应覆盖既有订阅的标题或分组",
                )
                require(len(after_import["articles"]) == 1, "导入订阅不应绕过刷新直接抓取文章")
                require(
                    after_import["articles"][existing_article["id"]]["read_at"] == read_at_before,
                    "确认导入不应改变既有文章的已读时间",
                )
                page.wait_for_function(
                    "() => document.querySelector('#notice')?.textContent.includes('成功新增 2 个')"
                )
                capture_screenshot(page, artifacts / "opml-after-confirm.png")

                with page.expect_response(
                    lambda response: response.url == base_url + "/api/refresh"
                    and response.request.method == "POST"
                ) as refresh_response:
                    page.locator("#refreshBtn").click()
                response = refresh_response.value
                require(response.status == 200, f"网页刷新返回 HTTP {response.status}")
                refreshed = response.json()
                write_json(
                    artifacts / "refresh-result.json",
                    {"http_status": response.status, **refreshed},
                )
                require(
                    refreshed.get("updated") == 3
                    and refreshed.get("new_articles") == 2
                    and not refreshed.get("errors"),
                    f"刷新应处理三条本地来源并新增两篇文章：{refreshed}",
                )
                page.wait_for_function(
                    "() => document.querySelector('#notice')?.textContent.includes('更新完成')"
                )
                after_refresh = state_snapshot(base_url)
                write_json(artifacts / "state-after-refresh.json", after_refresh)
                (artifacts / "database-after-refresh.json").write_bytes(database.read_bytes())
                feed_request_evidence["after_refresh"] = list(feed_requests)
                require(len(after_refresh["feeds"]) == 3, "刷新后订阅数量应保持为三条")
                require(len(after_refresh["articles"]) == 3, "刷新后应恰有三篇文章")
                require(
                    after_refresh["articles"][existing_article["id"]]["read_at"] == read_at_before,
                    "刷新导入后的订阅不应改变既有文章的已读时间",
                )
                require(
                    sum(path.endswith(".xml") for path in feed_requests) >= 3,
                    f"刷新没有真实访问全部本地 RSS/Atom：{feed_requests}",
                )
                require(
                    any(path == "/feeds/new-b.xml" for path in feed_requests),
                    f"刷新没有请求 OPML 中标记为 Atom 的订阅：{feed_requests}",
                )
                require(
                    any(item["title"] == "OPML 导入烟测：第二条来源文章"
                        for item in after_refresh["articles"].values()),
                    "Atom 来源文章没有被真实解析并保存",
                )

                page.locator("#articlesTab").click()
                imported_card = page.locator("#articles .article").filter(
                    has_text=IMPORTED_ARTICLE_TITLE
                )
                imported_card.wait_for(state="visible")
                imported_card.locator("details.article-detail > summary").click()
                require(
                    imported_card.locator("details.article-detail").evaluate(
                        "element => element.open"
                    ),
                    "点击新文章详情后应展开阅读内容",
                )
                capture_screenshot(page, artifacts / "opml-article-open.png")
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/digest/read"
                    and response.request.method == "POST"
                ) as read_response:
                    imported_card.locator(".read-status-toggle").click()
                response = read_response.value
                require(response.status == 200, f"新文章标记已读返回 HTTP {response.status}")
                page.wait_for_function(
                    "title => [...document.querySelectorAll('#articles .article')].some(card => "
                    "card.textContent.includes(title) && card.querySelector('.article-read-status')?.textContent === '已读')",
                    arg=IMPORTED_ARTICLE_TITLE,
                )

                final_state = state_snapshot(base_url)
                write_json(artifacts / "state-final.json", final_state)
                (artifacts / "database-final.json").write_bytes(database.read_bytes())
                require(len(final_state["feeds"]) == 3, "最终订阅数量应为三条")
                require(len(final_state["articles"]) == 3, "最终文章数量应为三篇")
                require(
                    final_state["articles"][existing_article["id"]]["read_at"] == read_at_before,
                    "最终既有文章的已读时间必须与导入前完全一致",
                )
                imported_article = next(
                    item
                    for item in final_state["articles"].values()
                    if item["title"] == IMPORTED_ARTICLE_TITLE
                )
                require(imported_article["read_at"], "新文章应在网页中打开并成功标记已读")
                capture_screenshot(page, artifacts / "opml-import-final.png")
                require(
                    all(
                        urlsplit(request_url).netloc == urlsplit(base_url).netloc
                        for request_url in browser_requests
                        if urlsplit(request_url).scheme in {"http", "https"}
                    ),
                    f"浏览器访问了 Feedloom 本地服务以外的地址：{browser_requests}",
                )
                write_json(
                    artifacts / "network-evidence.json",
                    {
                        "feed_requests": feed_request_evidence,
                        "database_sha256": database_sha256_evidence,
                        "browser_requests": browser_requests,
                    },
                )
                require_browser_clean(browser_errors)
                context.close()
            finally:
                if browser.is_connected():
                    browser.close()

        print("通过：浏览器通过文件选择器预览、取消并确认导入嵌套中文 OPML。", flush=True)
        print("通过：取消前后数据库 SHA-256 相同；导入阶段未请求 RSS/Atom 源或外部页面。", flush=True)
        print("通过：真实本地 RSS/Atom 刷新新增两篇文章，既有已读时间保持不变。", flush=True)
        print("通过：网页打开并标记新文章已读；订阅数为 3，文章数为 3。", flush=True)
        print(f"截图、日志和状态快照：{artifacts}", flush=True)
        print(f"应用日志：{log_path}", flush=True)
    except Exception:
        try:
            if page is not None and not page.is_closed():
                page.screenshot(
                    path=str(artifacts / "opml-import-failure.png"), full_page=True
                )
        except Exception:
            pass
        raise
    finally:
        stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
            feed_thread.join(timeout=2)
        web_log.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="用真实本地 RSS、Feedloom 网页和 Chromium 烟测 OPML 订阅导入。"
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="临时数据库、日志、截图和状态快照目录（默认在 TMPDIR 下保留）。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-opml-subscription-import-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
