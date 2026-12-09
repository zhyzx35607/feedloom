from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from feedloom.fulltext_reading import extract_article, fetch_and_save
from feedloom.store import Store


ARTICLE_HTML = """<!doctype html><html><head><title>网页标题</title></head><body>
<nav>站点导航，不应进入正文</nav><main><h1>公开文章标题</h1>
<p>这是一段原创文章正文，提供足够完整的文字供阅读器识别，并且保留中文段落内容。</p>
<p>行内空白应保留为中文，句前<strong>加粗内容</strong>句后仍需连贯。</p>
<div class="ad-slot"><p>广告样式区块不应进入正文。</p></div>
<p>这是第二段文章内容，说明页面结构中的导航和广告不会混入已保存的离线正文。</p>
<ul><li>第一项</li><li>第二项</li></ul>
</main></body></html>"""


class ArticleHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/blocked":
            self.send_error(403)
            return
        if self.path == "/redirect-private":
            self.send_response(302)
            self.send_header(
                "Location", f"http://127.0.0.1:{self.server.server_port + 1}/private"
            )
            self.end_headers()
            return
        body = ARTICLE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


class FulltextReadingTest(unittest.TestCase):
    def test_legacy_charset_and_navigation_login_notice(self) -> None:
        page = """<!doctype html><html><head><meta charset="gbk"><title>公开文章</title></head><body>
        <nav>请登录继续阅读其他会员文章</nav><main><h1>编码正常的文章标题</h1>
        <p>这是一段使用 GBK 编码的公开文章正文，长度足够供 Feedloom 识别，页面导航中的登录提示不应阻止正文提取。</p>
        <p>第二段内容用于确认提取结果仍保留文章的完整段落结构和中文文字。</p>
        </main></body></html>"""
        extracted = extract_article(page.encode("gbk"))

        self.assertEqual(extracted["title"], "编码正常的文章标题")
        self.assertIn("第二段内容", extracted["text"])
        self.assertNotIn("请登录继续阅读", extracted["text"])

    def test_public_article_is_cleaned_cached_and_summary_survives_failure(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), ArticleHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "feedloom.json"
            store = Store(db_path)
            feed = store.add_feed(f"http://127.0.0.1:{server.server_port}/feed")
            store.save_feed(feed["id"], "本地原创订阅", "", [
                {"title": "摘要标题", "link": f"http://127.0.0.1:{server.server_port}/article", "summary": "只有几句话的原订阅摘要", "content": ""},
                {"title": "受限文章", "link": f"http://127.0.0.1:{server.server_port}/blocked", "summary": "失败后仍保留的原摘要", "content": ""},
                {"title": "内网跳转", "link": f"http://127.0.0.1:{server.server_port}/redirect-private", "summary": "内网跳转失败后保留摘要", "content": ""},
            ])
            articles = {item["title"]: item for item in store.articles()}
            denied = fetch_and_save(store, articles["摘要标题"]["id"])
            self.assertFalse(denied["ok"])
            self.assertIn("仅能获取公网网页", denied["message"])
            allowed_origin = ("127.0.0.1", server.server_port)
            fetched = fetch_and_save(
                store, articles["摘要标题"]["id"], _allowed_local_origin=allowed_origin
            )
            self.assertTrue(fetched["ok"])
            self.assertEqual(fetched["article"]["fulltext_title"], "公开文章标题")
            self.assertIn("<h1>公开文章标题</h1>", fetched["article"]["fulltext_html"])
            self.assertIn("句前<strong>加粗内容</strong>句后", fetched["article"]["fulltext_html"])
            self.assertEqual(fetched["article"]["fulltext_html"].count("<li>"), 2)
            self.assertIn("<ul>", fetched["article"]["fulltext_html"])
            self.assertNotIn("站点导航", fetched["article"]["fulltext_text"])
            self.assertNotIn("广告样式区块", fetched["article"]["fulltext_text"])
            self.assertEqual(fetched["article"]["summary"], "只有几句话的原订阅摘要")

            failed = fetch_and_save(
                store, articles["受限文章"]["id"], _allowed_local_origin=allowed_origin
            )
            self.assertFalse(failed["ok"])
            self.assertIn("原站要求登录或限制了访问", failed["message"])
            self.assertEqual(failed["article"]["summary"], "失败后仍保留的原摘要")
            blocked_redirect = fetch_and_save(
                store, articles["内网跳转"]["id"], _allowed_local_origin=allowed_origin
            )
            self.assertFalse(blocked_redirect["ok"])
            self.assertIn("仅能获取公网网页", blocked_redirect["message"])
            self.assertEqual(blocked_redirect["article"]["summary"], "内网跳转失败后保留摘要")
            article_id = articles["摘要标题"]["id"]
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            reopened = Store(db_path).get_article(article_id)
            self.assertIn("第二段文章内容", reopened["fulltext_text"])
            self.assertIn("只有几句话的原订阅摘要", reopened["summary"])


if __name__ == "__main__":
    unittest.main()
