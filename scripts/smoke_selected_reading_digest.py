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

FIRST_TITLE = "Selected article one: First signal"
SECOND_TITLE = "Selected article two: Second signal"
THIRD_TITLE = "Selected article three: Third signal"
SENTINEL_TITLE = "SMOKE_MUTED_SENTINEL: Never include"
DIGEST_TITLE = "Selected reading digest smoke"
NO_RESULTS_TEXT = "没有找到文章。可以更新订阅源，或调整搜索词。"
EXPECTED_TITLES = [FIRST_TITLE, SECOND_TITLE, THIRD_TITLE]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def configure_browser_tmpdir() -> None:
    if sys.platform not in {"linux", "darwin"}:
        return
    current_tmpdir = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    if len(os.fsencode(current_tmpdir)) <= 48:
        return
    short_tmpdir = Path("/tmp")
    if not short_tmpdir.is_dir() or not os.access(short_tmpdir, os.W_OK):
        raise RuntimeError(
            f"Chromium needs a shorter temporary path than {current_tmpdir}; set TMPDIR to a writable short path."
        )
    os.environ["TMPDIR"] = str(short_tmpdir)
    tempfile.tempdir = None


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
        for field in ("title", "author", "pubDate", "description"):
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
        article["id"]: {
            "title": article.get("title", ""),
            "read_at": article.get("read_at", ""),
            "is_favorite": bool(article.get("is_favorite", False)),
            "muted": bool(article.get("muted", False)),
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


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包及 Chromium。") from error

    from feedloom.store import Store

    feed_servers = []
    web_process = None
    log_path = artifacts / "web.log"
    log = log_path.open("a", encoding="utf-8")
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    print(f"产物保留在：{artifacts}", flush=True)

    try:
        fixture_sets = (
            (
                "source-a.xml",
                "本地来源 A · Field notes",
                [
                    {
                        "slug": "first-signal",
                        "title": FIRST_TITLE,
                        "author": "Alice Reader",
                        "pubDate": "Sun, 13 Dec 2026 10:00:00 GMT",
                        "description": "DIGEST_SUMMARY_ONE: a saved summary for the first article.",
                    },
                    {
                        "slug": "second-signal",
                        "title": SECOND_TITLE,
                        "author": "Bo Reader",
                        "pubDate": "Sun, 13 Dec 2026 09:00:00 GMT",
                        "description": "DIGEST_SUMMARY_TWO: the second selected article summary.",
                    },
                ],
            ),
            (
                "source-b.xml",
                "本地来源 B · Dispatches",
                [
                    {
                        "slug": "third-signal",
                        "title": THIRD_TITLE,
                        "author": "Chen Reader",
                        "pubDate": "Sun, 13 Dec 2026 08:00:00 GMT",
                        "description": "DIGEST_SUMMARY_THREE: the third selected article summary.",
                    },
                    {
                        "slug": "muted-sentinel",
                        "title": SENTINEL_TITLE,
                        "author": "Not Selected",
                        "pubDate": "Sat, 12 Dec 2026 09:00:00 GMT",
                        "description": "MUTED_SENTINEL_BODY: this must never appear in the digest.",
                    },
                ],
            ),
        )
        feed_request_logs = {}
        for filename, title, entries in fixture_sets:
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
                    "text": f"Local source {index}",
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
            refreshed.get("new_articles") == 4 and not refreshed.get("errors"),
            f"刷新未获取四篇测试样本文章：{refreshed}",
        )
        feed_requests_after_refresh = {
            filename: list(requests) for filename, requests in feed_request_logs.items()
        }

        stop_web(web_process)
        web_process = None
        store = Store(database)
        all_articles = store.articles(limit=None, include_muted=True)
        by_title = {article["title"]: article for article in all_articles}
        require(
            set(by_title) == {*EXPECTED_TITLES, SENTINEL_TITLE},
            f"测试样本文章不符合预期：{list(by_title)}",
        )
        require(store.mark_article_read(by_title[FIRST_TITLE]["id"]), "无法预置已读状态")
        require(store.toggle_article_favorite(by_title[FIRST_TITLE]["id"]), "无法预置收藏状态")
        require(store.mark_article_read(by_title[SECOND_TITLE]["id"]), "无法预置第二篇已读状态")
        mute_rule = store.create_mute_rule({"keyword": "SMOKE_MUTED_SENTINEL"})
        require(mute_rule.get("id"), "无法创建屏蔽哨兵规则")

        before = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
        write_json(artifacts / "states-before.json", before)
        before_by_title = {state["title"]: state for state in before.values()}
        require(bool(before_by_title[FIRST_TITLE]["read_at"]), "预置文章未显示为已读")
        require(before_by_title[FIRST_TITLE]["is_favorite"], "预置文章未显示为收藏")
        require(before_by_title[SENTINEL_TITLE]["muted"], "哨兵文章未被屏蔽")

        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)
        visible_articles = request_json(base_url, "/api/articles").get("articles", [])
        visible_titles = [article.get("title") for article in visible_articles]
        require(visible_titles == EXPECTED_TITLES, f"网页可见文章与预期不符：{visible_titles}")
        selected_ids = [by_title[title]["id"] for title in EXPECTED_TITLES]

        errors = {"pageerror": [], "console.error": [], "http_5xx": []}
        with sync_playwright() as playwright_context:
            executable = Path(
                os.environ.get(
                    "PLAYWRIGHT_CHROMIUM_EXECUTABLE",
                    playwright_context.chromium.executable_path,
                )
            )
            require(executable.is_file(), f"找不到 Chromium 可执行文件：{executable}")
            browser = playwright_context.chromium.launch(headless=True, executable_path=str(executable))
            context = browser.new_context(
                accept_downloads=True,
                viewport={"width": 1365, "height": 1000},
            )
            page = context.new_page()
            capture_browser_errors(page, errors)
            page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
            page.goto(base_url + "/", wait_until="networkidle")
            page.locator("#articlesTab").click()
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles .article').length === expected",
                arg=3,
            )

            for article_id in selected_ids:
                page.locator(f'.newsletter-select input[value="{article_id}"]').check()
            require(
                page.locator("#newsletterSelectionCount").inner_text() == "已选 3 篇文章",
                "界面选中文章数不正确",
            )

            page.locator("#search").fill("NO_MATCH_SELECTED_DIGEST_SMOKE")
            page.locator("#articles .empty").filter(has_text=NO_RESULTS_TEXT).wait_for()
            require(
                page.locator("#newsletterSelectionCount").inner_text() == "已选 3 篇文章",
                "搜索无结果后选中文章数没有保留",
            )
            page.locator("#clearBtn").click()
            page.wait_for_function(
                "expected => document.querySelectorAll('#articles .article').length === expected",
                arg=3,
            )
            require(
                page.locator("#newsletterSelectionCount").inner_text() == "已选 3 篇文章",
                "清除搜索后选中文章数没有保留",
            )
            restored_titles = page.locator("#articles .article h2").all_text_contents()
            require(restored_titles == EXPECTED_TITLES, f"清除搜索后文章列表错误：{restored_titles}")

            page.locator("#selectedReadingDigestTitle").fill(DIGEST_TITLE)
            request_payload = {"title": DIGEST_TITLE, "article_ids": selected_ids}
            with page.expect_response(
                lambda response: response.url == base_url + "/api/selected-reading-digest"
                and response.request.method == "POST"
            ) as response_info:
                page.locator("#previewSelectedReadingDigestBtn").click()
            response = response_info.value
            require(response.status == 200, f"选读摘要预览返回 HTTP {response.status}")
            actual_payload = json.loads(response.request.post_data or "{}")
            require(actual_payload == request_payload, f"选读摘要请求顺序或标题错误：{actual_payload}")
            page.locator("#selectedReadingDigestPreview").wait_for(state="visible")
            markdown_preview = page.locator("#selectedReadingDigestMarkdown").inner_text()
            require(markdown_preview.startswith(f"# {DIGEST_TITLE}"), "Markdown 预览标题不正确")
            for title in EXPECTED_TITLES:
                require(title in markdown_preview, f"Markdown 预览缺少文章：{title}")
            for summary in (
                "DIGEST_SUMMARY_ONE",
                "DIGEST_SUMMARY_TWO",
                "DIGEST_SUMMARY_THREE",
            ):
                escaped_summary = summary.replace("_", r"\_")
                require(
                    escaped_summary in markdown_preview,
                    f"Markdown 预览缺少摘要：{summary}",
                )
            require(SENTINEL_TITLE not in markdown_preview, "Markdown 预览包含屏蔽哨兵文章")

            with page.expect_download() as download_info:
                page.locator("#downloadSelectedReadingDigestBtn").click()
            download = download_info.value
            require(
                download.suggested_filename == "feedloom-selected-reading-digest.md",
                f"Markdown 下载文件名错误：{download.suggested_filename}",
            )
            markdown_path = artifacts / "selected-reading-digest.md"
            download.save_as(markdown_path)
            require(download.failure() is None, "Markdown 下载失败")
            downloaded_markdown = markdown_path.read_text(encoding="utf-8")
            require(downloaded_markdown == markdown_preview, "下载 Markdown 与界面预览不一致")
            require(SENTINEL_TITLE not in downloaded_markdown, "下载 Markdown 包含屏蔽哨兵文章")
            page.screenshot(path=str(artifacts / "selected-reading-digest.png"), full_page=True)

            after = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
            write_json(artifacts / "states-after.json", after)
            require(after == before, "预览或下载改变了文章已读、收藏或屏蔽状态")
            require_browser_clean(errors)
            require(
                feed_request_logs == feed_requests_after_refresh,
                f"导出阶段不应再次请求本地订阅源：刷新后={feed_requests_after_refresh}，当前={feed_request_logs}",
            )
            context.close()

        print("通过：本地 OPML/RSS 样本完成导入与刷新。", flush=True)
        print("通过：无结果搜索与清除筛选后，选读选择保持不变。", flush=True)
        print("通过：真实浏览器预览并下载 Markdown，顺序、摘要与屏蔽内容正确。", flush=True)
        print("通过：已读、收藏、屏蔽状态均未改变。", flush=True)
        print(f"Markdown：{artifacts / 'selected-reading-digest.md'}")
        print(f"截图：{artifacts / 'selected-reading-digest.png'}")
        print(f"状态快照：{artifacts / 'states-before.json'}，{artifacts / 'states-after.json'}")
        print(f"应用日志：{log_path}")
    finally:
        stop_web(web_process)
        stop_feed_servers(feed_servers)
        log.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a real-browser smoke test for the selected-reading Markdown digest."
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="Directory for the temporary database, logs, screenshots, and Markdown output.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_browser_tmpdir()
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-selected-reading-digest-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
