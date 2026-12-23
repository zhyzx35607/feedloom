"""从本地已保存文章生成可离线阅读的 EPUB 3 杂志。"""

from __future__ import annotations

import base64
import mimetypes
import re
import uuid
import zipfile
from datetime import date, datetime, timezone
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import unquote, urlsplit


_ALLOWED_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
    "blockquote", "pre", "code", "strong", "b", "em", "i", "del",
    "s", "mark", "sub", "sup", "br", "hr", "a", "img",
}
_VOID_TAGS = {"br", "hr", "img"}
_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
}
_DATA_IMAGE = re.compile(r"data:(image/(?:jpeg|png|gif));base64,([A-Za-z0-9+/=]+)", re.I)
_XML_INVALID_CHARS = re.compile("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\ud800-\\udfff\\ufffe\\uffff]")
_DROP_TAGS = {"head", "iframe", "noscript", "object", "script", "style", "template"}


def article_reading_status(article: dict) -> dict[str, str | bool]:
    """描述文章能否导出，以及将使用全文还是订阅摘要。"""
    if str(article.get("fulltext_html") or "").strip() or str(article.get("fulltext_text") or "").strip():
        return {"has_content": True, "kind": "全文", "message": "已保存全文"}
    if str(article.get("content_html") or "").strip() or str(article.get("content") or "").strip():
        return {"has_content": True, "kind": "订阅正文", "message": "已保存订阅正文"}
    summary = str(article.get("summary") or "").strip()
    if summary:
        return {"has_content": True, "kind": "摘要", "message": "仅有摘要，导出时会明确标注"}
    return {"has_content": False, "kind": "无正文", "message": "无可用正文"}


def _single_line(value: object, fallback: str = "") -> str:
    return " ".join(str(value or fallback).split())


def _xml_safe(value: str) -> str:
    return _XML_INVALID_CHARS.sub("", value)


def _safe_http_link(value: object) -> str:
    link = str(value or "").strip()
    if not link or any(ord(char) < 32 or char.isspace() for char in link):
        return ""
    try:
        parsed = urlsplit(link)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return link


def _date_only(value: object) -> str:
    raw = _single_line(value)
    if not raw:
        return ""
    # Store timestamps are ISO 8601; feed dates can also be plain text. Keep the
    # original value for display and only normalize metadata when it is valid.
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return ""


class _XHTMLBody(HTMLParser):
    """Convert saved article markup to a small, safe XHTML fragment."""

    def __init__(
        self,
        image_map: dict[str, str],
        link_sanitizer: Callable[[object], str] = _safe_http_link,
        link_missing_images: bool = False,
    ):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.dropped: list[str] = []
        self.image_map = image_map
        self.link_sanitizer = link_sanitizer
        self.link_missing_images = link_missing_images
        self.missing_images = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if self.dropped:
            if tag in _DROP_TAGS:
                self.dropped.append(tag)
            return
        if tag in _DROP_TAGS:
            self.dropped.append(tag)
            return
        if tag in {"p", "a"}:
            self._close_open_tag(tag)
        values = {key.casefold(): value or "" for key, value in attrs}
        if tag == "img":
            source = values.get("src", "")
            packaged = self.image_map.get(source)
            alt = values.get("alt", "").strip()
            if packaged:
                self.parts.append(f'<img src="{escape(packaged, quote=True)}" alt="{escape(alt or "图片", quote=True)}" />')
            else:
                self.missing_images += 1
                description = f"{alt}（图片来源未保存在本地，离线无法显示）" if alt else "图片来源未保存在本地，离线无法显示"
                link = self.link_sanitizer(source) if self.link_missing_images else ""
                if link:
                    self.parts.append(
                        f'<span class="missing-image">{escape(description)} '
                        f'<a href="{escape(link, quote=True)}" rel="noreferrer">查看原图（需要联网）</a></span>'
                    )
                else:
                    self.parts.append(f'<span class="missing-image">{escape(description)}</span>')
            return
        if tag == "a":
            href = self.link_sanitizer(values.get("href"))
            if href:
                self.parts.append(f'<a href="{escape(href, quote=True)}">')
                self.stack.append(tag)
            else:
                self.stack.append("")
            return
        if tag not in _ALLOWED_TAGS:
            self.stack.append("")
            return
        if tag in _VOID_TAGS:
            self.parts.append(f"<{tag} />")
        else:
            self.parts.append(f"<{tag}>")
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if self.dropped:
            try:
                index = len(self.dropped) - 1 - self.dropped[::-1].index(tag)
            except ValueError:
                return
            del self.dropped[index:]
            return
        if tag in _VOID_TAGS:
            return
        self._close_open_tag(tag)

    def _close_open_tag(self, tag: str) -> None:
        try:
            index = len(self.stack) - 1 - self.stack[::-1].index(tag)
        except ValueError:
            return
        for opened in reversed(self.stack[index:]):
            if opened:
                self.parts.append(f"</{opened}>")
        del self.stack[index:]

    def handle_data(self, data: str) -> None:
        if data and not self.dropped:
            self.parts.append(escape(data))

    def finish(self) -> str:
        while self.stack:
            tag = self.stack.pop()
            if tag:
                self.parts.append(f"</{tag}>")
        return "".join(self.parts)


