from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]


class BilingualReadingSmokeTest(unittest.TestCase):
    def test_generate_save_and_reopen_in_running_app(self) -> None:
        translations = ["很多读者会关注以其他语言撰写的出版物。", "保存双语阅读稿后，读者可以日后继续阅读。"]

        class TranslationHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                size = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(size)
                content = json.dumps({"translations": translations}, ensure_ascii=False)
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

        translation_server = ThreadingHTTPServer(("127.0.0.1", 0), TranslationHandler)
        translation_thread = threading.Thread(target=translation_server.serve_forever, daemon=True)
        translation_thread.start()
        app_process: subprocess.Popen | None = None

        with socket.socket() as connection:
            connection.bind(("127.0.0.1", 0))
            app_port = connection.getsockname()[1]
        base_url = f"http://127.0.0.1:{app_port}"

        def request(path: str, method: str = "GET") -> tuple[int, bytes]:
            req = Request(base_url + path, data=b"{}" if method == "POST" else None,
                          headers={"Content-Type": "application/json"}, method=method)
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        def reading(method: str) -> dict:
            status, body = request(
                f"/api/articles/{article_id}/bilingual-reading", method
            )
            self.assertEqual(status, 200, body.decode("utf-8", errors="replace"))
            return json.loads(body)

        def start_app(database: Path, translation_configured: bool = True) -> subprocess.Popen:
            environment = os.environ.copy()
            environment["FEEDLOOM_API_BASE"] = (
                f"http://127.0.0.1:{translation_server.server_port}/v1"
            )
            if translation_configured:
                environment["FEEDLOOM_TRANSLATION_MODEL"] = "local-demo"
            else:
                environment.pop("FEEDLOOM_TRANSLATION_MODEL", None)
            environment.pop("FEEDLOOM_API_KEY", None)
            return subprocess.Popen(
                [
                    sys.executable, "-u", "-m", "feedloom", "--db", str(database),
                    "web", "--host", "127.0.0.1", "--port", str(app_port),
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

        try:
            with TemporaryDirectory(prefix=".feedloom-bilingual-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                store = Store(database)
                feed = store.add_feed("https://sample.example/feed.xml", "双语阅读样例")
                original_paragraphs = [
                    "Many readers follow publications written in another language.",
                    "Saved bilingual copies make it possible to return later.",
                ]
                store.save_feed(
                    feed["id"],
                    feed["title"],
                    feed["url"],
                    [{"title": "A sample article", "link": "https://sample.example/article"}],
                )
                article = store.articles(limit=None)[0]
                article_id = article["id"]
                store.save_fulltext(
                    article_id,
                    article["title"],
                    "".join(f"<p>{paragraph}</p>" for paragraph in original_paragraphs),
                    "\n\n".join(original_paragraphs),
                )

                app_process = start_app(database)
                deadline = time.monotonic() + 10
                while True:
                    if app_process.poll() is not None:
                        self.fail("Feedloom 网页进程提前退出")
                    try:
                        status, page = request("/")
                        if status == 200:
                            break
                    except URLError:
                        if time.monotonic() >= deadline:
                            self.fail("等待 Feedloom 网页服务启动超时")
                        time.sleep(0.05)
                self.assertIn("生成并保存双语稿".encode(), page)
                self.assertIn("打开已保存双语稿".encode(), page)
                listed = json.loads(request("/api/articles")[1])["articles"]
                self.assertEqual(listed[0]["id"], article_id)

                generated_response = reading("POST")
                self.assertTrue(generated_response["ok"], generated_response["message"])
                generated = generated_response["reading"]
                self.assertEqual(
                    [(item["original"], item["translation"]) for item in generated["paragraphs"]],
                    list(zip(original_paragraphs, translations)),
                )
                self.assertEqual(reading("GET")["reading"]["paragraphs"], generated["paragraphs"])
                stop_app(app_process)
                # 已保存的双语稿应在没有翻译配置时继续可读；新生成请求要说明如何启用翻译。
                app_process = start_app(database, translation_configured=False)
                deadline = time.monotonic() + 10
                while True:
                    if app_process.poll() is not None:
                        self.fail("Feedloom 网页进程重启后提前退出")
                    try:
                        status, _ = request("/")
                        if status == 200:
                            break
                    except URLError:
                        if time.monotonic() >= deadline:
                            self.fail("等待 Feedloom 重启后网页服务超时")
                        time.sleep(0.05)
                self.assertEqual(reading("GET")["reading"]["paragraphs"], generated["paragraphs"])
                unavailable = reading("POST")
                self.assertFalse(unavailable["ok"])
                self.assertIn("FEEDLOOM_TRANSLATION_MODEL", unavailable["message"])
                self.assertEqual(reading("GET")["reading"]["paragraphs"], generated["paragraphs"])
        finally:
            if app_process is not None:
                stop_app(app_process)
            translation_server.shutdown()
            translation_server.server_close()
            translation_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
