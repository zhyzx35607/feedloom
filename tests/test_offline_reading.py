from __future__ import annotations

import base64
from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from feedloom.offline_reading import (
    export_from_store,
    generate_html,
)
from feedloom.smoke import _free_port, _start_web, _stop_web, _wait_for_web
from feedloom.store import Store


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB9sAAAAASUVORK5CYII="
)


class ReadingDocument(HTMLParser):
    def __init__(self, payload: bytes):
        super().__init__(convert_charrefs=True)
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.title = ""
        self.toc: list[dict[str, str]] = []
        self.chapters: list[dict[str, str]] = []
        self._in_title = False
        self._in_nav = False
        self._in_heading = False
        self._toc_link: dict[str, str] | None = None
        self._chapter: dict[str, str] | None = None
        self.feed(payload.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        self.elements.append((tag, values))
        if tag == "title":
            self._in_title = True
        elif tag == "nav":
            self._in_nav = True
        elif tag == "article":
            self._chapter = {"id": values.get("id") or "", "title": "", "text": ""}
            self.chapters.append(self._chapter)
        elif tag == "h2" and self._chapter is not None and not self._chapter["title"]:
            self._in_heading = True
        elif tag == "a" and self._in_nav:
            self._toc_link = {"href": values.get("href") or "", "text": ""}
            self.toc.append(self._toc_link)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._toc_link is not None:
            self._toc_link["text"] += data
        if self._chapter is not None:
            self._chapter["text"] += data
            if self._in_heading:
                self._chapter["title"] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "nav":
            self._in_nav = False
        elif tag == "a":
            self._toc_link = None
        elif tag == "h2":
            self._in_heading = False
        elif tag == "article":
            self._chapter = None


def saved_articles(directory: Path) -> tuple[Store, dict[str, dict]]:
    store = Store(directory / "feedloom.json")
    first_feed = store.add_feed("https://example.com/feed.xml", "科技 & 深读")
    store.save_feed(first_feed["id"], "科技 & 深读", "https://example.com/", [
        {"title": "全文甲", "link": "https://example.com/a?one=1&two=2",
         "summary": "不应覆盖全文的摘要甲", "author": "作者甲", "published": "2026-12-01"},
        {"title": "摘要乙", "link": "https://example.com/b", "summary": "仅保存的摘要乙正文。",
         "author": "作者乙", "published": "2026-12-02"},
        {"title": "未选文章丁", "link": "https://example.com/d", "content": "未选文章独有正文。"},
    ])
    second_feed = store.add_feed("https://other.example/feed.xml", "文学订阅")
    store.save_feed(second_feed["id"], "文学订阅", "https://other.example/", [
        {"title": "订阅正文丙", "link": "https://other.example/c", "summary": "不应覆盖订阅正文的摘要丙",
         "content_html": "<p>已保存的订阅正文丙。</p>", "content": "已保存的订阅正文丙。",
         "author": "作者丙", "published": "2026-12-03"},
    ])
    articles = {article["title"]: article for article in store.articles()}
    store.save_fulltext(
        articles["全文甲"]["id"], "全文甲", "<p>已保存的完整中文正文甲。</p>", "已保存的完整中文正文甲。",
    )
    store.mark_article_read(articles["全文甲"]["id"])
    store.toggle_article_favorite(articles["订阅正文丙"]["id"])
    return store, {title: store.get_article(article["id"]) for title, article in articles.items()}


class OfflineReadingTest(unittest.TestCase):
    def test_store_export_keeps_cross_feed_order_metadata_and_selection(self) -> None:
        with TemporaryDirectory(prefix="feedloom-offline-", dir=os.environ.get("TMPDIR")) as temporary:
            store, articles = saved_articles(Path(temporary))
            ordered = [articles[title] for title in ("订阅正文丙", "全文甲", "摘要乙")]
            before = store.path.read_bytes()
            with patch("socket.socket.connect", side_effect=AssertionError("离线导出不应访问网络")):
                payload = export_from_store(
                    store, [article["id"] for article in ordered], "慢慢读 · 离线精选",
                )
            self.assertIsInstance(payload, bytes)
            document = ReadingDocument(payload)
            self.assertEqual(document.title, "慢慢读 · 离线精选")
            self.assertEqual([item["text"] for item in document.toc], [article["title"] for article in ordered])
            self.assertEqual([chapter["title"] for chapter in document.chapters], [article["title"] for article in ordered])
            self.assertEqual([item["href"] for item in document.toc], ["#" + chapter["id"] for chapter in document.chapters])
            self.assertEqual(len({chapter["id"] for chapter in document.chapters}), 3)
            links = [attrs.get("href") for tag, attrs in document.elements if tag == "a"]
            for article, chapter in zip(ordered, document.chapters):
                for field in ("feed_title", "author", "published", "link"):
                    self.assertIn(article[field], chapter["text"])
                self.assertIn(article["link"], links)
            self.assertIn("已保存的订阅正文丙。", document.chapters[0]["text"])
            self.assertIn("已保存的完整中文正文甲。", document.chapters[1]["text"])
            self.assertIn("仅保存的摘要乙正文。", document.chapters[2]["text"])
            self.assertIn("订阅摘要", document.chapters[2]["text"])
            self.assertIn("并非全文", document.chapters[2]["text"])
            html = payload.decode("utf-8")
            for excluded in ("未选文章丁", "未选文章独有正文", "不应覆盖全文的摘要甲", "不应覆盖订阅正文的摘要丙"):
                self.assertNotIn(excluded, html)
            self.assertEqual(store.path.read_bytes(), before)

    def test_skip_policy_and_blank_html_preserve_saved_plain_text(self) -> None:
        articles = [
            {"title": "纯文本全文", "fulltext_html": " \n ", "fulltext_text": "全文回退 <安全文本>。"},
            {"title": "纯文本订阅", "content_html": " \n ", "content": "订阅正文回退。"},
            {"title": "仅有摘要", "summary": "被跳过的摘要内容。"},
            {"title": "空文章"},
        ]
        payload = generate_html(articles, "纯文本离线阅读", summary_policy="skip")
        document = ReadingDocument(payload)
        self.assertEqual([item["text"] for item in document.toc], ["纯文本全文", "纯文本订阅"])
        self.assertIn("全文回退 <安全文本>。", document.chapters[0]["text"])
        self.assertIn("订阅正文回退。", document.chapters[1]["text"])
        self.assertIn("&lt;安全文本&gt;", payload.decode("utf-8"))
        self.assertNotIn("被跳过的摘要内容", payload.decode("utf-8"))
        with self.assertRaises(ValueError):
            generate_html([articles[2]], summary_policy="skip")

    def test_untrusted_html_is_escaped_and_has_no_remote_dependencies(self) -> None:
        title = '<script src="https://bad.invalid/title.js">标题</script> & 阅读'
        article = {
            "title": '<img src=x onerror="alert(1)"> & 文章',
            "feed_title": '<iframe src="https://bad.invalid/source">',
            "author": '<svg onload="alert(2)">',
            "published": '<script>日期</script>',
            "link": "javascript:alert(3)",
            "fulltext_html": (
                '<p onclick="alert(4)" style="background:url(https://bad.invalid/style)">保留中文正文。</p>'
                '<script src="https://bad.invalid/script">不可执行脚本</script>'
                '<style>@import "https://bad.invalid/css";</style>'
                '<iframe src="https://bad.invalid/frame">不可加载页面</iframe>'
                '<object data="https://bad.invalid/object">不可加载对象</object>'
                '<a href="javascript:alert(5)" onmouseover="alert(6)">危险链接文字</a>'
                '<a href="https://example.com/read?one=1&amp;two=2">安全链接</a>'
                '<img src="https://bad.invalid/image.png" srcset="https://bad.invalid/large.png 2x" alt="未保存插图">'
            ),
        }
        with patch("socket.socket.connect", side_effect=AssertionError("离线导出不应访问网络")):
            payload = generate_html([article], title)
        html = payload.decode("utf-8")
        document = ReadingDocument(payload)
        self.assertEqual(document.title, title)
        self.assertEqual(document.chapters[0]["title"], article["title"])
        for field in ("title", "feed_title", "author", "published"):
            self.assertIn(escape(article[field]), html)
        self.assertIn("保留中文正文。", document.chapters[0]["text"])
        self.assertIn("危险链接文字", document.chapters[0]["text"])
        self.assertIn("原文链接：未提供", document.chapters[0]["text"])
        self.assertIn("未保存插图", document.chapters[0]["text"])
        forbidden = {"script", "iframe", "object", "embed", "link", "base", "form", "input", "img"}
        for tag, attrs in document.elements:
            self.assertNotIn(tag, forbidden)
            self.assertFalse(any(name.startswith("on") for name in attrs))
            self.assertNotIn("srcset", attrs)
            if tag != "style":
                self.assertNotIn("style", attrs)
            if tag == "a":
                self.assertTrue((attrs.get("href") or "").startswith(("#", "https://")))
        self.assertNotIn("@import", html)
        self.assertNotIn("url(", html)
        self.assertNotIn("不可执行脚本", html)

    def test_saved_images_are_embedded_and_unavailable_images_are_labelled(self) -> None:
        with TemporaryDirectory(prefix="feedloom-offline-images-", dir=os.environ.get("TMPDIR")) as temporary:
            root = Path(temporary) / "images"
            root.mkdir()
            (root / "saved.png").write_bytes(PNG)
            (Path(temporary) / "outside.png").write_bytes(PNG)
            inline = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")
            article = {
                "title": "本地图文", "fulltext_html": (
                    '<p>图片前后的中文正文。</p><img src="saved.png" alt="缓存图片">'
                    f'<img src="{inline}" alt="内嵌图片">'
                    '<img src="https://example.invalid/missing.png" alt="远程缺图">'
                    '<img src="absent.png" alt="本地缺图">'
                    '<img src="../outside.png" alt="越界图片">'
                ),
            }
            with patch("socket.socket.connect", side_effect=AssertionError("离线导出不应访问网络")):
                document = ReadingDocument(generate_html([article], image_root=root))
            images = [attrs for tag, attrs in document.elements if tag == "img"]
            self.assertEqual([image["alt"] for image in images], ["缓存图片", "内嵌图片"])
            for image in images:
                self.assertTrue(image["src"].startswith("data:image/png;base64,"))
                self.assertEqual(base64.b64decode(image["src"].split(",", 1)[1]), PNG)
            for text in ("图片前后的中文正文。", "远程缺图", "本地缺图", "越界图片", "离线无法显示"):
                self.assertIn(text, document.chapters[0]["text"])
            missing = [attrs for tag, attrs in document.elements if attrs.get("class") == "missing-image"]
            self.assertEqual(len(missing), 3)

    def test_missing_remote_images_are_safe_user_activated_links(self) -> None:
        article = {
            "title": "缺失图片安全链接",
            "link": "https://reader:password@news.example.com/story?auth=top-secret&topic=offline",
            "fulltext_html": (
                '<a href="https://reader:password@news.example.com/story?api_key=top-secret&amp;topic=offline">'
                "原文链接</a>"
                '<img src="https://reader:password@images.example.com/cover.png?access_token=top-secret&amp;width=640" '
                'alt="未保存封面">'
                '<img src="http://127.0.0.1/private.png" alt="环回图片">'
                '<img src="http://10.0.0.12/private.png" alt="内网图片">'
                '<img src="http://catalog.service.internal/secret.png" alt="内部图片">'
                '<img src="http://[::1]/private.png" alt="IPv6环回图片">'
            ),
        }
        payload = generate_html([article])
        document = ReadingDocument(payload)
        html = payload.decode("utf-8")
        links = [attrs.get("href") for tag, attrs in document.elements if tag == "a"]

        self.assertIn("https://news.example.com/story?topic=offline", links)
        self.assertIn("https://images.example.com/cover.png?width=640", links)
        self.assertNotIn("top-secret", html)
        self.assertNotIn("reader:password", html)
        self.assertNotIn("127.0.0.1", html)
        self.assertNotIn("10.0.0.12", html)
        self.assertNotIn("catalog.service.internal", html)
        self.assertNotIn("[::1]", html)
        self.assertEqual([tag for tag, _attrs in document.elements if tag == "img"], [])
        for alt in ("未保存封面", "环回图片", "内网图片", "内部图片", "IPv6环回图片"):
            self.assertIn(alt, document.chapters[0]["text"])

    def test_generator_rejects_invalid_options_and_empty_content(self) -> None:
        article = {"title": "有效文章", "content": "有效正文。"}
        for title, articles, options in (
            ("", [article], {}),
            (" \n ", [article], {}),
            ("测试", [], {}),
            ("测试", [None], {}),
            ("测试", [{"title": "无正文"}], {}),
            ("测试", [article], {"summary_policy": "invalid"}),
        ):
            with self.subTest(title=title, articles=articles, options=options):
                with self.assertRaises(ValueError):
                    generate_html(articles, title, **options)
        with TemporaryDirectory(prefix="feedloom-offline-invalid-", dir=os.environ.get("TMPDIR")) as temporary:
            store, _ = saved_articles(Path(temporary))
            with self.assertRaises(ValueError):
                export_from_store(store, ["missing-article"])

    def test_http_download_validation_and_reading_state(self) -> None:
        with TemporaryDirectory(prefix="feedloom-offline-web-", dir=os.environ.get("TMPDIR")) as temporary:
            store, articles = saved_articles(Path(temporary))
            before = store.path.read_bytes()
            ids = [articles[title]["id"] for title in ("订阅正文丙", "全文甲", "摘要乙")]
            port = _free_port()
            base = f"http://127.0.0.1:{port}"
            process = _start_web(store.path, port)

            def download(payload: dict) -> tuple[bytes, object]:
                request = Request(
                    base + "/api/reading-html",
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json; charset=utf-8"},
                    method="POST",
                )
                with urlopen(request, timeout=5) as response:
                    return response.read(), response.headers

            try:
                _wait_for_web(process, base)
                payload, headers = download({"article_ids": ids, "title": "中文离线阅读包"})
                self.assertIn("text/html", headers.get("Content-Type", ""))
                self.assertIn("utf-8", headers.get("Content-Type", "").lower())
                self.assertIn("attachment", headers.get("Content-Disposition", ""))
                self.assertIn(".html", headers.get("Content-Disposition", ""))
                document = ReadingDocument(payload)
                self.assertEqual(document.title, "中文离线阅读包")
                self.assertEqual([chapter["title"] for chapter in document.chapters], ["订阅正文丙", "全文甲", "摘要乙"])
                self.assertNotIn("未选文章丁", payload.decode("utf-8"))
                skipped, _ = download({"article_ids": ids, "title": "跳过摘要", "summary_policy": "skip"})
                self.assertEqual([item["text"] for item in ReadingDocument(skipped).toc], ["订阅正文丙", "全文甲"])
                valid = {"article_ids": ids, "title": "有效标题"}
                invalid = [
                    {},
                    {**valid, "article_ids": []},
                    {**valid, "article_ids": "not-a-list"},
                    {**valid, "article_ids": [ids[0], ids[0]]},
                    {**valid, "article_ids": [None]},
                    {**valid, "article_ids": ["missing-article"]},
                    {**valid, "title": " \n "},
                    {**valid, "title": 42},
                    {**valid, "summary_policy": "invalid"},
                    {**valid, "summary_policy": []},
                    {**valid, "article_ids": [articles["摘要乙"]["id"]], "summary_policy": "skip"},
                ]
                for options in invalid:
                    with self.subTest(options=options):
                        with self.assertRaises(HTTPError) as caught:
                            download(options)
                        with caught.exception as response:
                            self.assertEqual(response.code, 400)
                            self.assertTrue(json.loads(response.read())["error"])
            finally:
                _stop_web(process)
            self.assertEqual(store.path.read_bytes(), before)
            reloaded = Store(store.path)
            self.assertTrue(reloaded.get_article(articles["全文甲"]["id"])["read_at"])
            self.assertTrue(reloaded.get_article(articles["订阅正文丙"]["id"])["is_favorite"])
            self.assertFalse(reloaded.get_article(articles["摘要乙"]["id"]).get("read_at"))


if __name__ == "__main__":
    unittest.main()
