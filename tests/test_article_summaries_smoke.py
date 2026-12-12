from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


class ArticleSummariesSmokeTest(unittest.TestCase):
    def test_rss_fulltext_summary_persistence_regeneration_and_failure_fallback(self) -> None:
        model_calls: list[dict] = []
        model_user_agents: list[str] = []
        model_lock = threading.Lock()
        block_model_call = threading.Event()
        model_call_started = threading.Event()
        release_model_call = threading.Event()
        first_result = {
            "key_points": [
                "订阅源可以用本地抓取减少对原站布局的依赖。",
                "正文提取后可供离线阅读和快速判断。",
                "摘要卡片应保留文章链接并展示预计阅读时间。",
            ],
            "suitable_for": "希望改善订阅阅读流程的产品和工程团队",
            "reading_minutes": 3,
        }
        second_result = {
            "key_points": [
                "重新生成会覆盖同一篇文章的旧摘要。",
                "摘要保存在文章记录中，重启后仍可查看。",
                "模型不可用时仍可继续打开原文并保留阅读状态。",
                "阅读时间帮助读者快速安排文章。",
            ],
            "suitable_for": "需要判断文章价值的订阅用户",
            "reading_minutes": 4,
        }

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path == "/feed.xml":
                    body = f'''<?xml version="1.0" encoding="UTF-8"?>
                    <rss version="2.0"><channel><title>Feedloom 摘要冒烟源</title>
                    <link>http://127.0.0.1:{self.server.server_port}/</link>
                    <item><title>让订阅文章更容易判断</title>
                    <link>http://127.0.0.1:{self.server.server_port}/article/summary</link>
                    <description>这是一段订阅源简短导语。</description></item>
                    </channel></rss>'''.encode("utf-8")
                    content_type = "application/rss+xml; charset=utf-8"
                elif self.path == "/article/summary":
                    body = '''<!doctype html><html><head><title>让订阅文章更容易判断</title></head>
                    <body><main><article><h1>让订阅文章更容易判断</h1>
                    <p>Feedloom 会从订阅源获取文章，并尝试提取原站正文。读者可以在网页中查看提取结果，也可以保留文章原始链接继续访问原站。</p>
                    <p>对于较长的文章，中文摘要卡片列出关键要点、适合人群和预计阅读时间。读者可以先用这些信息判断是否值得完整阅读。</p>
                    <p>摘要与文章绑定，支持重新生成和删除。即使模型服务暂时不可用，已保存的阅读状态、文章正文和原文链接仍保持可用。</p>
                    </article></main></body></html>'''.encode("utf-8")
                    content_type = "text/html; charset=utf-8"
                else:
                    body = b"not found"
                    content_type = "text/plain; charset=utf-8"
                    self.send_response(404)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        class ModelHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - OpenAI-compatible local model endpoint
                size = int(self.headers.get("Content-Length", "0"))
                request_data = json.loads(self.rfile.read(size).decode("utf-8"))
                with model_lock:
                    index = len(model_calls)
                    model_calls.append(request_data)
                    model_user_agents.append(self.headers.get("User-Agent", ""))
                if block_model_call.is_set():
                    model_call_started.set()
                    release_model_call.wait(timeout=15)
                result = first_result if index == 0 else second_result
                content = json.dumps(result, ensure_ascii=False)
                body = json.dumps(
                    {"choices": [{"message": {"content": content}}]},
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        model_server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
        model_thread.start()
        app_process: subprocess.Popen | None = None
        base_url = f"http://127.0.0.1:{_free_port()}"

        def request(path: str, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"Content-Type": "application/json"} if data is not None else {}
            req = Request(base_url + path, data=data, headers=headers, method=method)
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        def start_app(database: Path, summary_configured: bool = True) -> subprocess.Popen:
            environment = os.environ.copy()
            environment["FEEDLOOM_API_BASE"] = f"http://127.0.0.1:{model_server.server_port}/v1"
            environment["FEEDLOOM_SUMMARY_MODEL"] = "local-summary-smoke"
            environment.pop("FEEDLOOM_API_KEY", None)
            if not summary_configured:
                environment.pop("FEEDLOOM_SUMMARY_MODEL", None)
            port = int(base_url.rsplit(":", 1)[1])
            return subprocess.Popen(
                [
                    sys.executable, "-u", "-c",
                    "from feedloom.web import serve; import sys; serve("
                    "host='127.0.0.1', port=int(sys.argv[1]), db_path=sys.argv[2], "
                    "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))",
                    str(port), str(database), str(source_server.server_port),
                ],
                cwd=ROOT,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        def stop_app(process: subprocess.Popen) -> None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

        def wait_for_app(process: subprocess.Popen) -> None:
            deadline = time.monotonic() + 15
            last_error: OSError | URLError | None = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    self.fail(f"Feedloom 网页进程提前退出，状态码：{process.returncode}")
                try:
                    status, _body = request("/")
                    if status == 200:
                        return
                except (OSError, URLError) as exc:
                    last_error = exc
                time.sleep(0.1)
            self.fail(f"Feedloom 网页进程未能启动：{last_error}")

        try:
            with tempfile.TemporaryDirectory(
                prefix="feedloom-summary-", dir=os.environ.get("TMPDIR")
            ) as directory:
                database = Path(directory) / "feedloom.json"
                feed_url = f"http://127.0.0.1:{source_server.server_port}/feed.xml"
                for command in (("add", feed_url), ("update",)):
                    subprocess.run(
                        [sys.executable, "-m", "feedloom", "--db", str(database), *command],
                        cwd=ROOT,
                        check=True,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                    )

                app_process = start_app(database)
                wait_for_app(app_process)
                status, body = request("/api/articles")
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                article = json.loads(body)["articles"][0]
                article_id = article["id"]
                self.assertEqual(article["summary"], "这是一段订阅源简短导语。")
                self.assertIsNone(article.get("article_summary"))
                original_link = article["link"]

                status, body = request(f"/api/articles/{article_id}/fulltext", "POST", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                extracted = json.loads(body)["article"]
                self.assertIn("预计阅读时间", extracted["fulltext_text"])
                self.assertEqual(extracted["link"], original_link)

                status, body = request(f"/api/articles/{article_id}/summary", "POST", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                first = json.loads(body)["summary"]
                self.assertEqual(first["article_id"], article_id)
                self.assertEqual(len(first["key_points"]), 3)
                self.assertIsInstance(first["reading_minutes"], int)
                self.assertGreater(first["reading_minutes"], 0)
                self.assertIn("产品和工程团队", first["suitable_for"])
                self.assertEqual(len(model_calls), 1)
                self.assertEqual(model_user_agents, ["Feedloom/1.0"])
                self.assertIn("Feedloom 会从订阅源获取文章", json.dumps(model_calls[0], ensure_ascii=False))

                status, body = request(f"/api/articles/{article_id}/summary", "POST", {})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                regenerated = json.loads(body)["summary"]
                self.assertEqual(regenerated["key_points"], second_result["key_points"])
                self.assertEqual(regenerated["reading_minutes"], first["reading_minutes"])
                self.assertEqual(len(model_calls), 2)
                self.assertEqual(model_user_agents, ["Feedloom/1.0"] * 2)
                status, body = request(f"/api/articles/{article_id}/summary")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["summary"], regenerated)

                status, body = request("/api/digest/read", "POST", {"article_id": article_id})
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                stop_app(app_process)
                app_process = start_app(database, summary_configured=False)
                wait_for_app(app_process)

                status, body = request(f"/api/articles/{article_id}/summary")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["summary"], regenerated)
                status, body = request(f"/api/articles/{article_id}/summary", "POST", {})
                self.assertEqual(status, 400, body.decode("utf-8", errors="replace"))
                self.assertIn("FEEDLOOM_SUMMARY_MODEL", body.decode("utf-8"))
                stop_app(app_process)
                app_process = start_app(database)
                wait_for_app(app_process)

                status, body = request("/api/articles?read=read")
                self.assertEqual(status, 200)
                read_article = json.loads(body)["articles"][0]
                self.assertTrue(read_article["read_at"])
                self.assertEqual(read_article["link"], original_link)
                self.assertEqual(read_article["article_summary"], regenerated)
                with urlopen(original_link, timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn("原始链接", response.read().decode("utf-8"))
                page = request("/")[1].decode("utf-8")
                self.assertIn("回到原文", page)
                self.assertIn("文章摘要", page)

                status, body = request(f"/api/articles/{article_id}/summary", "DELETE")
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                status, body = request(f"/api/articles/{article_id}/summary")
                self.assertEqual(status, 200)
                self.assertIsNone(json.loads(body)["summary"])
                block_model_call.set()
                in_flight_result: list[tuple[int, bytes]] = []
                generation_thread = threading.Thread(
                    target=lambda: in_flight_result.append(
                        request(f"/api/articles/{article_id}/summary", "POST", {})
                    )
                )
                generation_thread.start()
                self.assertTrue(model_call_started.wait(timeout=5), "摘要请求没有到达模型服务")
                status, body = request(f"/api/articles/{article_id}/summary", "DELETE")
                self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
                release_model_call.set()
                generation_thread.join(timeout=5)
                self.assertFalse(generation_thread.is_alive(), "摘要生成请求未能结束")
                self.assertEqual(in_flight_result[0][0], 200)
                self.assertIsNone(json.loads(in_flight_result[0][1])["summary"])
                status, body = request(f"/api/articles/{article_id}/summary")
                self.assertEqual(status, 200)
                self.assertIsNone(json.loads(body)["summary"])
                status, body = request("/api/articles?read=read")
                self.assertEqual(status, 200)
                article_after_delete = json.loads(body)["articles"][0]
                self.assertTrue(article_after_delete["read_at"])
                self.assertEqual(article_after_delete["link"], original_link)
                saved_data = json.loads(database.read_text(encoding="utf-8"))
                self.assertEqual(saved_data.get("article_summary_generations", {}), {})
        finally:
            release_model_call.set()
            if app_process is not None:
                stop_app(app_process)
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)
            model_server.shutdown()
            model_server.server_close()
            model_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
