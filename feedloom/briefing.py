"""Build a readable Markdown digest from the local article store."""

from __future__ import annotations

from datetime import date
from html import escape
from urllib.parse import quote


def _markdown_text(value: str) -> str:
    special = r"\\`*_{}[]()#+-.!|>"
    value = escape(" ".join(value.split()), quote=False)
    return "".join(f"\\{character}" if character in special else character for character in value)


def _markdown_url(value: str) -> str:
    return quote(value, safe=":/?#[]@!$&'()*+,;=%")


def briefing_articles(store) -> list[dict]:
    feeds = {feed["id"]: feed for feed in store.feeds()}
    articles = store.articles(limit=500)
    grouped: dict[str, list[dict]] = {}
    for article in articles:
        grouped.setdefault(article.get("feed_id", ""), []).append(article)

    selected = []
    for feed_id, entries in grouped.items():
        feed = feeds.get(feed_id, {})
        for article in entries:
            if len(selected) >= 30:
                return selected
            item = dict(article)
            item.setdefault("feed_title", feed.get("title", "未命名订阅源"))
            selected.append(item)
    return selected


def generate_briefing(store, for_date: date | None = None) -> str:
    day = for_date or date.today()
    articles = briefing_articles(store)
    lines = [f"# 每日订阅简报 · {day.isoformat()}", ""]
    if not articles:
        lines.extend(["今天还没有文章。请先添加订阅源并运行更新。", ""])
        return "\n".join(lines)

    current_feed_id = None
    for article in articles:
        feed_id = article.get("feed_id", "")
        if feed_id != current_feed_id:
            if current_feed_id is not None:
                lines.append("")
            lines.extend([f"## {article.get('feed_title') or '未命名订阅源'}", ""])
            current_feed_id = feed_id
        title = article.get("title") or "（无标题）"
        link = article.get("link", "")
        lines.append(f"- [{title}]({link})" if link else f"- {title}")
        summary = (article.get("summary") or article.get("content") or "").strip()
        if summary:
            excerpt = " ".join(summary.split())
            if len(excerpt) > 360:
                excerpt = excerpt[:357].rstrip() + "…"
            lines.append(f"  {excerpt}")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def generate_topic_briefing(briefing: dict) -> str:
    """生成可分享、可留档的专题简报 Markdown。"""
    updated_at = str(briefing.get("updated_at", ""))
    day = updated_at[:10] if len(updated_at) >= 10 else date.today().isoformat()
    title = _markdown_text(str(briefing.get("title") or "未命名专题"))
    lines = [f"# {title}", "", f"> 专题简报 · {day}", ""]
    articles = briefing.get("articles", [])
    if not articles:
        lines.extend(["本专题暂时没有文章。", ""])
        return "\n".join(lines)

    for article in articles:
        article_title = _markdown_text(str(article.get("title") or "（无标题）"))
        lines.extend([f"## {article_title}", ""])
        summary = (article.get("summary") or article.get("content") or "").strip()
        if summary:
            lines.extend([f"- 摘要：{_markdown_text(summary)}"])
        else:
            lines.append("- 摘要：暂无摘要")
        source = article.get("feed_title") or article.get("source") or "未注明来源"
        lines.append(f"- 来源：{_markdown_text(str(source))}")
        link = str(article.get("link") or "").strip()
        if link:
            lines.append(f"- 原文：[查看原文](<{_markdown_url(link)}>)")
        else:
            lines.append("- 原文：未提供链接")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
