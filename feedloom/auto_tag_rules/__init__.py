"""Keyword and source rules for applying labels to saved articles."""

from __future__ import annotations


RULE_FIELDS = {"title", "content"}


def matches(rule: dict, article: dict) -> bool:
    """Return whether an article satisfies a rule's source and keyword conditions."""
    feed_id = rule.get("feed_id")
    if feed_id and article.get("feed_id") != feed_id:
        return False

    keyword = str(rule.get("keyword", "")).strip().casefold()
    if not keyword:
        return bool(feed_id)

    fields = rule.get("fields") or ["title", "content"]
    texts = []
    for field in fields:
        if field == "title":
            texts.append(str(article.get("title", "")))
        elif field == "content":
            texts.extend(
                str(article.get(name, ""))
                for name in ("content", "fulltext_text")
            )
    return any(keyword in text.casefold() for text in texts)


def add_tag(article: dict, tag: str) -> bool:
    """Add a tag while retaining all existing labels and avoiding duplicates."""
    tags = article.get("tags")
    if not isinstance(tags, list):
        tags = []
        article["tags"] = tags
    if any(str(existing).casefold() == tag.casefold() for existing in tags):
        return False
    tags.append(tag)
    return True
