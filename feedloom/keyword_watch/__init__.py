"""Keyword matching for articles saved from subscribed feeds."""

from __future__ import annotations


RULE_FIELDS = {"title", "summary", "content", "author"}


def matches(rule: dict, article: dict) -> bool:
    """Return whether the article matches a rule's keyword in its selected fields."""
    keyword = str(rule.get("keyword", "")).strip().casefold()
    if not keyword:
        return False

    fields = rule.get("fields") or ["title", "summary", "content", "author"]
    return any(
        keyword in str(article.get(field, "")).casefold()
        for field in fields
        if field in RULE_FIELDS
    )
