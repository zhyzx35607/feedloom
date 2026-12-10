"""Weekly reading statistics for saved Feedloom articles."""

from datetime import date, datetime, time, timedelta, timezone


def _week_monday(value: date | str | None) -> date:
    if value is None:
        selected = datetime.now(timezone.utc).date()
    elif isinstance(value, datetime):
        selected = value.date()
    elif isinstance(value, date):
        selected = value
    else:
        selected = date.fromisoformat(value)
    return selected - timedelta(days=selected.weekday())


def _read_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_weekly_stats(
    articles: list[dict], feeds: list[dict], week_start: date | str | None = None
) -> dict:
    """Summarize weekly reads, the current unread backlog, and counts by source."""
    monday = _week_monday(week_start)
    start = datetime.combine(monday, time.min, tzinfo=timezone.utc)
    next_monday = start + timedelta(days=7)
    previous_monday = start - timedelta(days=7)

    source_rows = {
        str(feed.get("id", "")): {
            "feed_id": str(feed.get("id", "")),
            "feed_title": str(feed.get("title") or feed.get("id") or "未知来源"),
            "read_count": 0,
            "unread_count": 0,
        }
        for feed in feeds
    }
    unknown_sources: dict[str, dict] = {}
    read_count = 0
    previous_read_count = 0
    unread_count = 0

    for article in articles:
        if article.get("duplicate_absorbed"):
            continue

        source_titles = {str(article.get("feed_id", "")): str(article.get("feed_title") or "")}
        if article.get("duplicate_merged"):
            for duplicate_source in article.get("duplicate_sources", []):
                if not isinstance(duplicate_source, dict):
                    continue
                feed_id = str(duplicate_source.get("feed_id") or "")
                if feed_id:
                    source_titles[feed_id] = str(duplicate_source.get("feed_title") or "")
        source_ids = set(source_titles) or {""}
        article_sources = []
        for feed_id in source_ids:
            source = source_rows.get(feed_id)
            if source is None:
                source = unknown_sources.setdefault(
                    feed_id,
                    {
                        "feed_id": feed_id,
                        "feed_title": source_titles.get(feed_id) or "未知来源",
                        "read_count": 0,
                        "unread_count": 0,
                    },
                )
            article_sources.append(source)

        read_at = article.get("read_at")
        if not read_at:
            unread_count += 1
            for source in article_sources:
                source["unread_count"] += 1
            continue

        try:
            read_time = _read_time(str(read_at))
        except ValueError:
            continue

        if start <= read_time < next_monday:
            read_count += 1
            for source in article_sources:
                source["read_count"] += 1
        elif previous_monday <= read_time < start:
            previous_read_count += 1

    sources = sorted(
        [*source_rows.values(), *unknown_sources.values()],
        key=lambda source: source["feed_title"].casefold(),
    )
    return {
        "week_start": monday.isoformat(),
        "week_end": next_monday.date().isoformat(),
        "read_count": read_count,
        "previous_read_count": previous_read_count,
        "change": read_count - previous_read_count,
        "unread_count": unread_count,
        "sources": sources,
    }
