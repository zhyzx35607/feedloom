"""将文章列表格式化为 Markdown 阅读摘要。"""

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
    link = _text(value)
    if not link:
        return ""

    try:
        parsed = urlsplit(link)
        port = parsed.port
    except ValueError:
        return ""

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or "@" in parsed.netloc
        or (parsed.netloc.endswith(":") and port is None)
        or any(character.isspace() for character in parsed.netloc)
        or "\\" in parsed.netloc
    ):
        return ""

    return quote(link, safe=":/?#[]@!$&'()*+,;=%-._~")


def generate_reading_summary(articles: list[dict], title: str = "阅读摘要") -> str:
    """生成包含文章标题、来源、日期和原文链接的 Markdown 摘要。"""
    if not articles:
        raise ValueError("文章列表不能为空，无法生成阅读摘要")

    lines = [f"# {_escape_markdown(_text(title, '阅读摘要'))}", ""]
    for article in articles:
        article_title = _text(article.get("title"), "（无标题）")
        source = _text(article.get("feed_title")) or _text(article.get("source"), "未知来源")
        published = _text(article.get("published"), "（无）")
        link = _safe_link(article.get("link"))

        lines.extend(
            (
                f"## {_escape_markdown(article_title)}",
                "",
                f"- 来源：{_escape_markdown(source)}",
                f"- 日期：{_escape_markdown(published)}",
            )
        )
        if not link:
            lines.append("- 原文链接：（无）")
        else:
            destination = quote(link, safe=":/?#[]@!$&'()*+,;=%-._~")
            lines.append(f"- 原文链接：[打开原文](<{destination}>)")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = ["generate_reading_summary"]
