#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"
: "${TMPDIR:?请先设置 TMPDIR；所有临时文件必须位于指定目录中。}"

exec "${FEEDLOOM_SMOKE_PYTHON:-python3}" - "$ROOT" <<'PY'
from __future__ import annotations

import base64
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

from playwright.sync_api import sync_playwright

from feedloom.store import Store


ROOT = Path(sys.argv[1])
EXAMPLES = ROOT / "examples" / "offline_reading"
ARTIFACT_ROOT = Path(
    os.environ.get("FEEDLOOM_SMOKE_ARTIFACT_ROOT") or os.environ["TMPDIR"]
)
ARTIFACTS = Path(tempfile.mkdtemp(prefix="feedloom-offline-reading-", dir=ARTIFACT_ROOT))
PACK_TITLE = "通勤阅读 · 离线简报（2026）"
FULL_TITLE = "离线正文：中文标题 & 标点「优先」"
SUMMARY_TITLE = "仅有摘要的文章：不是全文（已明确标注）"
SENTINEL_TITLE = "未选择文章：不得出现在阅读包"
SYNTHETIC_CREDENTIAL_CANARY = "FEEDLOOM_SYNTHETIC_CREDENTIAL_CANARY_NOT_A_SECRET"
MALICIOUS_SCRIPT_MARKER = "__feedloomSubscriptionScriptExecuted"
FULL_PARAGRAPHS = [
    "已保存正文第一段：早高峰通勤时可离线阅读；A & B 仍应显示为文本。",
    "已保存正文第二段：特殊字符「中文」— 以及标点（？，！）都可保留。",
]
FULL_SUMMARY = "重新抓取 RSS 的摘要内容不应覆盖已保存全文。"
SUMMARY_TEXT = "仅保存的订阅摘要：这是可读内容，但不是全文。"
SENTINEL_TEXT = "未选哨兵正文：该文章不应导出。"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB9sAAAAASUVORK5CYII="
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def make_feed_server(filename: str, sample: str, feed_format: str, article_sample: str | None = None):
    requests: list[str] = []
    fixture = ARTIFACTS / filename
    feed_path = "/feed.atom" if feed_format == "atom" else "/feed.xml"

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            if self.path == feed_path:
                document = fixture.read_bytes()
                content_type = (
                    "application/atom+xml; charset=utf-8"
                    if feed_format == "atom"
                    else "application/rss+xml; charset=utf-8"
                )
            elif self.path == "/uncached-image.png":
                document = PNG
                content_type = "image/png"
            elif self.path == "/malicious.js?credential=" + SYNTHETIC_CREDENTIAL_CANARY:
                document = f"window.{MALICIOUS_SCRIPT_MARKER} = true;".encode("utf-8")
                content_type = "application/javascript; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    replacements = {
        "__FEED_ORIGIN__": origin,
        "__CREDENTIAL_CANARY__": SYNTHETIC_CREDENTIAL_CANARY,
    }

    def load_sample(name: str) -> bytes:
        content = (EXAMPLES / name).read_text(encoding="utf-8")
        for placeholder, value in replacements.items():
            content = content.replace(placeholder, value)
        return content.encode("utf-8")

    if article_sample is not None:
        article_html = load_sample(article_sample)
        (ARTIFACTS / article_sample).write_bytes(article_html)
        replacements["__ARTICLE_HTML__"] = article_html.decode("utf-8")
    fixture.write_bytes(load_sample(sample))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requests


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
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
        [sys.executable, "-u", "-m", "feedloom", "--db", str(database),
         "web", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )


