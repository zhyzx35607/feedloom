#!/usr/bin/env python3
"""Exercise OPML subscription export in a real Feedloom browser session.

The smoke test deliberately uses the browser download path instead of calling
the exporter in-process.  A small local HTTP server supplies RSS and Atom
documents, while each Feedloom instance has its own temporary database.
"""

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
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
MAX_BROWSER_TMPDIR_BYTES = 48
sys.path.insert(0, str(ROOT))

RSS_TITLE = "烟测本地 RSS"
ATOM_TITLE = "烟测本地 Atom"
RSS_URL_PATH = "/feeds/smoke-rss.xml"
ATOM_URL_PATH = "/feeds/smoke-atom.xml"
RSS_CATEGORY = "科技 / 人工智能"
ATOM_CATEGORY = "文化"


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


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"截图未成功保存：{path}")


def make_feed_server(artifacts: Path):
    """Serve one RSS and one Atom fixture and retain request evidence."""

    request_log: list[str] = []
    atom_namespace = "http://www.w3.org/2005/Atom"
    published = format_datetime(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))

    rss = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(rss, "channel")
    ElementTree.SubElement(channel, "title").text = RSS_TITLE
    ElementTree.SubElement(channel, "link").text = "https://example.invalid/smoke-rss"
    rss_item = ElementTree.SubElement(channel, "item")
    ElementTree.SubElement(rss_item, "title").text = "OPML 导出烟测 RSS 文章"
    ElementTree.SubElement(rss_item, "link").text = "https://example.invalid/smoke-rss/article"
    ElementTree.SubElement(rss_item, "guid").text = "smoke-rss-article"
    ElementTree.SubElement(rss_item, "description").text = "由本地 RSS 服务器提供的烟测文章。"
    ElementTree.SubElement(rss_item, "pubDate").text = published

    ElementTree.register_namespace("", atom_namespace)
    atom = ElementTree.Element(f"{{{atom_namespace}}}feed")
    ElementTree.SubElement(atom, f"{{{atom_namespace}}}id").text = "https://example.invalid/smoke-atom"
    ElementTree.SubElement(atom, f"{{{atom_namespace}}}title").text = ATOM_TITLE
    ElementTree.SubElement(atom, f"{{{atom_namespace}}}updated").text = "2026-12-20T12:00:00Z"
    ElementTree.SubElement(
        atom,
        f"{{{atom_namespace}}}link",
        {"rel": "alternate", "href": "https://example.invalid/smoke-atom"},
    )
    atom_entry = ElementTree.SubElement(atom, f"{{{atom_namespace}}}entry")
    ElementTree.SubElement(atom_entry, f"{{{atom_namespace}}}id").text = "smoke-atom-article"
    ElementTree.SubElement(atom_entry, f"{{{atom_namespace}}}title").text = "OPML 导出烟测 Atom 文章"
    ElementTree.SubElement(
        atom_entry,
        f"{{{atom_namespace}}}link",
        {"rel": "alternate", "href": "https://example.invalid/smoke-atom/article"},
    )
    ElementTree.SubElement(atom_entry, f"{{{atom_namespace}}}summary").text = "由本地 Atom 服务器提供的烟测文章。"
    ElementTree.SubElement(atom_entry, f"{{{atom_namespace}}}published").text = "2026-12-20T12:00:00Z"

    documents = {
        RSS_URL_PATH: ElementTree.tostring(rss, encoding="utf-8", xml_declaration=True),
        ATOM_URL_PATH: ElementTree.tostring(atom, encoding="utf-8", xml_declaration=True),
    }
    (artifacts / "smoke-rss.xml").write_bytes(documents[RSS_URL_PATH])
    (artifacts / "smoke-atom.xml").write_bytes(documents[ATOM_URL_PATH])

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            request_log.append(self.path)
            document = documents.get(self.path)
            if document is None:
                self.send_error(404)
                return
            content_type = "application/atom+xml" if self.path == ATOM_URL_PATH else "application/rss+xml"
            self.send_response(200)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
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
            Request(base_url + path, data=data, headers=headers, method=method), timeout=10
        ) as response:
            body = response.read().decode("utf-8")
            value = json.loads(body)
            require(isinstance(value, dict), f"{method} {path} 未返回 JSON 对象")
            return value
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def request_bytes(base_url: str, path: str) -> bytes:
    try:
        with urlopen(Request(base_url + path, method="GET"), timeout=10) as response:
            return response.read()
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
    require(isinstance(feeds, list) and isinstance(articles, list), "状态 API 响应格式无效")
    return {
        "feeds": {
            str(feed["id"]): {
                "url": feed.get("url", ""),
                "title": feed.get("title", ""),
                "category": feed.get("category", ""),
                "type": feed.get("type", ""),
                "site_url": feed.get("site_url", ""),
            }
            for feed in feeds
        },
        "articles": {
            str(article["id"]): {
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


def write_import_opml(path: Path, origin: str) -> None:
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "OPML 导出烟测输入"
    body = ElementTree.SubElement(root, "body")
    technology = ElementTree.SubElement(body, "outline", {"text": "科技"})
    ai = ElementTree.SubElement(technology, "outline", {"text": "人工智能"})
    ElementTree.SubElement(
        ai,
        "outline",
        {
            "type": "rss",
            "text": RSS_TITLE,
            "xmlUrl": origin + RSS_URL_PATH,
        },
    )
    ElementTree.SubElement(
        body,
        "outline",
        {
            "type": "atom",
            "text": ATOM_TITLE,
            "xmlUrl": origin + ATOM_URL_PATH,
            "category": ATOM_CATEGORY,
        },
    )
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def import_sample_feeds(page, base_url: str, opml_path: Path) -> None:
    page.locator("#opmlImportBtn").click()
    with page.expect_response(
        lambda response: response.url == base_url + "/api/opml/preview"
        and response.request.method == "POST"
    ) as preview_response:
        page.locator("#opmlFile").set_input_files(str(opml_path))
    require(preview_response.value.status == 200, "OPML 预览应返回 HTTP 200")
    panel = page.locator("#opmlPanel")
    panel.wait_for(state="visible")
    require(page.locator("#opmlList input[type=checkbox]").count() == 2, "预览应包含两个样例订阅")
    with page.expect_response(
        lambda response: response.url == base_url + "/api/opml/import"
        and response.request.method == "POST"
    ) as import_response:
        page.locator("#opmlConfirm").click()
    require(import_response.value.status == 200, "OPML 确认导入应返回 HTTP 200")
    imported = import_response.value.json()
    require(imported.get("added") == 2, f"应新增两个样例订阅：{imported}")
    panel.wait_for(state="hidden")
    page.wait_for_function(
        "() => document.querySelector('#notice')?.textContent.includes('成功新增 2 个')"
    )


def refresh_sample_feeds(page, base_url: str, request_log: list[str]) -> None:
    with page.expect_response(
        lambda response: response.url == base_url + "/api/refresh"
        and response.request.method == "POST"
    ) as refresh_response:
        page.locator("#refreshBtn").click()
    require(refresh_response.value.status == 200, "本地 RSS/Atom 刷新应返回 HTTP 200")
    refreshed = refresh_response.value.json()
    require(
        refreshed.get("updated") == 2 and refreshed.get("new_articles") == 2 and not refreshed.get("errors"),
        f"刷新应访问两个本地源并保存两篇文章：{refreshed}",
    )
    require(RSS_URL_PATH in request_log and ATOM_URL_PATH in request_log, f"未访问两个本地源：{request_log}")
    page.wait_for_function("() => document.querySelector('#notice')?.textContent.includes('更新完成')")


def feed_outlines(root: ElementTree.Element) -> list[dict[str, str]]:
    body = next((node for node in root if node.tag.rsplit("}", 1)[-1] == "body"), None)
    require(body is not None, "OPML 缺少 body")
    records: list[dict[str, str]] = []

    def visit(parent: ElementTree.Element, categories: tuple[str, ...]) -> None:
        for node in list(parent):
            if node.tag.rsplit("}", 1)[-1].casefold() != "outline":
                continue
            url = (node.get("xmlUrl") or node.get("xmlurl") or "").strip()
            text = (node.get("text") or "").strip()
            title = (node.get("title") or "").strip()
            if url:
                records.append(
                    {
                        "url": url,
                        "text": text,
                        "title": title,
                        "type": (node.get("type") or "").strip().casefold(),
                        "category": " / ".join(categories),
                    }
                )
                continue
            visit(node, (*categories, text or title))

    visit(body, ())
    return records


def verify_export_document(
    document: bytes,
    expected: dict[str, dict[str, str]],
    expected_title: str = "Feedloom 订阅清单",
) -> list[dict[str, str]]:
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise RuntimeError(f"下载文件不是有效 XML：{error}") from error
    require(root.tag.rsplit("}", 1)[-1].casefold() == "opml", "导出根元素应为 opml")
    require(root.get("version") == "2.0", "导出 OPML 版本应为 2.0")
    head = next((node for node in root if node.tag.rsplit("}", 1)[-1].casefold() == "head"), None)
    require(head is not None, "导出 OPML 缺少 head")
    title = next((node for node in head if node.tag.rsplit("}", 1)[-1].casefold() == "title"), None)
    require(title is not None and (title.text or "") == expected_title, "导出标题不符合预期")
    records = feed_outlines(root)
    require(len(records) == len(expected), f"导出应包含 {len(expected)} 条订阅，实际为 {records}")
    for record in records:
        expected_record = expected.get(record["url"])
        require(expected_record is not None, f"导出包含意外地址：{record['url']}")
        for field in ("text", "title", "category", "type"):
            require(
                record[field] == expected_record[field],
                f"导出 {record['url']} 的 {field} 不正确：{record[field]!r}",
            )
    return records


def report_expected(report: dict, count: int, excluded_count: int, group: str | None = None) -> None:
    require(report.get("group") == group, f"报告分组错误：{report}")
    require(report.get("count") == count, f"报告计数错误：{report}")
    require(report.get("excluded_count") == excluded_count, f"报告排除计数错误：{report}")
    require(isinstance(report.get("feeds"), list), f"报告缺少 feeds：{report}")
    require(isinstance(report.get("excluded"), list), f"报告缺少 excluded：{report}")
    require(bool(report.get("empty")) is (count == 0), f"报告 empty 字段错误：{report}")


def write_redacted_report(path: Path, report: dict) -> None:
    safe = json.loads(json.dumps(report, ensure_ascii=False))
    for item in safe.get("excluded", []):
        if isinstance(item, dict) and item.get("url"):
            item["url"] = "[已脱敏]"
    write_json(path, safe)


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "运行此烟测需要 Playwright Python 包及可用的 Chromium；"
            "请安装 Playwright，并通过 PLAYWRIGHT_CHROMIUM_EXECUTABLE 指定已安装的浏览器路径。"
        ) from error

    print(f"产物保留在：{artifacts}", flush=True)
    database = artifacts / "feedloom.json"
    opml_path = artifacts / "subscription-export-input.opml"
    log_path = artifacts / "web.log"
    web_log = log_path.open("a", encoding="utf-8")
    feed_server = None
    web_process = None
    page = None
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    feed_requests: list[str] = []
    browser_tmpdir_fd, browser_tmpdir = configure_browser_tmpdir()

    try:
        feed_server, feed_thread, feed_origin, feed_requests = make_feed_server(artifacts)
        write_import_opml(opml_path, feed_origin)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port, web_log)
        wait_for_web(web_process, base_url, log_path)
        with sync_playwright() as playwright:
            executable = Path(
                os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path)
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
                context = browser.new_context(viewport={"width": 1365, "height": 1000}, accept_downloads=True)
                page = context.new_page()
                capture_browser_errors(page, browser_errors)
                page.goto(base_url + "/", wait_until="networkidle")
                import_sample_feeds(page, base_url, opml_path)
                refresh_sample_feeds(page, base_url, feed_requests)

                before_state = state_snapshot(base_url)
                require(len(before_state["feeds"]) == 2 and len(before_state["articles"]) == 2, "导出前状态应有两个订阅和两篇文章")
                before_database_sha256 = file_sha256(database)
                write_json(artifacts / "state-before-export.json", before_state)
                write_json(artifacts / "database-sha256-before.json", {"sha256": before_database_sha256})

                report = request_json(base_url, "/api/opml/export/report")
                report_expected(report, 2, 0)
                write_json(artifacts / "export-report.json", report)
                status = page.locator("#opmlExportStatus")
                status.wait_for(state="visible")
                status_text = status.inner_text()
                require("可导出" in status_text and "2" in status_text, f"网页未显示可导出数量：{status_text}")
                require("凭据" not in status_text, f"正常导出提示不应包含凭据排除：{status_text}")
                capture_screenshot(page, artifacts / "export-ready.png")

                expected = {
                    feed["url"]: {
                        "text": feed["title"],
                        "title": feed["title"],
                        "category": feed.get("category", ""),
                        "type": feed.get("type", "rss"),
                    }
                    for feed in before_state["feeds"].values()
                }
                with page.expect_download() as download_info:
                    page.locator("#opmlExportLink").click()
                download = download_info.value
                export_path = artifacts / "subscriptions-export.opml"
                download.save_as(str(export_path))
                require(export_path.is_file() and export_path.stat().st_size > 0, "OPML 下载文件为空")
                verify_export_document(export_path.read_bytes(), expected)
                capture_screenshot(page, artifacts / "export-downloaded.png")
                write_json(artifacts / "download-evidence.json", {"suggested_filename": download.suggested_filename, "sha256": file_sha256(export_path)})

                after_state = state_snapshot(base_url)
                after_database_sha256 = file_sha256(database)
                write_json(artifacts / "state-after-export.json", after_state)
                write_json(artifacts / "database-sha256-after.json", {"sha256": after_database_sha256})
                require(after_state == before_state, "下载 OPML 不应改变订阅或文章状态")
                require(after_database_sha256 == before_database_sha256, "下载 OPML 不应写入数据库")

                group = "科技"
                group_report = request_json(base_url, "/api/opml/export/report?group=" + quote(group))
                report_expected(group_report, 1, 0, group)
                page.locator("#opmlExportGroup").select_option(label=group)
                require("group=" in page.locator("#opmlExportLink").get_attribute("href"), "选择分组后导出链接缺少 group 参数")
                with page.expect_download() as group_download_info:
                    page.locator("#opmlExportLink").click()
                group_download = group_download_info.value
                group_path = artifacts / "subscriptions-export-technology.opml"
                group_download.save_as(str(group_path))
                verify_export_document(
                    group_path.read_bytes(),
                    {url: record for url, record in expected.items() if record["category"].startswith(group)},
                )
                require(state_snapshot(base_url) == before_state, "分组下载 OPML 不应改变状态")
                capture_screenshot(page, artifacts / "export-group-ready.png")
                context.close()
            finally:
                if browser.is_connected():
                    browser.close()

        stop_web(web_process)
        web_process = None
        run_empty_and_credential_scenarios(
            artifacts, browser_errors, web_log, sync_playwright, browser_tmpdir
        )
        require_browser_clean(browser_errors)
        write_json(artifacts / "feed-server-requests.json", feed_requests)
        print("通过：真实浏览器从网页下载 OPML，并独立核验版本、标题、地址、分组和类型。", flush=True)
        print("通过：下载前后订阅、文章和数据库 SHA-256 完全一致。", flush=True)
        print("通过：空库和含凭据地址实例均验证报告、网页提示和排除结果。", flush=True)
        print(f"截图、日志和状态快照：{artifacts}", flush=True)
    except Exception:
        try:
            if page is not None and not page.is_closed():
                page.screenshot(path=str(artifacts / "opml-export-failure.png"), full_page=True)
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
        if browser_tmpdir_fd is not None:
            os.close(browser_tmpdir_fd)


def seed_credential_database(path: Path, credential_url: str) -> None:
    """Seed a legacy record so the report can exercise credential exclusion."""

    path.write_text(
        json.dumps(
            {
                "feeds": {
                    "credential-smoke": {
                        "id": "credential-smoke",
                        "url": credential_url,
                        "title": "凭据排除烟测订阅",
                        "category": "私有 / 测试",
                        "site_url": "",
                        "type": "rss",
                        "added_at": "2026-12-21T00:00:00+00:00",
                        "updated_at": "",
                        "last_fetched_at": "",
                        "last_success_at": "",
                        "last_success_article_count": 0,
                        "last_attempt_status": "",
                        "last_error": "",
                        "consecutive_failures": 0,
                    }
                },
                "articles": {},
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def run_empty_and_credential_scenarios(
    artifacts: Path,
    browser_errors: dict[str, list[str]],
    web_log,
    sync_playwright,
    browser_tmpdir: str,
) -> None:
    scenarios = ["empty", "credential"]
    for scenario in scenarios:
        with tempfile.TemporaryDirectory(prefix=f"feedloom-opml-export-{scenario}-") as directory:
            directory_path = Path(directory)
            database = directory_path / "feedloom.json"
            credential_url = "http://smoke-user:smoke-password@127.0.0.1:9/private.xml"
            if scenario == "credential":
                seed_credential_database(database, credential_url)
            port = free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = start_web(database, port, web_log)
            page = None
            try:
                wait_for_web(process, base_url, artifacts / "web.log")
                report = request_json(base_url, "/api/opml/export/report")
                if scenario == "empty":
                    report_expected(report, 0, 0)
                    require(report.get("message") == "当前分组没有可导出订阅。", f"空库报告提示错误：{report}")
                else:
                    report_expected(report, 0, 1)
                    require(report.get("message"), f"凭据报告缺少提示：{report}")
                    excluded = report.get("excluded", [])
                    require(len(excluded) == 1 and excluded[0].get("url") == credential_url, f"凭据地址未被报告排除：{report}")
                    require("凭据" in str(excluded[0].get("reason", "")), f"排除原因未说明凭据：{report}")
                write_redacted_report(artifacts / f"{scenario}-export-report.json", report)
                with sync_playwright() as playwright:
                    executable = Path(os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path))
                    require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
                    browser_home = artifacts / f"browser-home-{scenario}"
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
                        context = browser.new_context(viewport={"width": 1365, "height": 1000}, accept_downloads=True)
                        page = context.new_page()
                        capture_browser_errors(page, browser_errors)
                        page.goto(base_url + "/", wait_until="networkidle")
                        status = page.locator("#opmlExportStatus")
                        status.wait_for(state="visible")
                        status_text = status.inner_text()
                        if scenario == "empty":
                            require(status_text == "当前分组没有可导出订阅。", f"空库网页提示错误：{status_text}")
                            capture_screenshot(page, artifacts / "empty-export-ready.png")
                        else:
                            require("排除 1 个订阅" in status_text and "凭据" in status_text, f"凭据网页提示错误：{status_text}")
                            require("smoke-user" not in status_text and "smoke-password" not in status_text, f"网页提示泄漏凭据：{status_text}")
                            page.locator("#opmlExportStatus").screenshot(path=str(artifacts / "credential-export-status.png"))
                        with page.expect_download() as download_info:
                            page.locator("#opmlExportLink").click()
                        download = download_info.value
                        output = artifacts / f"{scenario}-subscriptions-export.opml"
                        download.save_as(str(output))
                        root = ElementTree.fromstring(output.read_bytes())
                        require(not feed_outlines(root), f"{scenario} 导出不应包含订阅 outline")
                        require(credential_url.encode("utf-8") not in output.read_bytes(), "凭据字符串出现在导出 XML")
                        context.close()
                    finally:
                        if browser.is_connected():
                            browser.close()
            finally:
                stop_web(process)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="用真实本地 RSS/Atom、Feedloom 网页和 Chromium 烟测 OPML 订阅导出。")
    parser.add_argument("--artifacts-dir", type=Path, help="临时数据库、日志、截图和下载文件目录。")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-opml-export-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
