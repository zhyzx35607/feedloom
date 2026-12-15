#!/usr/bin/env python3
"""用本地 RSS 服务和 Chromium 验证网页单源重试。"""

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


def run_cli(database: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"CLI 命令失败：{' '.join(arguments)}\n{result.stderr.strip()}")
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
    counter_lock = threading.Lock()
    source_server: ThreadingHTTPServer | None = None
    source_thread: threading.Thread | None = None
    web_process: subprocess.Popen[bytes] | None = None
    original_tmpdir = os.environ.get("TMPDIR")
    original_tempfile_dir = tempfile.tempdir

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            with counter_lock:
                request_counts[self.path] += 1

            if self.path == "/target.xml" and not state["target_available"]:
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
            run_cli(database, "update")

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

            initial_articles = read_json(base_url, "/api/articles")["articles"]
            target_article = article_for_feed(initial_articles, target_feed["id"])
            article_id = target_article["id"]
            require(len(initial_articles) == 2, "初次抓取后应保存两篇文章")

            from playwright.sync_api import expect, sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(base_url, wait_until="domcontentloaded")
                    page.locator("#articlesTab").click()

                    article_card = page.locator(
                        f'#articles .article[data-article-id="{article_id}"]'
                    )
                    expect(article_card).to_be_visible()
                    read_button = article_card.locator('button[data-action="read-status"]')
                    expect(read_button).to_have_attribute("data-read-action", "read")
                    read_button.click()
                    expect(read_button).to_have_attribute("data-read-action", "unread")

                    # The article view renders the queue action in both its
                    # compact summary and the expandable detail panel. The
                    # compact form is visible without opening the detail.
                    queue_form = article_card.locator("form.queue-action").first
                    queue_form.locator('button[type="submit"]').click()
                    expect(queue_form).to_have_attribute("data-in-queue", "true")

                    read_articles = read_json(base_url, "/api/articles")["articles"]
                    read_target = article_for_feed(read_articles, target_feed["id"])
                    require(bool(read_target.get("read_at")), "网页标记已读后文章状态未保存")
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
                    counts_before_failure = request_snapshot()
                    retry_button.click()
                    expect(page.locator("#healthResult")).to_be_visible()
                    expect(page.locator("#healthResultSummary")).to_contain_text("抓取失败")

                    failed_health = health_by_url(base_url)
                    failed_target_feed = failed_health[target_url]
                    require(failed_target_feed["status"] == "failure", "503 后目标源未标记失败")
                    require(
                        failed_target_feed["consecutive_failures"] == 1,
                        "503 后目标源连续失败次数不为一",
                    )
                    failed_counts = request_snapshot()
                    require(
                        failed_counts.get("/target.xml", 0)
                        == counts_before_failure.get("/target.xml", 0) + 1,
                        "失败重试没有且仅有一次请求目标源",
                    )
                    require(
                        failed_counts.get("/normal.xml", 0)
                        == counts_before_failure.get("/normal.xml", 0),
                        "失败的单源重试额外请求了正常源",
                    )
                    failed_articles = read_json(base_url, "/api/articles")["articles"]
                    failed_target = article_for_feed(failed_articles, target_feed["id"])
                    require(len(failed_articles) == 2, "503 后已保存文章数发生变化")
                    require(failed_target["id"] == article_id, "503 后目标文章没有保留")
                    require(bool(failed_target.get("read_at")), "503 后目标文章已读状态没有保留")
                    failed_queue = read_json(base_url, "/api/queue")["articles"]
                    require(
                        any(article.get("id") == article_id for article in failed_queue),
                        "503 后目标文章的稍后阅读状态没有保留",
                    )

                    state["target_available"] = True
                    counts_before_recovery = request_snapshot()
                    retry_button = page.locator(
                        f'#healthFeeds [data-retry-feed-id="{target_feed["id"]}"]'
                    )
                    expect(retry_button).to_be_visible()
                    retry_button.click()
                    expect(page.locator("#healthResultSummary")).to_contain_text("抓取成功")

                    recovered_health = health_by_url(base_url)
                    recovered_target_feed = recovered_health[target_url]
                    require(recovered_target_feed["status"] == "success", "恢复后目标源未标记成功")
                    require(
                        recovered_target_feed["consecutive_failures"] == 0,
                        "恢复后目标源连续失败次数没有清零",
                    )
                    recovered_counts = request_snapshot()
                    require(
                        recovered_counts.get("/target.xml", 0)
                        == counts_before_recovery.get("/target.xml", 0) + 1,
                        "恢复重试没有且仅有一次请求目标源",
                    )
                    require(
                        recovered_counts.get("/normal.xml", 0)
                        == counts_before_recovery.get("/normal.xml", 0),
                        "恢复的单源重试额外请求了正常源",
                    )
                    require(
                        recovered_counts.get("/normal.xml", 0) == initial_counts["/normal.xml"],
                        "两次单源重试期间正常源请求计数发生变化",
                    )
                    final_articles = read_json(base_url, "/api/articles")["articles"]
                    final_target = article_for_feed(final_articles, target_feed["id"])
                    require(len(final_articles) == 2, "恢复后文章总数发生变化")
                    require(recovered_target_feed["article_count"] == 1, "恢复后目标源文章数不为一")
                    require(final_target["id"] == article_id, "恢复后产生重复文章或原文章丢失")
                    require(bool(final_target.get("read_at")), "恢复后目标文章已读状态没有保留")
                    final_queue = read_json(base_url, "/api/queue")["articles"]
                    require(
                        any(article.get("id") == article_id for article in final_queue),
                        "恢复后目标文章的稍后阅读状态没有保留",
                    )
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
        print(f"网页单源重试冒烟验证失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    print("网页单源重试冒烟验证通过：已检查 503、恢复、阅读状态和单源请求范围。")
