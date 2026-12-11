"""标题关键词屏蔽规则。"""

from __future__ import annotations


def source_feed_ids(article: dict) -> set[str]:
    """Return every feed represented by an article, including merged duplicates."""
    feed_ids = {str(article.get("feed_id", ""))}
    sources = (
        article.get("duplicate_sources", [])
        if article.get("duplicate_merged")
        else []
    )
    if isinstance(sources, list):
        feed_ids.update(
            str(source.get("feed_id", ""))
            for source in sources
            if isinstance(source, dict)
        )
    feed_ids.discard("")
    return feed_ids


def matches(rule: dict, article: dict) -> bool:
    """Return whether a title keyword rule matches the article and its source."""
    keyword = str(rule.get("keyword", "")).strip().casefold()
    if not keyword or keyword not in str(article.get("title", "")).casefold():
        return False
    feed_id = str(rule.get("feed_id", "")).strip()
    return not feed_id or feed_id in source_feed_ids(article)

