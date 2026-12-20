#!/usr/bin/env python3
"""用真实本地 RSS、正式网页入口与已有 Chromium 验证专题阅读链接。"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

SOURCE_A = "专题阅读 · 城市观察"
SOURCE_B = "专题阅读 · 流域周刊"
TITLE_MATCH = "气候观察：城市韧性"
SUMMARY_MATCH = "屋顶花园研究"
FULLTEXT_MATCH = "海岸湿地研究"
READ_MATCH = "气候观察：已读资料"
OTHER_MATCH = "气候观察：流域协作"
UNRELATED_A = "周末书单"
UNRELATED_B = "社区音乐日历"
SAVED_FULLTEXT = "已保存的离线全文：气候变化中的海盐实验，记录湿地保护的长期成果。"
ALL_TITLES = {TITLE_MATCH, SUMMARY_MATCH, FULLTEXT_MATCH, READ_MATCH, OTHER_MATCH, UNRELATED_A, UNRELATED_B}
MATCHING_TITLES = {TITLE_MATCH, SUMMARY_MATCH, FULLTEXT_MATCH, READ_MATCH, OTHER_MATCH}
UNREAD_SOURCE_A = {TITLE_MATCH, SUMMARY_MATCH, FULLTEXT_MATCH}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def bootstrap_playwright(artifacts: Path) -> int | None:
    try:
        available = importlib.util.find_spec("playwright.sync_api") is not None
    except ModuleNotFoundError:
        available = False
    if available:
        return None
    require(not os.environ.get("FEEDLOOM_LINKS_SMOKE_BOOTSTRAPPED"), "临时虚拟环境中仍缺少 Playwright，请查看 bootstrap.log。")
    environment = dict(os.environ, FEEDLOOM_LINKS_SMOKE_BOOTSTRAPPED="1")
    virtualenv = artifacts / "python-venv"
    print("未安装 Playwright Python 包，正在 TMPDIR 中创建临时虚拟环境；不会下载浏览器。", flush=True)
    with (artifacts / "bootstrap.log").open("a", encoding="utf-8") as log:
        for command in (
            [sys.executable, "-m", "venv", str(virtualenv)],
            [str(virtualenv / "bin" / "python"), "-m", "pip", "install", "--no-input", "--no-cache-dir", "playwright"],
        ):
            result = subprocess.run(command, cwd=artifacts, env=environment, stdout=log, stderr=subprocess.STDOUT)
            require(result.returncode == 0, "Playwright Python 依赖自举失败，请查看 bootstrap.log；本脚本不会安装 Chromium。")
    return subprocess.call(
        [str(virtualenv / "bin" / "python"), str(Path(__file__).resolve()), "--artifacts-dir", str(artifacts)],
        cwd=ROOT,
        env=environment,
    )


def existing_chromium(playwright) -> Path:
    explicit = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if explicit:
        executable = Path(explicit).expanduser().resolve()
        require(executable.is_file() and os.access(executable, os.X_OK), f"指定的已有 Chromium 不可执行：{executable}")
        return executable
    expected = Path(playwright.chromium.executable_path)
    if expected.is_file():
        return expected
    roots = [Path.home() / ".cache" / "ms-playwright"]
    for variable in ("PLAYWRIGHT_BROWSERS_PATH", "FEEDLOOM_ORIGINAL_XDG_CACHE_HOME"):
        value = os.environ.get(variable)
        if value and value != "0":
            roots.append(Path(value) / "ms-playwright" if variable.endswith("CACHE_HOME") else Path(value))
    candidates = [candidate for root in roots for candidate in root.glob("chromium-*/chrome-linux*/chrome")]
    candidates.sort(key=lambda candidate: candidate.stat().st_mtime, reverse=True)
    for candidate in candidates:
        if os.access(candidate, os.X_OK):
            return candidate
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        executable = shutil.which(name)
        if executable:
            return Path(executable)
    raise RuntimeError("没有找到已有 Chromium。请设置 PLAYWRIGHT_CHROMIUM_EXECUTABLE 指向现有浏览器，或在 CI 中预先准备 Chromium；本脚本绝不下载浏览器。")


def fixture_server(artifacts: Path, name: str, title: str, entries: list[dict]):
    requests: list[dict] = []
    fixture = artifacts / f"{name}.xml"
    article_paths = {"/articles/" + entry["slug"]: entry for entry in entries}

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append({"method": "GET", "path": self.path})
            if self.path == "/feed.xml":
                document = fixture.read_bytes()
                content_type = "application/rss+xml; charset=utf-8"
            elif self.path in article_paths:
                entry = article_paths[self.path]
                document = (
                    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
                    '<link rel="icon" href="data:,"><title>真实本地原文</title></head><body>'
                    f'<article><h1>{entry["title"]}</h1><p>这是通过本地 HTTP 服务实际打开的原文页面。</p>'
                    "<p>未保存的远端暗号：极地浮标。</p></article></body></html>"
                ).encode("utf-8")
                content_type = "text/html; charset=utf-8"
            elif self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_arguments: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    rss = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(rss, "channel")
    ElementTree.SubElement(channel, "title").text = title
    ElementTree.SubElement(channel, "link").text = origin + "/"
    for index, entry in enumerate(entries, start=1):
        item = ElementTree.SubElement(channel, "item")
        ElementTree.SubElement(item, "title").text = entry["title"]
        ElementTree.SubElement(item, "description").text = entry["summary"]
        ElementTree.SubElement(item, "link").text = origin + "/articles/" + entry["slug"]
        ElementTree.SubElement(item, "pubDate").text = f"{index:02d} Dec 2026 10:00:00 GMT"
    fixture.write_bytes(ElementTree.tostring(rss, encoding="utf-8", xml_declaration=True))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requests


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    document = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if document is not None else {}
    request = Request(base_url + path, data=document, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{error.read().decode('utf-8', errors='replace')}") from error


def start_web(database: Path, artifacts: Path):
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        port = connection.getsockname()[1]
    log_path = artifacts / "web.log"
    log = log_path.open("a", encoding="utf-8")
    command = [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web", "--host", "127.0.0.1", "--port", str(port)]
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    return process, log, f"http://127.0.0.1:{port}"


def wait_for_web(process, base_url: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        require(process.poll() is None, f"正式网页进程提前退出：{process.returncode}，请查看 web.log。")
        try:
            require(isinstance(request_json(base_url, "/api/feeds").get("feeds"), list), "网页就绪响应无效。")
            return
        except (URLError, OSError):
            time.sleep(0.1)
    raise RuntimeError("正式网页服务未能及时启动，请查看 web.log。")


def state_snapshot(articles: list[dict]) -> dict:
    return {
        article["id"]: {
            "title": article["title"],
            "feed_id": article["feed_id"],
            "read_at": article.get("read_at", ""),
            "is_favorite": bool(article.get("is_favorite", False)),
            "fulltext_fetched_at": article.get("fulltext_fetched_at", ""),
            "fulltext_text": article.get("fulltext_text", ""),
        }
        for article in articles
    }


def assert_filters(page, query: str = "", feed: str = "", read: str = "", source: str = "") -> None:
    parameters = parse_qs(urlsplit(page.url).query)
    for key, expected in (("q", query), ("feed", feed), ("read", read)):
        require(parameters.get(key, [""]) == [expected], f"URL 中的 {key} 未还原：{page.url}")
    require(page.locator("#search").input_value() == query, "搜索输入框未还原。")
    require(page.locator("#articleReadFilter").input_value() == read, "已读筛选未还原。")
    require(page.locator("#articleView").is_visible(), "阅读链接没有自动进入文章列表。")
    selected_source = page.locator("#feeds .feed.active").inner_text()
    require((source in selected_source) if feed else selected_source == "全部文章", f"订阅源选中态未还原：{selected_source}")


def assert_results(page, expected: set[str], label: str, evidence: dict) -> None:
    page.wait_for_function(
        "expected => !document.querySelector('#articleView').hidden && "
        "JSON.stringify([...document.querySelectorAll('#articles .article h2')].map(node => node.textContent.trim()).sort()) === JSON.stringify([...expected].sort())",
        arg=sorted(expected),
    )
    if not expected:
        page.locator("#articles .empty").wait_for(state="visible")
    page.wait_for_load_state("networkidle")
    actual = page.locator("#articles .article").evaluate_all(
        "cards => cards.map(card => ({id: card.dataset.articleId, title: card.querySelector('h2').textContent.trim()}))"
    )
    require({article["title"] for article in actual} == expected, f"{label} 的实际结果集不符：{actual}")
    expected_ids = {evidence["article_ids"][title] for title in expected}
    require({article["id"] for article in actual} == expected_ids, f"{label} 的实际文章 ID 不符：{actual}")
    evidence["stages"].append({"stage": label, "url": page.url, "articles": actual})


def run_smoke(artifacts: Path, evidence: dict) -> None:
    from playwright.sync_api import sync_playwright

    from feedloom.store import Store

    servers = []
    process = None
    web_log = None
    browser = None
    database = artifacts / "feedloom.json"
    fixture_entries = (
        ("source-a", SOURCE_A, [
            {"slug": "urban", "title": TITLE_MATCH, "summary": "城市适应能力的长期观察。"},
            {"slug": "garden", "title": SUMMARY_MATCH, "summary": "绿色屋顶如何应对气候变化。"},
            {"slug": "wetland", "title": FULLTEXT_MATCH, "summary": "本文仅提供简短的湿地研究摘要。"},
            {"slug": "archive", "title": READ_MATCH, "summary": "已经读过的历史资料。"},
            {"slug": "books", "title": UNRELATED_A, "summary": "文学与历史的新书推荐。"},
        ]),
        ("source-b", SOURCE_B, [
            {"slug": "river", "title": OTHER_MATCH, "summary": "跨地区合作的调查记录。"},
            {"slug": "music", "title": UNRELATED_B, "summary": "本周的室内乐与合唱安排。"},
        ]),
    )
    try:
        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        for name, title, entries in fixture_entries:
            server, thread, requests = fixture_server(artifacts, name, title, entries)
            servers.append((server, thread, requests))
            evidence["source_requests"][name] = requests
            ElementTree.SubElement(body, "outline", {"type": "rss", "text": title, "xmlUrl": f"http://127.0.0.1:{server.server_port}/feed.xml"})
        opml_xml = ElementTree.tostring(opml, encoding="unicode")
        (artifacts / "subscriptions.opml").write_text(opml_xml, encoding="utf-8")
        process, web_log, base_url = start_web(database, artifacts)
        evidence["base_url"] = base_url
        wait_for_web(process, base_url)
        preview = request_json(base_url, "/api/opml/preview", "POST", {"xml": opml_xml})
        require(len(preview.get("feeds", [])) == 2, f"OPML 未预览两个真实 RSS：{preview}")
        imported = request_json(base_url, "/api/opml/import", "POST", {"feeds": preview["feeds"]})
        require(imported.get("added") == 2, f"OPML 未导入两个真实 RSS：{imported}")

        with sync_playwright() as playwright:
            executable = existing_chromium(playwright)
            evidence["chromium"] = str(executable)
            browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
            context = browser.new_context(viewport={"width": 1440, "height": 1100}, permissions=["clipboard-read", "clipboard-write"])
            context.set_default_timeout(15000)
            def capture_page(page) -> None:
                page.on("pageerror", lambda error: evidence["browser_errors"]["pageerror"].append(str(error)))
                page.on("console", lambda message: evidence["browser_errors"]["console.error"].append(message.text) if message.type == "error" else None)

            context.on("page", capture_page)
            context.on("request", lambda request: evidence["browser_requests"].append({"method": request.method, "url": request.url}))
            context.on("response", lambda response: evidence["browser_errors"]["http_5xx"].append(f"HTTP {response.status} {response.url}") if response.status >= 500 else None)
            page = context.new_page()
            page.goto(base_url + "/", wait_until="networkidle")
            page.locator("#articlesTab").click()
            with page.expect_response(lambda response: urlsplit(response.url).path == "/api/refresh" and response.request.method == "POST") as refresh_response:
                page.locator("#refreshBtn").click()
            refreshed = refresh_response.value.json()
            require(refreshed.get("new_articles") == 7 and not refreshed.get("errors"), f"正式网页刷新未抓取七篇文章：{refreshed}")
            page.wait_for_function("!document.querySelector('#refreshBtn').disabled && document.querySelectorAll('#articles .article').length === 7")
            page.wait_for_load_state("networkidle")
            evidence["official_refresh"] = refreshed
            page.screenshot(path=str(artifacts / "00-official-refresh-multiple-sources.png"), full_page=True)
            baseline_requests = {name: list(requests) for name, requests in evidence["source_requests"].items()}
            require(all(requests == [{"method": "GET", "path": "/feed.xml"}] for requests in baseline_requests.values()), f"刷新时意外访问了原文：{baseline_requests}")
            evidence["source_requests_after_refresh"] = baseline_requests

            store = Store(database)
            articles = store.articles(limit=None, include_muted=True)
            by_title = {article["title"]: article for article in articles}
            require(set(by_title) == ALL_TITLES, f"真实 RSS 样本不完整：{set(by_title)}")
            evidence["article_ids"] = {title: article["id"] for title, article in by_title.items()}
            evidence["article_sources"] = {title: article["feed_id"] for title, article in by_title.items()}
            require(len(set(evidence["article_sources"].values())) == 2, "正式刷新结果没有覆盖两个独立订阅来源。")
            feed_id = by_title[TITLE_MATCH]["feed_id"]
            require(store.mark_article_read(by_title[READ_MATCH]["id"]), "无法预置已读样本。")
            require(store.set_article_favorite(by_title[SUMMARY_MATCH]["id"], True), "无法预置收藏样本。")
            store.save_fulltext(by_title[FULLTEXT_MATCH]["id"], FULLTEXT_MATCH, f"<p>{SAVED_FULLTEXT}</p>", SAVED_FULLTEXT)
            before = state_snapshot(Store(database).articles(limit=None, include_muted=True))
            original_database = database.read_bytes()
            write_json(artifacts / "states-before.json", before)
            evidence["states_before"] = before
            interaction_start = len(evidence["browser_requests"])

            page.reload(wait_until="networkidle")
            page.locator("#articlesTab").click()
            assert_results(page, ALL_TITLES, "全部真实订阅文章", evidence)
            for keyword, expected, label in (
                ("城市韧性", {TITLE_MATCH}, "中文标题命中"),
                ("绿色屋顶", {SUMMARY_MATCH}, "中文摘要命中"),
                ("海盐实验", {FULLTEXT_MATCH}, "已保存全文命中"),
                ("极地浮标", set(), "未保存的远端全文不得被搜索抓取"),
                ("气候", MATCHING_TITLES, "跨来源主题搜索"),
            ):
                page.locator("#search").fill(keyword)
                assert_results(page, expected, label, evidence)
                assert_filters(page, query=keyword)

            page.locator("#feeds .feed").filter(has_text=SOURCE_A).click()
            assert_results(page, UNREAD_SOURCE_A | {READ_MATCH}, "主题与来源组合", evidence)
            assert_filters(page, query="气候", feed=feed_id, source=SOURCE_A)
            page.locator("#articleReadFilter").select_option("read")
            assert_results(page, {READ_MATCH}, "主题与来源及已读组合", evidence)
            assert_filters(page, query="气候", feed=feed_id, read="read", source=SOURCE_A)
            page.locator("#articleReadFilter").select_option("unread")
            assert_results(page, UNREAD_SOURCE_A, "主题与来源及未读组合", evidence)
            assert_filters(page, query="气候", feed=feed_id, read="unread", source=SOURCE_A)

            page.locator("#copyReadingLink").click()
            page.wait_for_function("document.querySelector('#readingLinkStatus').textContent.includes('已复制')")
            copied_url = page.evaluate("navigator.clipboard.readText()")
            require(copied_url == page.url, f"复制的阅读链接与当前筛选 URL 不一致：{copied_url} != {page.url}")
            copied_parts = urlsplit(copied_url)
            copied_parameters = parse_qs(copied_parts.query)
            require(not copied_parts.username and not copied_parts.password, "复制的阅读链接包含 URL 用户名或密码。")
            require(copied_parts.path == "/" and not copied_parts.fragment, f"复制的阅读链接包含非筛选路径或片段：{copied_url}")
            require(set(copied_parameters) == {"q", "feed", "read"}, f"复制的阅读链接包含非筛选参数：{copied_parameters}")
            require(copied_parameters == {"q": ["气候"], "feed": [feed_id], "read": ["unread"]}, f"复制的筛选参数与当前条件不符：{copied_parameters}")
            require(
                not any(value in copied_url for value in (SAVED_FULLTEXT, "城市适应能力的长期观察。", "未保存的远端暗号：极地浮标。")),
                "复制的阅读链接包含文章正文或原文内容。",
            )
            require(
                not any(f"127.0.0.1:{server.server_port}/feed.xml" in copied_url for server, _thread, _requests in servers),
                "复制的阅读链接包含订阅源地址。",
            )
            evidence["link_safety"] = {
                "url_userinfo": False,
                "query_keys": sorted(copied_parameters),
                "contains_subscription_url": False,
                "contains_article_body": False,
            }
            evidence["copied_url"] = copied_url
            (artifacts / "copied-reading-link.txt").write_text(copied_url + "\n", encoding="utf-8")
            page.screenshot(path=str(artifacts / "01-filtered-reading-link.png"), full_page=True)
            page.reload(wait_until="networkidle")
            assert_results(page, UNREAD_SOURCE_A, "刷新后恢复阅读链接", evidence)
            assert_filters(page, query="气候", feed=feed_id, read="unread", source=SOURCE_A)

            reopened = context.new_page()
            reopened.goto(copied_url, wait_until="networkidle")
            assert_results(reopened, UNREAD_SOURCE_A, "新页面重开复制链接", evidence)
            assert_filters(reopened, query="气候", feed=feed_id, read="unread", source=SOURCE_A)
            reopened.screenshot(path=str(artifacts / "02-reopened-reading-link.png"), full_page=True)
            reopened.goto(base_url + "/", wait_until="networkidle")
            reopened.go_back(wait_until="networkidle")
            assert_results(reopened, UNREAD_SOURCE_A, "浏览器后退恢复阅读链接", evidence)
            assert_filters(reopened, query="气候", feed=feed_id, read="unread", source=SOURCE_A)

            card = reopened.locator(f'#articles .article[data-article-id="{by_title[FULLTEXT_MATCH]["id"]}"]')
            card.locator(":scope > details.article-detail > summary").click()
            require(card.locator("details.article-detail").get_attribute("open") is not None, "站内阅读器没有打开。")
            card.get_by_role("button", name="阅读提取全文", exact=True).click()
            require(card.locator(".fulltext-body:visible").inner_text() == SAVED_FULLTEXT, "阅读器没有显示已保存的全文。")
            reopened.screenshot(path=str(artifacts / "03-saved-fulltext-reader.png"), full_page=True)
            card.get_by_role("button", name="返回文章列表", exact=True).click()
            require(card.locator("details.article-detail").get_attribute("open") is None, "返回列表没有关闭站内阅读器。")
            assert_results(reopened, UNREAD_SOURCE_A, "站内阅读返回后保留筛选", evidence)
            assert_filters(reopened, query="气候", feed=feed_id, read="unread", source=SOURCE_A)

            card.locator(":scope > details.article-detail > summary").click()
            with reopened.expect_popup() as popup_event:
                card.locator("a.detail-link").click()
            popup = popup_event.value
            popup.wait_for_load_state("networkidle")
            require(popup.url == by_title[FULLTEXT_MATCH]["link"], f"原文没有通过真实链接打开：{popup.url}")
            require(popup.locator("h1").inner_text() == FULLTEXT_MATCH, "真实原文的标题不正确。")
            popup.screenshot(path=str(artifacts / "04-real-original-page.png"), full_page=True)
            evidence["original_page_url"] = popup.url
            popup.close()
            reopened.bring_to_front()
            card.get_by_role("button", name="返回文章列表", exact=True).click()
            assert_results(reopened, UNREAD_SOURCE_A, "关闭原文标签返回后保留筛选", evidence)
            assert_filters(reopened, query="气候", feed=feed_id, read="unread", source=SOURCE_A)
            reopened.screenshot(path=str(artifacts / "05-reading-returned-to-unread-list.png"), full_page=True)

            reopened.locator("#search").fill("不存在的中文专题")
            assert_results(reopened, set(), "无结果解释", evidence)
            empty_text = reopened.locator("#articles .empty").inner_text()
            require("没有" in empty_text and any(word in empty_text for word in ("调整", "清除", "筛选", "搜索")), f"无结果页面缺少解释和恢复提示：{empty_text}")
            evidence["empty_result_explanation"] = empty_text
            reopened.screenshot(path=str(artifacts / "06-empty-results.png"), full_page=True)
            reopened.locator("#clearArticleFilters").click()
            assert_results(reopened, ALL_TITLES, "清除专题筛选恢复全部结果", evidence)
            assert_filters(reopened)
            reopened.screenshot(path=str(artifacts / "07-cleared-filters.png"), full_page=True)

            after = state_snapshot(Store(database).articles(limit=None, include_muted=True))
            write_json(artifacts / "states-after.json", after)
            evidence["states_after"] = after
            require(after == before, "搜索、复制、站内阅读或打开原文改变了逐 ID 阅读/收藏/全文状态。")
            require(database.read_bytes() == original_database, "只读浏览流程意外修改了数据库。")
            interaction_requests = evidence["browser_requests"][interaction_start:]
            mutations = [request for request in interaction_requests if request["method"] not in ("GET", "HEAD", "OPTIONS")]
            fulltext_requests = [request for request in interaction_requests if "/fulltext" in urlsplit(request["url"]).path]
            require(not mutations, f"只读浏览触发了写入请求：{mutations}")
            require(not fulltext_requests, f"搜索或阅读触发了全文抓取：{fulltext_requests}")
            for name, requests in evidence["source_requests"].items():
                expected = baseline_requests[name] + ([{"method": "GET", "path": "/articles/wetland"}] if name == "source-a" else [])
                require(requests == expected, f"搜索或筛选触发额外 RSS/原文抓取：{name}: {requests}")
            evidence["readonly_checks"] = {"article_states_unchanged": True, "database_bytes_unchanged": True, "mutation_requests": mutations, "fulltext_requests": fulltext_requests}
            require(not any(evidence["browser_errors"].values()), f"浏览器错误不为零：{evidence['browser_errors']}")
            context.close()
            browser.close()
            browser = None
    finally:
        if browser is not None:
            try:
                for context in browser.contexts:
                    for index, page in enumerate(context.pages):
                        if not page.is_closed():
                            page.screenshot(path=str(artifacts / f"failure-page-{index}.png"), full_page=True, timeout=5000)
                browser.close()
            except Exception:
                pass
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if web_log is not None:
            web_log.close()
        for server, thread, _requests in servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", type=Path, help="TMPDIR 下保留证据的目录（默认自动创建）")
    arguments = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    artifacts = arguments.artifacts_dir.resolve() if arguments.artifacts_dir else Path(tempfile.mkdtemp(prefix="feedloom-topic-reading-links-", dir=temporary_root))
    require(artifacts.is_relative_to(temporary_root), f"证据目录必须位于 TMPDIR 下：{temporary_root}")
    artifacts.mkdir(parents=True, exist_ok=True)
    if os.environ.get("XDG_CACHE_HOME") and not os.environ.get("FEEDLOOM_ORIGINAL_XDG_CACHE_HOME"):
        os.environ["FEEDLOOM_ORIGINAL_XDG_CACHE_HOME"] = os.environ["XDG_CACHE_HOME"]
    os.environ.update({"PYTHONDONTWRITEBYTECODE": "1", "PIP_CACHE_DIR": str(artifacts / "cache" / "pip"), "XDG_CACHE_HOME": str(artifacts / "cache"), "TMPDIR": str(temporary_root)})
    evidence = {"status": "running", "artifacts": str(artifacts), "stages": [], "source_requests": {}, "browser_requests": [], "browser_errors": {"console.error": [], "pageerror": [], "http_5xx": []}}
    print(f"专题阅读链接烟测证据目录：{artifacts}", flush=True)
    try:
        bootstrapped = bootstrap_playwright(artifacts)
        if bootstrapped is not None:
            return bootstrapped
        run_smoke(artifacts, evidence)
        evidence["status"] = "passed"
        print("专题阅读链接烟测通过：真实 RSS、中文匹配、组合筛选、复制/刷新/重开/后退、站内与原文返回、只读状态及零浏览器错误。", flush=True)
        return 0
    except Exception as error:
        evidence["status"] = "failed"
        evidence["error"] = str(error)
        (artifacts / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        print(f"专题阅读链接烟测失败：{error}", file=sys.stderr, flush=True)
        return 1
    finally:
        if evidence["status"] != "running":
            write_json(artifacts / "results.json", evidence)
            print(f"结果：{artifacts / 'results.json'}", flush=True)
            print(f"数据库：{artifacts / 'feedloom.json'}；网页日志：{artifacts / 'web.log'}", flush=True)
            print(f"截图：{artifacts}/*.png；逐 ID 状态：{artifacts}/states-*.json", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
