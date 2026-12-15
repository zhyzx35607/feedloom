#!/usr/bin/env python3
"""用本地 RSS 服务、真实 CLI 和 Chromium 验证逐源状态及单源重试。"""

from __future__ import annotations

from collections import Counter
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
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def read_json(base_url: str, path: str) -> dict:
    request = Request(base_url + path, method="GET")
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} 返回 HTTP {error.code}：{body}") from error


def run_cli(
    database: Path, *arguments: str, expected_returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == expected_returncode,
        f"CLI {' '.join(arguments)} 退出码应为 {expected_returncode}，"
        f"实际为 {result.returncode}\n{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result


def free_port() -> int:
    import socket

    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def start_web(database: Path) -> tuple[subprocess.Popen[bytes], str]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            sys.executable,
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页应用提前退出，状态码：{process.returncode}")
        try:
            with urlopen(base_url, timeout=2) as response:
                response.read(1)
            return process, base_url
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    stop_web(process)
    raise RuntimeError(f"网页应用未能启动：{last_error}")


def stop_web(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def rss_document(origin: str, path: str) -> bytes:
    name = path.removeprefix("/").removesuffix(".xml")
    document = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        f"<rss version='2.0'><channel><title>{name} 本地验证源</title>"
        f"<link>{origin}/</link><item><title>{name} 验证文章</title>"
        f"<link>{origin}/article/{name}</link>"
        f"<description>{name} 的本地 RSS 冒烟文章。</description>"
        f"<guid>{origin}/article/{name}</guid>"
        "</item></channel></rss>"
    )
    return document.encode("utf-8")


def article_for_feed(articles: list[dict], feed_id: str) -> dict:
    matches = [article for article in articles if article.get("feed_id") == feed_id]
    require(len(matches) == 1, f"订阅源 {feed_id} 应恰好有一篇文章，实际为 {len(matches)} 篇")
    return matches[0]


def run() -> None:
    state = {"target_available": True}
    request_counts: Counter[str] = Counter()
    source_responses: list[tuple[str, int]] = []
    counter_lock = threading.Lock()
    source_server: ThreadingHTTPServer | None = None
    source_thread: threading.Thread | None = None
    web_process: subprocess.Popen[bytes] | None = None
    original_tmpdir = os.environ.get("TMPDIR")
    original_tempfile_dir = tempfile.tempdir

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            status = 200 if self.path in {"/normal.xml", "/target.xml"} else 404
            if self.path == "/target.xml" and not state["target_available"]:
                status = 503
            with counter_lock:
                request_counts[self.path] += 1
                source_responses.append((self.path, status))

            if status == 503:
                body = "本地目标源暂不可用".encode("utf-8")
                self.send_response(503, "Service Unavailable")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path not in {"/normal.xml", "/target.xml"}:
                self.send_error(404)
                return

            body = rss_document(source_base, self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    def request_snapshot() -> dict[str, int]:
        with counter_lock:
            return dict(request_counts)

    def health_by_url(base_url: str) -> dict[str, dict]:
        return {
            feed["url"]: feed
            for feed in read_json(base_url, "/api/feed-health")["feeds"]
        }

    with tempfile.TemporaryDirectory(prefix="feedloom-source-retry-smoke-") as directory:
        os.environ["TMPDIR"] = directory
        tempfile.tempdir = directory
        try:
            source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
            source_server.daemon_threads = True
            source_base = f"http://127.0.0.1:{source_server.server_port}"
            source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
            source_thread.start()

            database = Path(directory) / "feedloom.json"
            normal_url = f"{source_base}/normal.xml"
            target_url = f"{source_base}/target.xml"
            run_cli(database, "add", normal_url)
            run_cli(database, "add", target_url)
            updated = run_cli(database, "update")
            require(updated.stdout.count("更新成功：") == 2, "CLI 未逐源报告两次成功")

            web_process, base_url = start_web(database)
            initial_health = health_by_url(base_url)
            normal_feed = initial_health[normal_url]
            target_feed = initial_health[target_url]
            require(normal_feed["status"] == "success", "正常源初次抓取后未标记成功")
            require(target_feed["status"] == "success", "目标源初次抓取后未标记成功")
            require(normal_feed["article_count"] == 1, "正常源初次抓取后文章数不为一")
            require(target_feed["article_count"] == 1, "目标源初次抓取后文章数不为一")
            initial_counts = request_snapshot()
            require(initial_counts.get("/normal.xml") == 1, "正常源初次抓取请求次数不为一")
            require(initial_counts.get("/target.xml") == 1, "目标源初次抓取请求次数不为一")
            require(
                sorted(source_responses) == [("/normal.xml", 200), ("/target.xml", 200)],
                "初次抓取没有收到两个真实 HTTP 200 响应",
            )

            def check_cli_health(failed: bool) -> None:
                listed = run_cli(database, "health", "list").stdout
                for feed in (normal_feed, target_feed):
                    require(feed["id"] in listed, "CLI 状态列表缺少订阅源 ID")
                    require(feed["title"] in listed, "CLI 状态列表缺少订阅源名称")
                for label in ("最近成功：", "最近尝试：", "连续失败：", "文章数：1"):
                    require(listed.count(label) == 2, f"CLI 未逐源展示{label}")
                require(
                    listed.count("状态：成功") == (1 if failed else 2),
                    "CLI 未正确展示逐源成功状态",
                )
                abnormal = run_cli(database, "health", "list", "--abnormal").stdout
                if failed:
                    require("失败（待重试）" in listed, "CLI 未展示失败和待重试状态")
                    require("最近错误：HTTP Error 503" in listed, "CLI 未展示 503 失败原因")
                    require(target_feed["id"] in abnormal, "CLI 异常筛选漏掉失败源")
                    require(normal_feed["id"] not in abnormal, "CLI 异常筛选包含正常源")
                    require("503" in abnormal, "CLI 异常筛选缺少失败原因")
                else:
                    require("最近错误：" not in listed, "CLI 恢复后仍展示旧错误")
                    require("没有待处理的异常订阅源。" in abnormal, "CLI 恢复后仍有异常源")

            check_cli_health(failed=False)
            print(json.dumps({
                "阶段": "CLI 初次成功",
                "RSS响应": dict(source_responses),
                "CLI退出码": updated.returncode,
                "逐源状态": [normal_feed["status"], target_feed["status"]],
                "逐源文章数": [normal_feed["article_count"], target_feed["article_count"]],
                "CLI状态与异常筛选": "通过",
            }, ensure_ascii=False), flush=True)

            initial_articles = read_json(base_url, "/api/articles")["articles"]
            target_article = article_for_feed(initial_articles, target_feed["id"])
            article_id = target_article["id"]
            require(len(initial_articles) == 2, "初次抓取后应保存两篇文章")

            def check_retry(
                stage: str, before: dict[str, int], failed: bool,
                cli_result: subprocess.CompletedProcess[str] | None = None,
            ) -> None:
                health = health_by_url(base_url)
                target = health[target_url]
                require(health[normal_url] == normal_feed, f"{stage}改变了正常源的状态")
                require(target["status"] == ("failure" if failed else "success"),
                        f"{stage}的目标源状态不正确")
                require(target["consecutive_failures"] == (1 if failed else 0),
                        f"{stage}的连续失败次数不正确")
                require(bool(target["retry_pending"]) == failed, f"{stage}的待重试状态不正确")
                require(target["last_fetched_at"], f"{stage}缺少最近尝试时间")
                require(target["last_success_article_count"] == 1,
                        f"{stage}改变了最近成功获取篇数")
                if failed:
                    require("503" in target["error_summary"], f"{stage}缺少 503 错误原因")
                    require(target["last_success_at"] == previous_success_at,
                            f"{stage}覆盖了最近成功时间")
                else:
                    require(target["last_success_at"] == target["last_fetched_at"],
                            f"{stage}未更新最近成功时间")
                    require(not target["last_error"] and not target["error_summary"],
                            f"{stage}未清除旧错误")
                after = request_snapshot()
                delta = {path: after.get(path, 0) - before.get(path, 0)
                         for path in ("/normal.xml", "/target.xml")}
                require(delta == {"/normal.xml": 0, "/target.xml": 1},
                        f"{stage}没有且仅有一次请求目标源：{delta}")
                with counter_lock:
                    response = source_responses[-1]
                require(response == ("/target.xml", 503 if failed else 200),
                        f"{stage}的本地 RSS 响应不正确：{response}")
                articles = read_json(base_url, "/api/articles")["articles"]
                article = article_for_feed(articles, target_feed["id"])
                require(len(articles) == 2 and target["article_count"] == 1,
                        f"{stage}丢失或重复保存文章")
                require(article["id"] == article_id and article["read_at"] == read_at,
                        f"{stage}未保留原文章及已读时间")
                queued = read_json(base_url, "/api/queue")["articles"]
                require([item["id"] for item in queued] == [article_id],
                        f"{stage}未保留稍后阅读队列")
                check_cli_health(failed=failed)
                report = {
                    "阶段": stage, "RSS响应": response[1], "状态": target["status"],
                    "连续失败": target["consecutive_failures"], "错误": target["error_summary"],
                    "RSS请求增量": delta, "文章/已读/队列保留": True,
                    "CLI状态与异常筛选": "通过",
                }
                if cli_result is not None:
                    report["CLI退出码"] = cli_result.returncode
                print(json.dumps(report, ensure_ascii=False), flush=True)

            from playwright.sync_api import expect, sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(base_url, wait_until="domcontentloaded")
                    page.locator("#healthTab").click()
                    normal_row = page.locator("#healthFeeds .health-row").filter(has_text=normal_url)
                    target_row = page.locator("#healthFeeds .health-row").filter(has_text=target_url)
                    for row in (normal_row, target_row):
                        expect(row.locator(".health-badge.success")).to_have_text("成功")
                        for text in ("最近成功：", "最近尝试：", "连续失败：0 次", "已收录 1 篇文章"):
                            expect(row).to_contain_text(text)
                        expect(row.locator(".health-error")).to_have_count(0)
                    page.locator("#articlesTab").click()

                    article_card = page.locator(
                        f'#articles .article[data-article-id="{article_id}"]'
                    )
                    expect(article_card).to_be_visible()
                    read_button = article_card.locator('button[data-action="read-status"]')
                    expect(read_button).to_have_attribute("data-read-action", "read")
                    read_button.click()
                    expect(read_button).to_have_attribute("data-read-action", "unread")

                    queue_form = article_card.locator("form.queue-action").first
                    queue_form.locator('button[type="submit"]').click()
                    expect(queue_form).to_have_attribute("data-in-queue", "true")

                    read_articles = read_json(base_url, "/api/articles")["articles"]
                    read_target = article_for_feed(read_articles, target_feed["id"])
                    require(bool(read_target.get("read_at")), "网页标记已读后文章状态未保存")
                    read_at = read_target["read_at"]
                    queued_articles = read_json(base_url, "/api/queue")["articles"]
                    require(
                        any(article.get("id") == article_id for article in queued_articles),
                        "网页加入稍后阅读后队列中找不到目标文章",
                    )

                    state["target_available"] = False
                    page.locator("#healthTab").click()
                    retry_button = page.locator(
                        f'#healthFeeds [data-retry-feed-id="{target_feed["id"]}"]'
                    )
                    expect(retry_button).to_be_visible()
                    previous_success_at = health_by_url(base_url)[target_url]["last_success_at"]
                    counts_before_failure = request_snapshot()
                    retry_button.click()
                    expect(page.locator("#healthResult")).to_be_visible()
                    expect(page.locator("#healthResultSummary")).to_contain_text("抓取失败")
                    expect(page.locator("#healthResultError")).to_contain_text("503")
                    expect(target_row.locator(".health-badge.failure")).to_have_text("抓取失败")
                    expect(target_row.locator(".health-badge.pending")).to_have_text("待重试")
                    expect(target_row).to_contain_text("连续失败：1 次")
                    expect(target_row.locator(".health-error")).to_contain_text("503")
                    expect(normal_row.locator(".health-badge.success")).to_have_text("成功")
                    page.reload(wait_until="domcontentloaded")
                    page.locator("#healthTab").click()
                    expect(target_row.locator(".health-error")).to_contain_text("503")
                    page.locator("#healthFilter").select_option("anomalies")
                    expect(normal_row).to_have_count(0)
                    expect(target_row).to_be_visible()
                    check_retry("网页 503", counts_before_failure, failed=True)

                    state["target_available"] = True
                    counts_before_recovery = request_snapshot()
                    retry_button = page.locator(
                        f'#healthFeeds [data-retry-feed-id="{target_feed["id"]}"]'
                    )
                    expect(retry_button).to_be_visible()
                    retry_button.click()
                    expect(page.locator("#healthResultSummary")).to_contain_text("抓取成功")
                    expect(page.locator("#healthResultError")).to_be_empty()
                    expect(page.locator("#healthFeeds")).to_contain_text("没有异常订阅源。")
                    page.locator("#healthFilter").select_option("all")
                    expect(target_row.locator(".health-badge.success")).to_have_text("成功")
                    expect(target_row).to_contain_text("连续失败：0 次")
                    expect(target_row.locator(".health-error")).to_have_count(0)
                    check_retry("网页恢复", counts_before_recovery, failed=False)

                    state["target_available"] = False
                    previous_success_at = health_by_url(base_url)[target_url]["last_success_at"]
                    before_cli_failure = request_snapshot()
                    failed = run_cli(
                        database, "health", "retry", target_feed["id"], expected_returncode=1
                    )
                    require("抓取失败：" in failed.stdout and "503" in failed.stdout,
                            "CLI 单源重试未报告真实 503 错误")
                    check_retry("CLI 按 ID 重试 503", before_cli_failure, failed=True, cli_result=failed)

                    state["target_available"] = True
                    before_cli_recovery = request_snapshot()
                    recovered = run_cli(database, "source-health", "retry", target_url)
                    require("抓取成功：" in recovered.stdout and "新增：0 篇" in recovered.stdout,
                            "CLI 单源恢复未报告成功或产生重复文章")
                    check_retry("CLI 按 URL 恢复", before_cli_recovery, failed=False, cli_result=recovered)
                    page.locator("#healthReload").click()
                    expect(target_row.locator(".health-badge.success")).to_have_text("成功")
                    expect(target_row.locator(".health-error")).to_have_count(0)
                    require(request_snapshot() == {"/normal.xml": 1, "/target.xml": 5},
                            "最终 RSS 请求次数不符合单源重试范围")
                finally:
                    browser.close()
        finally:
            if web_process is not None:
                stop_web(web_process)
            if source_server is not None:
                source_server.shutdown()
                source_server.server_close()
            if source_thread is not None:
                source_thread.join(timeout=5)
            if original_tmpdir is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = original_tmpdir
            tempfile.tempdir = original_tempfile_dir


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print(f"订阅源状态与单源重试冒烟验证失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    print("订阅源状态与单源重试冒烟验证通过：网页与 CLI 的成功、503、恢复、错误展示、异常筛选及阅读状态均通过；RSS 请求次数：正常源=1，目标源=5。")
