from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from tempfile import TemporaryDirectory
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

    def test_real_web_endpoint_downloads_selected_articles_in_requested_order(self) -> None:
        with TemporaryDirectory(prefix=".feedloom-epub-web-", dir=ROOT) as directory:
            database = Path(directory) / "feedloom.json"
            store = Store(database)
            feed = store.add_feed("https://example.com/web-feed.xml", "网页验证订阅")
            store.save_feed(feed["id"], "网页验证订阅", "https://example.com/", [
                {"title": f"网页文章{number}", "link": f"https://example.com/{number}",
                 "summary": "仅用于网页下载验证的摘要。", "author": f"作者{number}", "published": f"2026-12-0{number}"}
                for number in (1, 2, 3)
            ])
            stored = {item["title"]: item for item in store.articles()}
            for number in (1, 2, 3):
                item = stored[f"网页文章{number}"]
                store.save_fulltext(item["id"], item["title"], f"<p>第{number}篇离线正文。</p>", f"第{number}篇离线正文。")

            port = _free_port()
            base = f"http://127.0.0.1:{port}"
            process = subprocess.Popen(
                [sys.executable, "-u", "-m", "feedloom", "--db", str(database), "web",
                 "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                _wait_for_web(process, base)
                ids = [stored[f"网页文章{number}"]["id"] for number in (3, 1, 2)]
                request = Request(
                    base + "/api/reading-epub",
                    data=json.dumps({"article_ids": ids, "title": "真实应用下载验证"}, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request, timeout=5) as response:
                    downloaded = response.read()
                    self.assertIn("application/epub+zip", response.headers.get("Content-Type", ""))
                    self.assertIn(".epub", response.headers.get("Content-Disposition", ""))
                with ZipFile(BytesIO(downloaded)) as book:
                    package, entries = _package(book)
                    self.assertEqual(package.findtext("opf:metadata/dc:title", namespaces=NS), "真实应用下载验证")
                    nav_item = next(item for item in package.findall("opf:manifest/opf:item", NS)
                                    if "nav" in item.get("properties", "").split())
                    nav_path = entries[nav_item.attrib["id"]]
                    nav = ET.fromstring(book.read(nav_path))
                    titles = ["".join(link.itertext()) for link in nav.findall(".//html:nav/html:ol/html:li/html:a", NS)]
                    self.assertEqual(titles, ["网页文章3", "网页文章1", "网页文章2"])
            finally:
                _stop_web(process)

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
