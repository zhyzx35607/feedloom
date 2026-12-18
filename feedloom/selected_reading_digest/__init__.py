"""Render a selected-article reading digest as Markdown."""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit


_MARKDOWN_PUNCTUATION = re.compile(r"([\\`*_{}\[\]<>()#+\-.!|~])")


def _text(value: object, fallback: str = "") -> str:
    text = " ".join(str(value).split()) if value is not None else ""
    return text or fallback


def _escape_markdown(value: str) -> str:
    return _MARKDOWN_PUNCTUATION.sub(r"\\\1", value)


def _safe_link(value: object) -> str:
    link = str(value or "").strip()
    if not link or any(ord(character) < 32 or ord(character) == 127 for character in link):
        return ""
    try:
        parsed = urlsplit(link)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        port = parsed.port
    except ValueError:
        return ""
    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or (parsed.netloc.endswith(":") and port is None)
        or any(character.isspace() for character in parsed.netloc)
        or "\\" in parsed.netloc
    ):
        return ""
    return quote(link, safe=":/?#[]@!$&'()*+,;=%-._~")


def render_markdown(title: str, articles: list[dict]) -> str:
    """Render selected articles, using only their already stored plain-text summaries."""
    digest_title = _text(title, "选中文章阅读摘要")
    lines = [f"# {_escape_markdown(digest_title)}", ""]

    for article in articles:
        article_title = _text(article.get("title"), "（无标题）")
        source = _text(article.get("feed_title") or article.get("source"), "未知来源")
        summary = _text(article.get("summary"))
        link = _safe_link(article.get("link"))

        lines.extend((f"## {_escape_markdown(article_title)}", ""))
        lines.append(f"- 来源：{_escape_markdown(source)}")
        published = _text(article.get("published"), "（无）")
        lines.append(f"- 日期：{_escape_markdown(published)}")
        if link:
            lines.append(f"- 原文链接：[打开原文](<{link}>)")
        else:
            lines.append("- 原文链接：（无）")
        if summary:
            lines.extend(("", _escape_markdown(summary)))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = ["render_markdown"]
