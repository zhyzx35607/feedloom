#!/usr/bin/env python3
"""Exercise feed import, refresh, reading, and offline HTML download in Chromium."""

from __future__ import annotations

import argparse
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
FEED_PATH = "/feeds/recovery-smoke.xml"
FEED_TITLE = "Feedloom 本地恢复烟测订阅"
ARTICLE_TITLE = "本地恢复烟测文章"
ARTICLE_CONTENT = "这段正文由本地 RSS 夹具提供，用于验证离线 HTML 下载内容。"
sys.path.insert(0, str(ROOT))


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


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def capture_screenshot(page, path: Path) -> None:
    page.screenshot(path=str(path), full_page=True)
    require(path.is_file() and path.stat().st_size > 0, f"截图未成功保存：{path}")


def make_feed_server(artifacts: Path):
    request_log: list[dict[str, object]] = []
    published = format_datetime(datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
    rss = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(rss, "channel")
    ElementTree.SubElement(channel, "title").text = FEED_TITLE
    ElementTree.SubElement(channel, "link").text = "https://example.invalid/recovery-smoke"
    item = ElementTree.SubElement(channel, "item")
    ElementTree.SubElement(item, "title").text = ARTICLE_TITLE
    ElementTree.SubElement(item, "link").text = "https://example.invalid/recovery-smoke/article"
    ElementTree.SubElement(item, "guid").text = "feedloom-current-ci-recovery-article"
    ElementTree.SubElement(item, "description").text = ARTICLE_CONTENT
    ElementTree.SubElement(item, "pubDate").text = published
    document = ElementTree.tostring(rss, encoding="utf-8", xml_declaration=True)
    (artifacts / "smoke-rss.xml").write_bytes(document)

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            record = {"path": self.path, "status": 200 if self.path == FEED_PATH else 404}
            request_log.append(record)
            if self.path != FEED_PATH:
                self.send_error(404)
                return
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
    return server, thread, f"http://127.0.0.1:{server.server_port}", request_log


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(Request(base_url + path, data=data, headers=headers, method=method), timeout=10) as response:
            value = json.loads(response.read().decode("utf-8"))
            require(isinstance(value, dict), f"{method} {path} 未返回 JSON 对象")
            return value
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def start_web(database: Path, port: int, log) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web", "--host", "127.0.0.1", "--port", str(port)],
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


def state_snapshot(base_url: str) -> dict[str, dict[str, dict[str, object]]]:
    feeds = request_json(base_url, "/api/feeds").get("feeds", [])
    articles = request_json(base_url, "/api/articles").get("articles", [])
    require(isinstance(feeds, list) and isinstance(articles, list), "状态 API 响应格式无效")
    return {
        "feeds": {str(feed["id"]): {"url": feed.get("url", ""), "title": feed.get("title", "")} for feed in feeds},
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


def write_import_opml(path: Path, origin: str) -> None:
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "Feedloom 本地恢复烟测输入"
    body = ElementTree.SubElement(root, "body")
    ElementTree.SubElement(
        body,
        "outline",
        {"type": "rss", "text": FEED_TITLE, "xmlUrl": origin + FEED_PATH},
    )
    path.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))


