"""OPML transfer helpers for subscription management."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..subscription_opml import (
    parse_opml,
    to_opml as _to_opml,
    url_identity,
    valid_feed_url,
)


def preview_opml(
    source: str | bytes, existing_feeds: Iterable[Mapping[str, object]]
) -> list[dict[str, object]]:
    """Return parsed subscriptions with an ``exists`` flag for previewing."""
    existing_urls = {
        url_identity(str(feed.get("url", "")))
        for feed in existing_feeds
        if feed.get("url")
    }
    return [
        {**feed, "exists": url_identity(feed["url"]) in existing_urls}
        for feed in parse_opml(source)
    ]


def import_selected(
    store,
    feeds: Iterable[Mapping[str, object]],
) -> dict[str, int]:
    """Add selected preview entries, skipping subscriptions already in the store."""
    selected = []
    for feed in feeds:
        url = str(feed.get("url", "")).strip()
        if not valid_feed_url(url):
            raise ValueError(f"无效订阅地址：{url}")
        selected.append((feed, url, url_identity(url)))

    existing = {url_identity(feed["url"]) for feed in store.feeds()}
    added = 0
    skipped = 0

    for feed, url, identity in selected:
        if identity in existing:
            skipped += 1
            continue
        store.add_feed(
            url,
            title=str(feed.get("title", "")).strip() or None,
            category=str(feed.get("category", "")).strip() or None,
            site_url=str(feed.get("site_url", "")).strip() or None,
            feed_type=str(feed.get("type", "")).strip() or None,
        )
        existing.add(identity)
        added += 1

    return {"added": added, "skipped": skipped}


def export_opml(store, title: str = "Feedloom 订阅清单") -> str:
    """Export every stored subscription as OPML."""
    return _to_opml(store.feeds(), title=title)


__all__ = ["export_opml", "import_selected", "preview_opml"]
