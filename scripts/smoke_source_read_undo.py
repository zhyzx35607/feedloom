from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FEED_A_TITLE = "Source read undo smoke · Source A"
FEED_B_TITLE = "Source read undo smoke · Source B"
A_UNREAD_ONE = "Source read undo smoke: source A unread one"
A_UNREAD_TWO = "Source read undo smoke: source A unread two"
A_ALREADY_READ = "Source read undo smoke: source A already read"
B_UNREAD = "Source read undo smoke: source B unread sentinel"
B_ALREADY_READ = "Source read undo smoke: source B already read sentinel"
ALL_TITLES = {A_UNREAD_ONE, A_UNREAD_TWO, A_ALREADY_READ, B_UNREAD, B_ALREADY_READ}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return int(connection.getsockname()[1])


def request_json(base_url: str, path: str) -> dict:
    try:
        with urlopen(base_url + path, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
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


def article_state_snapshot(articles: list[dict]) -> dict:
    return {
        article["title"]: {
            "feed_id": article.get("feed_id", ""),
            "read_at": article.get("read_at") or "",
        }
        for article in articles
        if article.get("title") in ALL_TITLES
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


def record_api_traffic(page, records: list[dict], base_url: str) -> None:
    in_flight: dict[int, dict] = {}

    def record_request(request) -> None:
        if not request.url.startswith(base_url + "/api/"):
            return
        record = {
            "method": request.method,
            "url": request.url,
            "request_body": request.post_data,
            "status": None,
            "response_body": None,
            "failure": None,
        }
        records.append(record)
        in_flight[id(request)] = record

    def record_response(response) -> None:
        record = in_flight.pop(id(response.request), None)
        if record is None:
            return
        record["status"] = response.status
        try:
            record["response_body"] = response.json()
        except Exception:
            try:
                record["response_body"] = response.text()
            except Exception:
                record["response_body"] = "<response body unavailable>"

    def record_failed_request(request) -> None:
        record = in_flight.pop(id(request), None)
        if record is not None:
            record["failure"] = request.failure

    page.on("request", record_request)
    page.on("response", record_response)
    page.on("requestfailed", record_failed_request)


def click_source_action(page, source_card, action: str) -> None:
    selectors = {
        "batch": (
            'button[data-action="mark-feed-read"]',
            'button[data-action="mark-source-read"]',
            'button[data-feed-action="mark-read"]',
        ),
        "undo": (
            'button[data-action="undo-feed-read"]',
            'button[data-action="undo-source-read"]',
            'button[data-feed-action="undo-read"]',
        ),
    }
    for selector in selectors[action]:
        candidate = source_card.locator(selector)
        if candidate.count() and candidate.first.is_visible():
            candidate.first.click()
            return

    patterns = {
        "batch": re.compile(r"(?:全部|所有|来源).*(?:未读|文章).*(?:标记|设为).*(?:已读)|(?:标记|设为).*(?:本来源|此来源|来源全部).*(?:已读)"),
        "undo": re.compile(r"撤销|恢复.*未读"),
    }
    candidates = source_card.locator("button") if action == "batch" else page.locator("button")
    for index in range(candidates.count()):
        button = candidates.nth(index)
        if button.is_visible() and patterns[action].search(button.inner_text().strip()):
            button.click()
            return
    raise RuntimeError(
        f"找不到来源 {action} 按钮；建议使用 data-action='{'mark-feed-read' if action == 'batch' else 'undo-feed-read'}'。"
    )


def wait_for_article_count(page, expected: int) -> None:
    page.wait_for_function(
        "expected => document.querySelectorAll('#articles .article').length === expected",
        arg=expected,
    )


def select_feed(page, title: str, article_count: int) -> object:
    feed = page.locator("#feeds .feed").filter(has_text=title)
    require(feed.count() == 1, f"来源列表中未找到唯一来源：{title}")
    feed.first.click()
    wait_for_article_count(page, article_count)
    return feed.first


def require_statuses(page, expected: dict[str, str]) -> None:
    for title, status in expected.items():
        card = page.locator("#articles .article").filter(
            has=page.locator("h2", has_text=title)
        )
        require(card.count() == 1, f"列表中未找到唯一文章：{title}")
        actual = card.locator(".article-read-status").inner_text().strip()
        require(actual == status, f"文章 {title} 状态应为 {status}，实际为 {actual}")


def require_feed_states(page, title: str, article_count: int, expected: dict[str, str]) -> None:
    select_feed(page, title, article_count)
    require_statuses(page, expected)


def require_action_response(response, action: str, feed_id: str, expected_ids: set[str]) -> None:
    try:
        payload = response.json()
    except Exception as error:
        raise RuntimeError(f"来源 {action} API 未返回有效 JSON：{error}") from error
    require(isinstance(payload, dict), f"来源 {action} API 响应应为 JSON 对象：{payload}")

    objects = [payload]
    for key in ("batch", "undo", "snapshot", "result", "data"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            objects.append(nested)

    returned_ids = None
    for item in objects:
        for key in ("article_ids", "updated_article_ids", "reverted_article_ids", "updated_ids"):
            if isinstance(item.get(key), list):
                returned_ids = item[key]
                break
        if returned_ids is not None:
            break

    if returned_ids is not None:
        require(
            set(returned_ids) == expected_ids and len(returned_ids) == len(expected_ids),
            f"来源 {action} API 返回的文章 ID 不符：{returned_ids}",
        )

    count = None
    for item in objects:
        for key in ("updated_count", "marked_count", "reverted_count", "count"):
            if isinstance(item.get(key), int) and not isinstance(item[key], bool):
                count = item[key]
                break
        if count is not None:
            break
    if count is None and returned_ids is not None:
        count = len(returned_ids)
    require(count == len(expected_ids), f"来源 {action} API 更新数量应为 {len(expected_ids)}，实际为 {count}：{payload}")

    if action == "batch":
        require(returned_ids is not None, f"批量标记 API 响应缺少文章 ID：{payload}")
        batch = next((item for item in objects if item.get("article_ids") == returned_ids), payload)
        require(batch.get("feed_id", payload.get("feed_id")) == feed_id,
                f"批量标记 API 返回了错误的来源 ID：{payload}")
        require(bool(batch.get("read_at", payload.get("read_at"))),
                f"批量标记 API 响应缺少撤销所需的已读时间：{payload}")


def run_smoke(artifacts: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("运行此烟测需要安装 Playwright Python 包并配置已有 Chromium。") from error

    from feedloom.store import Store

    print(f"产物保留在：{artifacts}", flush=True)
    database = artifacts / "feedloom.json"
    store = Store(database)
    feed_a = store.add_feed("https://source-read-undo.invalid/a.xml", FEED_A_TITLE)
    feed_b = store.add_feed("https://source-read-undo.invalid/b.xml", FEED_B_TITLE)
    base_date = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    entries_a = [
        {"title": A_UNREAD_ONE, "link": "https://source-read-undo.invalid/a/one", "published": base_date.isoformat(), "summary": "Unread article one."},
        {"title": A_UNREAD_TWO, "link": "https://source-read-undo.invalid/a/two", "published": base_date.isoformat(), "summary": "Unread article two."},
        {"title": A_ALREADY_READ, "link": "https://source-read-undo.invalid/a/read", "published": base_date.isoformat(), "summary": "Starts read and must remain read."},
    ]
    entries_b = [
        {"title": B_UNREAD, "link": "https://source-read-undo.invalid/b/unread", "published": base_date.isoformat(), "summary": "Another source unread sentinel."},
        {"title": B_ALREADY_READ, "link": "https://source-read-undo.invalid/b/read", "published": base_date.isoformat(), "summary": "Another source read sentinel."},
    ]
    store.save_feed(feed_a["id"], FEED_A_TITLE, "https://source-read-undo.invalid/", entries_a)
    store.save_feed(feed_b["id"], FEED_B_TITLE, "https://source-read-undo.invalid/", entries_b)
    by_title = {article["title"]: article for article in store.articles(limit=None)}
    require(set(by_title) == ALL_TITLES, f"测试样本文章不符合预期：{list(by_title)}")
    expected_batch_ids = {by_title[A_UNREAD_ONE]["id"], by_title[A_UNREAD_TWO]["id"]}
    require(store.mark_article_read(by_title[A_ALREADY_READ]["id"]), "无法预置来源 A 已读文章")
    require(store.mark_article_read(by_title[B_ALREADY_READ]["id"]), "无法预置来源 B 已读文章")

    before = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
    require(set(before) == ALL_TITLES, f"初始状态快照不完整：{list(before)}")
    write_json(artifacts / "states-before.json", before)
    for title in (A_UNREAD_ONE, A_UNREAD_TWO, B_UNREAD):
        require(not before[title]["read_at"], f"文章应从未读状态开始：{title}")
    for title in (A_ALREADY_READ, B_ALREADY_READ):
        require(bool(before[title]["read_at"]), f"文章应预置为已读：{title}")

    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = artifacts / "web.log"
    browser_errors = {"pageerror": [], "console.error": [], "http_5xx": []}
    api_records: list[dict] = []
    before_action_records = 0
    log = log_path.open("w", encoding="utf-8")
    web_process = None
    try:
        web_process = start_web(database, port, log)
        wait_for_web(web_process, base_url, log_path)
        with sync_playwright() as playwright_context:
            executable = Path(
                os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", playwright_context.chromium.executable_path)
            )
            try:
                browser = playwright_context.chromium.launch(headless=True, executable_path=str(executable))
            except Exception as error:
                raise RuntimeError(
                    "无法启动已有 Chromium；请确认可执行文件可用或设置 PLAYWRIGHT_CHROMIUM_EXECUTABLE。"
                ) from error
            try:
                context = browser.new_context(viewport={"width": 1365, "height": 1000})
                page = context.new_page()
                capture_browser_errors(page, browser_errors)
                record_api_traffic(page, api_records, base_url)
                page.route(base_url + "/favicon.ico", lambda route: route.fulfill(status=204, body=""))
                page.goto(base_url + "/", wait_until="networkidle")
                page.locator("#articlesTab").click()
                wait_for_article_count(page, 5)
                source_a = select_feed(page, FEED_A_TITLE, 3)
                require_statuses(page, {A_UNREAD_ONE: "未读", A_UNREAD_TWO: "未读", A_ALREADY_READ: "已读"})
                page.screenshot(path=str(artifacts / "before-batch.png"), full_page=True)

                before_action_records = len(api_records)
                with page.expect_response(
                    lambda response: response.url.startswith(base_url + "/api/")
                    and response.request.method == "POST"
                ) as batch_response:
                    click_source_action(page, source_a, "batch")
                require(200 <= batch_response.value.status < 300,
                        f"来源批量标记请求失败：HTTP {batch_response.value.status}")
                require_action_response(batch_response.value, "batch", feed_a["id"], expected_batch_ids)
                wait_for_article_count(page, 3)
                require_statuses(page, {A_UNREAD_ONE: "已读", A_UNREAD_TWO: "已读", A_ALREADY_READ: "已读"})
                after_batch = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
                write_json(artifacts / "states-after-batch.json", after_batch)
                require(bool(after_batch[A_UNREAD_ONE]["read_at"]), "来源 A 第一篇未读文章未持久化为已读")
                require(bool(after_batch[A_UNREAD_TWO]["read_at"]), "来源 A 第二篇未读文章未持久化为已读")
                for title in (A_ALREADY_READ, B_UNREAD, B_ALREADY_READ):
                    require(after_batch[title] == before[title], f"批量标记意外改变了文章：{title}")
                page.screenshot(path=str(artifacts / "after-batch.png"), full_page=True)

                page.reload(wait_until="networkidle")
                page.locator("#articlesTab").click()
                wait_for_article_count(page, 5)
                require_feed_states(
                    page,
                    FEED_A_TITLE,
                    3,
                    {A_UNREAD_ONE: "已读", A_UNREAD_TWO: "已读", A_ALREADY_READ: "已读"},
                )
                require_feed_states(page, FEED_B_TITLE, 2, {B_UNREAD: "未读", B_ALREADY_READ: "已读"})
                source_a = select_feed(page, FEED_A_TITLE, 3)
                after_refresh = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
                write_json(artifacts / "states-after-refresh.json", after_refresh)
                require(after_refresh == after_batch,
                        f"批量标记后的状态未在刷新后保持，或其他来源状态变化：{after_refresh}")
                for title in (A_ALREADY_READ, B_UNREAD, B_ALREADY_READ):
                    require(after_refresh[title] == before[title], f"刷新后意外改变了文章：{title}")
                page.screenshot(path=str(artifacts / "after-refresh.png"), full_page=True)

                with page.expect_response(
                    lambda response: response.url.startswith(base_url + "/api/")
                    and response.request.method == "POST"
                ) as undo_response:
                    click_source_action(page, source_a, "undo")
                require(200 <= undo_response.value.status < 300,
                        f"撤销来源批量标记请求失败：HTTP {undo_response.value.status}")
                require_action_response(undo_response.value, "undo", feed_a["id"], expected_batch_ids)
                wait_for_article_count(page, 3)
                require_statuses(page, {A_UNREAD_ONE: "未读", A_UNREAD_TWO: "未读", A_ALREADY_READ: "已读"})
                after_undo = article_state_snapshot(Store(database).articles(limit=None, include_muted=True))
                write_json(artifacts / "states-after-undo.json", after_undo)
                require(after_undo == before, f"撤销后未恢复原始状态，或其他来源状态变化：{after_undo}")
                require_feed_states(page, FEED_B_TITLE, 2, {B_UNREAD: "未读", B_ALREADY_READ: "已读"})
                source_a = select_feed(page, FEED_A_TITLE, 3)
                require_statuses(page, {A_UNREAD_ONE: "未读", A_UNREAD_TWO: "未读", A_ALREADY_READ: "已读"})
                page.screenshot(path=str(artifacts / "after-undo.png"), full_page=True)

                require(len(api_records) > before_action_records, "未捕获到来源批量操作 API 记录")
                captured_errors = {name: values for name, values in browser_errors.items() if values}
                require(not captured_errors, f"浏览器报告错误：{captured_errors}")
                context.close()
            finally:
                browser.close()
    finally:
        stop_web(web_process)
        log.close()
        write_json(artifacts / "api-requests-responses.json", api_records)
        write_json(artifacts / "browser-errors.json", browser_errors)

    action_posts = [
        record
        for record in api_records[before_action_records:]
        if record["method"] == "POST"
    ]
    require(len(action_posts) >= 2, f"没有同时记录到批量操作和撤销 API：{action_posts}")
    require(
        len(action_posts) == 2
        and all(record["status"] is not None and 200 <= record["status"] < 300 for record in action_posts)
        and all(isinstance(record["response_body"], dict) for record in action_posts),
        f"来源读状态操作存在失败的 API 请求：{action_posts}",
    )
    print("通过：来源 A 的未读文章批量标记后，刷新仍保持已读并可撤销。", flush=True)
    print("通过：来源 A 原已读文章及来源 B 在批量、刷新、撤销阶段均未被误改。", flush=True)
    print(f"截图：{artifacts / 'before-batch.png'}、{artifacts / 'after-batch.png'}、{artifacts / 'after-refresh.png'}、{artifacts / 'after-undo.png'}")
    print(f"请求/响应：{artifacts / 'api-requests-responses.json'}")
    print(f"状态快照：{artifacts / 'states-before.json'}、{artifacts / 'states-after-batch.json'}、{artifacts / 'states-after-undo.json'}、{artifacts / 'states-after-refresh.json'}")
    print(f"应用日志：{log_path}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="使用真实浏览器烟测验证订阅源批量标记已读及撤销。"
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保存临时数据库、应用日志、截图、API 记录及状态快照的目录。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.artifacts_dir:
        artifacts = args.artifacts_dir.expanduser().resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="feedloom-source-read-undo-"))
    run_smoke(artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
