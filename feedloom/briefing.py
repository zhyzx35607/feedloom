"""Build a readable Markdown digest from the local article store."""

from __future__ import annotations

from datetime import date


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
