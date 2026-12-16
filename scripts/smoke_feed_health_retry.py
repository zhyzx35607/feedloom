#!/usr/bin/env python3
"""Smoke-test CLI and web feed-health retries with a local RSS fixture."""

from __future__ import annotations

from collections import Counter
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


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STABLE_TITLE = "健康重试稳定源文章"
RECOVERED_TITLE = "健康重试恢复后新增文章"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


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
        f"CLI {' '.join(arguments)} 退出码应为 {expected_returncode}，实际为 "
        f"{result.returncode}\n{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result


def free_port() -> int:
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
    try:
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
        raise RuntimeError(f"网页应用未能启动：{last_error}")
    except BaseException:
        stop_web(process)
        raise


def stop_web(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def article_for_feed(articles: list[dict], feed_id: str, title: str | None = None) -> dict:
    matches = [
        article
        for article in articles
        if article.get("feed_id") == feed_id
        and (title is None or article.get("title") == title)
    ]
    require(len(matches) == 1, f"订阅源 {feed_id} 的文章 {title!r} 数量不为一")
    return matches[0]


def run() -> None:
    source_state = {"target_available": True, "include_recovered_article": False}
    request_counts: Counter[str] = Counter()
    counter_lock = threading.Lock()
    source_server: ThreadingHTTPServer | None = None
    source_thread: threading.Thread | None = None
    web_process: subprocess.Popen[bytes] | None = None
    original_tmpdir = os.environ.get("TMPDIR")
    original_tempfile_dir = tempfile.tempdir

    def rss_document(path: str) -> bytes:
        origin = f"http://127.0.0.1:{source_server.server_port}"
        items = [
            (STABLE_TITLE, f"{origin}/article/health-retry-existing"),
        ]
        if path == "/recovering.xml" and source_state["include_recovered_article"]:
            items.append(
                (RECOVERED_TITLE, f"{origin}/article/health-retry-recovered")
            )
        entries = "".join(
            f"<item><title>{title}</title><link>{link}</link>"
            f"<description>{title} 的本地健康重试验证文章。</description>"
            f"<guid>{link}</guid></item>"
            for title, link in items
        )
        name = "稳定" if path == "/stable.xml" else "待恢复"
        document = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            f"<rss version='2.0'><channel><title>健康重试{name}源</title>"
            f"<link>{origin}/</link>{entries}</channel></rss>"
        )
        return document.encode("utf-8")

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            with counter_lock:
                request_counts[self.path] += 1
            if self.path == "/recovering.xml" and not source_state["target_available"]:
                body = b"local feed unavailable"
                self.send_response(503, "Service Unavailable")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path not in {"/stable.xml", "/recovering.xml"}:
                self.send_error(404)
                return
            body = rss_document(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    def health_by_url(base_url: str) -> dict[str, dict]:
        return {
            feed["url"]: feed
            for feed in request_json(base_url, "/api/feed-health")["feeds"]
        }

    def feeds_by_url(base_url: str) -> dict[str, dict]:
        return {
            feed["url"]: feed for feed in request_json(base_url, "/api/feeds")["feeds"]
        }

    with tempfile.TemporaryDirectory(prefix="feedloom-feed-health-retry-") as directory:
        os.environ["TMPDIR"] = directory
        tempfile.tempdir = directory
        try:
            source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
            source_server.daemon_threads = True
            source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
            source_thread.start()

            database = Path(directory) / "feedloom.json"
            stable_url = f"http://127.0.0.1:{source_server.server_port}/stable.xml"
            target_url = f"http://127.0.0.1:{source_server.server_port}/recovering.xml"
            run_cli(database, "add", stable_url)
            run_cli(database, "add", target_url)
            update = run_cli(database, "update")
            require(update.stdout.count("更新成功：") == 2, "初次 CLI 更新未成功抓取两个源")

            web_process, base_url = start_web(database)
            initial_health = health_by_url(base_url)
            stable_feed = initial_health[stable_url]
            target_feed = initial_health[target_url]
            require(stable_feed["status"] == "success", "稳定源初次抓取后状态不为成功")
            require(target_feed["status"] == "success", "目标源初次抓取后状态不为成功")
            require(stable_feed["article_count"] == 1, "稳定源文章数不为一")
            require(target_feed["article_count"] == 1, "目标源初始文章数不为一")
            initial_feed_list = feeds_by_url(base_url)
            require(initial_feed_list[stable_url]["status"] == "success",
                    "订阅源列表未显示稳定源成功状态")
            require(initial_feed_list[target_url]["status"] == "success",
                    "订阅源列表未显示目标源成功状态")

            initial_articles = request_json(base_url, "/api/articles")["articles"]
            existing_article = article_for_feed(
                initial_articles, target_feed["id"], STABLE_TITLE
            )
            article_id = existing_article["id"]
            favorite = request_json(
                base_url, f"/api/articles/{article_id}/favorite", "POST", {}
            )
            require(favorite["is_favorite"] is True, "API 未能收藏目标文章")
            read = request_json(
                base_url, "/api/digest/read", "POST", {"article_id": article_id}
            )
            require(read.get("ok") is True, "API 未能将目标文章标记为已读")
            saved_article = article_for_feed(
                request_json(base_url, "/api/articles")["articles"],
                target_feed["id"],
                STABLE_TITLE,
            )
            require(saved_article.get("is_favorite") is True, "目标文章收藏状态未保存")
            require(saved_article.get("read_at"), "目标文章已读时间未保存")
            original_read_at = saved_article["read_at"]
            previous_success_at = target_feed["last_success_at"]

            source_state["target_available"] = False
            failed_retry = run_cli(
                database,
                "health",
                "retry",
                target_feed["id"],
                expected_returncode=1,
            )
            require("抓取失败：" in failed_retry.stdout, "CLI 重试未报告订阅源抓取失败")
            require("503" in failed_retry.stdout, "CLI 重试未报告本地源 HTTP 503")

            failed_api_retry = request_json(
                base_url, f"/api/feeds/{target_feed['id']}/retry", "POST", {}
            )
            failed_target_detail = failed_api_retry["feed"]
            require(failed_target_detail["status"] == "failure",
                    "API 单源重试详情未显示失败状态")
            require("503" in failed_target_detail["error_summary"],
                    "API 单源重试详情未显示 HTTP 503 错误原因")
            require(len(failed_api_retry["result"]["errors"]) == 1,
                    "API 单源重试未返回一次抓取错误")
            require("503" in failed_api_retry["result"]["errors"][0]["error"],
                    "API 单源重试错误未包含 HTTP 503")

            failed_health = health_by_url(base_url)
            failed_target = failed_health[target_url]
            require(failed_health[stable_url]["status"] == "success", "稳定源状态意外变化")
            require(failed_target["status"] == "failure", "503 后目标源未标记失败")
            require(failed_target["retry_pending"] is True, "失败源未标记待重试")
            require(failed_target["consecutive_failures"] == 2, "连续失败次数不为二")
            require("503" in failed_target["error_summary"], "健康状态缺少 HTTP 503 错误摘要")
            require(failed_target["last_success_at"] == previous_success_at,
                    "失败重试覆盖了最近成功时间")
            require(failed_target["last_success_article_count"] == 1,
                    "失败重试覆盖了最近成功获取文章数")
            require(failed_target["article_count"] == 1, "失败重试丢失既有文章")
            failed_feed_list = feeds_by_url(base_url)
            require(failed_feed_list[target_url]["status"] == "failure",
                    "订阅源列表未显示目标源失败状态")
            require("503" in failed_feed_list[target_url]["error_summary"],
                    "订阅源列表未显示目标源失败原因")

            failed_cli_list = run_cli(database, "health", "list").stdout
            require("失败（待重试）" in failed_cli_list, "CLI 健康列表未显示失败待重试")
            require("最近错误：" in failed_cli_list and "503" in failed_cli_list,
                    "CLI 健康列表未显示 HTTP 503 错误")
            abnormal_cli_list = run_cli(database, "health", "list", "--abnormal").stdout
            require(target_feed["id"] in abnormal_cli_list, "CLI 异常筛选漏掉失败源")
            require(stable_feed["id"] not in abnormal_cli_list, "CLI 异常筛选包含稳定源")

            failed_articles = request_json(base_url, "/api/articles")["articles"]
            preserved_article = article_for_feed(
                failed_articles, target_feed["id"], STABLE_TITLE
            )
            require(len(failed_articles) == 2, "失败重试改变了已保存文章列表")
            require(preserved_article["id"] == article_id, "失败重试替换了既有文章 ID")
            require(preserved_article.get("is_favorite") is True,
                    "失败重试未保留既有文章收藏状态")
            require(preserved_article.get("read_at") == original_read_at,
                    "失败重试未保留既有文章已读时间")

            source_state["target_available"] = True
            source_state["include_recovered_article"] = True
            recovered = request_json(
                base_url, f"/api/feeds/{target_feed['id']}/retry", "POST", {}
            )
            recovered_feed = recovered["feed"]
            require(recovered_feed["status"] == "success", "API 重试后目标源未恢复成功")
            require(recovered_feed["retry_pending"] is False, "恢复后仍显示待重试")
            require(recovered_feed["consecutive_failures"] == 0, "恢复后连续失败次数未清零")
            require(not recovered_feed["last_error"] and not recovered_feed["error_summary"],
                    "恢复后旧错误未清除")
            require(recovered_feed["article_count"] == 2, "恢复后健康状态文章数不为二")
            require(recovered["result"]["new_articles"] == 1,
                    "恢复重试未准确报告一篇新增文章")
            require(len(recovered["articles"]) == 1,
                    "恢复重试返回的新文章数量不为一")
            require(recovered["articles"][0]["title"] == RECOVERED_TITLE,
                    "恢复重试未返回预期新增文章")

            final_health = health_by_url(base_url)
            require(final_health[stable_url] == stable_feed, "恢复重试改变了稳定源状态")

            refresh_result = request_json(base_url, "/api/refresh", "POST", {})
            require(refresh_result["updated"] == 2, "全量刷新未处理两个本地订阅源")
            require(refresh_result["new_articles"] == 0,
                    f"全量刷新意外重复新增已由重试获取的文章：{refresh_result}")
            require(not refresh_result["errors"], "恢复后的全量刷新仍有订阅源失败")

            final_articles = request_json(base_url, "/api/articles")["articles"]
            require(len(final_articles) == 3, "恢复后文章列表未新增一篇文章")
            preserved_article = article_for_feed(
                final_articles, target_feed["id"], STABLE_TITLE
            )
            article_for_feed(final_articles, target_feed["id"], RECOVERED_TITLE)
            require(preserved_article["id"] == article_id, "恢复重试替换了既有文章 ID")
            require(preserved_article.get("is_favorite") is True,
                    "恢复重试未保留既有文章收藏状态")
            require(preserved_article.get("read_at") == original_read_at,
                    "恢复重试未保留既有文章已读时间")

            final_feed_list = feeds_by_url(base_url)
            require(final_feed_list[target_url]["status"] == "success",
                    "刷新后的订阅源列表未显示目标源成功状态")
            require(final_feed_list[target_url]["article_count"] == 2,
                    "刷新后的订阅源列表未显示新增文章")
            listed = run_cli(database, "health", "list").stdout
            require("失败（待重试）" not in listed, "CLI 恢复后仍显示失败待重试")
            require("最近错误：" not in listed, "CLI 恢复后仍显示旧错误")
            abnormal = run_cli(database, "health", "list", "--abnormal").stdout
            require("没有待处理的异常订阅源。" in abnormal,
                    "恢复后 CLI 异常筛选仍有待处理源")
            with counter_lock:
                counts = dict(request_counts)
            require(
                counts == {"/stable.xml": 2, "/recovering.xml": 5},
                f"重试访问了非目标源或请求次数不正确：{counts}",
            )

            print(
                "Feed health retry smoke passed: CLI recorded HTTP 503, "
                "API retry recovered one new article, and read/favorite state persisted."
            )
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
    run()
