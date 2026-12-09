from __future__ import annotations

import threading
import unittest
from contextlib import redirect_stdout
from io import StringIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from feedloom.briefing import generate_briefing
from feedloom.cli import main
from feedloom.feeds import parse_feed
from feedloom.store import Store


SAMPLE_FEED = Path(__file__).parents[1] / "examples" / "sample-feed.xml"


class SampleFeedHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = SAMPLE_FEED.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


class LocalWorkflowTest(unittest.TestCase):
    def test_atom_xhtml_content_is_readable(self) -> None:
        atom = '''<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>本地 Atom</title>
          <entry>
            <title>Atom 正文测试</title>
            <link href="https://example.com/atom" />
            <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">
              这是一篇嵌套 XHTML Atom 正文。
            </div></content>
          </entry>
        </feed>'''.encode("utf-8")
        _title, _site_url, articles = parse_feed(atom, "https://example.com/feed.xml")
        self.assertEqual(articles[0]["content"], "这是一篇嵌套 XHTML Atom 正文。")

    def test_fetch_search_briefing_and_markdown_export(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), SampleFeedHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/feed.xml"
            with TemporaryDirectory() as directory:
                db_path = Path(directory) / "subscriptions.json"
                output = StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main(["--db", str(db_path), "add", url]), 0)
                    self.assertEqual(main(["--db", str(db_path), "update"]), 0)
                    self.assertEqual(
                        main(["--db", str(db_path), "articles", "--search", "值得阅读"]), 0
                    )

                self.assertIn("添加", output.getvalue())
                self.assertIn("获取 2 篇文章", output.getvalue())
                self.assertIn("值得阅读", output.getvalue())
                store = Store(db_path)
                feed = store.feeds()[0]

                articles = store.articles(feed_id=feed["id"])
                self.assertEqual(len(articles), 2)
                self.assertEqual(articles[0]["title"], "今天的阅读：让本地软件更简单")
                self.assertEqual(len(store.articles(query="值得阅读")), 1)

                markdown = generate_briefing(store)
                self.assertIn("Feedloom 本地示例", markdown)
                self.assertIn("https://example.com/local-first", markdown)
                markdown_path = Path(directory) / "briefing.md"
                with redirect_stdout(StringIO()):
                    self.assertEqual(
                        main(["--db", str(db_path), "brief", "--output", str(markdown_path)]), 0
                    )
                self.assertEqual(markdown_path.read_text(encoding="utf-8"), markdown)
                with redirect_stdout(StringIO()):
                    self.assertEqual(main(["--db", str(db_path), "remove", url]), 0)
                self.assertEqual(Store(db_path).feeds(), [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
