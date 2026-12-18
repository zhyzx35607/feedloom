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
    """Render a share-safe list of selected article titles and public links."""
    digest_title = _text(title, "选中文章阅读摘要")
    lines = [f"# {_escape_markdown(digest_title)}", ""]

    for article in articles:
        article_title = _text(article.get("title"), "（无标题）")
        link = _safe_link(article.get("link"))

        lines.extend((f"## {_escape_markdown(article_title)}", ""))
        if link:
            lines.append(f"- 原文链接：[打开原文](<{link}>)")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = ["render_markdown"]
