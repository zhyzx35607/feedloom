#!/usr/bin/env python3
"""Exercise reading-position save and resume in a persistent real browser."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        base_url + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method=method,
    )
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def run_cli(database: Path, *arguments: str) -> str:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            f"CLI 命令失败：{' '.join(arguments)}\n{error.stderr.strip()}"
        ) from error
    return result.stdout


def wait_for_web(process: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 15
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页应用提前退出，状态码：{process.returncode}")
        try:
            with urlopen(base_url, timeout=2):
                return
        except (OSError, URLError) as error:
            last_error = error
        time.sleep(0.1)
    raise RuntimeError(f"网页应用未能启动，最后一次请求失败：{last_error}")


def browser_saved_positions(page) -> dict:
    return page.evaluate(
        """() => JSON.parse(localStorage.getItem('feedloom:reading-positions:v1') || '{}')"""
    )


def open_queued_article(page, article_id: str) -> None:
    page.locator("#queueTab").click()
    page.locator("#queueView").wait_for(state="visible")
    page.locator(
        f'button[data-queue-action="start"][data-article-id="{article_id}"]'
    ).click()
    page.locator("#queueReaderContent .fulltext-body").wait_for(state="visible")


def save_at_offset(page, article_id: str, offset: int) -> dict:
    page.evaluate(
        """offset => {
          const pane = document.querySelector('#queueReaderContent .fulltext-pane:not([hidden])');
          if (!pane) throw new Error('全文阅读面板不可见');
          window.scrollTo(0, Math.max(0, pane.getBoundingClientRect().top + window.scrollY + offset));
        }""",
        offset,
    )
    page.wait_for_function(
        """id => {
          const value = JSON.parse(localStorage.getItem('feedloom:reading-positions:v1') || '{}');
          return Number(value[id]?.offset) > 0;
        }""",
        arg=article_id,
        timeout=5000,
    )
    page.wait_for_timeout(400)
    record = browser_saved_positions(page).get(article_id)
    require(record is not None, f"文章未保存阅读位置：{article_id}")
    require(record.get("source") == "fulltext", f"文章保存位置来源不是全文：{article_id}")
    require(float(record.get("offset", 0)) >= offset - 8, f"文章保存偏移量不足：{record!r}")
    return record


def resume_at_saved_offset(page, article_id: str, expected: float) -> None:
    page.wait_for_function(
        """expected => {
          const pane = document.querySelector('#queueReaderContent .fulltext-pane:not([hidden])');
          return pane && Math.abs(-pane.getBoundingClientRect().top - expected) < 5;
        }""",
        arg=expected,
        timeout=5000,
    )
    actual = page.evaluate(
        """() => {
          const pane = document.querySelector('#queueReaderContent .fulltext-pane:not([hidden])');
          return {
            offset: -pane.getBoundingClientRect().top,
            scrollY: window.scrollY,
            viewportHeight: window.innerHeight,
          };
        }"""
    )
    require(
        abs(actual["offset"] - expected) < 5,
        f"文章恢复位置不正确：{article_id}，期望 {expected}，实际 {actual!r}",
    )


def queue_read_at(base_url: str, article_ids: list[str]) -> dict[str, str]:
    queue = request_json(base_url, "/api/queue").get("articles", [])
    by_id = {item.get("id"): item for item in queue}
    require(all(article_id in by_id for article_id in article_ids), "阅读队列缺少测试文章")
    return {article_id: str(by_id[article_id].get("read_at") or "") for article_id in article_ids}


def run() -> Path:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright Python 包，无法运行真实浏览器烟测") from error

    temp_root = Path(os.environ.get("TMPDIR") or "/tmp")
    temp_root.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="feedloom-reading-position-resume-", dir=temp_root))
    profile = artifacts / "browser-profile"
    profile.mkdir()
    database = artifacts / "feedloom.json"
    web_log_path = artifacts / "web.log"
    screenshot_paths: list[str] = []
    browser_errors: list[str] = []
    http_errors: list[str] = []
    web_process: subprocess.Popen | None = None
    web_log = None
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None
    context = None
    outcome = {"status": "running", "artifacts": str(artifacts)}

    class FeedHandler(BaseHTTPRequestHandler):
        revisions = {1: 1, 2: 1}

        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.path == "/feed.xml":
                items = "".join(
                    f"<item><title>位置恢复文章{number}</title>"
                    f"<link>{origin}/article/{number}</link>"
                    f"<description>用于阅读位置恢复的第{number}篇测试文章。</description>"
                    f"<pubDate>Thu, {number:02d} Dec 2026 12:00:00 +0000</pubDate></item>"
                    for number in (1, 2)
                )
                body = (
                    "<?xml version='1.0' encoding='UTF-8'?>"
                    f"<rss version='2.0'><channel><title>阅读位置恢复测试订阅</title>"
                    f"<link>{origin}/</link>{items}</channel></rss>"
                ).encode("utf-8")
                content_type = "application/rss+xml; charset=utf-8"
            elif self.path in {"/article/1", "/article/2"}:
                number = int(self.path.rsplit("/", 1)[-1])
                revision = self.revisions[number]
                paragraphs = "".join(
                    f"<p>文章{number} 正文修订版{revision}，第{index}段。"
                    f"这是一段专门用于验证浏览器阅读位置保存和恢复的连续正文内容，包含稳定且可识别的测试文字。"
                    f"阅读时可以在长文中滚动到任意位置，并在刷新页面或重新打开浏览器之后回到该位置。"
                    f"文章编号{number} 修订编号{revision} 段落编号{index}。</p>"
                    for index in range(1, 101)
                )
                body = (
                    "<!doctype html><html lang='zh'><head><meta charset='utf-8'>"
                    f"<title>位置恢复文章{number} 修订版{revision}</title></head>"
                    f"<body><main><article><h1>位置恢复文章{number} 修订版{revision}</h1>"
                    f"{paragraphs}</article></main></body></html>"
                ).encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    try:
        feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
        feed_server.daemon_threads = True
        feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
        feed_thread.start()
        feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"

        run_cli(database, "add", feed_url)
        run_cli(database, "update")
        listed = run_cli(database, "articles")
        for number in (1, 2):
            require(f"位置恢复文章{number}" in listed, f"CLI 文章列表缺少测试文章{number}")

        # The CLI creates the database before the web process starts. Its article IDs
        # are obtained below through the normal web API after startup.
        web_port = _free_port()
        web_url = f"http://127.0.0.1:{web_port}"
        web_log = web_log_path.open("w", encoding="utf-8")
        server_code = (
            "from feedloom.web import serve; import sys; "
            "serve(host='127.0.0.1', port=int(sys.argv[1]), db_path=sys.argv[2], "
            "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))"
        )
        web_process = subprocess.Popen(
            [sys.executable, "-u", "-c", server_code, str(web_port), str(database), str(feed_server.server_port)],
            cwd=ROOT,
            stdout=web_log,
            stderr=subprocess.STDOUT,
        )
        wait_for_web(web_process, web_url)

        articles = request_json(web_url, "/api/articles").get("articles", [])
        by_title = {article.get("title"): article for article in articles}
        article_ids = [by_title[f"位置恢复文章{number}"]["id"] for number in (1, 2)]
        for article_id in article_ids:
            response = request_json(
                web_url,
                "/api/queue",
                "POST",
                {"article_id": article_id, "topic": "位置恢复烟测"},
            )
            require(response.get("article", {}).get("id") == article_id, "测试文章未加入队列")
        initial_read_at = queue_read_at(web_url, article_ids)
        require(not any(initial_read_at.values()), f"测试文章初始阅读状态应为未读：{initial_read_at!r}")

        for article_id in article_ids:
            result = request_json(web_url, f"/api/articles/{quote(article_id, safe='')}/fulltext", "POST", {})
            require(result.get("ok") is True, f"全文抓取失败：{article_id}，{result!r}")
            require(result.get("article", {}).get("fulltext_html"), f"全文内容为空：{article_id}")

        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=True,
                viewport={"width": 1280, "height": 800},
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "console",
                lambda message: browser_errors.append(message.text) if message.type == "error" else None,
            )
            page.on(
                "response",
                lambda response: http_errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                else None,
            )

            page.goto(web_url, wait_until="networkidle")
            open_queued_article(page, article_ids[0])
            page.screenshot(path=str(artifacts / "01-article-one-reader.png"), full_page=True)
            first_record = save_at_offset(page, article_ids[0], 1400)
            screenshot_paths.append(str(artifacts / "01-article-one-reader.png"))

            page.locator("#queueReaderContent button", has_text="下一篇").click()
            page.locator("#queueReaderTitle", has_text="位置恢复文章2").wait_for(state="visible")
            second_record = save_at_offset(page, article_ids[1], 2200)
            page.screenshot(path=str(artifacts / "02-article-two-position-saved.png"), full_page=True)
            screenshot_paths.append(str(artifacts / "02-article-two-position-saved.png"))

            saved = browser_saved_positions(page)
            require(article_ids[0] in saved and article_ids[1] in saved, "两篇文章的位置没有分别保存")
            require(saved[article_ids[0]]["offset"] != saved[article_ids[1]]["offset"], "两篇文章的位置记录未隔离")
            require(queue_read_at(web_url, article_ids) == initial_read_at, "保存位置改变了文章 read_at")

            page.reload(wait_until="networkidle")
            open_queued_article(page, article_ids[0])
            resume_at_saved_offset(page, article_ids[0], first_record["offset"])
            page.screenshot(path=str(artifacts / "03-refresh-restored.png"), full_page=True)
            screenshot_paths.append(str(artifacts / "03-refresh-restored.png"))

            context.close()
            context = None
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=True,
                viewport={"width": 1280, "height": 800},
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            page.on(
                "console",
                lambda message: browser_errors.append(message.text) if message.type == "error" else None,
            )
            page.on(
                "response",
                lambda response: http_errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                else None,
            )
            page.goto(web_url, wait_until="networkidle")
            open_queued_article(page, article_ids[1])
            resume_at_saved_offset(page, article_ids[1], second_record["offset"])
            page.screenshot(path=str(artifacts / "04-browser-reopen-restored.png"), full_page=True)
            screenshot_paths.append(str(artifacts / "04-browser-reopen-restored.png"))

            # Change the full-text HTML. Its content signature must invalidate article 1's old offset.
            FeedHandler.revisions[1] = 2
            refreshed = request_json(
                web_url,
                f"/api/articles/{quote(article_ids[0], safe='')}/fulltext",
                "POST",
                {},
            )
            require(refreshed.get("ok") is True, "更新正文失败")
            require("修订版2" in refreshed["article"].get("fulltext_title", ""), "正文更新版本没有生效")

            page.reload(wait_until="networkidle")
            page.locator("#queueTab").click()
            page.locator("#queueView").wait_for(state="visible")
            saved_after_body_update = browser_saved_positions(page)
            require(article_ids[0] not in saved_after_body_update, "正文更新后仍保留旧阅读位置")
            first_start = page.locator(
                f'button[data-queue-action="start"][data-article-id="{article_ids[0]}"]'
            )
            require(first_start.inner_text() == "开始阅读", "正文更新后队列入口仍显示继续阅读")
            open_queued_article(page, article_ids[0])
            page.screenshot(path=str(artifacts / "05-body-update-invalidated.png"), full_page=True)
            screenshot_paths.append(str(artifacts / "05-body-update-invalidated.png"))

            open_queued_article(page, article_ids[1])
            clear_button = page.locator(
                "#queueReaderContent .reading-position-controls button",
                has_text="清除阅读位置",
            )
            clear_button.click()
            page.wait_for_function(
                """id => {
                  const value = JSON.parse(localStorage.getItem('feedloom:reading-positions:v1') || '{}');
                  return !Object.prototype.hasOwnProperty.call(value, id);
                }""",
                arg=article_ids[1],
                timeout=3000,
            )
            page.screenshot(path=str(artifacts / "06-position-cleared.png"), full_page=True)
            screenshot_paths.append(str(artifacts / "06-position-cleared.png"))
            require(queue_read_at(web_url, article_ids) == initial_read_at, "清除阅读位置改变了文章 read_at")

            require(not browser_errors, f"浏览器 JavaScript/console 错误：{browser_errors!r}")
            relevant_http_errors = [error for error in http_errors if "/favicon.ico" not in error]
            require(not relevant_http_errors, f"浏览器请求出现 HTTP 错误：{relevant_http_errors!r}")
            outcome.update(
                {
                    "status": "passed",
                    "article_ids": article_ids,
                    "read_at": initial_read_at,
                    "saved_offsets": {
                        article_ids[0]: first_record["offset"],
                        article_ids[1]: second_record["offset"],
                    },
                    "http_errors": http_errors,
                    "browser_errors": browser_errors,
                    "screenshots": screenshot_paths,
                    "web_log": str(web_log_path),
                    "browser_profile": str(profile),
                }
            )
            context.close()
            context = None
    except Exception as error:
        outcome.update(
            {
                "status": "failed",
                "error": str(error),
                "http_errors": http_errors,
                "browser_errors": browser_errors,
                "screenshots": screenshot_paths,
                "web_log": str(web_log_path),
            }
        )
        raise
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                # Playwright stops its event loop when an exception leaves its context.
                pass
        if web_process is not None and web_process.poll() is None:
            web_process.terminate()
            try:
                web_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                web_process.kill()
                web_process.wait(timeout=5)
        if web_log is not None:
            web_log.close()
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)
        (artifacts / "smoke-result.json").write_text(
            json.dumps(outcome, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"烟测产物目录：{artifacts}")

    return artifacts


if __name__ == "__main__":
    run()
