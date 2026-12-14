#!/usr/bin/env python3
"""Smoke-test cross-feed duplicate grouping through the real Feedloom web app."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.request import urlopen
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def start_rss_server() -> tuple[ThreadingHTTPServer, threading.Thread]:
    feeds = {
        "/first.xml": ("甲来源", [("跨源重复文章", "/article-first"), ("独立文章", "/article-unique")]),
        "/second.xml": ("乙来源", [("跨源重复文章", "/article-second")]),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            feed = feeds.get(self.path)
            if feed:
                title, entries = feed
                root = ElementTree.Element("rss", {"version": "2.0"})
                channel = ElementTree.SubElement(root, "channel")
                ElementTree.SubElement(channel, "title").text = title
                ElementTree.SubElement(channel, "link").text = f"http://127.0.0.1:{self.server.server_port}/"
                for article_title, article_path in entries:
                    item = ElementTree.SubElement(channel, "item")
                    ElementTree.SubElement(item, "title").text = article_title
                    ElementTree.SubElement(item, "link").text = (
                        f"http://127.0.0.1:{self.server.server_port}{article_path}"
                    )
                    ElementTree.SubElement(item, "description").text = f"{article_title}摘要"
                    ElementTree.SubElement(item, "pubDate").text = "Tue, 08 Dec 2026 09:00:00 GMT"
                body = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
                content_type = "application/rss+xml; charset=utf-8"
            elif self.path in {"/article-first", "/article-second", "/article-unique"}:
                body = f"<html><body>原文 {self.path}</body></html>".encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def api(base: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    return json.loads(_request(base + path, method, payload).decode("utf-8"))


def run() -> None:
    source_server, source_thread = start_rss_server()
    web_process: subprocess.Popen | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="feedloom-cross-feed-dedup-") as directory:
            database = Path(directory) / "feedloom.json"
            base = f"http://127.0.0.1:{_free_port()}"
            web_process = _start_web(database, int(base.rsplit(":", 1)[1]))
            try:
                _wait_for_web(web_process, base)
                source = f"http://127.0.0.1:{source_server.server_port}"
                opml = (
                    '<opml version="2.0"><body>'
                    f'<outline type="rss" text="甲来源" xmlUrl="{source}/first.xml" />'
                    f'<outline type="rss" text="乙来源" xmlUrl="{source}/second.xml" />'
                    "</body></opml>"
                )
                preview = api(base, "/api/opml/preview", "POST", {"xml": opml})
                require(len(preview.get("feeds", [])) == 2, "OPML preview did not find both feeds")
                imported = api(base, "/api/opml/import", "POST", {"feeds": preview["feeds"]})
                require(imported.get("added") == 2, "web API did not import both feeds")
                refreshed = api(base, "/api/refresh", "POST", {})
                require(
                    (refreshed.get("updated"), refreshed.get("new_articles"), refreshed.get("errors"))
                    == (2, 3, []),
                    f"unexpected feed refresh result: {refreshed!r}",
                )

                articles = api(base, "/api/articles").get("articles", [])
                require(len(articles) == 3, f"expected three visible articles, got {len(articles)}")
                duplicates = [article for article in articles if article.get("duplicate_group_id")]
                unique = [article for article in articles if article.get("title") == "独立文章"]
                require(len(duplicates) == 2, "the same-title articles were not grouped across feeds")
                require(
                    len({article["duplicate_group_id"] for article in duplicates}) == 1
                    and all(article.get("duplicate_count") == 2 for article in duplicates),
                    "duplicate group does not contain exactly two sources",
                )
                require(len(unique) == 1 and not unique[0].get("duplicate_group_id"),
                        "the unrelated article did not remain a standalone listing")

                expected_links = {source + "/article-first", source + "/article-second"}
                expanded_sources = duplicates[0].get("duplicate_sources", [])
                require(
                    {item.get("link") for item in expanded_sources} == expected_links,
                    "expanded duplicate sources are missing an original link",
                )
                require(
                    {item.get("feed_title") for item in expanded_sources} == {"甲来源", "乙来源"},
                    "expanded duplicate sources are missing a source name",
                )
                page = _request(base).decode("utf-8")
                for hook in (
                    "function makeDuplicateDetails(article){",
                    "重复文章 · ${count} 个订阅来源",
                    "link.textContent='打开原文'",
                    "if(duplicate)detail.append(duplicate)",
                    "badge.textContent=`重复 · ${Number(article.duplicate_count)",
                ):
                    require(hook in page, f"web page is missing duplicate-source UI: {hook}")
                for link in expected_links:
                    with urlopen(link, timeout=5) as response:
                        article_page = response.read().decode("utf-8")
                        require(response.status == 200 and link.rsplit("/", 1)[-1] in article_page,
                                f"original article link is not accessible: {link}")
            finally:
                _stop_web(web_process)
    finally:
        source_server.shutdown()
        source_server.server_close()
        source_thread.join(timeout=5)

    print("跨订阅源去重冒烟验证通过：重复分组、来源名称、原文链接和独立文章均已核对。")


if __name__ == "__main__":
    run()
