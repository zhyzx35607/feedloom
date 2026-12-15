#!/usr/bin/env python3
"""Smoke-test today's reading calendar with a local RSS feed and web API."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import (  # noqa: E402
    _free_port,
    _request,
    _start_web,
    _stop_web,
    _wait_for_web,
)


FEED_TITLE = "阅读日历本地订阅"
ARTICLE_TITLE = "阅读日历持久化烟测文章"
ARTICLE_PATH = "/articles/reading-calendar-smoke"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
    expected_status: int = 200,
) -> dict:
    """Send a real HTTP JSON request and report response bodies on errors."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            body = response.read().decode("utf-8")
            if response.status != expected_status:
                raise RuntimeError(
                    f"{method} {path} 返回 HTTP {response.status}，预期 {expected_status}：{body}"
                )
            return json.loads(body)
    except HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"{method} {path} 返回 HTTP {error.code}，预期 {expected_status}：{body}"
        ) from error


def assert_calendar_article(article: dict, expected: dict[str, str], context: str) -> None:
    fields = ("feed_title", "title", "published", "link")
    for field in fields:
        require(
            article.get(field) == expected[field],
            f"{context}的 {field} 不正确：预期 {expected[field]!r}，实际 {article.get(field)!r}",
        )


def article_state(base_url: str, article_id: str) -> dict:
    articles = request_json(base_url, "/api/articles").get("articles", [])
    return next(
        (article for article in articles if article.get("id") == article_id),
        {},
    )


def run() -> None:
    web_process = None
    feed_server: ThreadingHTTPServer | None = None
    feed_thread: threading.Thread | None = None
    selected_date = date.today().isoformat()
    published = datetime.combine(date.today(), time(9, 30), tzinfo=timezone.utc)
    expected_published = published.isoformat(timespec="seconds")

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
                f"<link>{origin}/</link><description>本地日历冒烟订阅</description>"
                f"<item><title>{ARTICLE_TITLE}</title>"
                f"<link>{origin}{ARTICLE_PATH}</link>"
                "<description>用于校验阅读计划保存和重新加载。</description>"
                f"<pubDate>{pub_date}</pubDate></item></channel></rss>"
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

        with tempfile.TemporaryDirectory(prefix="feedloom-reading-calendar-smoke-") as directory:
            database = Path(directory) / "feedloom.json"
            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            opml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<opml version="2.0"><head><title>阅读日历烟测</title></head><body>'
                f'<outline type="rss" text="{FEED_TITLE}" title="{FEED_TITLE}" '
                f'xmlUrl="{feed_url}" /></body></opml>'
            )

            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)

            preview = request_json(
                base_url,
                "/api/opml/preview",
                "POST",
                {"xml": opml},
            )
            feeds = preview.get("feeds", [])
            require(len(feeds) == 1, "OPML 预览没有返回唯一的本地 RSS 订阅")
            require(feeds[0].get("url") == feed_url, "OPML 预览中的订阅地址不正确")
            require(feeds[0].get("exists") is False, "首次导入前本地 RSS 不应已存在")

            imported = request_json(
                base_url,
                "/api/opml/import",
                "POST",
                {"feeds": feeds},
            )
            require(imported.get("added") == 1, "HTTP OPML 导入没有新增本地 RSS 订阅")
            require(imported.get("skipped") == 0, "HTTP OPML 导入意外跳过了本地 RSS 订阅")

            refreshed = request_json(base_url, "/api/refresh", "POST", {})
            require(refreshed.get("updated") == 1, "网页服务未能抓取本地 RSS 订阅")
            require(refreshed.get("new_articles") == 1, "本地 RSS 抓取未新增唯一烟测文章")
            require(not refreshed.get("errors"), f"本地 RSS 抓取失败：{refreshed.get('errors')}")

            articles = request_json(base_url, "/api/articles").get("articles", [])
            matches = [article for article in articles if article.get("title") == ARTICLE_TITLE]
            require(len(matches) == 1, "文章接口没有返回唯一的本地 RSS 烟测文章")
            article = matches[0]
            expected_article = {
                "feed_title": FEED_TITLE,
                "title": ARTICLE_TITLE,
                "published": expected_published,
                "link": f"http://127.0.0.1:{feed_server.server_port}{ARTICLE_PATH}",
            }
            assert_calendar_article(article, expected_article, "刚抓取的文章")
            article_id = article["id"]

            schedule_payload = {"article_id": article_id, "scheduled_date": selected_date}
            added = request_json(
                base_url,
                "/api/reading-calendar",
                "POST",
                schedule_payload,
                expected_status=201,
            )
            require(added.get("article", {}).get("scheduled_date") == selected_date,
                    "加入今日阅读计划后日期不正确")
            assert_calendar_article(added["article"], expected_article, "加入计划的文章")
            require(
                article_state(base_url, article_id).get("scheduled_date") == selected_date,
                "加入今日阅读计划后文章入口没有显示已安排状态",
            )

            today_path = f"/api/reading-calendar?date={selected_date}"
            today = request_json(base_url, today_path)
            require(today.get("date") == selected_date, "今日阅读计划接口返回了错误日期")
            require(len(today.get("articles", [])) == 1, "今日阅读计划没有返回已安排文章")
            assert_calendar_article(today["articles"][0], expected_article, "今日计划列表中的文章")

            article_query = quote(article_id, safe="")
            removed = request_json(
                base_url,
                f"/api/reading-calendar?article_id={article_query}",
                "DELETE",
            )
            require(removed.get("ok") is True, "HTTP 移除阅读计划没有成功")
            today = request_json(base_url, today_path)
            require(not today.get("articles"), "移除阅读计划后今日列表仍有文章")
            require(
                not article_state(base_url, article_id).get("scheduled_date"),
                "移除今日阅读计划后文章入口仍显示已安排状态",
            )

            readded = request_json(
                base_url,
                "/api/reading-calendar",
                "POST",
                schedule_payload,
                expected_status=201,
            )
            assert_calendar_article(readded.get("article", {}), expected_article, "重新加入计划的文章")
            _stop_web(web_process)
            web_process = None

            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            restored = request_json(base_url, today_path)
            require(len(restored.get("articles", [])) == 1,
                    "网页服务重启后没有重新读取已持久化的今日计划")
            require(restored.get("articles", [])[0].get("id") == article_id,
                    "网页服务重启后读取到了错误的今日计划文章")
            assert_calendar_article(restored["articles"][0], expected_article, "重启后恢复的计划文章")

            removed_after_restart = request_json(
                base_url,
                f"/api/reading-calendar?article_id={article_query}",
                "DELETE",
            )
            require(removed_after_restart.get("ok") is True,
                    "重启后 HTTP 移除阅读计划没有成功")
            _stop_web(web_process)
            web_process = None

            web_process = _start_web(database, port)
            _wait_for_web(web_process, base_url)
            after_remove_reload = request_json(base_url, today_path)
            require(not after_remove_reload.get("articles"),
                    "再次重启后今日列表仍包含已移除的计划")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        if feed_server is not None:
            feed_server.shutdown()
            feed_server.server_close()
        if feed_thread is not None:
            feed_thread.join(timeout=5)

    print(
        "阅读日历冒烟验证通过：HTTP OPML 导入、本地 RSS 抓取、今日加入/移除/重加、"
        "标题/来源/发布时间/链接及服务重启后的计划与移除持久化均已核对。"
    )


if __name__ == "__main__":
    run()
