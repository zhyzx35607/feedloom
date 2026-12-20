#!/usr/bin/env python3
"""通过本地 RSS 测试源验证网页 OPML 导入、刷新与文章列表。"""

from __future__ import annotations

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web


FEED_TITLE = "CI 恢复本地订阅"
ARTICLE_TITLE = "CI 恢复本地验证文章"
ARTICLE_LINK = "https://example.test/articles/ci-recovery"
ARTICLE_BODY = "CI 恢复烟测专用正文：订阅文章可从详情阅读入口打开。"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    fixture_requests = 0
    request_lock = threading.Lock()
    feed_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
        f"<title>{FEED_TITLE}</title>"
        "<link>https://example.test/</link>"
        f"<item><title>{ARTICLE_TITLE}</title><link>{ARTICLE_LINK}</link>"
        f"<guid>{ARTICLE_LINK}</guid><description>{ARTICLE_TITLE} 摘要</description>"
        f"<content:encoded>{ARTICLE_BODY}</content:encoded></item>"
        "</channel></rss>"
    ).encode("utf-8")

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal fixture_requests
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            with request_lock:
                fixture_requests += 1
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(feed_xml)))
            self.end_headers()
            self.wfile.write(feed_xml)

        def log_message(self, *_args: object) -> None:
            pass

    feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    feed_server.daemon_threads = True
    feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
    feed_thread.start()

    try:
        with (
            tempfile.TemporaryDirectory(prefix="feedloom-feed-import-ci-") as directory,
            ExitStack() as cleanup,
        ):
            database = Path(directory) / "feedloom.json"
            web_port = _free_port()
            base_url = f"http://127.0.0.1:{web_port}"
            web_process = _start_web(database, web_port)
            cleanup.callback(_stop_web, web_process)
            _wait_for_web(web_process, base_url)

            page = _request(base_url).decode("utf-8")
            for marker in ('id="opmlImportBtn"', 'id="opmlFile"', 'id="opmlPanel"'):
                require(marker in page, f"网页未提供 OPML 导入控件：{marker}")
            for marker in (
                'id="articles"',
                "textContent='文章详情'",
                "makeFulltextReader(article",
                "article.summary||article.content||''",
            ):
                require(marker in page, f"订阅文章真实阅读入口缺少渲染标记：{marker}")

            feed_url = f"http://127.0.0.1:{feed_server.server_port}/feed.xml"
            opml = (
                '<opml version="2.0"><head><title>CI 恢复验证</title></head><body>'
                f'<outline type="rss" text="{FEED_TITLE}" title="{FEED_TITLE}" '
                f'xmlUrl="{feed_url}" htmlUrl="https://example.test/" />'
                "</body></opml>"
            )
            preview = json.loads(
                _request(base_url + "/api/opml/preview", "POST", {"xml": opml}).decode("utf-8")
            )
            feeds = preview.get("feeds", [])
            require(len(feeds) == 1, f"OPML 预览应返回一个订阅源，实际为 {len(feeds)} 个")
            require(feeds[0].get("url") == feed_url, "OPML 预览未保留本地订阅地址")
            require(not feeds[0].get("exists"), "隔离数据库中的订阅源不应预先存在")

            imported = json.loads(
                _request(
                    base_url + "/api/opml/import", "POST", {"feeds": feeds}
                ).decode("utf-8")
            )
            require(imported.get("added") == 1, "OPML 确认导入未新增唯一订阅源")

            refreshed = json.loads(
                _request(base_url + "/api/refresh", "POST", {}).decode("utf-8")
            )
            require(refreshed.get("updated") == 1, "刷新未处理刚导入的订阅源")
            require(refreshed.get("new_articles") == 1, "刷新未新增唯一预期文章")
            require(not refreshed.get("errors"), f"本地订阅刷新失败：{refreshed.get('errors')}")

            articles = json.loads(_request(base_url + "/api/articles").decode("utf-8")).get(
                "articles", []
            )
            require(len(articles) == 1, f"文章总数应为 1，实际为 {len(articles)}")
            require(articles[0].get("title") == ARTICLE_TITLE, "导入文章标题与预期不符")
            require(articles[0].get("link") == ARTICLE_LINK, "导入文章链接与预期不符")
            require(articles[0].get("feed_title") == FEED_TITLE, "导入文章来源与预期不符")
            require(articles[0].get("content") == ARTICLE_BODY, "导入文章正文与预期不符")
            with request_lock:
                request_count = fixture_requests
            require(request_count > 0, "本地 RSS 测试源未收到刷新请求")

    finally:
        feed_server.shutdown()
        feed_server.server_close()
        feed_thread.join(timeout=5)

    print(
        json.dumps(
            {
                "result": "passed",
                "isolated_temporary_database": True,
                "feed_fixture": "loopback_http_rss",
                "web_import_controls": "present",
                "web_article_reading_entry": "present",
                "formal_import_endpoint": "/api/opml/import",
                "imported_subscriptions": imported["added"],
                "refresh": {
                    "updated_subscriptions": refreshed["updated"],
                    "new_articles": refreshed["new_articles"],
                },
                "rss_fixture_requests": request_count,
                "article_list": {
                    "endpoint": "/api/articles",
                    "count": len(articles),
                    "titles": [article["title"] for article in articles],
                    "sources": [article["feed_title"] for article in articles],
                    "links": [article["link"] for article in articles],
                    "body_entries": [article["content"] for article in articles],
                },
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
