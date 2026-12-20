#!/usr/bin/env python3
"""通过本地订阅与文章样例验证 OPML 导入、抓取和全文阅读。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _request, _stop_web, _wait_for_web


FEED_TITLE = "CI 恢复端到端本地订阅"
ARTICLE_TITLE = "CI 恢复端到端本地文章"
ARTICLE_LINK_PATH = "/article/ci-recovery"
ARTICLE_SUMMARY = "本地 RSS 提供的短摘要，用于验证原订阅内容仍然保留。"
FULLTEXT_TITLE = "CI 恢复端到端正文标题"
FULLTEXT_MARKER = "这段原创正文来自本地 HTML 测试页面，用于确认 Feedloom 能够提取并保存完整文章内容。"
AD_MARKER = "广告区块不应被提取到正文中。"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _write_response(handler: BaseHTTPRequestHandler, content_type: str, body: bytes) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def main() -> int:
    fixture_requests = {"rss": 0, "article": 0}
    request_lock = threading.Lock()
    failure: str | None = None
    result_details: dict[str, object] = {}
    cleanup_status = {
        "web_process": "not_started",
        "browser": "not_started",
        "browser_profile_directory": "not_created",
        "playwright": "not_started",
        "temporary_root_descriptor": "not_opened",
        "fixture_server": "not_started",
        "fixture_thread": "not_started",
        "temporary_directory": "not_created",
        "errors": [],
    }

    fixture_server: ThreadingHTTPServer | None = None
    fixture_thread: threading.Thread | None = None
    web_process: subprocess.Popen | None = None
    temporary_directory: tempfile.TemporaryDirectory | None = None
    browser_profile_directory: tempfile.TemporaryDirectory | None = None
    playwright_context = None
    browser_context = None
    browser_temporary_environment: dict[str, str | None] | None = None
    browser_original_tempfile_directory: str | None = None
    temporary_root_fd: int | None = None
    browser_errors: dict[str, list[str]] = {
        "console": [],
        "page": [],
        "http_5xx": [],
    }
    browser_error_counts = {
        "console_errors": 0,
        "page_errors": 0,
        "http_5xx_responses": 0,
    }
    screenshot_status: dict[str, str] = {"status": "not_requested"}

    article_html = (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>"
        f"{FULLTEXT_TITLE}</title></head><body>"
        "<nav>本地站点导航不应被提取。</nav>"
        f"<div class=\"ad-banner\">{AD_MARKER}</div>"
        "<main><article>"
        f"<h1>{FULLTEXT_TITLE}</h1>"
        f"<p>{FULLTEXT_MARKER}</p>"
        "<p>正文还包含第二段内容，确保提取结果保留正常段落结构，供阅读器离线展示。</p>"
        "</article></main><footer>页脚链接不应进入正文。</footer>"
        "</body></html>"
    ).encode("utf-8")

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/feed.xml":
                with request_lock:
                    fixture_requests["rss"] += 1
                feed_xml = (
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<rss version="2.0"><channel>'
                    f"<title>{FEED_TITLE}</title>"
                    "<link>https://example.test/</link>"
                    f"<item><title>{ARTICLE_TITLE}</title><link>{article_link}</link>"
                    f"<guid>{article_link}</guid><description>{ARTICLE_SUMMARY}</description></item>"
                    "</channel></rss>"
                ).encode("utf-8")
                _write_response(self, "application/rss+xml; charset=utf-8", feed_xml)
                return
            if self.path == ARTICLE_LINK_PATH:
                with request_lock:
                    fixture_requests["article"] += 1
                _write_response(self, "text/html; charset=utf-8", article_html)
                return
            self.send_error(404)

        def log_message(self, *_args: object) -> None:
            pass

    try:
        fixture_server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        fixture_server.daemon_threads = True
        fixture_thread = threading.Thread(target=fixture_server.serve_forever, daemon=True)
        fixture_thread.start()
        fixture_port = fixture_server.server_port
        feed_url = f"http://127.0.0.1:{fixture_port}/feed.xml"
        article_link = f"http://127.0.0.1:{fixture_port}{ARTICLE_LINK_PATH}"

        temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
        temporary_root.mkdir(parents=True, exist_ok=True)
        temporary_directory = tempfile.TemporaryDirectory(prefix="fl-", dir=str(temporary_root))
        database = Path(temporary_directory.name) / "feedloom.json"
        web_port = _free_port()
        base_url = f"http://127.0.0.1:{web_port}"
        command = (
            "from feedloom.web import serve; import sys; "
            "serve(host='127.0.0.1', port=int(sys.argv[1]), db_path=sys.argv[2], "
            "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))"
        )
        web_process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                command,
                str(web_port),
                str(database),
                str(fixture_port),
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_web(web_process, base_url)

        page = _request(base_url).decode("utf-8")
        reader_markers = (
            'id="articles"',
            "文章详情",
            "阅读订阅内容",
            "阅读提取全文",
            "获取全文",
        )
        for marker in reader_markers:
            require(marker in page, f"网页阅读入口缺少标记：{marker}")

        opml = (
            '<opml version="2.0"><head><title>CI 恢复验证</title></head><body>'
            f'<outline type="rss" text="{FEED_TITLE}" title="{FEED_TITLE}" '
            f'xmlUrl="{feed_url}" htmlUrl="https://example.test/" />'
            "</body></opml>"
        )
        preview = json.loads(
            _request(base_url + "/api/opml/preview", "POST", {"xml": opml}).decode("utf-8")
        )
        feeds = preview.get("feeds", [])
        require(len(feeds) == 1, f"OPML 预览应返回一个订阅源，实际为 {len(feeds)} 个")
        require(feeds[0].get("url") == feed_url, "OPML 预览未保留本地订阅地址")
        require(not feeds[0].get("exists"), "隔离数据库中的订阅源不应预先存在")

        imported = json.loads(
            _request(base_url + "/api/opml/import", "POST", {"feeds": feeds}).decode("utf-8")
        )
        require(imported.get("added") == 1, "OPML 导入未新增唯一订阅源")

        refreshed = json.loads(
            _request(base_url + "/api/refresh", "POST", {}).decode("utf-8")
        )
        require(refreshed.get("updated") == 1, "刷新未处理刚导入的订阅源")
        require(refreshed.get("new_articles") == 1, "刷新未新增唯一预期文章")
        require(not refreshed.get("errors"), f"本地订阅刷新失败：{refreshed.get('errors')}")

        articles = json.loads(_request(base_url + "/api/articles").decode("utf-8")).get(
            "articles", []
        )
        require(len(articles) == 1, f"文章总数应为 1，实际为 {len(articles)}")
        article = articles[0]
        require(article.get("title") == ARTICLE_TITLE, "导入文章标题与预期不符")
        require(article.get("link") == article_link, "文章接口未保留本地 HTML 测试地址")
        require(article.get("feed_title") == FEED_TITLE, "文章接口未返回所属订阅源标题")
        require(article.get("summary") == ARTICLE_SUMMARY, "文章接口未保留 RSS 摘要")

        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("此烟测需要安装 Playwright Python 包并配置 Chromium。") from exc

        temporary_root_fd = os.open(temporary_root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        cleanup_status["temporary_root_descriptor"] = "open"
        browser_tempdir = f"/proc/{os.getpid()}/fd/{temporary_root_fd}"
        browser_temporary_environment = {
            name: os.environ.get(name)
            for name in (
                "TMPDIR",
                "TEMP",
                "TMP",
                "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME",
                "XDG_DATA_HOME",
                "XDG_STATE_HOME",
            )
        }
        browser_original_tempfile_directory = tempfile.tempdir
        for name in browser_temporary_environment:
            os.environ[name] = browser_tempdir
        for name in (
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
        ):
            xdg_directory = Path(temporary_directory.name) / name.lower()
            xdg_directory.mkdir()
            os.environ[name] = str(xdg_directory)
        tempfile.tempdir = None
        playwright_context = sync_playwright().start()
        executable = Path(
            os.environ.get(
                "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                playwright_context.chromium.executable_path,
            )
        )
        require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
        browser_profile_directory = tempfile.TemporaryDirectory(
            prefix="fl-", dir=str(temporary_root)
        )
        browser_context = playwright_context.chromium.launch_persistent_context(
            browser_profile_directory.name,
            headless=True,
            executable_path=str(executable),
            viewport={"width": 1365, "height": 1000},
        )
        page = browser_context.new_page()
        page.on(
            "console",
            lambda message: browser_errors["console"].append(
                f"{message.text} ({message.location.get('url', '')})"
            )
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: browser_errors["page"].append(str(error)))
        page.on(
            "response",
            lambda response: browser_errors["http_5xx"].append(
                f"{response.status} {response.url}"
            )
            if response.status >= 500
            else None,
        )
        page.goto(base_url + "/", wait_until="networkidle")
        page.locator("#articlesTab").click()
        page.wait_for_function(
            "title => [...document.querySelectorAll('#articles .article')].some(card => "
            "card.querySelector('h2')?.textContent?.trim() === title)",
            arg=ARTICLE_TITLE,
        )
        article_card = page.locator("#articles .article").filter(has_text=ARTICLE_TITLE)
        require(article_card.count() == 1, "用户界面中未显示唯一的导入文章卡片")
        rendered_title = article_card.locator("h2").inner_text().strip()
        require(rendered_title == ARTICLE_TITLE, "用户界面中显示的文章标题与预期不符")
        rendered_source = article_card.locator(".meta").inner_text().strip()
        require(FEED_TITLE in rendered_source, "用户界面中未显示所属订阅源")

        detail = article_card.locator("details.article-detail").first
        detail.locator("summary").click()
        subscription_body = detail.locator(".full-content")
        require(subscription_body.is_visible(), "展开文章详情后订阅正文未显示")
        rendered_summary = subscription_body.inner_text().strip()
        require(ARTICLE_SUMMARY in rendered_summary, "用户界面中未显示原 RSS 摘要")

        fetch_button = detail.get_by_role("button", name="获取全文", exact=True)
        require(fetch_button.is_enabled(), "用户界面中的全文获取按钮不可用")
        with page.expect_response(
            lambda response: response.url.endswith(
                f"/api/articles/{article['id']}/fulltext"
            )
            and response.request.method == "POST"
        ) as extraction_response:
            fetch_button.click()
        response = extraction_response.value
        require(response.ok, f"用户界面全文提取 API 返回 HTTP {response.status}")
        page.wait_for_function(
            "marker => [...document.querySelectorAll('#articles details.article-detail .fulltext-body')]"
            ".some(body => body.innerText.includes(marker))",
            arg=FULLTEXT_MARKER,
        )
        detail.get_by_role("button", name="阅读提取全文", exact=True).click()
        fulltext_body = detail.locator(".fulltext-body")
        require(fulltext_body.is_visible(), "用户界面中提取后的正文未显示")
        rendered_fulltext = fulltext_body.inner_text()
        rendered_fulltext_title = detail.locator(".fulltext-pane h3").inner_text().strip()
        require(rendered_fulltext_title == FULLTEXT_TITLE, "用户界面中显示的提取正文标题与预期不符")
        require(FULLTEXT_MARKER in rendered_fulltext, "用户界面中显示的提取正文缺少预期内容")
        require(AD_MARKER not in rendered_fulltext, "广告区块错误地显示在用户界面正文中")

        saved_articles = json.loads(_request(base_url + "/api/articles").decode("utf-8")).get(
            "articles", []
        )
        saved = next(
            (
                saved_article
                for saved_article in saved_articles
                if saved_article.get("id") == article["id"]
            ),
            None,
        )
        require(saved is not None, "全文提取后 API 中找不到原文章")
        require(saved.get("fulltext_title") == FULLTEXT_TITLE, "API 未保存预期的提取正文标题")
        require(FULLTEXT_MARKER in saved.get("fulltext_text", ""), "API 未保存预期的提取正文内容")
        require(AD_MARKER not in saved.get("fulltext_text", ""), "API 保存的正文中包含广告区块")
        require(saved.get("summary") == ARTICLE_SUMMARY, "提取全文后原 RSS 摘要未保留")

        browser_error_counts = {
            "console_errors": len(browser_errors["console"]),
            "page_errors": len(browser_errors["page"]),
            "http_5xx_responses": len(browser_errors["http_5xx"]),
        }
        require(
            not any(browser_error_counts.values()),
            "浏览器错误检查失败："
            + json.dumps(browser_errors, ensure_ascii=False, sort_keys=True),
        )

        screenshot_value = os.environ.get("FEEDLOOM_CI_RECOVERY_SCREENSHOT")
        if screenshot_value:
            screenshot_path = Path(screenshot_value).expanduser().resolve()
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot_path), full_page=True)
            screenshot_status = {"status": "captured", "path": str(screenshot_path)}

        with request_lock:
            request_counts = dict(fixture_requests)
        require(request_counts["rss"] > 0, "本地 RSS 测试源未收到刷新请求")
        require(request_counts["article"] == 1, "本地文章测试页未被准确请求一次")

        result_details = {
            "isolated_temporary_database": True,
            "fixture": "loopback_http_rss_and_article_html",
            "web_reader_entry": {"present_markers": list(reader_markers)},
            "endpoints": [
                "/api/opml/preview",
                "/api/opml/import",
                "/api/refresh",
                "/api/articles",
                f"/api/articles/{article['id']}/fulltext",
            ],
            "imported_subscriptions": imported["added"],
            "refresh": {
                "updated_subscriptions": refreshed["updated"],
                "new_articles": refreshed["new_articles"],
            },
            "article": {
                "title": article["title"],
                "feed_title": article["feed_title"],
                "fulltext_title": saved["fulltext_title"],
                "fulltext_characters": len(saved["fulltext_text"]),
                "summary_preserved": True,
                "extraction_trigger": "browser_ui",
            },
            "rendered_article_view": {
                "title": rendered_title,
                "source": FEED_TITLE,
                "summary_visible": True,
                "fulltext_title": rendered_fulltext_title,
                "fulltext_marker_visible": True,
            },
            "fixture_requests": request_counts,
        }
    except Exception as exc:
        failure = f"{type(exc).__name__}: {exc}"
    finally:
        cleanup_errors: list[str] = cleanup_status["errors"]
        if browser_context is not None:
            try:
                browser_context.close()
                cleanup_status["browser"] = "closed"
            except Exception as exc:
                cleanup_errors.append(f"browser: {exc}")
                cleanup_status["browser"] = "failed"

        if browser_profile_directory is not None:
            try:
                browser_profile_directory.cleanup()
                cleanup_status["browser_profile_directory"] = "removed"
            except Exception as exc:
                cleanup_errors.append(f"browser profile directory: {exc}")
                cleanup_status["browser_profile_directory"] = "failed"

        if playwright_context is not None:
            try:
                playwright_context.stop()
                cleanup_status["playwright"] = "stopped"
            except Exception as exc:
                cleanup_errors.append(f"Playwright: {exc}")
                cleanup_status["playwright"] = "failed"

        if browser_temporary_environment is not None:
            for name, value in browser_temporary_environment.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            tempfile.tempdir = browser_original_tempfile_directory

        if temporary_root_fd is not None:
            try:
                os.close(temporary_root_fd)
                cleanup_status["temporary_root_descriptor"] = "closed"
            except OSError as exc:
                cleanup_errors.append(f"temporary root descriptor: {exc}")
                cleanup_status["temporary_root_descriptor"] = "failed"

        if web_process is not None:
            try:
                was_running = web_process.poll() is None
                _stop_web(web_process)
                cleanup_status["web_process"] = "stopped" if was_running else "already_stopped"
            except Exception as exc:
                cleanup_errors.append(f"web process: {exc}")
                cleanup_status["web_process"] = "failed"

        if fixture_server is not None:
            try:
                fixture_server.shutdown()
                fixture_server.server_close()
                cleanup_status["fixture_server"] = "closed"
            except Exception as exc:
                cleanup_errors.append(f"fixture server: {exc}")
                cleanup_status["fixture_server"] = "failed"

        if fixture_thread is not None:
            try:
                fixture_thread.join(timeout=5)
                if fixture_thread.is_alive():
                    raise RuntimeError("fixture thread did not stop")
                cleanup_status["fixture_thread"] = "stopped"
            except Exception as exc:
                cleanup_errors.append(f"fixture thread: {exc}")
                cleanup_status["fixture_thread"] = "failed"

        if temporary_directory is not None:
            try:
                temporary_directory.cleanup()
                cleanup_status["temporary_directory"] = "removed"
            except Exception as exc:
                cleanup_errors.append(f"temporary directory: {exc}")
                cleanup_status["temporary_directory"] = "failed"

        browser_error_counts = {
            "console_errors": len(browser_errors["console"]),
            "page_errors": len(browser_errors["page"]),
            "http_5xx_responses": len(browser_errors["http_5xx"]),
        }

    cleanup_outcome = "failed" if cleanup_status["errors"] else "passed"
    passed = failure is None and cleanup_outcome == "passed"
    output = {
        "result": "passed" if passed else "failed",
        "exit_outcome": "success" if passed else "failure",
        "exit_code": 0 if passed else 1,
        "cleanup_outcome": cleanup_outcome,
        "cleanup": cleanup_status,
        "screenshot": screenshot_status,
        "browser_error_counts": browser_error_counts,
        **result_details,
    }
    if failure is not None:
        output["failure"] = failure
    print(json.dumps(output, ensure_ascii=False, sort_keys=True), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
