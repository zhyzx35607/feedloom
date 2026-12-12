"""订阅文章阅读重点的持久化记录格式。"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4


def _slice_utf16(value: str, limit: int, from_end: bool = False) -> str:
    """按浏览器字符串坐标保留上下文，同时避免截断代理对。"""
    selected = []
    units = 0
    characters = reversed(value) if from_end else iter(value)
    for character in characters:
        width = 2 if ord(character) > 0xFFFF else 1
        if units + width > limit:
            break
        selected.append(character)
        units += width
    if from_end:
        selected.reverse()
    return "".join(selected)


def create_highlight(
    article_id: str,
    quote: str,
    note: str = "",
    start_offset: int | None = None,
    end_offset: int | None = None,
    context_before: str = "",
    context_after: str = "",
    source: str | None = None,
) -> dict:
    """创建保留用户原始选区和正文位置的阅读重点记录。"""
    quote = str(quote)
    if not article_id.strip():
        raise ValueError("文章标识不能为空")
    if not quote.strip():
        raise ValueError("请先选择要保存的文字")
    if source not in (None, "subscription", "fulltext"):
        raise ValueError("摘录正文来源无效")
    if (start_offset is None) != (end_offset is None):
        raise ValueError("摘录位置不完整")
    if start_offset is not None:
        if (
            isinstance(start_offset, bool)
            or isinstance(end_offset, bool)
            or not isinstance(start_offset, int)
            or not isinstance(end_offset, int)
            or start_offset < 0
            or end_offset <= start_offset
        ):
            raise ValueError("摘录位置无效")
    context_before = _slice_utf16(str(context_before or ""), 80, from_end=True)
    context_after = _slice_utf16(str(context_after or ""), 80)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "id": uuid4().hex,
        "article_id": article_id,
        "quote": quote,
        "note": str(note).strip(),
        "start_offset": start_offset,
        "end_offset": end_offset,
        "context_before": context_before,
        "context_after": context_after,
        "source": source,
        "created_at": created_at,
        "updated_at": created_at,
    }