def _image_resources(
    article: dict, article_index: int, image_root: Path | None
) -> tuple[dict[str, str], list[tuple[str, bytes, str]]]:
    """Collect image files already saved with an article; never fetch the network."""
    image_map: dict[str, str] = {}
    resources: list[tuple[str, bytes, str]] = []
    source_html = str(article.get("fulltext_html") or "").strip()
    if not source_html and not str(article.get("fulltext_text") or "").strip():
        source_html = str(article.get("content_html") or "").strip()
    seen_data: set[str] = set()
    image_number = 0
    for match in _DATA_IMAGE.finditer(source_html):
        uri = match.group(0)
        if uri in seen_data:
            continue
        seen_data.add(uri)
        media_type = match.group(1).lower()
        try:
            payload = base64.b64decode(match.group(2), validate=True)
        except (ValueError, base64.binascii.Error):
            continue
        if len(payload) > 10_000_000:
            continue
        image_number += 1
        suffix = _MIME_EXTENSIONS[media_type]
        href = f"images/article-{article_index}-{image_number}{suffix}"
        image_map[uri] = f"../{href}"
        resources.append((href, payload, media_type))

    if image_root is not None and source_html:
        class ImageSourceParser(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.sources: list[str] = []

            def handle_starttag(self, tag, attrs):
                if tag.casefold() == "img":
                    source = dict(attrs).get("src")
                    if source:
                        self.sources.append(source)

        source_parser = ImageSourceParser()
        source_parser.feed(source_html)
        source_parser.close()
        root = image_root.resolve()
        for source in source_parser.sources:
            if source in image_map:
                continue
            try:
                parsed = urlsplit(source)
                if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
                    continue
                path = (root / unquote(parsed.path)).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    continue
                payload = path.read_bytes()
            except (OSError, ValueError):
                continue
            media_type = mimetypes.guess_type(path.name)[0]
            if media_type not in _MIME_EXTENSIONS or len(payload) > 10_000_000:
                continue
            image_number += 1
            href = f"images/article-{article_index}-{image_number}{_MIME_EXTENSIONS[media_type]}"
            image_map[source] = f"../{href}"
            resources.append((href, payload, media_type))

    images = article.get("images", [])
    if not isinstance(images, list):
        return image_map, resources
    for image_index, image in enumerate(images, 1):
        if not isinstance(image, dict):
            continue
        source = str(image.get("src") or image.get("url") or "").strip()
        saved_path = image.get("path") or image.get("file")
        saved_data = image.get("data")
        media_type = str(image.get("media_type") or image.get("mime_type") or "").split(";", 1)[0].strip().lower()
        if saved_path:
            if image_root is None:
                continue
            try:
                path = Path(str(saved_path)).expanduser()
                if not path.is_absolute():
                    path = image_root / path
                root = image_root.resolve()
                path = path.resolve()
                if not path.is_relative_to(root):
                    continue
                if not path.is_file():
                    continue
                payload = path.read_bytes()
                media_type = media_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            except OSError:
                continue
        elif saved_data:
            try:
                payload = base64.b64decode(str(saved_data), validate=True)
            except (ValueError, base64.binascii.Error):
                continue
            media_type = media_type or "application/octet-stream"
        else:
            continue
        if media_type not in _MIME_EXTENSIONS or len(payload) > 10_000_000:
            continue
        suffix = _MIME_EXTENSIONS[media_type]
        href = f"images/article-{article_index}-{image_number + image_index}{suffix}"
        if source:
            image_map[source] = f"../{href}"
        resources.append((href, payload, media_type))
    return image_map, resources


def _article_body(
    article: dict,
    image_map: dict[str, str],
    *,
    link_sanitizer: Callable[[object], str] = _safe_http_link,
    link_missing_images: bool = False,
) -> tuple[str, bool]:
    status = article_reading_status(article)
    if status["kind"] == "全文":
        source = str(article.get("fulltext_html") or "").strip()
        if not source:
            source = f"<p>{escape(str(article.get('fulltext_text') or ''))}</p>"
    elif status["kind"] == "订阅正文":
        source = str(article.get("content_html") or "").strip()
        if not source:
            source = f"<p>{escape(str(article.get('content') or ''))}</p>"
    else:
        source = str(article.get("summary") or "").strip()
        if not source:
            return "", False
        source = f"<p>{escape(source)}</p>"
    parser = _XHTMLBody(image_map, link_sanitizer, link_missing_images)
    parser.feed(source)
    parser.close()
    return parser.finish(), bool(parser.missing_images)


def _summary_policy(value: str) -> str:
    if value not in ("keep", "skip"):
        raise ValueError("摘要处理方式必须为 keep（保留摘要）或 skip（跳过摘要）")
    return value


def generate_epub(
    articles: Iterable[dict],
    title: str = "Feedloom 离线杂志",
    *,
    image_root: str | Path | None = None,
    summary_policy: str = "keep",
) -> bytes:
    """根据按阅读顺序排列的文章生成 EPUB 3 字节内容。"""
    magazine_title = _single_line(title)
    if not magazine_title:
        raise ValueError("杂志标题不能为空")
    summary_policy = _summary_policy(summary_policy)
    selected = list(articles)
    if not selected:
        raise ValueError("请至少选择一篇文章")

    chapters: list[tuple[str, str, str, str]] = []
    image_files: list[tuple[str, bytes, str]] = []
    resource_root = Path(image_root) if image_root is not None else None
    for index, article in enumerate(selected, 1):
        if not isinstance(article, dict):
            raise ValueError("文章数据格式无效")
        status = article_reading_status(article)
        if not status["has_content"]:
            continue
        if status["kind"] == "摘要" and summary_policy == "skip":
            continue
        article_title = _single_line(article.get("fulltext_title") or article.get("title"), "（无标题）") or "（无标题）"
        source_title = _single_line(article.get("feed_title"), "未知来源") or "未知来源"
        author = _single_line(article.get("author")) or "未知作者"
        published = _single_line(article.get("published")) or "日期未知"
        original_link = _safe_http_link(article.get("link"))
        image_map, resources = _image_resources(article, index, resource_root)
        image_files.extend(resources)
        body, has_missing_images = _article_body(article, image_map)
        details = [f"<p class=\"metadata\">来源：{escape(source_title)} · 作者：{escape(author)} · 日期：{escape(published)}</p>"]
        details.append(f"<p class=\"metadata\">原文：<a href=\"{escape(original_link, quote=True)}\">{escape(original_link)}</a></p>" if original_link else '<p class="metadata">原文链接：未提供</p>')
        if status["kind"] == "摘要":
            details.append('<p class="notice">以下内容为订阅摘要，并非全文。</p>')
        if has_missing_images:
            details.append('<p class="notice">部分图片未保存在本地，离线阅读时无法显示；文字内容已保留。</p>')
        if not body:
            body = '<p class="notice">这篇文章没有可导出的正文。</p>'
        chapter_path = f"text/article-{index}.xhtml"
        chapter = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">\n'
            '<head><meta charset="utf-8" /><title>' + escape(article_title) + '</title>'
            '<link rel="stylesheet" type="text/css" href="../styles/book.css" /></head>\n'
            '<body><section epub:type="chapter"><h1>' + escape(article_title) + '</h1>'
            + "".join(details) + body + '</section></body></html>\n'
        )
        chapters.append((chapter_path, article_title, chapter, _date_only(article.get("published"))))
    if not chapters:
        if summary_policy == "skip" and any(
            article_reading_status(article)["kind"] == "摘要"
            for article in selected
            if isinstance(article, dict)
        ):
            raise ValueError("没有可导出的已保存正文；摘要文章已按所选方式跳过")
        raise ValueError("所选文章都没有已保存正文或订阅摘要")

    book_uuid = f"urn:uuid:{uuid.uuid4()}"
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="styles/book.css" media-type="text/css"/>',
        '<item id="cover-page" href="text/cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine: list[str] = ['<itemref idref="cover-page"/>']
    nav_items: list[str] = []
    for index, (href, chapter_title, _chapter, _published) in enumerate(chapters, 1):
        manifest.append(f'<item id="article-{index}" href="{href}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="article-{index}"/>')
        nav_items.append(f'<li><a href="{href}">{escape(chapter_title)}</a></li>')
    for index, (href, _payload, media_type) in enumerate(image_files, 1):
        manifest.append(f'<item id="image-{index}" href="{href}" media-type="{escape(media_type, quote=True)}"/>')

    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">'
        '<head><meta charset="utf-8" /><title>目录</title></head><body>'
        '<nav epub:type="toc" id="toc"><h1>目录</h1><ol>' + "".join(nav_items) + '</ol></nav>'
        '</body></html>\n'
    )
    cover = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN" lang="zh-CN">'
        '<head><meta charset="utf-8" /><title>' + escape(magazine_title) + '</title>'
        '<link rel="stylesheet" type="text/css" href="../styles/book.css" /></head>'
        '<body><section class="cover"><h1>' + escape(magazine_title) + '</h1>'
        '<p>Feedloom 离线阅读杂志</p><p>' + datetime.now(timezone.utc).strftime("%Y-%m-%d") + '</p>'
        '</section></body></html>\n'
    )
    package = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id" xml:lang="zh-CN">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:identifier id="book-id">' + book_uuid + '</dc:identifier>'
        '<dc:title>' + escape(magazine_title) + '</dc:title><dc:language>zh-CN</dc:language>'
        '<meta property="dcterms:modified">' + datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z") + '</meta>'
        '</metadata><manifest>' + "".join(manifest) + '</manifest><spine>' + "".join(spine) + '</spine></package>\n'
    )
    stylesheet = (
        "body{font-family:serif;line-height:1.75;margin:5%;color:#222}"
        "h1{font-size:1.55em;line-height:1.35}p{margin:.8em 0}.metadata,.notice{font-size:.88em;color:#555}"
        ".notice{border-left:.2em solid #999;padding-left:.8em}img{max-width:100%;height:auto}"
    )

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>\n', compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/content.opf", _xml_safe(package), compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/nav.xhtml", _xml_safe(nav), compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/text/cover.xhtml", _xml_safe(cover), compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/styles/book.css", stylesheet, compress_type=zipfile.ZIP_DEFLATED)
        for href, _title, chapter, _published in chapters:
            archive.writestr(f"OEBPS/{href}", _xml_safe(chapter), compress_type=zipfile.ZIP_DEFLATED)
        for href, payload, _media_type in image_files:
            archive.writestr(f"OEBPS/{href}", payload, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def export_from_store(
    store,
    article_ids: Iterable[str],
    title: str = "Feedloom 离线杂志",
    *,
    summary_policy: str = "keep",
) -> bytes:
    """按传入顺序从本地 Store 取文并生成 EPUB。"""
    summary_policy = _summary_policy(summary_policy)
    articles = []
    for article_id in article_ids:
        article = store.get_article(str(article_id))
        if article is None:
            raise ValueError(f"找不到文章：{article_id}")
        articles.append(article)
    return generate_epub(
        articles,
        title,
        image_root=Path(store.path).parent,
        summary_policy=summary_policy,
    )


generate_epub_from_store = export_from_store


build_epub = generate_epub

__all__ = [
    "article_reading_status",
    "build_epub",
    "export_from_store",
    "generate_epub",
    "generate_epub_from_store",
]
