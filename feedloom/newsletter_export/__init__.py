"""生成可复制或下载的简报邮件 HTML 与纯文本内容。"""

from __future__ import annotations

from html import escape
from typing import Iterable
from urllib.parse import urlsplit

_SUMMARY_LIMIT = 320


def _single_line(value: object, fallback: str = "") -> str:
    return " ".join(str(value or fallback).split())


def _summary(value: object) -> str:
    text = _single_line(value)
    if len(text) > _SUMMARY_LIMIT:
        return text[: _SUMMARY_LIMIT - 1].rstrip() + "…"
    return text


def _safe_link(value: object) -> str:
    link = str(value or "").strip()
    if not link or any(ord(char) < 32 or char.isspace() for char in link):
        return ""
    try:
        parsed = urlsplit(link)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        # Accessing port validates malformed port numbers without restricting
        # ordinary HTTP(S) URLs to a particular host or path format.
        _ = parsed.port
    except ValueError:
        return ""
    return link


def generate_newsletter(articles: Iterable[dict], title: str = "订阅简报") -> dict[str, str]:
    """从文章列表生成邮件友好的 HTML 与纯文本简报。

    Each article should provide ``title``, ``summary`` (or ``content``),
    ``feed_title`` and ``link`` fields, matching the dictionaries returned by
    ``Store.articles``.  Missing optional fields are rendered as a useful,
    readable empty value rather than leaking markup into the email.
    """
    newsletter_title = _single_line(title, "订阅简报") or "订阅简报"
    entries: list[tuple[str, str, str, str, str]] = []
    for article in articles:
        article_title = _single_line(article.get("title"), "（无标题）") or "（无标题）"
        source = _single_line(article.get("feed_title"), "未知来源") or "未知来源"
        summary = _summary(article.get("summary") or article.get("content"))
        link = _safe_link(article.get("link"))
        published = _single_line(article.get("published"))
        entries.append((article_title, source, summary, link, published))

    escaped_title = escape(newsletter_title, quote=True)
    html_entries = []
    text_entries = []
    for index, (article_title, source, summary, link, published) in enumerate(entries, 1):
        escaped_article_title = escape(article_title, quote=True)
        heading = (
            f'<a href="{escape(link, quote=True)}" style="color:#155eef;text-decoration:underline">'
            f"{escaped_article_title}</a>"
            if link
            else escaped_article_title
        )
        details = [f"来源：{escape(source)}"]
        if published:
            details.append(escape(published))
        escaped_summary = escape(summary)
        summary_html = (
            f'<p class="summary" style="white-space:pre-wrap;overflow-wrap:anywhere;'
            f'margin:.5rem 0 0">{escaped_summary}</p>'
            if summary
            else ""
        )
        html_entries.append(
            '<li style="padding:0 0 1rem;margin:0 0 1rem;border-bottom:1px solid #e5e7eb">'
            '<h2 style="font-size:1.15rem;line-height:1.35;margin:0 0 .3rem;color:#155eef">'
            f"{heading}</h2>"
            '<p class="source" style="color:#606872;font-size:.9rem;line-height:1.5;margin:0">'
            f'{" · ".join(details)}</p>'
            f"{summary_html}"
            "</li>"
        )

        text_entries.append(f"{index}. {article_title}")
        text_entries.append(f"   来源：{source}")
        if published:
            text_entries.append(f"   日期：{published}")
        if summary:
            text_entries.append(f"   摘要：{summary}")
        if link:
            text_entries.append(f"   链接：{link}")
        text_entries.append("")

    if not entries:
        html_entries.append('<li class="empty" style="padding:.5rem 0">当前没有选中的文章。</li>')
        text_entries.append("当前没有选中的文章。")

    document = (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{escaped_title}</title>\n"
        "  <style>body{font-family:system-ui,-apple-system,sans-serif;line-height:1.6;"
        "max-width:680px;margin:2rem auto;padding:0 1rem;color:#20242a}"
        "h1{font-size:1.8rem}li{padding:0 0 1rem;margin-bottom:1rem;"
        "border-bottom:1px solid #e5e7eb}h2{font-size:1.15rem;margin-bottom:.3rem}"
        ".source{color:#606872;font-size:.9rem;margin-top:0}.summary{white-space:pre-wrap;"
        "overflow-wrap:anywhere}a{color:#155eef}</style>\n"
        "</head>\n"
        "<body>\n"
        '  <main style="max-width:680px;margin:2rem auto;padding:0 1rem;'
        'font-family:Arial,Helvetica,sans-serif;line-height:1.6;color:#20242a">'
        f'<h1 style="font-size:1.8rem;line-height:1.25;margin:0 0 1rem">{escaped_title}</h1>'
        '<ol style="padding-left:1.5rem;margin:0">\n'
        + "\n".join(f"    {entry}" for entry in html_entries)
        + "\n  </ol></main>\n</body>\n</html>\n"
    )
    plain_text = "\n".join([newsletter_title, "=" * len(newsletter_title), "", *text_entries]).rstrip() + "\n"
    return {"html": document, "text": plain_text}


__all__ = ["generate_newsletter"]
