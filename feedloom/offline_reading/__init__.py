"""将本地已保存文章打包为无需联网的单文件 HTML 阅读包。"""

from __future__ import annotations

import base64
from html import escape
import ipaddress
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..epub_reading_pack import (
    _article_body,
    _image_resources,
    _single_line,
    _xml_safe,
    article_reading_status,
)


_DEFAULT_TITLE = "Feedloom 离线阅读包"
_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token", "accesstoken", "apikey", "auth", "authorization", "password", "passwd",
        "pwd", "secret", "clientsecret", "refreshtoken", "credential", "credentials",
        "session", "sessionid", "jwt", "signature", "sig", "key", "bearer",
    }
)
_SENSITIVE_QUERY_SUFFIXES = ("token", "apikey", "password", "passwd", "secret", "credential", "signature")
_INTERNAL_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".test", ".invalid")
_STYLESHEET = (
    ":root{color-scheme:light dark}"
    "*{box-sizing:border-box}"
    "body{margin:0;background:#f5f4ef;color:#24292f;font-family:system-ui,-apple-system,"
    "BlinkMacSystemFont,'Segoe UI','Noto Sans CJK SC',sans-serif;line-height:1.8;overflow-wrap:anywhere}"
    "main{max-width:52rem;margin:auto;padding:2.5rem 1.25rem}"
    "h1,h2,h3,h4,h5,h6{line-height:1.4}h1{font-size:2rem}h2{font-size:1.5rem}"
    "a{color:#1557a5;text-underline-offset:.15em}"
    ".pack-header,.toc,article{padding:1.5rem;background:#fff;border:1px solid #dedfd8;"
    "border-radius:.65rem;margin:0 0 1.5rem}"
    ".pack-header h1,article header h2{margin-top:0}.toc h2{margin-top:0}"
    ".toc ol{padding-left:1.6rem}.toc li{padding:.35rem 0}"
    ".metadata,.pack-note,.back-to-toc{color:#58646f;font-size:.9rem}"
    ".metadata{margin:.35rem 0}.content-kind{font-size:.8em;margin-left:.5em;color:#58646f}"
    ".notice,.missing-image{display:block;padding:.7rem 1rem;border-left:.25rem solid #a77822;"
    "background:#fff8e7;color:#694b16;font-size:.95rem}"
    ".article-body{margin-top:1.5rem}.article-body p{white-space:pre-wrap}"
    ".article-body img{display:block;max-width:100%;height:auto;margin:1rem auto}"
    ".article-body blockquote{margin:1rem 0;padding-left:1rem;border-left:.2rem solid #ccd1d5}"
    ".article-body pre{white-space:pre-wrap;background:#f1f3f5;padding:1rem;overflow-x:auto}"
    ".article-body code{font-family:ui-monospace,monospace}.back-to-toc{margin-bottom:0}"
    "article{scroll-margin-top:1rem}"
    "@media(max-width:36rem){main{padding:1rem .6rem}.pack-header,.toc,article{padding:1rem}"
    "h1{font-size:1.6rem}h2{font-size:1.3rem}}"
    "@media(prefers-color-scheme:dark){body{background:#161b20;color:#e6edf3}"
    ".pack-header,.toc,article{background:#20272e;border-color:#39434d}a{color:#9cc8ff}"
    ".metadata,.pack-note,.back-to-toc,.content-kind{color:#bdc7d2}"
    ".notice,.missing-image{background:#332a19;color:#f3d797}.article-body pre{background:#151c23}}"
    "@media print{body{background:#fff;color:#000}main{max-width:none;padding:0}"
    ".pack-header,.toc,article{border:0;border-radius:0;padding:0}article{break-before:page}"
    ".back-to-toc{display:none}a{color:inherit}.article-body img{max-height:90vh;object-fit:contain}}"
)


def _safe_offline_http_link(value: object) -> str:
    link = str(value or "").strip()
    if not link or any(ord(char) < 32 or char.isspace() for char in link):
        return ""
    try:
        parsed = urlsplit(link)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        port = parsed.port
        hostname = parsed.hostname
        normalized_host = hostname.rstrip(".").casefold()
        try:
            address = ipaddress.ip_address(normalized_host)
        except ValueError:
            if not normalized_host or "." not in normalized_host or normalized_host.endswith(_INTERNAL_HOST_SUFFIXES):
                return ""
            try:
                normalized_host.encode("idna")
            except UnicodeError:
                return ""
        else:
            if not address.is_global:
                return ""
        if ":" in hostname:
            safe_netloc = f"[{hostname}]"
        else:
            safe_netloc = hostname
        if port is not None:
            safe_netloc += f":{port}"
        query_items = []
        for key, query_value in parse_qsl(parsed.query, keep_blank_values=True):
            normalized_key = "".join(character for character in key.casefold() if character.isalnum())
            if normalized_key in _SENSITIVE_QUERY_KEYS or any(
                normalized_key.endswith(suffix) for suffix in _SENSITIVE_QUERY_SUFFIXES
            ):
                continue
            query_items.append((key, query_value))
    except (UnicodeError, ValueError):
        return ""
    return urlunsplit((parsed.scheme.casefold(), safe_netloc, parsed.path, urlencode(query_items), parsed.fragment))


def _summary_policy(value: str) -> str:
    if value not in ("keep", "skip"):
        raise ValueError("摘要处理方式必须为 keep（保留摘要）或 skip（跳过摘要）")
    return value


