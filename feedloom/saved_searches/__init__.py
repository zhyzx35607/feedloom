"""Named combinations of article filters."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4


READ_STATUSES = {"all", "unread", "read"}


def normalize(values: dict, existing: dict | None = None) -> dict:
    """Return a saved-search record with a consistent, user-facing shape."""
    if not isinstance(values, dict):
        raise ValueError("筛选条件格式无效")

    data = {**(existing or {}), **values}
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("请填写筛选名称")

    feed_ids = data.get("feed_ids", [])
    if not isinstance(feed_ids, list):
        raise ValueError("订阅来源必须是列表")
    selected_feed_ids = list(
        dict.fromkeys(
            str(item).strip() for item in feed_ids if str(item).strip()
        )
    )

    tags = data.get("tags", [])
    if not isinstance(tags, list):
        raise ValueError("文章标签必须是列表")
    selected_tags = list(
        dict.fromkeys(str(item).strip() for item in tags if str(item).strip())
    )

    read_status = str(data.get("read_status") or "all").strip()
    if read_status not in READ_STATUSES:
        raise ValueError("阅读状态必须是 all、unread 或 read")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "id": str(data.get("id") or uuid4().hex[:12]),
        "name": name,
        "query": str(data.get("query") or "").strip(),
        "feed_ids": selected_feed_ids,
        "tags": selected_tags,
        "read_status": read_status,
        "created_at": str(data.get("created_at") or now),
        "updated_at": now,
    }


def matches(search: dict, article: dict) -> bool:
    """Return whether an article satisfies a saved search's non-text filters."""
    feed_ids = search.get("feed_ids", [])
    if feed_ids:
        article_feed_ids = {str(article.get("feed_id", ""))}
        article_feed_ids.update(
            str(source.get("feed_id", ""))
            for source in article.get("duplicate_sources", [])
            if isinstance(source, dict)
        )
        if not article_feed_ids.intersection(str(feed_id) for feed_id in feed_ids):
            return False

    article_tags = article.get("tags", [])
    article_tags = (
        {str(tag).casefold() for tag in article_tags}
        if isinstance(article_tags, list)
        else set()
    )
    if any(str(tag).casefold() not in article_tags for tag in search.get("tags", [])):
        return False

    read_status = search.get("read_status", "all")
    if read_status == "unread" and article.get("read_at"):
        return False
    if read_status == "read" and not article.get("read_at"):
        return False
    return True
