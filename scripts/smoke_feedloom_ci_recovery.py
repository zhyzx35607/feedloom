#!/usr/bin/env python3
"""通过本地订阅与文章样例验证 OPML 导入、抓取和全文阅读。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _request, _stop_web, _wait_for_web


FEED_TITLE = "CI 恢复端到端本地订阅"
ARTICLE_TITLE = "CI 恢复端到端本地文章"
ARTICLE_LINK_PATH = "/article/ci-recovery"
ARTICLE_SUMMARY = "本地 RSS 提供的短摘要，用于验证原订阅内容仍然保留。"
FULLTEXT_TITLE = "CI 恢复端到端正文标题"
FULLTEXT_MARKER = "这段原创正文来自本地 HTML 测试页面，用于确认 Feedloom 能够提取并保存完整文章内容。"
AD_MARKER = "广告区块不应被提取到正文中。"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _write_response(handler: BaseHTTPRequestHandler, content_type: str, body: bytes) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def main() -> int:
    fixture_requests = {"rss": 0, "article": 0}
    request_lock = threading.Lock()
    failure: str | None = None
    result_details: dict[str, object] = {}
    cleanup_status = {
        "web_process": "not_started",
        "fixture_server": "not_started",
        "fixture_thread": "not_started",
        "temporary_directory": "not_created",
        "errors": [],
    }

    fixture_server: ThreadingHTTPServer | None = None
    fixture_thread: threading.Thread | None = None
    web_process: subprocess.Popen | None = None
    temporary_directory: tempfile.TemporaryDirectory | None = None

    article_html = (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>"
        f"{FULLTEXT_TITLE}</title></head><body>"
        "<nav>本地站点导航不应被提取。</nav>"
        f"<div class=\"ad-banner\">{AD_MARKER}</div>"
        "<main><article>"
        f"<h1>{FULLTEXT_TITLE}</h1>"
        f"<p>{FULLTEXT_MARKER}</p>"
        "<p>正文还包含第二段内容，确保提取结果保留正常段落结构，供阅读器离线展示。</p>"
        "</article></main><footer>页脚链接不应进入正文。</footer>"
        "</body></html>"
    ).encode("utf-8")

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/feed.xml":
                with request_lock:
                    fixture_requests["rss"] += 1
                feed_xml = (
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<rss version="2.0"><channel>'
                    f"<title>{FEED_TITLE}</title>"
                    "<link>https://example.test/</link>"
                    f"<item><title>{ARTICLE_TITLE}</title><link>{article_link}</link>"
                    f"<guid>{article_link}</guid><description>{ARTICLE_SUMMARY}</description></item>"
                    "</channel></rss>"
                ).encode("utf-8")
                _write_response(self, "application/rss+xml; charset=utf-8", feed_xml)
                return
            if self.path == ARTICLE_LINK_PATH:
                with request_lock:
                    fixture_requests["article"] += 1
                _write_response(self, "text/html; charset=utf-8", article_html)
                return
            self.send_error(404)

        def log_message(self, *_args: object) -> None:
            pass

    try:
        fixture_server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        fixture_server.daemon_threads = True
        fixture_thread = threading.Thread(target=fixture_server.serve_forever, daemon=True)
        fixture_thread.start()
        fixture_port = fixture_server.server_port
        feed_url = f"http://127.0.0.1:{fixture_port}/feed.xml"
        article_link = f"http://127.0.0.1:{fixture_port}{ARTICLE_LINK_PATH}"

        temporary_directory = tempfile.TemporaryDirectory(prefix="feedloom-ci-recovery-")
        database = Path(temporary_directory.name) / "feedloom.json"
        web_port = _free_port()
        base_url = f"http://127.0.0.1:{web_port}"
        command = (
            "from feedloom.web import serve; import sys; "
            "serve(host='127.0.0.1', port=int(sys.argv[1]), db_path=sys.argv[2], "
            "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))"
        )
        web_process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                command,
                str(web_port),
                str(database),
                str(fixture_port),
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_web(web_process, base_url)

        page = _request(base_url).decode("utf-8")
        reader_markers = (
            'id="articles"',
            "文章详情",
            "阅读订阅内容",
            "阅读提取全文",
            "获取全文",
        )
        for marker in reader_markers:
            require(marker in page, f"网页阅读入口缺少标记：{marker}")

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
            _request(base_url + "/api/opml/import", "POST", {"feeds": feeds}).decode("utf-8")
        )
        require(imported.get("added") == 1, "OPML 导入未新增唯一订阅源")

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
        article = articles[0]
        require(article.get("title") == ARTICLE_TITLE, "导入文章标题与预期不符")
        require(article.get("link") == article_link, "文章接口未保留本地 HTML 测试地址")
        require(article.get("feed_title") == FEED_TITLE, "文章接口未返回所属订阅源标题")
        require(article.get("summary") == ARTICLE_SUMMARY, "文章接口未保留 RSS 摘要")

        extraction = json.loads(
            _request(
                base_url + f"/api/articles/{article['id']}/fulltext",
                "POST",
                {},
            ).decode("utf-8")
        )
        require(extraction.get("ok") is True, f"全文提取失败：{extraction.get('message')}")
        saved = extraction.get("article") or {}
        require(saved.get("fulltext_title") == FULLTEXT_TITLE, "提取后的正文标题与预期不符")
        require(FULLTEXT_MARKER in saved.get("fulltext_text", ""), "提取后的正文缺少预期内容")
        require(AD_MARKER not in saved.get("fulltext_text", ""), "广告区块错误地进入正文")
        require(saved.get("summary") == ARTICLE_SUMMARY, "提取全文后原 RSS 摘要未保留")

        with request_lock:
            request_counts = dict(fixture_requests)
        require(request_counts["rss"] > 0, "本地 RSS 测试源未收到刷新请求")
        require(request_counts["article"] == 1, "本地文章测试页未被准确请求一次")

        result_details = {
            "isolated_temporary_database": True,
            "fixture": "loopback_http_rss_and_article_html",
            "web_reader_entry": {"present_markers": list(reader_markers)},
            "endpoints": [
                "/api/opml/preview",
                "/api/opml/import",
                "/api/refresh",
                "/api/articles",
                f"/api/articles/{article['id']}/fulltext",
            ],
            "imported_subscriptions": imported["added"],
            "refresh": {
                "updated_subscriptions": refreshed["updated"],
                "new_articles": refreshed["new_articles"],
            },
            "article": {
                "title": article["title"],
                "feed_title": article["feed_title"],
                "fulltext_title": saved["fulltext_title"],
                "fulltext_characters": len(saved["fulltext_text"]),
                "summary_preserved": True,
            },
            "fixture_requests": request_counts,
        }
    except Exception as exc:
        failure = f"{type(exc).__name__}: {exc}"
    finally:
        cleanup_errors: list[str] = cleanup_status["errors"]
        if web_process is not None:
            try:
                was_running = web_process.poll() is None
                _stop_web(web_process)
                cleanup_status["web_process"] = "stopped" if was_running else "already_stopped"
            except Exception as exc:
                cleanup_errors.append(f"web process: {exc}")
                cleanup_status["web_process"] = "failed"

        if fixture_server is not None:
            try:
                fixture_server.shutdown()
                fixture_server.server_close()
                cleanup_status["fixture_server"] = "closed"
            except Exception as exc:
                cleanup_errors.append(f"fixture server: {exc}")
                cleanup_status["fixture_server"] = "failed"

        if fixture_thread is not None:
            try:
                fixture_thread.join(timeout=5)
                if fixture_thread.is_alive():
                    raise RuntimeError("fixture thread did not stop")
                cleanup_status["fixture_thread"] = "stopped"
            except Exception as exc:
                cleanup_errors.append(f"fixture thread: {exc}")
                cleanup_status["fixture_thread"] = "failed"

        if temporary_directory is not None:
            try:
                temporary_directory.cleanup()
                cleanup_status["temporary_directory"] = "removed"
            except Exception as exc:
                cleanup_errors.append(f"temporary directory: {exc}")
                cleanup_status["temporary_directory"] = "failed"

    cleanup_outcome = "failed" if cleanup_status["errors"] else "passed"
    passed = failure is None and cleanup_outcome == "passed"
    output = {
        "result": "passed" if passed else "failed",
        "exit_outcome": "success" if passed else "failure",
        "exit_code": 0 if passed else 1,
        "cleanup_outcome": cleanup_outcome,
        "cleanup": cleanup_status,
        **result_details,
    }
    if failure is not None:
        output["failure"] = failure
    print(json.dumps(output, ensure_ascii=False, sort_keys=True), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
