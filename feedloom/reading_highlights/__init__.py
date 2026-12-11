"""阅读摘录的数据格式与校验。"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4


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
    """创建一条带有可选正文位置和短上下文的摘录记录。

    偏移按阅读器的规范化纯文本坐标保存。短上下文让界面能在正文轻微
    变化时尝试重新定位；规范化引文始终单独保存。
    """
    quote = " ".join(str(quote).split())
    if not article_id.strip():
        raise ValueError("文章标识不能为空")
    if not quote:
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
    context_before = " ".join(str(context_before or "").split())[-80:]
    context_after = " ".join(str(context_after or "").split())[:80]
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
