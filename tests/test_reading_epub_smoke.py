from __future__ import annotations

import base64
from io import BytesIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

from feedloom.reading_epub import article_reading_status, generate_epub
from feedloom.smoke import _free_port, _stop_web, _wait_for_web
from feedloom.store import Store


ROOT = Path(__file__).resolve().parents[1]
NS = {
    "container": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
    "html": "http://www.w3.org/1999/xhtml",
}


def _package(book: ZipFile) -> tuple[ET.Element, dict[str, str]]:
    container = ET.fromstring(book.read("META-INF/container.xml"))
    rootfile = container.find("container:rootfiles/container:rootfile", NS)
    assert rootfile is not None
    path = rootfile.attrib["full-path"]
    package = ET.fromstring(book.read(path))
    parent = PurePosixPath(path).parent
    entries = {
        item.attrib["id"]: str(parent / item.attrib["href"])
        for item in package.findall("opf:manifest/opf:item", NS)
    }
    return package, entries


class ReadingEpubSmokeTest(unittest.TestCase):
    def test_saved_articles_keep_chinese_contents_order_and_summary_labels(self) -> None:
        with TemporaryDirectory(prefix=".feedloom-epub-", dir=ROOT) as directory:
            store = Store(Path(directory) / "feedloom.json")
            feed = store.add_feed("https://example.com/feed.xml", "中文阅读订阅")
            store.save_feed(feed["id"], "中文阅读订阅", "https://example.com/", [
                {"title": "文章甲：本地阅读", "link": "https://example.com/a", "summary": "甲的简短摘要。", "author": "作者甲", "published": "2026-12-08"},
                {"title": "文章乙：只有摘要", "link": "https://example.com/b", "summary": "乙只保存了这一段摘要。", "author": "作者乙", "published": "2026-12-09"},
                {"title": "文章丙：离线杂志", "link": "https://example.com/c", "summary": "丙的简短摘要。", "author": "作者丙", "published": "2026-12-10"},
            ])
            articles = {article["title"]: article for article in store.articles()}
            first, summary, third = [articles[title] for title in (
                "文章甲：本地阅读", "文章乙：只有摘要", "文章丙：离线杂志",
            )]
            for article in (first, third):
                store.save_fulltext(article["id"], article["title"],
                                    f'<p>{article["title"]}的已保存中文正文。</p>',
                                    f'{article["title"]}的已保存中文正文。')
            ordered = [store.get_article(article["id"]) for article in (third, first, summary)]
            self.assertTrue(article_reading_status(ordered[0])["has_content"])
            self.assertIn("摘要", article_reading_status(ordered[2])["message"])

            with ZipFile(BytesIO(generate_epub(ordered, title="慢慢读 · 冬日精选"))) as book:
                self.assertEqual(book.namelist()[0], "mimetype")
                self.assertEqual(book.getinfo("mimetype").compress_type, ZIP_STORED)
                self.assertEqual(book.read("mimetype"), b"application/epub+zip")
                package, entries = _package(book)
                self.assertEqual(package.findtext("opf:metadata/dc:title", namespaces=NS), "慢慢读 · 冬日精选")
                self.assertTrue(package.findtext("opf:metadata/dc:language", namespaces=NS).startswith("zh"))
                for path in entries.values():
                    self.assertIn(path, book.namelist())
                    if path.endswith((".xhtml", ".xml", ".ncx")):
                        ET.fromstring(book.read(path))
                nav_item = next(item for item in package.findall("opf:manifest/opf:item", NS)
                                if "nav" in item.get("properties", "").split())
                nav_path = entries[nav_item.attrib["id"]]
                nav = ET.fromstring(book.read(nav_path))
                links = nav.findall(".//html:nav/html:ol/html:li/html:a", NS)
                self.assertEqual(["".join(link.itertext()) for link in links],
                                 [article["title"] for article in ordered])
                chapter_paths = [str(PurePosixPath(nav_path).parent / link.attrib["href"].split("#")[0])
                                 for link in links]
                spine = [entries[item.attrib["idref"]]
                         for item in package.findall("opf:spine/opf:itemref", NS)]
                self.assertEqual([path for path in spine if path in chapter_paths], chapter_paths)
                for article, path in zip(ordered, chapter_paths):
                    chapter = book.read(path).decode("utf-8")
                    for value in (article["title"], article["author"], article["published"], article["link"], "中文阅读订阅"):
                        self.assertIn(value, chapter)
                summary_chapter = book.read(chapter_paths[-1]).decode("utf-8")
                self.assertIn("乙只保存了这一段摘要。", summary_chapter)
                self.assertIn("摘要", summary_chapter)
                self.assertIn("已保存中文正文", book.read(chapter_paths[0]).decode("utf-8"))

    def test_real_web_import_and_epub_download_preserve_reading_state(self) -> None:
        image = "iVBORw0KGgoAAAANSUhEUgAAAPAAAAB4CAIAAABD1OhwAAAB6ElEQVR42u3Sy1EDQRQEQTmEQxiCFZiFGRjDQQcuBB8hze7Uy4iyoDsvr2/vUqaLCQS0BLQEtAS0gJaAloCWgJaAFtAS0BLQEtAS0AJaAloCWgJaAlpAS0BLQEtAS0ALaAloCWgJaAloAS0BLQEtAS0BLaAloCWgJaAFtNQB/fTybAWlQF+zhbbuyvgTNNbamvLXoLHWppS/A421tqP8M2istRHl34LGWltQ/htorHVyyreAxlqnpXw7aKx1Qsr/BY21TkX5PqCx1kko3xM01jqc8v1BY60DKT8KNNY6hPJjQWOtxZRXgMZayyivA421FlBeDRprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBprlIOgsUY5CBrr4ZSboLEeS7kMGuuBlPugsR5FeQporIdQngV6OOs5F88CPZD1tHMngh7Ceuatc0GHWU8+dDroGGtXAh1h7T6gI6xdBnSEtZuAjrB2DdAR1u4AOsLaBUBHWJsd6AhrUwMdYW1eoCOsTQp0hLUZgY6wNh3QEdbmAjrC2kRAR1ibBegIa1MALQEtoCWgJaAloCWgBbQEtAS0BLQEtICWgJaAloCWgBbQEtDSYX0AXPNJFwAKQqcAAAAASUVORK5CYII="
        with TemporaryDirectory(prefix=".feedloom-epub-web-", dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            entries = "".join(
                f"<item><title>网页文章{number}</title><link>https://example.com/原文/{number}</link>"
                f"<description>仅用于网页下载验证的摘要{number}。</description><author>作者{number}</author>"
                f"<pubDate>Tue, 0{number} Dec 2026 12:00:00 +0000</pubDate></item>"
                for number in (1, 2, 3)
            )
            feed_xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<rss version="2.0"><channel><title>本地阅读订阅</title>'
                f'<link>https://example.com/</link>{entries}</channel></rss>'
            )
            class FeedHandler(BaseHTTPRequestHandler):
                def do_GET(self) -> None:
                    body = feed_xml.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, format: str, *args: object) -> None:
                    return

            feed_server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
            feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
            feed_thread.start()
            port = _free_port()
            base = f"http://127.0.0.1:{port}"
            process = None

            def request(path: str, payload: dict | None = None) -> tuple[bytes, object]:
                request = Request(
                    base + path,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
                    headers={"Content-Type": "application/json; charset=utf-8"} if payload is not None else {},
                    method="POST" if payload is not None else "GET",
                )
                with urlopen(request, timeout=5) as response:
                    data = response.read()
                    return data, response.headers

            try:
                process = subprocess.Popen(
                    [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web",
                     "--host", "127.0.0.1", "--port", str(port)],
                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                _wait_for_web(process, base)
                opml = (
                    f'<opml version="2.0"><head><title>本地源</title></head><body><outline type="rss" '
                    f'text="本地阅读订阅" title="本地阅读订阅" xmlUrl="http://127.0.0.1:{feed_server.server_port}/feed.xml" '
                    'htmlUrl="http://127.0.0.1/"/></body></opml>'
                )
                preview_bytes, _ = request("/api/opml/preview", {"xml": opml})
                preview = json.loads(preview_bytes)
                imported_bytes, _ = request("/api/opml/import", {"feeds": preview["feeds"]})
                self.assertEqual(json.loads(imported_bytes)["added"], 1)
                refresh_bytes, _ = request("/api/refresh", {})
                refresh = json.loads(refresh_bytes)
                self.assertEqual(refresh["new_articles"], 3)
                self.assertFalse(refresh["errors"])
                articles_bytes, _ = request("/api/articles")
                articles = json.loads(articles_bytes)["articles"]
                self.assertEqual(len(articles), 3)
                stored = {article["title"]: article for article in articles}
                self.assertEqual(stored["网页文章1"]["author"], "作者1")
                self.assertEqual(stored["网页文章1"]["published"], "2026-12-01T12:00:00+00:00")
                # 本地 RSS 导入不含可读图片，模拟用户已保存的全文正文和内嵌本地图片。
                _stop_web(process)
                process = None
                store = Store(database)
                item = stored["网页文章3"]
                image_data = base64.b64decode(image)
                store.save_fulltext(
                    item["id"], item["title"],
                    f'<p>第三篇已保存中文正文。</p><img src="data:image/png;base64,{image}" alt="山水插图" />',
                    "第三篇已保存中文正文。",
                )
                store.mark_article_read(stored["网页文章1"]["id"])
                before = {article["id"]: article["read_at"] for article in store.articles()}
                process = subprocess.Popen(
                    [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web",
                     "--host", "127.0.0.1", "--port", str(port)],
                    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                _wait_for_web(process, base)
                ids = [stored[f"网页文章{number}"]["id"] for number in (3, 1, 2)]
                downloaded, headers = request(
                    "/api/reading-epub", {"article_ids": ids, "title": "本地 RSS 中文阅读包"}
                )
                self.assertIn("application/epub+zip", headers.get("Content-Type", ""))
                verification_dir = ROOT / ".factory-verify"
                verification_dir.mkdir(exist_ok=True)
                epub_path = verification_dir / "feedloom-reading.epub"
                epub_path.write_bytes(downloaded)
                with ZipFile(BytesIO(downloaded)) as book:
                    package, entries = _package(book)
                    self.assertEqual(package.findtext("opf:metadata/dc:title", namespaces=NS), "本地 RSS 中文阅读包")
                    nav_item = next(item for item in package.findall("opf:manifest/opf:item", NS)
                                    if "nav" in item.get("properties", "").split())
                    nav_path = entries[nav_item.attrib["id"]]
                    nav = ET.fromstring(book.read(nav_path))
                    titles = ["".join(link.itertext()) for link in nav.findall(".//html:nav/html:ol/html:li/html:a", NS)]
                    self.assertEqual(titles, ["网页文章3", "网页文章1", "网页文章2"])
                    chapters = [book.read(str(PurePosixPath(nav_path).parent / link.attrib["href"].split("#")[0])).decode("utf-8")
                                for link in nav.findall(".//html:nav/html:ol/html:li/html:a", NS)]
                    self.assertIn("第三篇已保存中文正文", chapters[0])
                    self.assertIn("订阅摘要", chapters[1])
                    self.assertIn("https://example.com/原文/1", chapters[1])
                    self.assertIn("作者3", chapters[0])
                    self.assertIn("2026-12-03", chapters[0])
                    self.assertTrue(any(book.read(path) == image_data for path in book.namelist()))
                skipped, _ = request(
                    "/api/reading-epub",
                    {"article_ids": ids, "title": "跳过摘要验证", "summary_policy": "skip"},
                )
                with ZipFile(BytesIO(skipped)) as book:
                    package, entries = _package(book)
                    nav_item = next(item for item in package.findall("opf:manifest/opf:item", NS)
                                    if "nav" in item.get("properties", "").split())
                    nav = ET.fromstring(book.read(entries[nav_item.attrib["id"]]))
                    titles = ["".join(link.itertext()) for link in nav.findall(".//html:nav/html:ol/html:li/html:a", NS)]
                    self.assertEqual(titles, ["网页文章3"])
                articles_bytes, _ = request("/api/articles")
                after = {article["id"]: article["read_at"] for article in json.loads(articles_bytes)["articles"]}
                self.assertEqual(after, before)
            finally:
                if process is not None:
                    _stop_web(process)
                feed_server.shutdown()
                feed_server.server_close()
                feed_thread.join(timeout=2)

    def test_blank_saved_html_falls_back_to_saved_text(self) -> None:
        articles = [
            {"id": "plain-fulltext", "title": "纯文本全文", "fulltext_html": " \n ",
             "fulltext_text": "空白 HTML 后保留的全文。"},
            {"id": "plain-content", "title": "纯文本订阅正文", "content_html": " \n ",
             "content": "空白 HTML 后保留的订阅正文。"},
        ]
        with ZipFile(BytesIO(generate_epub(articles, title="正文回退验证"))) as book:
            for number, text in enumerate(("空白 HTML 后保留的全文。", "空白 HTML 后保留的订阅正文。"), 1):
                chapter = book.read(f"OEBPS/text/article-{number}.xhtml").decode("utf-8")
                self.assertIn(text, chapter)

    def test_saved_image_is_packaged_and_missing_image_keeps_text_readable(self) -> None:
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB9sAAAAASUVORK5CYII=")
        image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        article = {
            "id": "saved-images", "title": "图文离线阅读", "link": "https://example.com/images",
            "fulltext_text": "图片前后的中文正文仍然可读。",
            "fulltext_html": f'<p>图片前后的中文正文仍然可读。</p><img src="{image}" alt="本地图片" />'
                             '<img src="https://example.invalid/missing.png" alt="远程示意图" />',
        }
        with ZipFile(BytesIO(generate_epub([article], title="图文精选"))) as book:
            package, entries = _package(book)
            images = [entries[item.attrib["id"]]
                      for item in package.findall("opf:manifest/opf:item", NS)
                      if item.get("media-type") == "image/png"]
            self.assertEqual(len(images), 1)
            self.assertEqual(book.read(images[0]), png)
            documents = "\n".join(book.read(path).decode("utf-8")
                                  for path in entries.values() if path.endswith(".xhtml"))
            self.assertIn("图片前后的中文正文仍然可读。", documents)
            self.assertIn("远程示意图", documents)
            self.assertNotIn('src="https://example.invalid/', documents)


if __name__ == "__main__":
    unittest.main()
