"""离线端到端冒烟：使用仓库样例，经本机 HTTP 抓取并实际写入临时数据库。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import tempfile
from pathlib import Path

from .briefing import generate_briefing
from .feeds import refresh
from .store import Store


def run_smoke() -> None:
    sample = Path(__file__).resolve().parent.parent / "examples" / "sample-feed.xml"
    if not sample.is_file():
        raise RuntimeError(f"找不到本地样例订阅：{sample}")
    payload = sample.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="feedloom-smoke-") as directory:
            db_path = Path(directory) / "feedloom.json"
            markdown_path = Path(directory) / "briefing.md"
            store = Store(db_path)
            store.add_feed(f"http://127.0.0.1:{server.server_port}/sample-feed.xml")
            result = refresh(store)
            articles = store.articles()
            if not articles:
                raise RuntimeError(f"本地订阅没有抓取到文章：{result}")
            markdown = generate_briefing(store)
            if not markdown.strip() or not any(article.get("title", "") in markdown for article in articles):
                raise RuntimeError("生成的简报未包含抓取到的文章标题")
            markdown_path.write_text(markdown, encoding="utf-8")
            exported = markdown_path.read_text(encoding="utf-8")
            if exported != markdown:
                raise RuntimeError("Markdown 导出内容与简报不一致")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
