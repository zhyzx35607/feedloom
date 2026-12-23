#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"
: "${TMPDIR:?请先设置 TMPDIR；所有临时文件必须位于指定目录中。}"

exec python3 - "$ROOT" <<'PY'
from __future__ import annotations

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
            elif self.path == "/articles/fulltext" and article_sample is not None:
                document = (ARTIFACTS / article_sample).read_bytes()
                content_type = "text/html; charset=utf-8"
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
        "__ARTICLE_URL__": origin + "/articles/fulltext",
        "__CREDENTIAL_CANARY__": SYNTHETIC_CREDENTIAL_CANARY,
    }

    def load_sample(name: str) -> bytes:
        content = (EXAMPLES / name).read_text(encoding="utf-8")
        for placeholder, value in replacements.items():
            content = content.replace(placeholder, value)
        return content.encode("utf-8")

    fixture.write_bytes(load_sample(sample))
    if article_sample is not None:
        (ARTIFACTS / article_sample).write_bytes(load_sample(article_sample))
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


def start_web(database: Path, port: int, source_port: int, log) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-u", "-c",
         "from feedloom.web import serve; import sys; "
         "serve('127.0.0.1', int(sys.argv[1]), sys.argv[2], "
         "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))",
         str(port), str(database), str(source_port)],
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
    web_process = start_web(database, port, feed_servers[0][0].server_port, log)
    wait_for_web(web_process, base_url)

    playwright = sync_playwright().start()
    executable = Path(os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path))
    require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
    browser = playwright.chromium.launch(headless=True, executable_path=str(executable))
    online = browser.new_context(accept_downloads=True, viewport={"width": 1365, "height": 1000})
    online.add_init_script(f"window.{MALICIOUS_SCRIPT_MARKER} = false;")
    page = online.new_page()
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
    print("通过：真实界面 OPML 导入及刷新获取一个本地 RSS 和一个 Atom 源；恶意脚本未请求或执行。", flush=True)

    page.goto("about:blank", wait_until="load")
    stop_web(web_process)
    store = Store(database)
    by_title = {article["title"]: article for article in store.articles(limit=None)}
    require(set(by_title) == {FULL_TITLE, SUMMARY_TITLE, SENTINEL_TITLE},
            f"测试样本文章不符合预期：{list(by_title)}")
    require(store.mark_article_read(by_title[FULL_TITLE]["id"]), "无法预置全文文章的已读状态")
    require(store.toggle_article_favorite(by_title[FULL_TITLE]["id"]), "无法预置收藏状态")
    require(store.mark_article_read(by_title[SENTINEL_TITLE]["id"]), "无法预置未选文章的已读状态")
    before = article_states(store.articles(limit=None))
    write_json(ARTIFACTS / "states-before.json", before)
    selected_ids = [by_title[title]["id"] for title in (FULL_TITLE, SUMMARY_TITLE)]

    web_process = start_web(database, port, feed_servers[0][0].server_port, log)
    wait_for_web(web_process, base_url)
    articles = request_json(base_url, "/api/articles")["articles"]
    require(article_states(articles) == before, "重启后预置的已读或收藏状态发生变化")
    statuses = {article["title"]: article["reading_status"]["kind"] for article in articles}
    require(statuses[FULL_TITLE] == "摘要" and statuses[SUMMARY_TITLE] == "摘要",
            f"抓取全文前测试样本未回退到订阅摘要：{statuses}")

    page.goto(base_url + "/", wait_until="networkidle")
    page.locator("#articlesTab").click()
    fulltext_card = page.locator(f'#articles .article[data-article-id="{by_title[FULL_TITLE]["id"]}"]')
    fulltext_card.locator("details.article-detail > summary").click()
    with page.expect_response(lambda response: response.url == (
            base_url + "/api/articles/" + by_title[FULL_TITLE]["id"] + "/fulltext")
                              and response.request.method == "POST") as fulltext_response_info:
        fulltext_card.get_by_role("button", name="获取全文").click()
    fulltext_response = fulltext_response_info.value
    fulltext_result = fulltext_response.json()
    require(fulltext_response.status == 200 and fulltext_result.get("ok"),
            f"界面获取全文失败：HTTP {fulltext_response.status} {fulltext_result}")
    page.wait_for_function(
        "document.querySelector('.fulltext-body')?.innerText.includes(arguments[0])",
        arg=FULL_PARAGRAPHS[0],
    )
    full_body = fulltext_card.locator(".fulltext-body").inner_text()
    require(all(paragraph in full_body for paragraph in FULL_PARAGRAPHS),
            f"界面提取的正文缺少预期段落：{full_body}")
    require("全文已保存在本地，可离线阅读。" in fulltext_card.locator(".fulltext-status").inner_text(),
            "获取全文后未显示本地保存状态")
    statuses = {article["title"]: article["reading_status"]["kind"]
                for article in request_json(base_url, "/api/articles")["articles"]}
    require(statuses[FULL_TITLE] == "全文" and statuses[SUMMARY_TITLE] == "摘要",
            f"测试样本未覆盖全文优先及摘要回退：{statuses}")
    require(feed_request_logs["source-a.xml"] == ["/feed.xml", "/articles/fulltext"],
            f"全文不是从本地原文链接提取：{feed_request_logs['source-a.xml']}")
    selected = [store.get_article(article_id) for article_id in selected_ids]
    require(all(article is not None for article in selected), "无法重新读取导出文章")
    require(article_states(request_json(base_url, "/api/articles")["articles"]) == before,
            "获取全文改变了文章已读或收藏状态")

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
            no_match_payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        no_match_status = error.code
        no_match_payload = json.loads(error.read().decode("utf-8"))
    require(no_match_status == 400 and "没有可导出的已保存正文" in no_match_payload.get("error", ""),
            f"摘要跳过后的空结果未由导出 API 明确拒绝：{no_match_status} {no_match_payload}")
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
    require(feed_request_logs == requests_before, "导出意外请求了订阅源")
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
    html = downloaded_html.read_text(encoding="utf-8")
    for excluded in (SENTINEL_TITLE, SENTINEL_TEXT, FULL_SUMMARY):
        require(excluded not in html, f"下载的 HTML 包含不应纳入的内容：{excluded}")
    require(SYNTHETIC_CREDENTIAL_CANARY not in html,
            "下载的 HTML 泄漏了合成凭据 canary")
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
    print("通过：未选文章未纳入，无网络请求及浏览器错误。", flush=True)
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
