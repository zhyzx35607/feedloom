from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _stop_web, _wait_for_web

FIRST_TITLE = "Reading position recovery · Field notes"
SECOND_TITLE = "Reading position recovery · Dispatches"
FIRST_MARKER = "RECOVERY_FIRST_ARTICLE_BODY"
SECOND_MARKER = "RECOVERY_SECOND_ARTICLE_BODY"
POSITION_KEY_PREFIX = "feedloom:reading-position:v1:"
POSITION_SESSION_KEY = "feedloom:reading-session:v1"
SCREENSHOT_REDACTION_STYLE = """
#articles .article h2,
#articles .article .meta,
#articles .article .summary,
#articles .article a,
#articles .article .full-content,
#articles .article .fulltext-body,
#articles .article .bilingual-reader,
#articles .article .reader-highlight-quote,
#articles .article .reader-highlight-list,
#notice,
input:not([type="checkbox"]),
textarea {
  filter: blur(7px) !important;
}
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def long_description(marker: str) -> str:
    passages = [
        f"{marker} section {index:04d} follows a distinct sentence for reliable reading position recovery."
        for index in range(900)
    ]
    return " ".join(passages)


def make_feed_server(
    title: str, article_title: str, slug: str, description: str
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)
    origin = f"http://127.0.0.1:{server.server_port}"
    root = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(root, "channel")
    ElementTree.SubElement(channel, "title").text = title
    ElementTree.SubElement(channel, "link").text = origin + "/"
    item = ElementTree.SubElement(channel, "item")
    ElementTree.SubElement(item, "title").text = article_title
    ElementTree.SubElement(item, "author").text = "Feedloom smoke test"
    ElementTree.SubElement(item, "pubDate").text = "Mon, 14 Dec 2026 10:00:00 GMT"
    ElementTree.SubElement(item, "description").text = description
    ElementTree.SubElement(item, "link").text = origin + "/articles/" + slug
    payload = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server.RequestHandlerClass = FeedHandler
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def position_storage(page, article_id: str) -> dict | None:
    return page.evaluate(
        """({articleId, keyPrefix}) => {
          const value = localStorage.getItem(keyPrefix + encodeURIComponent(articleId));
          return value ? JSON.parse(value) : null;
        }""",
        {"articleId": article_id, "keyPrefix": POSITION_KEY_PREFIX},
    )


def actual_reader_offset(page, article_id: str) -> float:
    return page.locator(
        f'.article[data-article-id="{article_id}"] .fulltext-reader'
    ).evaluate(
        """reader => {
          const root = reader.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
            || reader.querySelector('.full-content');
          return Math.max(0, -root.getBoundingClientRect().top);
        }"""
    )


def set_reader_offset(page, article_id: str, offset: int) -> None:
    reader = page.locator(
        f'.article[data-article-id="{article_id}"] .fulltext-reader'
    )
    reader.evaluate(
        """(element, targetOffset) => {
          const root = element.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
            || element.querySelector('.full-content');
          const documentTop = root.getBoundingClientRect().top + window.scrollY;
          window.scrollTo({top: documentTop + targetOffset, behavior: 'instant'});
        }""",
        offset,
    )
    page.wait_for_function(
        """({articleId, targetOffset}) => {
          const card = [...document.querySelectorAll('.article[data-article-id]')]
            .find(element => element.dataset.articleId === articleId);
          const reader = card?.querySelector('.fulltext-reader');
          const root = reader?.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
            || reader?.querySelector('.full-content');
          return root && Math.abs(Math.max(0, -root.getBoundingClientRect().top) - targetOffset) < 8;
        }""",
        arg={"articleId": article_id, "targetOffset": offset},
    )
    page.wait_for_function(
        """({articleId, keyPrefix, targetOffset}) => {
          const saved = JSON.parse(localStorage.getItem(keyPrefix + encodeURIComponent(articleId)) || 'null');
          return saved && saved.offset >= targetOffset - 8 && saved.offset <= targetOffset + 8;
        }""",
        arg={
            "articleId": article_id,
            "keyPrefix": POSITION_KEY_PREFIX,
            "targetOffset": offset,
        },
    )


def open_reader(page, article_id: str) -> None:
    card = page.locator(f'.article[data-article-id="{article_id}"]')
    details = card.locator(":scope > details.article-detail")
    if not details.evaluate("element => element.open"):
        details.locator(":scope > summary").click()
    reader = details.locator(".fulltext-reader")
    reader.wait_for(state="visible")
    if reader.get_attribute("data-reader-mode") != "subscription":
        reader.get_by_role("button", name="阅读订阅内容").click()
    page.wait_for_function(
        """articleId => {
          const reader = [...document.querySelectorAll('.fulltext-reader')]
            .find(element => element.dataset.articleId === articleId);
          return reader?.dataset.readerMode === 'subscription';
        }""",
        arg=article_id,
    )
    require(FIRST_MARKER in reader.locator(".full-content").inner_text()
            or SECOND_MARKER in reader.locator(".full-content").inner_text(),
            f"文章 {article_id} 的订阅正文没有显示测试标记")


def show_articles(page) -> None:
    page.locator("#articlesTab").click()
    page.locator("#articleView").wait_for(state="visible")


def wait_for_reader_open(page, article_id: str) -> None:
    page.wait_for_function(
        """articleId => {
          const card = [...document.querySelectorAll('.article[data-article-id]')]
            .find(element => element.dataset.articleId === articleId);
          return card?.querySelector(':scope > details.article-detail')?.open === true;
        }""",
        arg=article_id,
        timeout=30000,
    )


def close_reader(page, article_id: str) -> None:
    details = page.locator(
        f'.article[data-article-id="{article_id}"] > details.article-detail'
    )
    if details.evaluate("element => element.open"):
        details.locator(":scope > summary").click()
        page.wait_for_function(
            """articleId => {
              const card = [...document.querySelectorAll('.article[data-article-id]')]
                .find(element => element.dataset.articleId === articleId);
              return card && !card.querySelector(':scope > details.article-detail').open;
            }""",
            arg=article_id,
        )


def require_offset(page, article_id: str, expected: int, context: str) -> None:
    try:
        page.wait_for_function(
            """({articleId, expected}) => {
          const card = [...document.querySelectorAll('.article[data-article-id]')]
            .find(element => element.dataset.articleId === articleId);
          const reader = card?.querySelector('.fulltext-reader');
          const root = reader?.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
            || reader?.querySelector('.full-content');
          const actual = root && Math.max(0, -root.getBoundingClientRect().top);
          return Number.isFinite(actual) && Math.abs(actual - expected) < 35;
        }""",
            arg={"articleId": article_id, "expected": expected},
            timeout=5000,
        )
    except Exception as error:
        state = page.evaluate(
            """({articleId, keyPrefix, sessionKey}) => {
              const card = [...document.querySelectorAll('.article[data-article-id]')]
                .find(element => element.dataset.articleId === articleId);
              const detail = card?.querySelector(':scope > details.article-detail');
              const reader = card?.querySelector('.fulltext-reader');
              const root = reader?.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
                || reader?.querySelector('.full-content');
              return {
                detailOpen: detail?.open,
                readerMode: reader?.dataset.readerMode,
                positionRestored: reader?.dataset.positionRestored,
                windowScrollY: window.scrollY,
                actualOffset: root && Math.max(0, -root.getBoundingClientRect().top),
                position: localStorage.getItem(keyPrefix + encodeURIComponent(articleId)),
                session: localStorage.getItem(sessionKey),
              };
            }""",
            arg={
                "articleId": article_id,
                "keyPrefix": POSITION_KEY_PREFIX,
                "sessionKey": POSITION_SESSION_KEY,
            },
        )
        raise RuntimeError(f"{context}等待位置恢复超时：{state!r}") from error
    actual = actual_reader_offset(page, article_id)
    require(
        abs(actual - expected) < 35,
        f"{context}位置不正确：预期约 {expected}px，实际 {actual:.0f}px",
    )
    saved = position_storage(page, article_id)
    require(
        saved is not None and saved.get("mode") == "subscription",
        f"{context}没有保存订阅阅读模式：{saved!r}",
    )
    require(
        abs(float(saved.get("offset", -10000)) - expected) < 35,
        f"{context}保存的位置不正确：{saved!r}",
    )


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


def save_redacted_screenshot(page, path: Path) -> None:
    page.screenshot(
        path=str(path),
        full_page=False,
        style=SCREENSHOT_REDACTION_STYLE,
    )


def run_smoke(artifacts: Path, launch_visible: bool) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包及 Chromium。") from error

    from feedloom.store import Store

    feed_servers: list[tuple[ThreadingHTTPServer, threading.Thread]] = []
    web_process: subprocess.Popen | None = None
    errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    database = artifacts / "feedloom.json"
    profile = artifacts / "chromium-profile"
    web_log_path = artifacts / "web.log"
    screenshot_path = artifacts / "reading-position.png"
    log_path = artifacts / "smoke.log"
    web_log = None
    page = None
    previous_directory = Path.cwd()

    def log_event(message: str) -> None:
        entry = f"{datetime.now(UTC).isoformat(timespec='seconds')} {message}"
        print(entry, flush=True)
        with log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(entry + "\n")

    log_path.write_text("", encoding="utf-8")
    log_event("开始阅读位置恢复端到端烟测。")

    try:
        feeds = (
            ("Local reading source one", FIRST_TITLE, "first-article", FIRST_MARKER),
            ("Local reading source two", SECOND_TITLE, "second-article", SECOND_MARKER),
        )
        feed_urls = []
        for feed_title, article_title, slug, marker in feeds:
            server, thread = make_feed_server(
                feed_title, article_title, slug, long_description(marker)
            )
            feed_servers.append((server, thread))
            feed_urls.append(f"http://127.0.0.1:{server.server_port}/feed.xml")
        log_event("本地 RSS 测试服务已启动。")

        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_log = web_log_path.open("w", encoding="utf-8")
        web_process = subprocess.Popen(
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
            stdout=web_log,
            stderr=subprocess.STDOUT,
        )
        _wait_for_web(web_process, base_url)
        log_event("Feedloom 网页服务已就绪。")

        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        for index, feed_url in enumerate(feed_urls, start=1):
            ElementTree.SubElement(
                body,
                "outline",
                {
                    "type": "rss",
                    "text": f"Local reading source {index}",
                    "xmlUrl": feed_url,
                },
            )
        opml_path = artifacts / "subscriptions.opml"
        opml_path.write_bytes(ElementTree.tostring(opml, encoding="utf-8", xml_declaration=True))

        display_available = bool(
            os.environ.get("DISPLAY")
            or os.environ.get("WAYLAND_DISPLAY")
            or sys.platform in {"darwin", "win32"}
        )
        headless = not (launch_visible and display_available)
        log_event(f"烟测产物目录：{artifacts}")

        # Keep Chromium's Unix-domain singleton socket short; relative TMPDIR
        # resolves under this artifact directory, so all files stay in $TMPDIR.
        os.chdir(artifacts)
        with sync_playwright() as playwright:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                    playwright.chromium.executable_path,
                )
            )
            require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
            browser_environment = os.environ.copy()
            browser_environment["TMPDIR"] = "."

            def launch_context():
                return playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile),
                    headless=headless,
                    executable_path=str(executable),
                    env=browser_environment,
                    accept_downloads=True,
                    viewport={"width": 1365, "height": 1000},
                )

            context = launch_context()
            page = context.pages[0] if context.pages else context.new_page()
            capture_browser_errors(page, errors)
            page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
            page.goto(base_url + "/", wait_until="networkidle")
            save_redacted_screenshot(page, screenshot_path)
            page.locator("#opmlImportBtn").click()
            page.locator("#opmlFile").set_input_files(str(opml_path))
            page.locator("#opmlPanel").wait_for(state="visible")
            page.locator("#opmlConfirm").click()
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles > .article').length === expected",
                arg=2,
                timeout=30000,
            )
            show_articles(page)
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles > .article').length === expected",
                arg=2,
                timeout=30000,
            )

            articles = Store(database).articles(limit=None, include_muted=True)
            by_title = {article["title"]: article for article in articles}
            require(FIRST_TITLE in by_title and SECOND_TITLE in by_title,
                    f"界面导入后数据库缺少测试文章：{list(by_title)}")
            first_id = str(by_title[FIRST_TITLE]["id"])
            second_id = str(by_title[SECOND_TITLE]["id"])

            first_card = page.locator(f'.article[data-article-id="{first_id}"]')
            second_card = page.locator(f'.article[data-article-id="{second_id}"]')
            require(first_card.count() == 1 and second_card.count() == 1,
                    "导入后的文章卡片与本地测试文章不匹配")
            require(
                first_card.get_attribute("data-article-id") == first_id
                and second_card.get_attribute("data-article-id") == second_id,
                "文章卡片缺少匹配的 data-article-id 属性",
            )
            save_redacted_screenshot(page, screenshot_path)
            log_event("已通过网页导入两篇本地 RSS 长文。")

            open_reader(page, first_id)
            require(
                first_card.locator(".fulltext-reader").get_attribute("data-article-id")
                == first_id,
                "阅读器缺少匹配的 data-article-id 属性",
            )
            set_reader_offset(page, first_id, 1500)
            require_offset(page, first_id, 1500, "初次阅读")

            page.reload(wait_until="networkidle")
            show_articles(page)
            page.locator(f'.article[data-article-id="{first_id}"]').wait_for()
            wait_for_reader_open(page, first_id)
            require_offset(page, first_id, 1500, "页面重新加载后恢复")

            close_reader(page, first_id)
            open_reader(page, first_id)
            require_offset(page, first_id, 1500, "详情关闭后重新打开")

            close_reader(page, first_id)
            open_reader(page, second_id)
            require_offset(page, second_id, 0, "切换到另一篇文章")
            set_reader_offset(page, second_id, 2800)
            require_offset(page, second_id, 2800, "第二篇文章阅读")
            close_reader(page, second_id)
            open_reader(page, first_id)
            require_offset(page, first_id, 1500, "切换文章后返回")

            context.close()
            context = launch_context()
            page = context.pages[0] if context.pages else context.new_page()
            capture_browser_errors(page, errors)
            page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
            page.goto(base_url + "/", wait_until="networkidle")
            show_articles(page)
            page.locator(f'.article[data-article-id="{first_id}"]').wait_for()
            wait_for_reader_open(page, first_id)
            require_offset(page, first_id, 1500, "浏览器重启后恢复")
            log_event("重新加载、关闭详情、切换文章和重启浏览器均恢复了阅读位置。")

            restart = page.locator(
                f'.article[data-article-id="{first_id}"] .fulltext-reader '
                'button[data-reader-action="restart"]'
            )
            require(restart.count() == 1, "阅读器缺少“从头阅读”操作")
            restart.click()
            page.wait_for_function(
                """articleId => {
                  const card = [...document.querySelectorAll('.article[data-article-id]')]
                    .find(element => element.dataset.articleId === articleId);
                  const reader = card?.querySelector('.fulltext-reader');
                  const root = reader?.querySelector('.fulltext-pane:not([hidden]) .fulltext-body')
                    || reader?.querySelector('.full-content');
                  return root && Math.max(0, -root.getBoundingClientRect().top) < 8;
                }""",
                arg=first_id,
            )
            require_offset(page, first_id, 0, "从头阅读")

            saved = position_storage(page, first_id)
            require(saved and saved.get("offset") == 0,
                    f"从头阅读后位置没有归零：{saved!r}")
            session = page.evaluate(
                "key => JSON.parse(localStorage.getItem(key) || 'null')",
                POSITION_SESSION_KEY,
            )
            require(session and session.get("articleId") == first_id,
                    f"当前阅读会话没有保留文章：{session!r}")
            require_browser_clean(errors)
            save_redacted_screenshot(page, screenshot_path)
            context.close()

        after = Store(database).articles(limit=None, include_muted=True)
        require(
            all(not article.get("read_at") for article in after),
            "阅读位置恢复烟测不应改变文章已读状态",
        )
        log_event("通过：从头阅读将订阅正文位置重置到开头。")
        log_event("通过：文章已读状态保持不变。")
        log_event(f"数据库：{database}")
        log_event(f"浏览器配置：{profile}")
        log_event(f"应用日志：{web_log_path}")
        log_event(f"脱敏浏览器截图：{screenshot_path}")
        log_event(f"成功：阅读位置恢复烟测通过。日志：{log_path}")
    except Exception as error:
        diagnostics = [f"失败：{error}"]
        for phase, values in errors.items():
            diagnostics.extend(f"{phase}: {value}" for value in values)
        (artifacts / "browser-errors.txt").write_text(
            "\n".join(diagnostics) + "\n", encoding="utf-8"
        )
        if page is not None:
            try:
                save_redacted_screenshot(page, screenshot_path)
            except (OSError, PlaywrightError) as screenshot_error:
                diagnostics.append(f"截图保存失败：{screenshot_error}")
                (artifacts / "browser-errors.txt").write_text(
                    "\n".join(diagnostics) + "\n", encoding="utf-8"
                )
        log_event(f"失败：{error}")
        log_event(f"失败诊断：{artifacts / 'browser-errors.txt'}")
        raise
    finally:
        os.chdir(previous_directory)
        _stop_web(web_process) if web_process is not None else None
        if web_log is not None:
            web_log.close()
        for server, thread in feed_servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用持久化浏览器端到端验证阅读位置恢复。",
        epilog="示例：python scripts/smoke_reading_position_recovery.py --launch",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        help="有图形桌面时显示 Chromium，否则以无头模式运行。",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保存临时数据库、OPML 测试文件、浏览器配置和日志的目录。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
    else:
        temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
        artifacts = Path(
            tempfile.mkdtemp(prefix="feedloom-reading-position-", dir=temp_root)
        )
    artifacts.mkdir(parents=True, exist_ok=True)
    run_smoke(artifacts, args.launch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