def wait_for_web(process: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 20
    last_error = None
    while time.monotonic() < deadline:
        require(process.poll() is None, f"Feedloom 网页进程已退出，状态码为 {process.returncode}")
        try:
            payload = request_json(base_url, "/api/feeds")
            require(isinstance(payload.get("feeds"), list), "网页就绪检查返回了无效响应")
            return
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"Feedloom 网页启动失败：{last_error}；请查看 {ARTIFACTS / 'web.log'}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def stop_feed_servers(servers: list) -> None:
    for server, thread, _requests in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    servers.clear()


def article_states(articles: list[dict]) -> dict:
    return {
        article["id"]: {
            "read_at": article.get("read_at", ""),
            "is_favorite": bool(article.get("is_favorite", False)),
        }
        for article in articles
    }


def capture_browser_errors(page, errors: dict[str, list[str]]) -> None:
    page.on("pageerror", lambda error: errors["pageerror"].append(str(error)))
    page.on("console", lambda message: errors["console.error"].append(message.text)
            if message.type == "error" else None)
    page.on("response", lambda response: errors["http_5xx"].append(
        f"HTTP {response.status} {response.url}") if response.status >= 500 else None)


def require_browser_clean(errors: dict) -> None:
    captured = {phase: values for phase, values in errors.items() if any(values.values())}
    require(not captured, f"浏览器报告错误：{captured}")


feed_servers = []
feed_request_logs = {}
web_process = None
playwright = None
browser = None
page = None
browser_errors = {
    phase: {"pageerror": [], "console.error": [], "http_5xx": []}
    for phase in ("online", "offline")
}
external_requests: list[str] = []
log = (ARTIFACTS / "web.log").open("a", encoding="utf-8")
print(f"产物已保留在 TMPDIR 下：{ARTIFACTS}", flush=True)
try:
    for filename, sample, feed_format, article_sample in (
        ("source-a.xml", "rss.xml", "rss", "article_zh.html"),
        ("source-b.atom", "atom.xml", "atom", None),
    ):
        server, thread, requests = make_feed_server(filename, sample, feed_format, article_sample)
        feed_servers.append((server, thread, requests))
        feed_request_logs[filename] = requests

    database = ARTIFACTS / "feedloom.json"
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    web_process = start_web(database, port, log)
    wait_for_web(web_process, base_url)

    playwright = sync_playwright().start()
    executable = Path(os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path))
    require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
    browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
    online = browser.new_context(accept_downloads=True, viewport={"width": 1365, "height": 1000})
    online.add_init_script(f"window.{MALICIOUS_SCRIPT_MARKER} = false;")
    page = online.new_page()
    downloads = []
    page.on("download", lambda download: downloads.append(download))
    capture_browser_errors(page, browser_errors["online"])
    page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
    page.goto(base_url + "/", wait_until="networkidle")

    opml = ElementTree.Element("opml", {"version": "2.0"})
    body = ElementTree.SubElement(opml, "body")
    for index, (server, _thread, _requests) in enumerate(feed_servers, start=1):
        feed_path = "/feed.atom" if index == 2 else "/feed.xml"
        ElementTree.SubElement(body, "outline", {
            "type": "atom" if index == 2 else "rss", "text": f"Local source {index}",
            "xmlUrl": f"http://127.0.0.1:{server.server_port}{feed_path}",
        })
    opml_xml = ElementTree.tostring(opml, encoding="unicode")
    opml_path = ARTIFACTS / "subscriptions.opml"
    opml_path.write_text(opml_xml, encoding="utf-8")
    with page.expect_file_chooser() as file_chooser_info:
        page.locator("#opmlImportBtn").click()
    file_chooser_info.value.set_files(str(opml_path))
    page.locator("#opmlPanel").wait_for(state="visible")
    require(page.locator("#opmlList .opml-item").count() == 2,
            f"OPML 界面预览未显示两个订阅源：{page.locator('#opmlSummary').inner_text()}")
    require(page.locator("#opmlList input:checked").count() == 2,
            "OPML 界面未默认选中两个新订阅源")
    with page.expect_response(lambda response: response.url == base_url + "/api/opml/import"
                              and response.request.method == "POST") as import_response_info:
        page.locator("#opmlConfirm").click()
    import_response = import_response_info.value
    imported = import_response.json()
    require(import_response.status == 200, f"界面 OPML 导入返回 HTTP {import_response.status}")
    require(imported.get("added") == 2, f"OPML 导入未添加两个订阅源：{imported}")
    page.wait_for_function("document.querySelector('#notice').textContent.includes('OPML 导入完成')")
    with page.expect_response(lambda response: response.url == base_url + "/api/refresh"
                              and response.request.method == "POST") as refresh_response_info:
        page.locator("#refreshBtn").click()
    refresh_response = refresh_response_info.value
    refreshed = refresh_response.json()
    require(refresh_response.status == 200, f"界面刷新返回 HTTP {refresh_response.status}")
    require(refreshed.get("new_articles") == 3 and refreshed.get("updated") == 2
            and not refreshed.get("errors"),
            f"刷新未获取三个测试样本文章：{refreshed}")
    page.wait_for_function("document.querySelector('#notice').textContent.includes('更新完成')")
    page.wait_for_load_state("networkidle")
    require(not page.evaluate(f"window.{MALICIOUS_SCRIPT_MARKER}"),
            "订阅中的恶意脚本在正式应用页面执行了")
    require(not any(path.startswith("/malicious.js") for paths in feed_request_logs.values()
                    for path in paths), "正式应用请求了订阅中的恶意脚本")
    require(feed_request_logs == {
        "source-a.xml": ["/feed.xml"], "source-b.atom": ["/feed.atom"],
    }, f"未通过本地 RSS 与 Atom 源各抓取一次：{feed_request_logs}")
    require_browser_clean(browser_errors)
    print("通过：正式 CLI 启动；真实界面 OPML 导入及刷新获取一个本地 RSS 和一个 Atom 源；恶意脚本未请求或执行。", flush=True)

    fetched = request_json(base_url, "/api/articles")["articles"]
    fetched_by_title = {article["title"]: article for article in fetched}
    require(set(fetched_by_title) == {FULL_TITLE, SUMMARY_TITLE, SENTINEL_TITLE},
            "正式入口未获取全部 RSS、Atom 样例")
    subscription_article = fetched_by_title[FULL_TITLE]
    require(subscription_article["reading_status"]["kind"] == "订阅正文"
            and all(paragraph in subscription_article["content"] for paragraph in FULL_PARAGRAPHS)
            and not subscription_article.get("fulltext_text"),
            "中文订阅正文不是从 RSS 获取，或被缓存全文预置替代")
    initial_states = article_states(fetched)
    write_json(ARTIFACTS / "subscription-states-before.json", initial_states)
    page.goto("about:blank", wait_until="load")
    stop_web(web_process)
    persisted = Store(database).get_article(subscription_article["id"])
    require(persisted["content"] == subscription_article["content"], "RSS 中文正文未持久化保存")
    web_process = start_web(database, port, log)
    wait_for_web(web_process, base_url)
    page.goto(base_url + "/", wait_until="networkidle")
    page.locator("#articlesTab").click()
    with page.expect_response(lambda response: "/api/articles?" in response.url
                              and "q=" in response.url) as filter_response_info:
        page.locator("#search").fill("离线正文")
    filtered = filter_response_info.value.json()["articles"]
    require([article["id"] for article in filtered] == [subscription_article["id"]],
            "正式界面搜索未将 RSS 中文正文筛选为唯一结果")
    page.wait_for_function("document.querySelectorAll('#articles .article').length === 1")
    require(FULL_TITLE in page.locator("#articles .article").inner_text(), "筛选后的页面不是中文正文")
    page.locator("#selectEpubResults").click()
    require(page.locator("#epubSelectionCount").inner_text() == "已选 1 篇", "未仅选中当前筛选结果")
    page.locator("#epubTitle").fill(PACK_TITLE + " · 订阅正文")
    source_requests_before = {name: list(paths) for name, paths in feed_request_logs.items()}
    database_before = database.read_bytes()
    with page.expect_response(lambda response: response.url == base_url + "/api/reading-html"
                              and response.request.method == "POST") as subscription_response_info:
        with page.expect_download() as subscription_download_info:
            page.locator("#downloadReadingHtml").click()
    subscription_response = subscription_response_info.value
    require(subscription_response.status == 200 and subscription_response.request.post_data_json == {
        "article_ids": [subscription_article["id"]], "title": PACK_TITLE + " · 订阅正文",
        "summary_policy": "keep",
    }, "正式筛选结果未通过网页导出入口下载")
    subscription_download = subscription_download_info.value
    subscription_html_path = ARTIFACTS / "subscription-reading.html"
    subscription_download.save_as(subscription_html_path)
    subscription_html = subscription_html_path.read_text(encoding="utf-8")
    require(subscription_download.failure() is None and subscription_html.count("<article ") == 1
            and all(paragraph.replace("&", "&amp;") in subscription_html for paragraph in FULL_PARAGRAPHS)
            and "订阅正文" in subscription_html and SENTINEL_TITLE not in subscription_html,
            "正式入口导出的中文订阅正文内容不正确")
    subscription_after = article_states(request_json(base_url, "/api/articles")["articles"])
    write_json(ARTIFACTS / "subscription-states-after.json", subscription_after)
    require(subscription_after == initial_states and database.read_bytes() == database_before,
            "正式订阅正文导出改变了阅读、收藏或数据库内容")
    require(feed_request_logs == source_requests_before, "订阅正文导出请求了远程资源")
    page.screenshot(path=str(ARTIFACTS / "filtered-subscription.png"), full_page=True)
    page.locator("#clearEpubSelection").click()
    with page.expect_response(lambda response: "/api/articles?" in response.url
                              and "q=" in response.url):
        page.locator("#search").fill("不匹配任何文章的合成关键词")
    page.locator("#articles .empty").wait_for(state="visible")
    require("没有找到文章。可以更新订阅源，或调整搜索词。" in page.locator("#articles .empty").inner_text(),
            "无匹配筛选没有中文提示")
    page.locator("#selectEpubResults").click()
    require(page.locator("#epubSelectionCount").inner_text() == "已选 0 篇"
            and page.locator("#downloadReadingHtml").is_disabled(), "空筛选结果仍可导出空包")
    write_json(ARTIFACTS / "filter-results.json", {
        "keyword": "离线正文", "article_ids": [article["id"] for article in filtered],
        "empty_message": page.locator("#articles .empty").inner_text(),
        "entrypoint": "python3 -m feedloom --db <database> web --host 127.0.0.1 --port <port>",
    })
    print("通过：未预置数据库，经正式入口获取、重启保存、中文搜索筛选并下载订阅正文；空筛选显示中文提示且禁用导出。", flush=True)

    page.goto("about:blank", wait_until="load")
    stop_web(web_process)
    store = Store(database)
    by_title = {article["title"]: article for article in store.articles(limit=None)}
    require(set(by_title) == {FULL_TITLE, SUMMARY_TITLE, SENTINEL_TITLE},
            f"测试样本文章不符合预期：{list(by_title)}")
    image_url = f"http://127.0.0.1:{feed_servers[0][0].server_port}/uncached-image.png"
    require(store.save_fulltext(
        by_title[FULL_TITLE]["id"], FULL_TITLE,
        f'<p>{FULL_PARAGRAPHS[0]}</p><img src="{image_url}" alt="Uncached field diagram">'
        f'<p>{FULL_PARAGRAPHS[1]}</p>'
        f'<a href="https://reader:{SYNTHETIC_CREDENTIAL_CANARY}@articles.example.com/more?'
        f'auth={SYNTHETIC_CREDENTIAL_CANARY}&amp;topic=offline">安全原文跳转</a>'
        '<a href="http://catalog.service.internal/private">内部链接占位</a>',
        "\n\n".join(FULL_PARAGRAPHS),
    ), "无法预置已有全文与缺图回归样例")
    require(store.mark_article_read(by_title[FULL_TITLE]["id"]), "无法预置全文文章的已读状态")
    require(store.toggle_article_favorite(by_title[FULL_TITLE]["id"]), "无法预置收藏状态")
    require(store.mark_article_read(by_title[SENTINEL_TITLE]["id"]), "无法预置未选文章的已读状态")
    before = article_states(store.articles(limit=None))
    write_json(ARTIFACTS / "states-before.json", before)
    selected_ids = [by_title[title]["id"] for title in (FULL_TITLE, SUMMARY_TITLE)]

    web_process = start_web(database, port, log)
    wait_for_web(web_process, base_url)
    articles = request_json(base_url, "/api/articles")["articles"]
    require(article_states(articles) == before, "重启后预置的已读或收藏状态发生变化")
    statuses = {article["title"]: article["reading_status"]["kind"] for article in articles}
    require(statuses[FULL_TITLE] == "全文" and statuses[SUMMARY_TITLE] == "摘要",
            f"测试样本未覆盖全文优先及摘要回退：{statuses}")
    selected = [store.get_article(article_id) for article_id in selected_ids]
    require(all(article is not None for article in selected), "无法重新读取导出文章")
    require(article_states(request_json(base_url, "/api/articles")["articles"]) == before,
            "载入缓存全文改变了文章已读或收藏状态")
    print("通过：独立缓存回归样例覆盖全文优先、未缓存图片和混合已读/收藏状态；不冒充正文获取链路。", flush=True)

    page.goto(base_url + "/", wait_until="networkidle")
    page.locator("#articlesTab").click()

    summary_id = by_title[SUMMARY_TITLE]["id"]
    page.locator(f'.epub-select input[value="{summary_id}"]').check()
    page.locator("#epubTitle").fill(PACK_TITLE + " · 仅摘要")
    page.locator("#epubSummaryPolicy").select_option("keep")
    require(page.locator("#epubSelectionCount").inner_text() == "已选 1 篇",
            "摘要专用导出未选中一篇文章")
    require(page.locator("#epubIncludedPreview li").count() == 1
            and SUMMARY_TITLE in page.locator("#epubIncludedPreview li").inner_text(),
            "摘要专用导出预览未纳入订阅摘要")
    summary_only_title = PACK_TITLE + " · 仅摘要"
    page.locator("#epubTitle").fill(summary_only_title)
    with page.expect_response(lambda response: response.url == base_url + "/api/reading-html"
                              and response.request.method == "POST") as summary_response_info:
        with page.expect_download() as summary_download_info:
            page.locator("#downloadReadingHtml").click()
    summary_response = summary_response_info.value
    require(summary_response.status == 200, f"仅摘要 HTML 下载返回 HTTP {summary_response.status}")
    summary_download = summary_download_info.value
    summary_html_path = ARTIFACTS / "summary-only.html"
    summary_download.save_as(summary_html_path)
    summary_html = summary_html_path.read_text(encoding="utf-8")
    require(summary_download.failure() is None and summary_html.count("<article ") == 1
            and SUMMARY_TITLE in summary_html and SUMMARY_TEXT in summary_html,
            "仅摘要导出未生成一篇可读的摘要章节")
    require("以下内容为订阅摘要，并非全文" in summary_html,
            "仅摘要导出未标明其不是全文")
    require(article_states(request_json(base_url, "/api/articles")["articles"]) == before,
            "仅摘要导出改变了文章已读或收藏状态")

    page.locator("#epubSummaryPolicy").select_option("skip")
    require(page.locator("#epubIncludedPreview li").count() == 0
            and SUMMARY_TITLE in page.locator("#epubSkippedPreview").inner_text(),
            "跳过摘要时的无匹配预览不正确")
    require(page.locator("#downloadReadingHtml").is_disabled(),
            "没有可导出的文章时网页下载按钮仍可用")
    require("预计纳入 0 篇" in page.locator("#epubPreviewStatus").inner_text()
            and "按设置跳过摘要" in page.locator("#epubSkippedPreview").inner_text(),
            "跳过摘要的空结果没有中文说明")
    downloads_before = len(downloads)
    files_before = sorted(path.name for path in ARTIFACTS.glob("*.html"))
    no_match_request = Request(
        base_url + "/api/reading-html",
        data=json.dumps({
            "article_ids": [summary_id], "title": summary_only_title, "summary_policy": "skip",
        }, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(no_match_request, timeout=10) as response:
            no_match_status = response.status
            no_match_headers = dict(response.headers)
            no_match_payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        no_match_status = error.code
        no_match_headers = dict(error.headers)
        no_match_payload = json.loads(error.read().decode("utf-8"))
    require(no_match_status == 400 and "没有可导出的已保存正文" in no_match_payload.get("error", ""),
            f"摘要跳过后的空结果未由导出 API 明确拒绝：{no_match_status} {no_match_payload}")
    require(not any(key.lower() == "content-disposition" for key in no_match_headers)
            and any(key.lower() == "content-type" and value.startswith("application/json")
                    for key, value in no_match_headers.items())
            and len(downloads) == downloads_before
            and sorted(path.name for path in ARTIFACTS.glob("*.html")) == files_before,
            "空结果返回了下载附件或生成了空包")
    write_json(ARTIFACTS / "empty-export.json", {
        "status": no_match_status, "headers": no_match_headers, "payload": no_match_payload,
        "downloads_before": downloads_before, "downloads_after": len(downloads),
        "html_files_before": files_before,
        "html_files_after": sorted(path.name for path in ARTIFACTS.glob("*.html")),
    })
    require(article_states(request_json(base_url, "/api/articles")["articles"]) == before,
            "摘要跳过且无匹配时改变了文章已读或收藏状态")
    page.locator(f'.epub-select input[value="{summary_id}"]').uncheck()
    page.locator("#epubSummaryPolicy").select_option("keep")
    print("通过：仅摘要可独立导出；跳过摘要后空结果会被界面和 API 安全拒绝，状态不变。", flush=True)

    for article_id in selected_ids:
        page.locator(f'.epub-select input[value="{article_id}"]').check()
    page.locator("#epubTitle").fill(PACK_TITLE)
    page.locator("#epubSummaryPolicy").select_option("keep")
    require(page.locator("#epubSelectionCount").inner_text() == "已选 2 篇", "界面选中文章数不正确")
    included = page.locator("#epubIncludedPreview li").all_text_contents()
    require(len(included) == 2 and all(title in value for title, value in zip(
        (FULL_TITLE, SUMMARY_TITLE), included)), f"界面导出顺序不正确：{included}")
    require("预计纳入 2 篇" in page.locator("#epubPreviewStatus").inner_text(), "纳入文章预览不正确")
    page.wait_for_load_state("networkidle")
    requests_before = {name: list(requests) for name, requests in feed_request_logs.items()}
    with page.expect_response(lambda response: response.url == base_url + "/api/reading-html"
                              and response.request.method == "POST") as response_info:
        with page.expect_download() as download_info:
            page.locator("#downloadReadingHtml").click()
    response = response_info.value
    require(response.status == 200, f"HTML 下载返回 HTTP {response.status}")
    require(response.headers.get("content-type", "").startswith("text/html"), "下载文件不是 HTML")
    require(response.request.post_data_json == {
        "article_ids": selected_ids, "title": PACK_TITLE, "summary_policy": "keep",
    }, f"界面导出请求不符合预期：{response.request.post_data_json}")
    download = download_info.value
    require(download.suggested_filename == PACK_TITLE + ".html", "界面未使用阅读包标题作为文件名")
    downloaded_html = ARTIFACTS / "offline-reading.html"
    download.save_as(downloaded_html)
    require(download.failure() is None and downloaded_html.stat().st_size > 0, "HTML 下载失败")
    require(feed_request_logs == requests_before, "导出意外请求了订阅源或未缓存图片")
    after = article_states(request_json(base_url, "/api/articles")["articles"])
    write_json(ARTIFACTS / "states-after.json", after)
    require(after == before, "界面导出改变了文章的已读或收藏状态")
    require_browser_clean(browser_errors)
    online.close()
    print("通过：真实界面 HTML 下载保留选中顺序及全部已读、收藏状态。", flush=True)

    stop_web(web_process)
    require(article_states(Store(database).articles(limit=None)) == before, "持久化的文章状态发生变化")
    stop_feed_servers(feed_servers)
    print("通过：重新打开下载文件前已停止 Feedloom 及两个 RSS 服务。", flush=True)

    offline = browser.new_context(offline=True, service_workers="block",
                                  viewport={"width": 1365, "height": 1000})
    offline.add_init_script(f"window.{MALICIOUS_SCRIPT_MARKER} = false;")
    page = offline.new_page()
    capture_browser_errors(page, browser_errors["offline"])
    page.on("request", lambda request: external_requests.append(request.url)
            if urlsplit(request.url).scheme in ("http", "https", "ws", "wss") else None)
    for path, expected_text in ((subscription_html_path, FULL_PARAGRAPHS[0]),
                                (summary_html_path, "以下内容为订阅摘要，并非全文")):
        page.goto(path.resolve().as_uri(), wait_until="load")
        require(expected_text in page.locator("main").inner_text(), f"离线无法阅读 {path.name}")
        require(not external_requests, f"{path.name} 尝试自动加载远程资源：{external_requests}")
    page.goto(downloaded_html.resolve().as_uri(), wait_until="load")
    require(page.title() == PACK_TITLE and page.locator("h1").inner_text() == PACK_TITLE,
            "离线文档标题不正确")
    require(page.locator("article").count() == 2, "离线文档中的文章数不是两篇")
    require(page.locator("#toc a").all_text_contents() == [FULL_TITLE, SUMMARY_TITLE], "离线目录顺序发生变化")
    require(page.locator("article h2").all_text_contents() == [FULL_TITLE, SUMMARY_TITLE], "离线章节顺序发生变化")
    for index, article in enumerate(selected, start=1):
        chapter = page.locator(f"#article-{index}")
        chapter_text = chapter.inner_text()
        for field in ("feed_title", "author", "published", "link"):
            require(article[field] and article[field] in chapter_text,
                    f"离线文章 {index} 缺少 {field}：{article.get(field)}")
        require(chapter.locator("a").evaluate_all("anchors => anchors.map(anchor => anchor.getAttribute('href'))")
                .count(article["link"]) == 1, f"离线文章 {index} 缺少原文链接")
        require("访问原文需要联网" in chapter_text, f"离线文章 {index} 缺少原文链接联网提示")
        page.locator(f'#toc a[href="#article-{index}"]').click()
        require(urlsplit(page.url).fragment == f"article-{index}", f"目录链接 {index} 未跳转")
        chapter.locator('.back-to-toc a[href="#toc"]').click()
        require(urlsplit(page.url).fragment == "toc", f"文章 {index} 无法返回目录")

    full_body = page.locator("#article-1 .article-body").inner_text()
    require(all(paragraph in full_body for paragraph in FULL_PARAGRAPHS), "缺少已保存的全文段落")
    require(SUMMARY_TEXT in page.locator("#article-2 .article-body").inner_text(), "缺少回退使用的订阅摘要")
    require("订阅摘要（非全文）" in page.locator("#toc").inner_text(), "目录未标明订阅摘要")
    require("以下内容为订阅摘要，并非全文" in page.locator("#article-2 .notice").inner_text(),
            "摘要与全文未明确区分")
    require("部分图片未保存在本地，离线无法显示；文字内容已保留。" in page.locator("#article-1 .notice").inner_text(),
            "未缓存图片缺少离线说明")
    require("Uncached field diagram" in page.locator("#article-1 .missing-image").inner_text(),
            "未缓存图片缺少可读占位提示")
    html = downloaded_html.read_text(encoding="utf-8")
    for excluded in (SENTINEL_TITLE, SENTINEL_TEXT, FULL_SUMMARY, image_url):
        require(excluded not in html, f"下载的 HTML 包含不应纳入的内容：{excluded}")
    require(SYNTHETIC_CREDENTIAL_CANARY not in html,
            "下载的 HTML 泄漏了合成凭据 canary")
    for path in (subscription_html_path, summary_html_path, downloaded_html):
        document = path.read_text(encoding="utf-8")
        require(all(value not in document for value in (
            SYNTHETIC_CREDENTIAL_CANARY, "127.0.0.1", "localhost", "catalog.service.internal",
            "access_token=", "auth=", "reader:",
        )), f"{path.name} 泄漏了凭据或内部地址")
    require(page.locator('a[href="https://articles.example.com/more?topic=offline"]').count() == 1,
            "含凭据链接没有被净化为安全的用户点击链接")
    require(page.locator("script, link[rel=stylesheet], iframe, object, embed").count() == 0,
            "离线阅读文档包含可执行内容或外部依赖")
    require(not page.evaluate(f"window.{MALICIOUS_SCRIPT_MARKER}"),
            "离线阅读文档执行了订阅中的恶意脚本")
    require(not external_requests, f"离线阅读尝试发起网络请求：{external_requests}")
    page.evaluate("window.scrollTo(0, 0)")
    screenshot = ARTIFACTS / "offline-reading.png"
    page.screenshot(path=str(screenshot), full_page=True)
    require_browser_clean(browser_errors)
    require(not external_requests, f"离线截图尝试发起网络请求：{external_requests}")
    print("通过：全新离线浏览器可读取本地 HTML、元数据、目录与返回链接、全文及摘要。", flush=True)
    print("通过：未缓存图片提示可见，未选文章未纳入，三个下载文件均无凭据或内部地址，无网络请求及浏览器错误。", flush=True)
    print(f"下载的 HTML：{downloaded_html}")
    print(f"离线截图：{screenshot}")
    print(f"应用日志：{ARTIFACTS / 'web.log'}")
    print("离线阅读烟测通过。", flush=True)
except Exception:
    if page is not None and not page.is_closed():
        try:
            page.screenshot(path=str(ARTIFACTS / "failure.png"), full_page=True, timeout=5000)
        except Exception:
            pass
    raise
finally:
    write_json(ARTIFACTS / "browser-errors.json", browser_errors)
    write_json(ARTIFACTS / "feed-requests.json", feed_request_logs)
    write_json(ARTIFACTS / "offline-network-requests.json", external_requests)
    try:
        if browser is not None:
            browser.close()
    finally:
        try:
            if playwright is not None:
                playwright.stop()
        finally:
            stop_web(web_process)
            stop_feed_servers(feed_servers)
            log.close()
PY
