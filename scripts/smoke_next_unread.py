from __future__ import annotations

import argparse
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
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FEED_A_TITLE = "Next unread smoke · Source A"
FEED_B_TITLE = "Next unread smoke · Source B"
FIRST_TITLE = "Next unread smoke: oldest article"
READ_TITLE = "Next unread smoke: already-read article"
NEXT_TITLE = "Next unread smoke: next unread article"
LAST_TITLE = "Next unread smoke: final article"
SENTINEL_TITLE = "Next unread smoke: other-source sentinel"
EXPECTED_TITLES = [FIRST_TITLE, READ_TITLE, NEXT_TITLE, LAST_TITLE]
EXPECTED_READ_TITLES = set(EXPECTED_TITLES)
FINISHED_TEXT = "文章已标记为已读；当前筛选结果中没有下一篇未读文章。"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def make_feed_server(artifacts: Path, filename: str, title: str, entries: list[dict]):
    fixture = artifacts / filename
    requests: list[str] = []

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            document = fixture.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    origin = f"http://127.0.0.1:{server.server_port}"
    root = ElementTree.Element("rss", {"version": "2.0"})
    channel = ElementTree.SubElement(root, "channel")
    ElementTree.SubElement(channel, "title").text = title
    ElementTree.SubElement(channel, "link").text = origin + "/"
    for entry in entries:
        item = ElementTree.SubElement(channel, "item")
        for field in ("title", "pubDate", "description"):
            ElementTree.SubElement(item, field).text = entry[field]
        ElementTree.SubElement(item, "link").text = origin + "/articles/" + entry["slug"]
    fixture.write_bytes(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requests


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


def stop_feed_servers(servers: list) -> None:
    for server, thread, _requests in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    servers.clear()


def article_state_snapshot(articles: list[dict]) -> dict:
    return {
        article["title"]: {
            "feed_id": article.get("feed_id", ""),
            "read_at": article.get("read_at", ""),
        }
        for article in articles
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


def require_browser_clean(errors: dict) -> None:
    captured = {phase: values for phase, values in errors.items() if values}
    require(not captured, f"浏览器报告错误：{captured}")


def browser_card(page, title: str):
    return page.locator("#articles .article").filter(has_text=title)


def open_reader(page, title: str):
    card = browser_card(page, title)
    card.locator("details.article-detail > summary").click()
    page.wait_for_function(
        "title => [...document.querySelectorAll('#articles .article')].some(card => "
        "card.querySelector('h2')?.textContent?.trim() === title && "
        "card.querySelector('details.article-detail')?.open)",
        arg=title,
    )
    return card


def wait_for_reader(page, title: str) -> None:
    page.wait_for_function(
        "title => [...document.querySelectorAll('#articles .article')].some(card => "
        "card.querySelector('h2')?.textContent?.trim() === title && "
        "card.querySelector('details.article-detail')?.open)",
        arg=title,
    )


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包并配置已有 Chromium。") from error

    from feedloom.store import Store

    feed_servers = []
    web_process = None
    log_path = artifacts / "web.log"
    log = log_path.open("a", encoding="utf-8")
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    print(f"产物保留在：{artifacts}", flush=True)

    try:
        fixtures = (
            (
                "source-a.xml",
                FEED_A_TITLE,
                [
                    {
                        "slug": "oldest",
                        "title": FIRST_TITLE,
                        "pubDate": "Tue, 01 Dec 2026 10:00:00 GMT",
                        "description": "Oldest article for next-unread navigation.",
                    },
                    {
                        "slug": "already-read",
                        "title": READ_TITLE,
                        "pubDate": "Wed, 02 Dec 2026 10:00:00 GMT",
                        "description": "Pre-read article should be skipped.",
                    },
                    {
                        "slug": "next-unread",
                        "title": NEXT_TITLE,
                        "pubDate": "Thu, 03 Dec 2026 10:00:00 GMT",
                        "description": "The next unread article in the current order.",
                    },
                    {
                        "slug": "final",
                        "title": LAST_TITLE,
                        "pubDate": "Fri, 04 Dec 2026 10:00:00 GMT",
                        "description": "The final article in the selected source.",
                    },
                ],
            ),
            (
                "source-b.xml",
                FEED_B_TITLE,
                [
                    {
                        "slug": "sentinel",
                        "title": SENTINEL_TITLE,
                        "pubDate": "Sat, 05 Dec 2026 10:00:00 GMT",
                        "description": "This other-source article must not be reached.",
                    }
                ],
            ),
        )
        feed_request_logs = {}
        for filename, title, entries in fixtures:
            server, thread, requests = make_feed_server(artifacts, filename, title, entries)
            feed_servers.append((server, thread, requests))
            feed_request_logs[filename] = requests

        database = artifacts / "feedloom.json"
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)

        opml = ElementTree.Element("opml", {"version": "2.0"})
        body = ElementTree.SubElement(opml, "body")
        for index, (server, _thread, _requests) in enumerate(feed_servers, start=1):
            ElementTree.SubElement(
                body,
                "outline",
                {
                    "type": "rss",
                    "text": f"Next unread local source {index}",
                    "xmlUrl": f"http://127.0.0.1:{server.server_port}/feed.xml",
                },
            )
        opml_xml = ElementTree.tostring(opml, encoding="unicode")
        (artifacts / "subscriptions.opml").write_text(opml_xml, encoding="utf-8")
        preview = request_json(base_url, "/api/opml/preview", "POST", {"xml": opml_xml})
        require(len(preview.get("feeds", [])) == 2, f"OPML 预览未返回两个订阅源：{preview}")
        imported = request_json(base_url, "/api/opml/import", "POST", {"feeds": preview["feeds"]})
        require(imported.get("added") == 2, f"OPML 导入未添加两个订阅源：{imported}")
        refreshed = request_json(base_url, "/api/refresh", "POST", {})
        require(
            refreshed.get("new_articles") == 5 and not refreshed.get("errors"),
            f"刷新未获取五篇测试文章：{refreshed}",
        )
        feed_requests_after_refresh = {
            filename: list(requests) for filename, requests in feed_request_logs.items()
        }

        stop_web(web_process)
        web_process = None
        store = Store(database)
        feeds_by_title = {feed["title"]: feed for feed in store.feeds()}
        require(FEED_A_TITLE in feeds_by_title and FEED_B_TITLE in feeds_by_title,
                f"测试订阅源未正确保存：{list(feeds_by_title)}")
        all_articles = store.articles(limit=None, include_muted=True)
        by_title = {article["title"]: article for article in all_articles}
        require(
            set(by_title) == {*EXPECTED_TITLES, SENTINEL_TITLE},
            f"测试样本文章不符合预期：{list(by_title)}",
        )
        require(store.mark_article_read(by_title[READ_TITLE]["id"]), "无法预置已读文章")
        before = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
        write_json(artifacts / "states-before.json", before)
        require(bool(before[READ_TITLE]["read_at"]), "预置文章未显示为已读")
        require(not before[SENTINEL_TITLE]["read_at"], "来源哨兵文章不应预先标记为已读")

        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)
        errors = {"pageerror": [], "console.error": [], "http_5xx": []}
        with sync_playwright() as playwright_context:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                    playwright_context.chromium.executable_path,
                )
            )
            require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
            try:
                browser = playwright_context.chromium.launch(
                    headless=True,
                    executable_path=str(executable),
                )
            except Exception as error:
                raise RuntimeError(
                    "无法启动已有 Chromium；请确认可执行文件可用或设置 PLAYWRIGHT_CHROMIUM_EXECUTABLE。"
                ) from error
            try:
                context = browser.new_context(viewport={"width": 1365, "height": 1000})
                page = context.new_page()
                capture_browser_errors(page, errors)
                page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
                page.goto(base_url + "/", wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=5,
                )

                page.locator("#feeds .feed").filter(has_text=FEED_A_TITLE).click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=4,
                )
                page.locator("#articleSort").select_option("oldest")
                page.wait_for_function(
                    "expected => [...document.querySelectorAll('#articles .article h2')].map(node => "
                    "node.textContent.trim()).join('|') === expected",
                    arg="|".join(EXPECTED_TITLES),
                )
                current_titles = page.evaluate(
                    "(window.currentArticles || []).map(article => article.title)"
                )
                require(current_titles == EXPECTED_TITLES,
                        f"当前来源和最早优先排序错误：{current_titles}")
                require(SENTINEL_TITLE not in current_titles, "来源筛选结果包含另一来源哨兵文章")

                first_reader = open_reader(page, FIRST_TITLE)
                first_reader.screenshot(path=str(artifacts / "next-unread-before.png"))
                page.reload(wait_until="networkidle")
                refreshed_state = article_state_snapshot(
                    Store(database).articles(limit=None, include_muted=True)
                )
                require(
                    refreshed_state == before,
                    f"刷新已打开的文章详情时阅读状态发生变化：{refreshed_state}",
                )
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=5,
                )
                page.locator("#feeds .feed").filter(has_text=FEED_A_TITLE).click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=4,
                )
                page.locator("#articleSort").select_option("oldest")
                page.wait_for_function(
                    "expected => [...document.querySelectorAll('#articles .article h2')].map(node => "
                    "node.textContent.trim()).join('|') === expected",
                    arg="|".join(EXPECTED_TITLES),
                )

                first_card = open_reader(page, FIRST_TITLE)
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/digest/read"
                    and response.request.method == "POST"
                ) as first_read_response:
                    first_card.locator("button", has_text="标为已读并读下一篇").click()
                require(first_read_response.value.status == 200, "标记首篇已读请求失败")
                wait_for_reader(page, NEXT_TITLE)
                require(not browser_card(page, READ_TITLE).locator("details.article-detail").evaluate(
                    "node => node.open"), "导航错误地停在预先已读文章")

                next_card = browser_card(page, NEXT_TITLE)
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/digest/read"
                    and response.request.method == "POST"
                ) as next_read_response:
                    next_card.locator("button", has_text="标为已读并读下一篇").click()
                require(next_read_response.value.status == 200, "标记下一篇已读请求失败")
                wait_for_reader(page, LAST_TITLE)

                last_card = browser_card(page, LAST_TITLE)
                with page.expect_response(
                    lambda response: response.url == base_url + "/api/digest/read"
                    and response.request.method == "POST"
                ) as last_read_response:
                    last_card.locator("button", has_text="标为已读并读下一篇").click()
                require(last_read_response.value.status == 200, "标记末篇已读请求失败")
                require(
                    last_card.locator(".fulltext-status").inner_text() == FINISHED_TEXT,
                    "末篇未显示当前筛选结果的结束提示",
                )
                require(not page.locator("#articles .article").filter(
                    has_text=SENTINEL_TITLE
                ).count(), "导航跨来源到达哨兵文章")
                last_card.screenshot(path=str(artifacts / "next-unread.png"))

                last_card.locator("button", has_text="返回文章列表").click()
                page.wait_for_function(
                    "title => [...document.querySelectorAll('#articles .article')].some(card => "
                    "card.querySelector('h2')?.textContent?.trim() === title && "
                    "!card.querySelector('details.article-detail')?.open)",
                    arg=LAST_TITLE,
                )
                page.reload(wait_until="networkidle")
                page.locator("#articlesTab").click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=5,
                )
                page.locator("#feeds .feed").filter(has_text=FEED_A_TITLE).click()
                page.wait_for_function(
                    "expected => document.querySelectorAll('#articles .article').length === expected",
                    arg=4,
                )
                page.locator("#articleSort").select_option("oldest")
                page.wait_for_function(
                    "expected => [...document.querySelectorAll('#articles .article h2')].map(node => "
                    "node.textContent.trim()).join('|') === expected",
                    arg="|".join(EXPECTED_TITLES),
                )
                restored_titles = page.locator("#articles .article h2").all_text_contents()
                require(restored_titles == EXPECTED_TITLES,
                        f"关闭阅读器后文章列表或排序未恢复：{restored_titles}")
                require(
                    page.locator("#feeds .feed.active").inner_text().startswith(FEED_A_TITLE),
                    "关闭阅读器后来源筛选未恢复",
                )
                page.locator("#articleReadFilter").select_option("unread")
                page.wait_for_function(
                    "document.querySelectorAll('#articles .article').length === 0"
                )
                empty_hint = page.locator("#articles .empty").inner_text()
                require(
                    "当前筛选结果中没有未读文章" in empty_hint,
                    f"来源 A 无未读文章时未显示空结果提示：{empty_hint}",
                )
                page.locator("#articleReadFilter").select_option("")
                page.wait_for_function(
                    "expected => [...document.querySelectorAll('#articles .article h2')].map(node => "
                    "node.textContent.trim()).join('|') === expected",
                    arg="|".join(EXPECTED_TITLES),
                )
                restored_titles = page.locator("#articles .article h2").all_text_contents()
                require(restored_titles == EXPECTED_TITLES,
                        f"关闭阅读器后文章列表或排序未恢复：{restored_titles}")
                require(
                    page.locator("#articles .article .article-read-status").all_text_contents()
                    == ["已读"] * len(EXPECTED_TITLES),
                    "标记并前进后，列表阅读状态没有完整刷新",
                )
                after = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
                write_json(artifacts / "states-after.json", after)
                after_read_titles = {
                    title for title, state in after.items() if state["read_at"]
                }
                require(after_read_titles == EXPECTED_READ_TITLES,
                        f"阅读状态变更范围错误：{sorted(after_read_titles)}")
                require(not after[SENTINEL_TITLE]["read_at"], "导航意外标记了来源哨兵文章")
                require_browser_clean(errors)
                require(
                    feed_request_logs == feed_requests_after_refresh,
                    f"浏览器阅读阶段不应重新请求订阅源：刷新后={feed_requests_after_refresh}，"
                    f"当前={feed_request_logs}",
                )
                context.close()
                browser.close()
            finally:
                if browser.is_connected():
                    browser.close()

        print("通过：本地 OPML/RSS 样本完成导入与刷新。", flush=True)
        print("通过：最早优先排序和来源筛选内前进，并跳过已读文章。", flush=True)
        print("通过：末篇显示结束提示，未跨来源触达哨兵文章。", flush=True)
        print("通过：刷新后已读状态保留，列表顺序和来源筛选可重新应用。", flush=True)
        print(f"截图：{artifacts / 'next-unread-before.png'}，{artifacts / 'next-unread.png'}")
        print(f"状态快照：{artifacts / 'states-before.json'}，{artifacts / 'states-after.json'}")
        print(f"应用日志：{log_path}")
    finally:
        stop_web(web_process)
        stop_feed_servers(feed_servers)
        log.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a real-browser smoke test for mark-as-read-and-next navigation."
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="Directory for the temporary database, logs, screenshots, and state snapshots.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-next-unread-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
