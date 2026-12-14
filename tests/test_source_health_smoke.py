"""用本地 HTTP 源验证抓取失败、重试和状态持久化。"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from io import StringIO
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from feedloom.cli import main
from feedloom.store import Store

ROOT = Path(__file__).resolve().parents[1]


RSS_DOCUMENT = (ROOT / "examples" / "sample-feed.xml").read_bytes()


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def _request(
    base_url: str,
    path: str = "/",
    method: str = "GET",
    payload: dict | None = None,
) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(base_url + path, data=data, headers=headers, method=method)
    with urlopen(request, timeout=5) as response:
        return response.read()


def _json_request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    return json.loads(_request(base_url, path, method, payload).decode("utf-8"))


class SourceHealthSmokeTest(unittest.TestCase):
    def test_source_health_retry_and_redirect_confirmation(self) -> None:
        source_state = {
            "normal_available": True,
            "broken_available": False,
            "cli_redirect_target_available": True,
            "hits": {},
        }
        source_base = ""

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                source_state["hits"][self.path] = source_state["hits"].get(self.path, 0) + 1
                if self.path == "/old.xml":
                    self.send_response(302)
                    self.send_header("Location", f"{source_base}/new.xml")
                    self.end_headers()
                    return
                if self.path == "/cli-old.xml":
                    self.send_response(302)
                    self.send_header("Location", f"{source_base}/cli-new.xml")
                    self.end_headers()
                    return
                if self.path == "/cli-new.xml" and not source_state[
                    "cli_redirect_target_available"
                ]:
                    self.send_response(503, "Service Unavailable")
                    body = "本地跳转目标暂不可用".encode("utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/normal.xml" and not source_state["normal_available"]:
                    self.send_response(503, "Service Unavailable")
                    body = "本地正常源暂不可用".encode("utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/broken.xml" and not source_state["broken_available"]:
                    self.send_response(503, "Service Unavailable")
                    body = "本地失效源暂不可用".encode("utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path not in {
                    "/normal.xml",
                    "/broken.xml",
                    "/new.xml",
                    "/cli-new.xml",
                }:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(RSS_DOCUMENT)))
                self.end_headers()
                self.wfile.write(RSS_DOCUMENT)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        source_base = f"http://127.0.0.1:{source_server.server_port}"
        normal_url = f"{source_base}/normal.xml"
        broken_url = f"{source_base}/broken.xml"
        old_url = f"{source_base}/old.xml"
        new_url = f"{source_base}/new.xml"
        web_process: subprocess.Popen | None = None
        try:
            with tempfile.TemporaryDirectory(
                prefix=".feedloom-source-health-", dir=ROOT
            ) as directory:
                database = Path(directory) / "feedloom.json"
                cli_output = StringIO()
                with redirect_stdout(cli_output):
                    for url in (normal_url, broken_url, old_url):
                        self.assertEqual(main(["--db", str(database), "add", url]), 0)
                store = Store(database)
                feeds_by_url = {feed["url"]: feed for feed in store.feeds()}
                normal_feed = feeds_by_url[normal_url]
                broken_feed = feeds_by_url[broken_url]
                redirect_feed = feeds_by_url[old_url]
                port = _free_port()
                base_url = f"http://127.0.0.1:{port}"
                web_process = subprocess.Popen(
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
                    if web_process.poll() is not None:
                        self.fail(f"网页应用提前退出，状态码：{web_process.returncode}")
                    try:
                        _request(base_url)
                        break
                    except (OSError, URLError) as exc:
                        last_error = exc
                        time.sleep(0.1)
                else:
                    self.fail(f"网页应用未能启动：{last_error}")

                page = _request(base_url).decode("utf-8")
                self.assertIn("仅显示异常订阅", page)
                self.assertIn("最近成功获取", page)
                initial_health = _json_request(base_url, "/api/feed-health")
                self.assertEqual(
                    {feed["status"] for feed in initial_health["feeds"]}, {"pending"}
                )

                # 通过真实 CLI 更新全部源，验证成功、失败和 HTTP 跳转的状态变化。
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                    self.assertEqual(main(["--db", str(database), "update"]), 1)
                current = {
                    item["id"]: item
                    for item in _json_request(base_url, "/api/feed-health")["feeds"]
                }
                normal_success_at = current[normal_feed["id"]]["last_success_at"]
                self.assertEqual(current[normal_feed["id"]]["status"], "success")
                self.assertEqual(current[normal_feed["id"]]["consecutive_failures"], 0)
                self.assertEqual(current[broken_feed["id"]]["status"], "failure")
                self.assertEqual(current[broken_feed["id"]]["consecutive_failures"], 1)
                self.assertEqual(current[redirect_feed["id"]]["url"], old_url)
                self.assertEqual(current[redirect_feed["id"]]["redirect_candidate_url"], new_url)
                self.assertEqual(current[redirect_feed["id"]]["status"], "success")
                listed_feeds = {
                    item["id"]: item for item in _json_request(base_url, "/api/feeds")["feeds"]
                }
                self.assertEqual(
                    listed_feeds[normal_feed["id"]]["last_success_article_count"], 2
                )
                self.assertEqual(listed_feeds[normal_feed["id"]]["article_count"], 2)
                self.assertEqual(listed_feeds[broken_feed["id"]]["status"], "failure")
                self.assertEqual(
                    listed_feeds[broken_feed["id"]]["last_success_article_count"], 0
                )
                cli_list = StringIO()
                with redirect_stdout(cli_list):
                    self.assertEqual(main(["--db", str(database), "list"]), 0)
                self.assertIn("最近成功获取：2 篇；累计文章：2 篇", cli_list.getvalue())
                self.assertIn("状态：失败", cli_list.getvalue())

                anomaly_feeds = _json_request(
                    base_url, "/api/feed-health?anomalies=1"
                )["feeds"]
                anomaly_urls = {item["url"] for item in anomaly_feeds}
                self.assertIn(broken_url, anomaly_urls)
                self.assertIn(old_url, anomaly_urls)
                self.assertNotIn(normal_url, anomaly_urls)
                cli_health = StringIO()
                with redirect_stdout(cli_health):
                    self.assertEqual(
                        main(["--db", str(database), "health", "list", "--abnormal"]),
                        0,
                    )
                self.assertIn(broken_feed["id"], cli_health.getvalue())
                self.assertIn(redirect_feed["id"], cli_health.getvalue())
                self.assertNotIn(normal_feed["id"], cli_health.getvalue())

                # 两次失败会累加连续失败次数，且不覆盖此前的成功时间。
                source_state["normal_available"] = False
                retry_normal = f"/api/feeds/{normal_feed['id']}/retry"
                for expected_failures in (1, 2):
                    failed = _json_request(base_url, retry_normal, "POST", {})
                    self.assertEqual(len(failed["result"]["errors"]), 1)
                    self.assertIn("503", failed["result"]["errors"][0]["error"])
                    self.assertEqual(failed["feed"]["status"], "failure")
                    self.assertEqual(
                        failed["feed"]["consecutive_failures"], expected_failures
                    )
                    self.assertEqual(failed["feed"]["last_success_at"], normal_success_at)
                    self.assertEqual(failed["feed"]["article_count"], 2)
                    self.assertEqual(failed["feed"]["last_success_article_count"], 2)
                self.assertIn(
                    normal_url,
                    {
                        item["url"]
                        for item in _json_request(
                            base_url, "/api/feed-health?anomalies=1"
                        )["feeds"]
                    },
                )

                # 候选地址先展示给用户确认，确认后才修改订阅源网址。
                confirm_path = f"/api/feeds/{redirect_feed['id']}/url"
                updated = _json_request(
                    base_url, confirm_path, "PUT", {"url": new_url}
                )
                self.assertEqual(updated["feed"]["url"], new_url)
                old_hits = source_state["hits"].get("/old.xml", 0)
                new_hits = source_state["hits"].get("/new.xml", 0)
                retried_redirect = _json_request(
                    base_url,
                    f"/api/feeds/{redirect_feed['id']}/retry",
                    "POST",
                    {},
                )
                self.assertEqual(retried_redirect["result"]["errors"], [])
                self.assertEqual(source_state["hits"].get("/old.xml", 0), old_hits)
                self.assertEqual(source_state["hits"].get("/new.xml", 0), new_hits + 1)
                self.assertEqual(retried_redirect["feed"]["url"], new_url)

                # CLI 在跳转目标抓取失败时展示候选地址，用户确认后更新网址。
                cli_old_url = f"{source_base}/cli-old.xml"
                cli_new_url = f"{source_base}/cli-new.xml"
                with redirect_stdout(StringIO()):
                    self.assertEqual(
                        main(["--db", str(database), "add", cli_old_url]), 0
                    )
                cli_redirect_feed = Store(database).get_feed(cli_old_url)
                self.assertIsNotNone(cli_redirect_feed)
                source_state["cli_redirect_target_available"] = False
                cli_retry_output = StringIO()
                cli_retry_errors = StringIO()

                def confirm_cli_redirect(prompt: str) -> str:
                    self.assertIn("确认将订阅地址更新为新地址", prompt)
                    current = Store(database).get_feed(cli_redirect_feed["id"])
                    self.assertEqual(current["url"], cli_old_url)
                    return "y"

                with (
                    patch("builtins.input", side_effect=confirm_cli_redirect),
                    redirect_stdout(cli_retry_output),
                    redirect_stderr(cli_retry_errors),
                ):
                    self.assertEqual(
                        main(
                            [
                                "--db",
                                str(database),
                                "health",
                                "retry",
                                cli_redirect_feed["id"],
                            ]
                        ),
                        1,
                    )
                self.assertIn(cli_new_url, cli_retry_output.getvalue())
                self.assertIn("已将订阅地址更新为", cli_retry_output.getvalue())
                self.assertIn("503", cli_retry_output.getvalue())
                cli_redirect_health = next(
                    item
                    for item in Store(database).feed_health()
                    if item["id"] == cli_redirect_feed["id"]
                )
                self.assertEqual(cli_redirect_health["url"], cli_new_url)
                self.assertEqual(cli_redirect_health["status"], "failure")

                # 失效源恢复后再次抓取会清零失败次数，健康列表即时更新。
                source_state["broken_available"] = True
                retried = _json_request(
                    base_url,
                    f"/api/feeds/{broken_feed['id']}/retry",
                    "POST",
                    {},
                )
                self.assertEqual(retried["result"]["errors"], [])
                self.assertEqual(retried["result"]["new_articles"], 2)
                self.assertEqual(len(retried["result"]["new_article_ids"]), 2)
                self.assertEqual(retried["feed"]["status"], "success")
                self.assertEqual(retried["feed"]["consecutive_failures"], 0)
                self.assertEqual(
                    {article["id"] for article in retried["articles"]},
                    set(retried["result"]["new_article_ids"]),
                )
                self.assertEqual(
                    {article["title"] for article in retried["articles"]},
                    {"今天的阅读：让本地软件更简单", "设计一份清晰的每日简报"},
                )
                self.assertEqual(
                    len(_json_request(
                        base_url,
                        "/api/articles?" + urlencode({"feed": broken_feed["id"]}),
                    )["articles"]),
                    2,
                )
                article_path = "/api/articles?" + urlencode(
                    {"feed": broken_feed["id"], "id": retried["articles"][0]["id"]}
                )
                selected_articles = _json_request(base_url, article_path)["articles"]
                self.assertEqual(
                    [article["id"] for article in selected_articles],
                    [retried["articles"][0]["id"]],
                )

                reopened = Store(database)
                succeeded_health = next(
                    item for item in reopened.feed_health() if item["id"] == broken_feed["id"]
                )
                self.assertEqual(succeeded_health["status"], "success")
                self.assertEqual(succeeded_health["article_count"], 2)
                self.assertEqual(succeeded_health["last_success_article_count"], 2)
                self.assertTrue(succeeded_health["last_fetched_at"])
                self.assertEqual(succeeded_health["consecutive_failures"], 0)
                rule = reopened.create_tag_rule({"feed_id": new_url, "tag": "重定向源"})
                self.assertEqual(rule["feed_id"], redirect_feed["id"])
                saved_articles = reopened.articles(feed_id=broken_feed["id"])
                self.assertEqual(
                    saved_articles[0]["id"], retried["result"]["new_article_ids"][0]
                )
        finally:
            if web_process is not None and web_process.poll() is None:
                web_process.terminate()
                try:
                    web_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    web_process.kill()
                    web_process.wait(timeout=5)
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
