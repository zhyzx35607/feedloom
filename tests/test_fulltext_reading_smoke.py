from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).parents[1]


def _request(url: str, method: str = "GET", payload: dict | None = None) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(url, data=data, headers=headers, method=method)
    with urlopen(request, timeout=3) as response:
        return response.read()


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


class FulltextReadingSmokeTest(unittest.TestCase):
    def test_fetch_fallback_and_offline_reading_after_restart(self) -> None:
        article_html = """<!doctype html><html><head><title>公开网页样例</title></head><body>
        <nav>频道导航不应进入正文</nav><div class="ad-banner">广告样式区块不应进入正文</div>
        <main><article><h1>原创文章标题</h1>
        <p>这是第一段原创正文，用来验证 Feedloom 能够从公开网页中提取文章内容，而不是只展示订阅源提供的简短摘要。</p>
        <p>这是第二段正文，保留了文章的基础段落排版。读者获取后可以在 Feedloom 内继续阅读，也可以下次离线打开。</p>
        <div class="sponsored">推广内容不应进入正文</div>
        <p>文章最后一段用于确认提取范围完整，同时不会把原站导航、广告或推广区域混入正文。</p>
        </article></main><footer>页脚链接不应进入正文</footer></body></html>""".encode()
        feed_server: ThreadingHTTPServer | None = None
        feed_thread: threading.Thread | None = None
        web_process: subprocess.Popen | None = None

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path == "/feed.xml":
                    body = f"""<?xml version="1.0" encoding="UTF-8"?>
                    <rss version="2.0"><channel><title>本地原创样例</title>
                    <link>http://127.0.0.1:{self.server.server_port}/</link>
                    <item><title>摘要文章一</title><link>http://127.0.0.1:{self.server.server_port}/article/clean</link>
                    <description>这是订阅只提供的短摘要。</description></item>
                    <item><title>摘要文章二</title><link>http://127.0.0.1:{self.server.server_port}/article/missing</link>
                    <description>获取失败时仍然保留这段短摘要。</description></item>
                    </channel></rss>""".encode("utf-8")
                    content_type = "application/rss+xml; charset=utf-8"
                elif self.path == "/article/clean":
                    body = article_html
                    content_type = "text/html; charset=utf-8"
                else:
                    body = "找不到网页".encode()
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

        def start_web(db_path: Path, port: int, source_port: int) -> subprocess.Popen:
            return subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-c",
                    "from feedloom.web import serve; import sys; serve("
                    "host='127.0.0.1', port=int(sys.argv[1]), db_path=sys.argv[2], "
                    "_allowed_local_origin=('127.0.0.1', int(sys.argv[3])))",
                    str(port),
                    str(db_path),
                    str(source_port),
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        def stop_web(process: subprocess.Popen) -> None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

        def wait_for_web(process: subprocess.Popen, base_url: str) -> None:
            deadline = time.monotonic() + 15
            last_error: OSError | URLError | None = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    self.fail(f"Feedloom 网页进程提前退出，状态码：{process.returncode}")
                try:
                    _request(base_url)
                    return
                except (OSError, URLError) as exc:
                    last_error = exc
                    time.sleep(0.1)
            self.fail(f"Feedloom 网页进程未能启动：{last_error}")

        try:
            feed_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
            source_port = feed_server.server_port
            feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
            feed_thread.start()
            with tempfile.TemporaryDirectory(prefix=".feedloom-fulltext-", dir=ROOT) as directory:
                db_path = Path(directory) / "feedloom.json"
                feed_url = f"http://127.0.0.1:{source_port}/feed.xml"
                for command in (("add", feed_url), ("update",)):
                    subprocess.run(
                        [sys.executable, "-m", "feedloom", "--db", str(db_path), *command],
                        cwd=ROOT,
                        check=True,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                    )

                port = _free_port()
                base_url = f"http://127.0.0.1:{port}"
                web_process = start_web(db_path, port, source_port)
                wait_for_web(web_process, base_url)
                page = _request(base_url).decode("utf-8")
                self.assertIn("文章详情", page)
                self.assertIn("获取全文", page)
                self.assertIn("重新获取全文", page)
                self.assertIn("阅读订阅内容", page)
                self.assertIn("阅读提取全文", page)
                self.assertIn("订阅文章", page)
                self.assertIn("摘录", page)
                self.assertIn("保存摘录", page)
                self.assertIn("回到原文", page)
                self.assertIn("window.openHighlight", page)
                self.assertIn("scrollIntoView", page)

                articles = json.loads(_request(base_url + "/api/articles"))["articles"]
                by_title = {article["title"]: article for article in articles}
                clean = by_title["摘要文章一"]
                missing = by_title["摘要文章二"]
                self.assertEqual(clean["summary"], "这是订阅只提供的短摘要。")
                self.assertEqual(missing["summary"], "获取失败时仍然保留这段短摘要。")

                extracted = json.loads(_request(
                    base_url + f"/api/articles/{clean['id']}/fulltext", "POST", {}
                ))
                self.assertTrue(extracted["ok"], extracted["message"])
                saved = extracted["article"]
                self.assertEqual(saved["fulltext_title"], "原创文章标题")
                self.assertEqual(saved["link"], clean["link"])
                self.assertEqual(saved["summary"], clean["summary"])
                for excluded in ("频道导航不应进入正文", "广告样式区块不应进入正文", "推广内容不应进入正文", "页脚链接不应进入正文"):
                    self.assertNotIn(excluded, saved["fulltext_text"])
                    self.assertNotIn(excluded, saved["fulltext_html"])
                self.assertIn("第二段正文", saved["fulltext_text"])
                self.assertIn("<p>", saved["fulltext_html"])

                quote = "第二段正文，保留了文章的基础段落排版。"
                start_offset = saved["fulltext_text"].index(quote)
                highlight_response = json.loads(_request(
                    base_url + f"/api/articles/{clean['id']}/highlights",
                    "POST",
                    {
                        "quote": quote,
                        "note": "初次备注",
                        "start_offset": start_offset,
                        "end_offset": start_offset + len(quote),
                    },
                ))
                highlight = highlight_response["highlight"]
                self.assertEqual(highlight["article_id"], clean["id"])
                self.assertEqual(highlight["start_offset"], start_offset)
                self.assertEqual(highlight["end_offset"], start_offset + len(quote))
                updated = json.loads(_request(
                    base_url + f"/api/highlights/{highlight['id']}",
                    "PUT",
                    {"note": "重启后继续阅读"},
                ))["highlight"]
                self.assertEqual(updated["note"], "重启后继续阅读")
                filtered = json.loads(_request(
                    base_url + "/api/highlights?" + urlencode({"q": "继续阅读"})
                ))["highlights"]
                self.assertEqual([item["id"] for item in filtered], [highlight["id"]])
                for_article = json.loads(_request(
                    base_url + "/api/highlights?" + urlencode({"article_id": clean["id"]})
                ))["highlights"]
                self.assertEqual([item["id"] for item in for_article], [highlight["id"]])

                failed = json.loads(_request(
                    base_url + f"/api/articles/{missing['id']}/fulltext", "POST", {}
                ))
                self.assertFalse(failed["ok"])
                self.assertIn("摘要仍可阅读", failed["message"])
                self.assertEqual(failed["article"]["summary"], missing["summary"])

                feed_server.shutdown()
                feed_server.server_close()
                feed_thread.join(timeout=2)
                feed_server = None
                stop_web(web_process)
                web_process = start_web(db_path, port, source_port)
                wait_for_web(web_process, base_url)
                persisted = json.loads(_request(base_url + "/api/articles"))["articles"]
                offline = next(article for article in persisted if article["id"] == clean["id"])
                self.assertEqual(offline["fulltext_text"], saved["fulltext_text"])
                self.assertEqual(offline["fulltext_html"], saved["fulltext_html"])
                self.assertEqual(offline["summary"], clean["summary"])
                self.assertEqual(offline["link"], clean["link"])
                restored_highlights = json.loads(_request(
                    base_url + "/api/highlights?" + urlencode({"q": "继续阅读"})
                ))["highlights"]
                restored = next(item for item in restored_highlights if item["id"] == highlight["id"])
                self.assertEqual(restored["article_id"], clean["id"])
                self.assertEqual(restored["note"], "重启后继续阅读")
                self.assertEqual(restored["quote"], quote)
                self.assertEqual(restored["start_offset"], start_offset)
                self.assertEqual(restored["end_offset"], start_offset + len(quote))
                self.assertEqual(restored["link"], clean["link"])
                self.assertTrue(json.loads(_request(
                    base_url + f"/api/highlights/{highlight['id']}", "DELETE"
                ))["ok"])
                self.assertEqual(
                    json.loads(_request(base_url + "/api/highlights"))["highlights"], []
                )
                fallback = next(article for article in persisted if article["id"] == missing["id"])
                self.assertEqual(fallback["summary"], missing["summary"])
        finally:
            if web_process is not None:
                stop_web(web_process)
            if feed_server is not None:
                feed_server.shutdown()
                feed_server.server_close()
            if feed_thread is not None:
                feed_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
