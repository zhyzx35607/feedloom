"""Ordering helpers for the persistent reading queue."""

from __future__ import annotations


def ordered_queue_ids(queue: dict, articles: dict) -> list[str]:
    """Return queued article IDs in saved order, with date order for legacy data."""
    entries = [
        (article_id, item)
        for article_id, item in queue.items()
        if isinstance(item, dict) and article_id in articles
    ]
    positioned = [
        (article_id, item)
        for article_id, item in entries
        if isinstance(item.get("position"), int)
        and not isinstance(item.get("position"), bool)
        and item["position"] > 0
    ]
    if positioned:
        positioned.sort(key=lambda entry: (entry[1]["position"], entry[0]))
        positioned_ids = {article_id for article_id, _ in positioned}
        legacy = [entry for entry in entries if entry[0] not in positioned_ids]
        legacy.sort(
            key=lambda entry: (
                articles[entry[0]].get("published", ""),
                articles[entry[0]].get("fetched_at", ""),
            ),
            reverse=True,
        )
        return [article_id for article_id, _ in positioned + legacy]

    entries.sort(
        key=lambda entry: (
            articles[entry[0]].get("published", ""),
            articles[entry[0]].get("fetched_at", ""),
        ),
        reverse=True,
    )
    return [article_id for article_id, _ in entries]


def normalize_queue_order(queue: dict, articles: dict) -> list[str]:
    """Make saved positions contiguous and discard entries without an article."""
    for article_id in list(queue):
        if article_id not in articles or not isinstance(queue[article_id], dict):
            del queue[article_id]
    article_ids = ordered_queue_ids(queue, articles)
    for position, article_id in enumerate(article_ids, start=1):
        queue[article_id]["position"] = position
    return article_ids


def move_queue_item(queue: dict, articles: dict, article_id: str, position: int) -> None:
    """Move a queued article to a 1-based position and renumber the queue."""
    article_ids = ordered_queue_ids(queue, articles)
    if article_id not in article_ids:
        raise ValueError(f"文章不在稍后阅读队列中: {article_id}")
    if position < 1 or position > len(article_ids):
        raise ValueError(f"队列位置必须在 1 到 {len(article_ids)} 之间")
    article_ids.remove(article_id)
    article_ids.insert(position - 1, article_id)
    for item_position, item_id in enumerate(article_ids, start=1):
        queue[item_id]["position"] = item_position
