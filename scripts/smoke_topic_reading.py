#!/usr/bin/env python3
"""通过本地 RSS 验证网页专题匹配、阅读状态与重启持久化。"""

from __future__ import annotations

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.parse import quote
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.smoke import _free_port, _request, _start_web, _stop_web, _wait_for_web


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request_json(base_url: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    response = _request(base_url + path, method, payload)
    try:
        return json.loads(response.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"{method} {path} returned invalid JSON: {error}") from error


def topic_articles(base_url: str, search: dict) -> list[dict]:
    search_id = quote(search["id"], safe="")
    articles = request_json(base_url, f"/api/saved-searches/{search_id}/articles").get("articles")
    require(isinstance(articles, list), f"Saved topic {search.get('name')!r} returned no article list")
    return articles


def titles(articles: list[dict]) -> set[str]:
    return {article["title"] for article in articles}


def make_feed_server(feed_title: str, initial_entries: list[tuple[str, str, str]]):
    state = {"entries": list(initial_entries)}

    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            root = ElementTree.Element("rss", {"version": "2.0"})
            channel = ElementTree.SubElement(root, "channel")
            ElementTree.SubElement(channel, "title").text = feed_title
            ElementTree.SubElement(channel, "link").text = (
                f"http://127.0.0.1:{self.server.server_port}/"
            )
            for slug, title, summary in state["entries"]:
                item = ElementTree.SubElement(channel, "item")
                ElementTree.SubElement(item, "title").text = title
                ElementTree.SubElement(item, "link").text = (
                    f"http://127.0.0.1:{self.server.server_port}/articles/{slug}"
                )
                ElementTree.SubElement(item, "description").text = summary
            document = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, state


def stop_feed_server(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def main() -> int:
    feed_servers = []
    try:
        server_a, thread_a, state_a = make_feed_server(
            "本地来源 A",
            [
                ("climate-outlook", "Climate outlook", "Regional temperatures"),
                ("solar-launch", "Solar panel launch", "Climate-friendly generation"),
                ("solar-storage", "Solar storage guide", "Battery systems"),
            ],
        )
        server_b, thread_b, _state_b = make_feed_server(
            "本地来源 B",
            [
                ("climate-budget", "Climate budget report", "Solar investment"),
                ("community-calendar", "Community calendar", "Local events"),
            ],
        )
        feed_servers.extend(((server_a, thread_a), (server_b, thread_b)))

        with (
            tempfile.TemporaryDirectory(prefix="feedloom-topic-reading-") as directory,
            ExitStack() as cleanup,
        ):
            for server, thread in feed_servers:
                cleanup.callback(stop_feed_server, server, thread)

            database = Path(directory) / "feedloom.json"
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"

            def boot_web():
                process = _start_web(database, port)
                cleanup.callback(_stop_web, process)
                _wait_for_web(process, base_url)
                return process

            web_process = boot_web()

            opml = ElementTree.Element("opml", {"version": "2.0"})
            body = ElementTree.SubElement(opml, "body")
            for title, server in (("本地来源 A", server_a), ("本地来源 B", server_b)):
                ElementTree.SubElement(
                    body,
                    "outline",
                    {
                        "type": "rss",
                        "text": title,
                        "xmlUrl": f"http://127.0.0.1:{server.server_port}/feed.xml",
                    },
                )
            preview = request_json(
                base_url,
                "/api/opml/preview",
                "POST",
                {"xml": ElementTree.tostring(opml, encoding="unicode")},
            )
            require(len(preview.get("feeds", [])) == 2, "OPML preview did not return both local feeds")
            imported = request_json(
                base_url, "/api/opml/import", "POST", {"feeds": preview["feeds"]}
            )
            require(imported.get("added") == 2, f"Expected two imported feeds, got {imported}")

            feed_by_url = {
                feed["url"]: feed for feed in request_json(base_url, "/api/feeds")["feeds"]
            }
            feed_a = feed_by_url[f"http://127.0.0.1:{server_a.server_port}/feed.xml"]
            feed_b = feed_by_url[f"http://127.0.0.1:{server_b.server_port}/feed.xml"]

            first_refresh = request_json(base_url, "/api/refresh", "POST", {})
            require(first_refresh.get("new_articles") == 5, f"Expected five initial articles, got {first_refresh}")
            require(not first_refresh.get("errors"), f"Initial refresh had errors: {first_refresh['errors']}")

            any_a = request_json(
                base_url,
                "/api/saved-searches",
                "POST",
                {
                    "name": "任一关键词 · 来源 A",
                    "keywords": ["climate", "solar"],
                    "keyword_mode": "any",
                    "feed_ids": [feed_a["id"]],
                },
            )["search"]
            all_a = request_json(
                base_url,
                "/api/saved-searches",
                "POST",
                {
                    "name": "全部关键词 · 来源 A",
                    "keywords": ["climate", "solar"],
                    "keyword_mode": "all",
                    "feed_ids": [feed_a["id"]],
                },
            )["search"]
            all_b = request_json(
                base_url,
                "/api/saved-searches",
                "POST",
                {
                    "name": "全部关键词 · 来源 B",
                    "keywords": ["climate", "solar"],
                    "keyword_mode": "all",
                    "feed_ids": [feed_b["id"]],
                },
            )["search"]

            require(
                titles(topic_articles(base_url, any_a))
                == {"Climate outlook", "Solar panel launch", "Solar storage guide"},
                "Any-keyword matching or source-A scoping returned unexpected articles",
            )
            all_a_results = topic_articles(base_url, all_a)
            require(titles(all_a_results) == {"Solar panel launch"}, "All-keyword matching failed for source A")
            require(
                all_a_results[0].get("match_evidence")
                == [
                    {"keyword": "climate", "locations": ["summary"]},
                    {"keyword": "solar", "locations": ["title"]},
                ],
                f"Unexpected source-A match evidence: {all_a_results[0].get('match_evidence')}",
            )
            all_b_results = topic_articles(base_url, all_b)
            require(titles(all_b_results) == {"Climate budget report"}, "Source-B scope was not applied")
            require(
                all_b_results[0].get("match_evidence")
                == [
                    {"keyword": "climate", "locations": ["title"]},
                    {"keyword": "solar", "locations": ["summary"]},
                ],
                f"Unexpected source-B match evidence: {all_b_results[0].get('match_evidence')}",
            )

            state_a["entries"].append(
                ("climate-solar-grid", "Climate solar grid update", "New battery generation")
            )
            second_refresh = request_json(base_url, "/api/refresh", "POST", {})
            require(second_refresh.get("new_articles") == 1, f"Expected one new article, got {second_refresh}")
            require(not second_refresh.get("errors"), f"Second refresh had errors: {second_refresh['errors']}")
            refreshed_articles = topic_articles(base_url, all_a)
            require(
                "Climate solar grid update" in titles(refreshed_articles),
                "A newly fetched matching article did not enter the saved topic",
            )
            new_article = next(
                article for article in refreshed_articles if article["title"] == "Climate solar grid update"
            )

            request_json(base_url, "/api/digest/read", "POST", {"article_id": new_article["id"]})
            favorite = request_json(
                base_url,
                f"/api/articles/{quote(new_article['id'], safe='')}/favorite",
                "POST",
            )
            require(favorite.get("is_favorite") is True, f"Could not favorite the new article: {favorite}")
            persisted_article = next(
                article
                for article in topic_articles(base_url, all_a)
                if article["id"] == new_article["id"]
            )
            require(bool(persisted_article.get("read_at")), "Read state was not returned after marking read")
            require(persisted_article.get("is_favorite") is True, "Favorite state was not returned after toggling")

            _stop_web(web_process)
            boot_web()

            persisted_searches = request_json(base_url, "/api/saved-searches").get("searches", [])
            persisted_by_name = {search["name"]: search for search in persisted_searches}
            require(len(persisted_by_name) == 3, "Saved topics did not persist across web restart")
            persisted_all_a = persisted_by_name["全部关键词 · 来源 A"]
            require(
                persisted_all_a.get("keywords") == ["climate", "solar"]
                and persisted_all_a.get("keyword_mode") == "all"
                and persisted_all_a.get("feed_ids") == [feed_a["id"]],
                f"Saved topic rules did not persist: {persisted_all_a}",
            )
            restarted_article = next(
                article
                for article in topic_articles(base_url, persisted_all_a)
                if article["id"] == new_article["id"]
            )
            require(bool(restarted_article.get("read_at")), "Read state did not persist across web restart")
            require(restarted_article.get("is_favorite") is True, "Favorite state did not persist across web restart")

    except Exception:
        raise
    finally:
        for server, thread in feed_servers:
            if not thread.is_alive():
                continue
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    print("Topic reading smoke passed: OPML, matching, scope, refresh, evidence, read/favorite, restart.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
