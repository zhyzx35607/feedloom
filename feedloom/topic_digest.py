"""Build a local, keyword-based digest from recently saved articles."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import escape
from urllib.parse import quote, urlsplit


_MATCH_FIELDS = ("title", "summary", "content", "fulltext_text", "author")


def _parse_datetime(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed


def _article_datetime(article: dict) -> datetime | None:
    for field in ("published", "fetched_at"):
        value = article.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        parsed = _parse_datetime(value.strip())
        if parsed is not None:
            return parsed
    return None


def _article_datetime_text(article: dict) -> str:
    article_datetime = _article_datetime(article)
    if article_datetime is None:
        return "日期未知"
    return article_datetime.isoformat(sep=" ", timespec="minutes")


def _markdown_text(value: str) -> str:
    special = r"\\`*_{}[]()#+.!|>"
    value = escape(" ".join(value.split()), quote=False)
    return "".join(f"\\{character}" if character in special else character for character in value)


def _markdown_url(value: str) -> str:
    if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
        return ""
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        parts.port
    except ValueError:
        return ""
    if (
        parts.scheme.casefold() not in {"http", "https"}
        or not hostname
        or any(character.isspace() or character in "\\<>\"'`" for character in parts.netloc)
    ):
        return ""
    return quote(value, safe=":/?#[]@!$&'()*+,;=%")


def _article_excerpt(article: dict, limit: int = 240) -> str:
    for field in ("summary", "content", "fulltext_text"):
        excerpt = " ".join(str(article.get(field) or "").split())
        if excerpt:
            if len(excerpt) > limit:
                return excerpt[:limit].rstrip() + "…"
            return excerpt
    return ""


def generate_topic_digest(store, keyword: str, days: int = 7) -> dict:
    """Match recent local articles and return their data with a Markdown digest."""
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise ValueError("days 必须是正整数")
    if not isinstance(keyword, str):
        raise ValueError("关键词不能为空")
    keyword = keyword.strip()
    if not keyword:
        raise ValueError("关键词不能为空")

    today = date.today()
    first_day = today - timedelta(days=days - 1)
    matches: list[tuple[float, int, dict]] = []
    for position, article in enumerate(store.articles(limit=None)):
        if not isinstance(article, dict):
            continue
        article_datetime = _article_datetime(article)
        if article_datetime is None or not first_day <= article_datetime.date() <= today:
            continue
        searchable_text = "\n".join(str(article.get(field) or "") for field in _MATCH_FIELDS)
        if keyword.casefold() not in searchable_text.casefold():
            continue
        result_article = dict(article)
        result_article.setdefault("feed_title", "")
        matches.append((article_datetime.timestamp(), position, result_article))

    matches.sort(key=lambda entry: (-entry[0], entry[1]))
    articles = [entry[2] for entry in matches]
    lines = [
        f"# {_markdown_text(keyword)} · 主题简报",
        "",
        f"> 最近 {days} 天 · 共 {len(articles)} 篇",
        "",
    ]
    if not articles:
        lines.append(f"最近 {days} 天没有找到包含“{_markdown_text(keyword)}”的文章。")
        return {
            "keyword": keyword,
            "days": days,
            "articles": articles,
            "markdown": "\n".join(lines) + "\n",
        }

    for article in articles:
        title = _markdown_text(str(article.get("title") or "（无标题）"))
        source = _markdown_text(str(article.get("feed_title") or "未知来源"))
        excerpt = _article_excerpt(article)
        published = _markdown_text(_article_datetime_text(article))
        link = _markdown_url(str(article.get("link") or "").strip())
        lines.extend([f"## {title}", "", f"- 来源：{source}", f"- 发布时间：{published}"])
        if excerpt:
            lines.append(f"- 摘要：{_markdown_text(excerpt)}")
        if link:
            lines.append(f"- 原文：[查看原文](<{link}>)")
        else:
            lines.append("- 原文：未提供可用链接")
        lines.append("")

    return {
        "keyword": keyword,
        "days": days,
        "articles": articles,
        "markdown": "\n".join(lines).rstrip() + "\n",
    }
