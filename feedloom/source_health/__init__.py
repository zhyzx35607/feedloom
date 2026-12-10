"""订阅源健康状态的展示数据。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _timestamp(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _error_summary(error: str, limit: int = 180) -> str:
    summary = " ".join(str(error).split())
    if len(summary) > limit:
        return summary[: limit - 1].rstrip() + "…"
    return summary


def feed_health_rows(
    feeds: list[dict],
    article_counts: dict[str, int],
    stale_after_days: int = 7,
    now: datetime | None = None,
) -> list[dict]:
    """为订阅源生成健康状态行，保留原始 feed 字段以供现有页面复用。"""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    stale_after = timedelta(days=max(1, stale_after_days))
    rows = []

    for feed in feeds:
        last_fetched_at = feed.get("last_fetched_at") or feed.get("updated_at", "")
        last_success_at = feed.get("last_success_at") or feed.get("updated_at", "")
        last_success = _timestamp(last_success_at)
        last_attempt_status = feed.get("last_attempt_status", "")
        stale_days = max(0, (current_time - last_success).days) if last_success else None
        is_stale = bool(last_success and current_time - last_success >= stale_after)

        if last_attempt_status == "failure":
            status = "failure"
        elif last_success is None:
            status = "pending"
        elif is_stale:
            status = "stale"
        else:
            status = "success"

        error = str(feed.get("last_error", "") or "")
        row = {
            **feed,
            "status": status,
            "last_fetched_at": last_fetched_at,
            "last_success_at": last_success_at,
            "consecutive_failures": max(0, int(feed.get("consecutive_failures", 0) or 0)),
            "article_count": article_counts.get(str(feed.get("id", "")), 0),
            "last_error": error,
            "error_summary": _error_summary(error),
            "redirect_candidate_url": str(feed.get("redirect_candidate_url", "") or ""),
            "stale_days": stale_days,
            "is_stale": is_stale,
            # 仅在已有抓取失败、需要用户再次执行时显示待重试。
            "retry_pending": last_attempt_status == "failure",
        }
        rows.append(row)

    return rows


__all__ = ["feed_health_rows"]
