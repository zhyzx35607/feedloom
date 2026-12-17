#!/usr/bin/env python3
"""Smoke-test topic digest CLI and web API using a local RSS feed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import (  # noqa: E402
    _free_port,
    _start_web,
    _stop_web,
    _wait_for_web,
)


FEED_TITLE = "专题简报烟测本地来源"
KEYWORD = "量子计算"
MATCH_TITLE = "量子计算产业进展烟测文章"
OLD_MATCH_TITLE = "过期量子计算产业进展烟测文章"
UNMATCHED_TITLE = "社区天气观察烟测文章"
ARTICLE_PATH = "/articles/quantum-computing-smoke"
DAYS = 7


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == 0,
        f"CLI {' '.join(arguments)} 失败，退出码 {result.returncode}\n"
        f"{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result.stdout


def request_json(
    base_url: str, path: str, method: str = "GET", payload: dict | None = None
) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            require(
                200 <= response.status < 300,
                f"{method} {path} 返回 HTTP {response.status}",
            )
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{body}") from error


def assert_http_error(base_url: str, path: str, status: int) -> None:
    try:
        with urlopen(Request(base_url + path), timeout=5) as response:
            raise RuntimeError(f"GET {path} 应返回 HTTP {status}，实际为 {response.status}")
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        require(error.code == status, f"GET {path} 应返回 HTTP {status}，实际为 {error.code}：{body}")


def result_articles(payload: dict) -> list[dict]:
    articles = payload.get("articles")
    if articles is None and isinstance(payload.get("digest"), dict):
        articles = payload["digest"].get("articles")
    require(isinstance(articles, list), "专题简报 API 未返回文章列表")
    return articles


def assert_article(article: dict, origin: str, published_date: str, context: str) -> None:
    expected = {
        "title": MATCH_TITLE,
        "feed_title": FEED_TITLE,
        "link": f"{origin}{ARTICLE_PATH}",
    }
    for field, value in expected.items():
        require(
            article.get(field) == value,
            f"{context}的 {field} 不正确：预期 {value!r}，实际 {article.get(field)!r}",
        )
    raw_published = str(article.get("published") or "").strip()
    try:
        article_published = datetime.fromisoformat(raw_published.replace("Z", "+00:00"))
    except ValueError:
        try:
            article_published = parsedate_to_datetime(raw_published)
        except (TypeError, ValueError, OverflowError):
            article_published = None
    require(
        article_published is not None
        and article_published.date().isoformat() == published_date,
        f"{context}未保留发布时间 {published_date}：{raw_published!r}",
    )


def run() -> None:
    web_process: subprocess.Popen | None = None
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None
    published = datetime.now(timezone.utc).replace(microsecond=0)
    published_date = published.date().isoformat()
    published_rfc = format_datetime(published)
    old_published_rfc = format_datetime(published - timedelta(days=DAYS + 1))

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            pub_date = format_datetime(published)
            body = (
                "<?xml version='1.0' encoding='UTF-8'?>"
                f"<rss version='2.0'><channel><title>{FEED_TITLE}</title>"
                f"<link>{origin}/</link><description>本地专题简报烟测</description>"
                f"<item><title>{MATCH_TITLE}</title>"
                f"<link>{origin}{ARTICLE_PATH}</link>"
                f"<description>本地研究报道聚焦{KEYWORD}硬件发展。</description>"
                f"<pubDate>{pub_date}</pubDate></item>"
                f"<item><title>{OLD_MATCH_TITLE}</title>"
                f"<link>{origin}/articles/old-quantum-computing-smoke</link>"
                f"<description>过期的本地研究报道仍聚焦{KEYWORD}硬件发展。</description>"
                f"<pubDate>{old_published_rfc}</pubDate></item>"
                f"<item><title>{UNMATCHED_TITLE}</title>"
                f"<link>{origin}/articles/community-weather-smoke</link>"
                "<description>本地社区天气与活动信息。</description>"
                f"<pubDate>{pub_date}</pubDate></item>"
                "</channel></rss>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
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

        with tempfile.TemporaryDirectory(prefix="feedloom-topic-digest-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            origin = f"http://127.0.0.1:{feed_server.server_port}"
            feed_url = f"{origin}/feed.xml"
            added = run_cli(database, "add", feed_url)
            require("已添加：" in added, "CLI 未确认添加本地 RSS 来源")
            updated = run_cli(database, "update")
            require("更新成功：" in updated, "CLI 未确认抓取本地 RSS 来源")

            matching = run_cli(database, "topic-digest", KEYWORD, "--days", str(DAYS))
            for expected in (
                MATCH_TITLE,
                FEED_TITLE,
                published_date,
                f"{origin}{ARTICLE_PATH}",
            ):
                require(expected in matching, f"CLI 专题简报缺少内容：{expected}\n实际输出：{matching}")
            require(UNMATCHED_TITLE not in matching, "CLI 专题简报包含不匹配文章")
            require(OLD_MATCH_TITLE not in matching, "CLI 专题简报包含超出日期范围的文章")

            no_match = run_cli(database, "topic-digest", "完全不存在的专题词", "--days", str(DAYS))
            require("没有找到" in no_match, "CLI 无匹配结果时没有显示提示")

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            with urlopen(Request(base_url + "/"), timeout=5) as response:
                homepage = response.read().decode("utf-8")
            for control in (
                "近期关键词简报",
                "topicDigestTab",
                "topicDigestForm",
                "topicDigestKeyword",
                "topicDigestDays",
                "topicDigestSubmit",
                "topicDigestArticles",
            ):
                require(control in homepage, f"网页首页缺少近期关键词简报入口或控件：{control}")

            query = urlencode({"keyword": KEYWORD, "days": DAYS})
            payload = request_json(base_url, f"/api/topic-digest?{query}")
            articles = result_articles(payload)
            require(len(articles) == 1, f"网页专题简报应返回唯一匹配文章，实际 {len(articles)} 篇")
            assert_article(articles[0], origin, published_date, "网页专题简报")
            markdown = payload.get("markdown")
            require(isinstance(markdown, str), "网页专题简报 API 未返回 Markdown")
            for expected in (MATCH_TITLE, FEED_TITLE, published_date, f"{origin}{ARTICLE_PATH}"):
                require(expected in markdown, f"网页专题简报 Markdown 缺少内容：{expected}")
            require(OLD_MATCH_TITLE not in markdown, "网页专题简报 Markdown 包含超出日期范围的文章")

            created = request_json(
                base_url,
                "/api/topic-briefings",
                method="POST",
                payload={"title": "保持不变的手动专题简报", "article_ids": [articles[0]["id"]]},
            )
            require(created.get("briefing", {}).get("id"), "无法创建手动专题简报基线")
            saved_before = request_json(base_url, "/api/topic-briefings").get("briefings")
            require(isinstance(saved_before, list) and saved_before, "无法读取已保存的手动专题简报")

            empty_query = urlencode({"keyword": "完全不存在的专题词", "days": DAYS})
            empty_payload = request_json(base_url, f"/api/topic-digest?{empty_query}")
            require(not result_articles(empty_payload), "网页无匹配专题结果仍返回文章")
            require("没有找到" in empty_payload.get("markdown", ""), "无匹配专题 Markdown 缺少提示")
            assert_http_error(base_url, "/api/topic-digest?keyword=&days=7", 400)
            assert_http_error(base_url, "/api/topic-digest?keyword=%E9%87%8F%E5%AD%90&days=0", 400)
            assert_http_error(base_url, "/api/topic-digest?keyword=%E9%87%8F%E5%AD%90&days=invalid", 400)
            saved_after = request_json(base_url, "/api/topic-briefings").get("briefings")
            require(saved_after == saved_before, "关键词专题简报改动了已保存的手动专题简报")

        print("专题简报烟测通过：本地 RSS 抓取、CLI 与网页 API 均正确筛选并报告无匹配结果。")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=2)


if __name__ == "__main__":
    run()