def generate_html(
    articles: Iterable[dict],
    title: str = _DEFAULT_TITLE,
    *,
    image_root: str | Path | None = None,
    summary_policy: str = "keep",
) -> bytes:
    """按输入顺序生成 UTF-8 HTML；只使用已保存正文与图片，不请求网络。"""
    reading_title = _single_line(title)
    if not reading_title:
        raise ValueError("阅读包标题不能为空")
    summary_policy = _summary_policy(summary_policy)
    selected = list(articles)
    if not selected:
        raise ValueError("请至少选择一篇文章")

    resource_root = Path(image_root) if image_root is not None else None
    chapters: list[str] = []
    toc_items: list[str] = []
    skipped_empty = 0
    skipped_summary = 0
    for article in selected:
        if not isinstance(article, dict):
            raise ValueError("文章数据格式无效")
        status = article_reading_status(article)
        if not status["has_content"]:
            skipped_empty += 1
            continue
        if status["kind"] == "摘要" and summary_policy == "skip":
            skipped_summary += 1
            continue

        index = len(chapters) + 1
        saved_images, resources = _image_resources(article, index, resource_root)
        inline_images = {
            f"../{href}": f"data:{media_type};base64,{base64.b64encode(payload).decode('ascii')}"
            for href, payload, media_type in resources
        }
        image_map = {
            source: inline_images[href]
            for source, href in saved_images.items()
            if href in inline_images
        }
        body, has_missing_images = _article_body(
            article,
            image_map,
            link_sanitizer=_safe_offline_http_link,
            link_missing_images=True,
        )
        if not body.strip():
            skipped_empty += 1
            continue

        article_title = _single_line(article.get("fulltext_title") or article.get("title"), "（无标题）") or "（无标题）"
        source_title = _single_line(article.get("feed_title"), "未知来源") or "未知来源"
        author = _single_line(article.get("author")) or "未知作者"
        published = _single_line(article.get("published")) or "日期未知"
        original_link = _safe_offline_http_link(article.get("link"))
        kind = "订阅摘要（非全文）" if status["kind"] == "摘要" else str(status["kind"])
        details = [
            f'<p class="metadata">来源：{escape(source_title)} · 作者：{escape(author)}</p>',
            f'<p class="metadata">发布时间：{escape(published)}</p>',
        ]
        details.append(
            f'<p class="metadata">原文：<a href="{escape(original_link, quote=True)}" rel="noreferrer">'
            f"{escape(original_link)}</a>（访问原文需要联网）</p>"
            if original_link
            else '<p class="metadata">原文链接：未提供</p>'
        )
        if status["kind"] == "摘要":
            details.append('<p class="notice">以下内容为订阅摘要，并非全文；本地尚未保存完整正文。</p>')
        if has_missing_images:
            details.append('<p class="notice">部分图片未保存在本地，离线无法显示；文字内容已保留。</p>')
        toc_items.append(
            f'<li><a href="#article-{index}">{escape(article_title)}</a>'
            f'<span class="content-kind">{escape(kind)}</span></li>'
        )
        chapters.append(
            f'<article id="article-{index}" aria-labelledby="article-title-{index}"><header>'
            f'<h2 id="article-title-{index}">{escape(article_title)}</h2>'
            + "".join(details)
            + f'</header><div class="article-body">{body}</div>'
            '<p class="back-to-toc"><a href="#toc">返回目录</a></p></article>'
        )

    if not chapters:
        if skipped_summary:
            raise ValueError("没有可导出的已保存正文；摘要文章已按所选方式跳过")
        raise ValueError("所选文章都没有已保存正文或订阅摘要")

    notes = [f"共 {len(chapters)} 篇文章。此文件包含阅读所需的样式和已保存图片，可直接离线打开。"]
    if skipped_empty:
        notes.append(f"已跳过 {skipped_empty} 篇没有可用正文的文章。")
    if skipped_summary:
        notes.append(f"已按所选方式跳过 {skipped_summary} 篇仅有摘要的文章。")
    document = (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
        f"<title>{escape(reading_title)}</title><style>{_STYLESHEET}</style></head><body><main>"
        f'<header class="pack-header"><h1>{escape(reading_title)}</h1>'
        f'<p class="pack-note">{escape(" ".join(notes))}</p></header>'
        '<nav class="toc" id="toc" aria-label="目录"><h2>目录</h2><ol>'
        + "".join(toc_items)
        + "</ol></nav>"
        + "".join(chapters)
        + "</main></body></html>\n"
    )
    return _xml_safe(document).encode("utf-8")


def export_from_store(
    store,
    article_ids: Iterable[str],
    title: str = _DEFAULT_TITLE,
    *,
    summary_policy: str = "keep",
    image_root: str | Path | None = None,
) -> bytes:
    """从 Store 只读取文章数据，保持阅读与收藏状态不变。"""
    summary_policy = _summary_policy(summary_policy)
    articles = []
    for article_id in article_ids:
        article = store.get_article(str(article_id))
        if article is None:
            raise ValueError(f"找不到文章：{article_id}")
        articles.append(article)
    return generate_html(
        articles,
        title,
        image_root=image_root if image_root is not None else Path(store.path).parent,
        summary_policy=summary_policy,
    )


__all__ = ["export_from_store", "generate_html"]
