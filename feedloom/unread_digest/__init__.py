"""按订阅源整理未读文章并导出 Markdown。"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit


_MARKDOWN_PUNCTUATION = re.compile(r"([\\`*_{}\[\]<>()#+\-.!|~])")


def _text(value: object) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _escape_markdown(value: str) -> str:
    return _MARKDOWN_PUNCTUATION.sub(r"\\\1", value)


def _safe_link(value: object) -> str:
    link = _text(value)
    if not link or any(ord(character) < 32 or ord(character) == 127 for character in link):
        return ""
    try:
        parsed = urlsplit(link)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return quote(link, safe=":/?#[]@!$&'()*+,;=%-._~")


def generate_unread_digest(store, *, feed_id: str | None = None) -> dict:
    """Return unread articles grouped by source, optionally limited to one feed."""
    articles = store.articles(feed_id=feed_id, limit=None, read_status="unread")
    groups_by_feed: dict[str, dict] = {}
    for article in articles:
        selected = dict(article)
        selected["published_at"] = _text(
            selected.get("published") or selected.get("fetched_at")
        )
        source_id = _text(selected.get("feed_id"))
        source = _text(selected.get("feed_title")) or source_id or "未知订阅源"
        key = source_id or source
        group = groups_by_feed.setdefault(
            key,
            {"feed_id": source_id, "source": source, "articles": [], "count": 0},
        )
        group["articles"].append(selected)
        group["count"] += 1

    groups = list(groups_by_feed.values())
    return {
        "feed_id": feed_id or "",
        "groups": groups,
        "articles": [article for group in groups for article in group["articles"]],
        "count": len(articles),
        "source_count": len(groups),
    }


def export_unread_digest_markdown(digest: dict) -> str:
    """Render source-grouped unread articles as Markdown."""
    count = int(digest.get("count", 0) or 0)
    source_count = int(digest.get("source_count", len(digest.get("groups", []))) or 0)
    lines = ["# 未读文章", "", f"> 共 {count} 篇 · {source_count} 个来源", ""]
    if not digest.get("articles"):
        lines.extend(["当前没有未读文章。", ""])
        return "\n".join(lines)

    for group in digest.get("groups", []):
        source = _escape_markdown(_text(group.get("source")) or "未知订阅源")
        lines.extend((f"## {source}", ""))
        for article in group.get("articles", []):
            title = _escape_markdown(_text(article.get("title")) or "（无标题）")
            lines.extend((f"### {title}", ""))
            published = _text(article.get("published"))
            fetched = _text(article.get("fetched_at"))
            if published:
                lines.append(f"- 发布时间：{_escape_markdown(published)}")
            elif fetched:
                lines.append(f"- 抓取时间：{_escape_markdown(fetched)}")
            link = _safe_link(article.get("link"))
            if link:
                lines.append(f"- 原文链接：[打开原文](<{link}>)")
            else:
                raw_link = _text(article.get("link"))
                lines.append(
                    f"- 原文链接：{_escape_markdown(raw_link)}" if raw_link else "- 原文链接：（无）"
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = ["export_unread_digest_markdown", "generate_unread_digest"]
