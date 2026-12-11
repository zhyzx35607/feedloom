"""将选中的阅读摘录导出为 Markdown。"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from urllib.parse import quote


_MARKDOWN_PUNCTUATION = re.compile(r"([\\`*_{}\[\]<>()#+\-.!|~])")


def _text(item: Mapping[str, object], field: str, default: str = "") -> str:
    value = item.get(field)
    return str(value).strip() if value is not None else default


def _escape_markdown(value: str) -> str:
    return _MARKDOWN_PUNCTUATION.sub(r"\\\1", value)


def _blockquote(value: str) -> list[str]:
    return [f"> {_escape_markdown(line)}" for line in value.split("\n")]


def _link_destination(value: str) -> str:
    # Angle-bracket Markdown destinations support ordinary URL punctuation,
    # while spaces and angle brackets must be percent-encoded.
    return quote(value, safe=":/?#[]@!$&'()*+,;=%-._~")


def export_highlights_markdown(
    highlights: Iterable[Mapping[str, object]],
) -> str:
    """导出摘录列表，按文章分组并保留文章链接、引文和批注。"""
    groups: dict[str, tuple[str, str, list[Mapping[str, object]]]] = {}
    for index, highlight in enumerate(highlights):
        title = _text(highlight, "title", "（无标题）") or "（无标题）"
        link = _text(highlight, "link")
        article_id = _text(highlight, "article_id")
        group_key = article_id or link or title or f"摘录-{index}"
        if group_key not in groups:
            groups[group_key] = (title, link, [])
        groups[group_key][2].append(highlight)

    lines = ["# 阅读摘录", ""]
    if not groups:
        return "# 阅读摘录\n\n未选择摘录。\n"

    for title, link, items in groups.values():
        lines.extend((f"## {_escape_markdown(title)}", ""))
        if link:
            destination = _link_destination(link)
            lines.append(f"原文链接：[打开原文](<{destination}>)")
        else:
            lines.append("原文链接：（无）")
        lines.append("")

        for number, highlight in enumerate(items, start=1):
            quote_text = _text(highlight, "quote")
            note = _text(highlight, "note")
            lines.extend((f"### 摘录 {number}", "", *_blockquote(quote_text), ""))
            if note:
                lines.extend(("**批注**", "", *_blockquote(note), ""))

    return "\n".join(lines).rstrip() + "\n"