def run_smoke(artifacts: Path) -> None:
    browser_tmpdir_fd, browser_tmpdir = configure_browser_tmpdir()
    database = artifacts / "feedloom.json"
    opml_path = artifacts / "subscriptions.opml"
    web_log = (artifacts / "feedloom.log").open("w", encoding="utf-8")
    feed_server = None
    feed_thread = None
    feed_requests: list[dict[str, object]] = []
    web_process = None
    page = None
    browser = None
    result: dict[str, object] = {"status": "running", "artifacts_dir": str(artifacts)}
    try:
        feed_server, feed_thread, feed_origin, feed_requests = make_feed_server(artifacts)
        write_import_opml(opml_path, feed_origin)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        result["base_url"] = base_url
        web_process = start_web(database, port, web_log)
        wait_for_web(web_process, base_url, artifacts / "feedloom.log")

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright.chromium.executable_path))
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
            context = browser.new_context(viewport={"width": 1365, "height": 1000}, accept_downloads=True)
            page = context.new_page()
            page.goto(base_url + "/", wait_until="networkidle")
            page.locator("#opmlImportBtn").click()
            with page.expect_response(
                lambda response: response.url == base_url + "/api/opml/preview" and response.request.method == "POST"
            ) as preview_info:
                page.locator("#opmlFile").set_input_files(str(opml_path))
            require(preview_info.value.status == 200, "OPML 预览应返回 HTTP 200")
            page.locator("#opmlPanel").wait_for(state="visible")
            require(page.locator("#opmlList input[type=checkbox]").count() == 1, "OPML 预览应包含一个样例订阅")
            with page.expect_response(
                lambda response: response.url == base_url + "/api/opml/import" and response.request.method == "POST"
            ) as import_info:
                page.locator("#opmlConfirm").click()
            require(import_info.value.status == 200, "OPML 导入应返回 HTTP 200")
            require(import_info.value.json().get("added") == 1, f"OPML 应新增一个订阅：{import_info.value.json()}")
            page.locator("#opmlPanel").wait_for(state="hidden")
            page.wait_for_function("() => document.querySelector('#notice')?.textContent.includes('成功新增 1 个')")

            with page.expect_response(
                lambda response: response.url == base_url + "/api/refresh" and response.request.method == "POST"
            ) as refresh_info:
                page.locator("#refreshBtn").click()
            require(refresh_info.value.status == 200, "订阅刷新应返回 HTTP 200")
            refresh = refresh_info.value.json()
            require(
                refresh.get("updated") == 1 and refresh.get("new_articles") == 1 and not refresh.get("errors"),
                f"刷新应新增一篇文章且无错误：{refresh}",
            )
            page.wait_for_function("() => document.querySelector('#notice')?.textContent.includes('更新完成')")
            require(any(record["path"] == FEED_PATH and record["status"] == 200 for record in feed_requests), f"未请求本地 RSS：{feed_requests}")

            before_state = state_snapshot(base_url)
            require(len(before_state["feeds"]) == 1 and len(before_state["articles"]) == 1, "刷新后应有一个订阅和一篇文章")
            article_id, article_state = next(iter(before_state["articles"].items()))
            require(article_state["title"] == ARTICLE_TITLE, f"文章标题不匹配：{article_state}")
            write_json(artifacts / "state-before-download.json", before_state)
            article = page.locator(f'#articles .article[data-article-id="{article_id}"]')
            article.wait_for(state="visible")
            require(ARTICLE_CONTENT in article.inner_text(), "文章列表未显示本地 RSS 正文")
            article.locator(":scope > details.article-detail > summary").click()
            article.locator(":scope > details.article-detail[open]").wait_for(state="visible")
            require(ARTICLE_CONTENT in article.locator(".full-content").inner_text(), "文章详情未显示本地 RSS 正文")
            capture_screenshot(page, artifacts / "article-detail.png")

            page.locator("#selectEpubResults").click()
            require(not page.locator("#downloadReadingHtml").is_disabled(), "选择文章后 HTML 下载应可用")
            page.locator("#epubTitle").fill("Feedloom 本地恢复烟测")
            with page.expect_download() as download_info:
                page.locator("#downloadReadingHtml").click()
            download = download_info.value
            html_path = artifacts / "offline-reading.html"
            download.save_as(str(html_path))
            html = html_path.read_text(encoding="utf-8")
            require(html_path.is_file() and html_path.stat().st_size > 0, "离线 HTML 下载文件为空")
            require(ARTICLE_TITLE in html and ARTICLE_CONTENT in html, "离线 HTML 未包含预期文章标题和正文")
            page.wait_for_function("() => document.querySelector('#notice')?.textContent.includes('网页 已生成并开始下载。')")
            capture_screenshot(page, artifacts / "html-downloaded.png")

            after_state = state_snapshot(base_url)
            write_json(artifacts / "state-after-download.json", after_state)
            require(after_state == before_state, "打开文章和下载离线 HTML 不应改变文章状态")
            result.update(
                {
                    "status": "passed",
                    "feed_requests": feed_requests,
                    "article_id": article_id,
                    "article_title": ARTICLE_TITLE,
                    "html_download": str(html_path),
                    "html_bytes": html_path.stat().st_size,
                    "checks": ["OPML UI import", "local RSS refresh", "article detail", "offline HTML title/content", "read/favorite state unchanged"],
                }
            )
            context.close()
            browser.close()
            browser = None
        print(f"运行地址：{base_url}", flush=True)
        print("通过：网页 OPML 导入、本地 RSS 刷新、文章详情和离线 HTML 下载。", flush=True)
    except Exception as error:
        result.update({"status": "failed", "error": f"{type(error).__name__}: {error}"})
        if page is not None:
            try:
                if not page.is_closed():
                    capture_screenshot(page, artifacts / "failure.png")
            except Exception as screenshot_error:
                result["failure_screenshot_error"] = str(screenshot_error)
        raise
    finally:
        result["feed_requests"] = feed_requests
        write_json(artifacts / "feed-server-requests.json", feed_requests)
        write_json(artifacts / "result.json", result)
        if browser is not None and browser.is_connected():
            browser.close()
        stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=2)
        web_log.close()
        if browser_tmpdir_fd is not None:
            os.close(browser_tmpdir_fd)
        print(f"截图、日志和下载样本：{artifacts}", flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="用本地 RSS、真实 Feedloom 网页和 Chromium 验证阅读恢复流程。")
    parser.add_argument("--artifacts-dir", type=Path, help="保留 RSS、日志、截图和下载文件的目录。")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        tmpdir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-current-ci-recovery-", dir=tmpdir))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
