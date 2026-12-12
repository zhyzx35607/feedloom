"""Validation helpers for scheduled reading dates."""

from __future__ import annotations

import re
from datetime import date


_DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")


def validate_scheduled_date(value: str) -> str:
    """Return a valid calendar date in strict YYYY-MM-DD format."""
    if not isinstance(value, str) or not _DATE_PATTERN.fullmatch(value):
        raise ValueError("排期日期必须使用 YYYY-MM-DD 格式")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("排期日期不是有效日期") from exc
    if parsed.isoformat() != value:
        raise ValueError("排期日期必须使用 YYYY-MM-DD 格式")
    return value
