from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.request import Request, urlopen
import unittest
from urllib.parse import urlencode

from feedloom.smoke import _free_port, _request, _stop_web, _wait_for_web


ROOT = Path(__file__).resolve().parents[1]


class NewsletterExportSmokeTest(unittest.TestCase):
    def test_filter_preview_and_download_newsletter_from_real_articles(self) -> None:
        sample = (ROOT / "examples" / "sample-feed.xml").read_bytes()

        class SourceHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(sample)))
                self.end_headers()
                self.wfile.write(sample)

            def log_message(self, *_args: object) -> None:
                pass

        source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
        source_thread = threading.Thread(target=source_server.serve_forever, daemon=True)
        source_thread.start()
        source = f"http://127.0.0.1:{source_server.server_port}"
        environment = {**os.environ, "FEEDLOOM_SUMMARY_MODEL": ""}
        try:
            with tempfile.TemporaryDirectory(prefix=".feedloom-newsletter-", dir=ROOT) as directory:
                database = Path(directory) / "feedloom.json"
                opml = Path(directory) / "subscriptions.opml"
                opml.write_text(
                    '<opml version="2.0"><body><outline text="样例">'
                    f'<outline type="rss" text="样例订阅" xmlUrl="{source}/sample.xml" />'
                    "</outline></body></opml>",
                    encoding="utf-8",
                )

                def run_cli(*arguments: str) -> None:
                    result = subprocess.run(
                        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
                        cwd=ROOT,
                        env=environment,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)

                run_cli("import-opml", str(opml), "--yes")
                run_cli("update")

                base = f"http://127.0.0.1:{_free_port()}"
                process = subprocess.Popen(
                    [sys.executable, "-m", "feedloom", "--db", str(database), "web",
                     "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1]],
                    cwd=ROOT,
                    env=environment,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                try:
                    _wait_for_web(process, base)
                    page = _request(base).decode("utf-8")
                    for control in (
                        "articleDateFilter", "tagFilter", "newsletterTitle",
                        "generateNewsletterBtn", "downloadNewsletterHtml", "downloadNewsletterText",
                    ):
                        self.assertIn(f'id="{control}"', page)

                    def api(path: str, payload: dict | None = None) -> dict:
                        body = _request(
                            base + path,
                            "POST" if payload is not None else "GET",
                            payload,
                        )
                        return json.loads(body.decode("utf-8"))

                    feed = api("/api/feeds")["feeds"][0]
                    rule = api("/api/tag-rules", {
                        "name": "精选文章", "feed_id": feed["id"],
                        "keyword": "本地软件", "fields": ["title"], "tag": "精选",
                    })["rule"]
                    api(f"/api/tag-rules/{rule['id']}/apply", {})

                    filtered = api("/api/articles?" + urlencode({
                        "date": "2026-12-08", "tag": "精选",
                    }))
                    self.assertEqual(len(filtered["articles"]), 1)
                    article = filtered["articles"][0]
                    title = "今天的阅读：让本地软件更简单"
                    link = "https://example.com/local-first"
                    self.assertEqual(article["title"], title)

                    payload = {"title": "本周阅读简报", "article_ids": [article["id"]]}
                    preview = api("/api/newsletter", payload)
                    for output in (preview["html"], preview["text"]):
                        self.assertIn("本周阅读简报", output)
                        self.assertIn(title, output)
                        self.assertIn("Feedloom 本地示例", output)
                        self.assertIn(link, output)

                    for output_type, filename, content_type in (
                        ("html", "feedloom-newsletter.html", "text/html"),
                        ("text", "feedloom-newsletter.txt", "text/plain"),
                    ):
                        request = Request(
                            base + f"/api/newsletter/download/{output_type}",
                            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urlopen(request, timeout=3) as response:
                            downloaded = response.read().decode("utf-8")
                            self.assertIn(filename, response.headers["Content-Disposition"])
                            self.assertIn(content_type, response.headers["Content-Type"])
                        self.assertIn(title, downloaded)
                        self.assertIn(link, downloaded)
                finally:
                    _stop_web(process)
        finally:
            source_server.shutdown()
            source_server.server_close()
            source_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
