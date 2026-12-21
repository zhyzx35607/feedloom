"""Named combinations of article filters."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from uuid import uuid4


READ_STATUSES = {"all", "unread", "read"}
KEYWORD_MATCH_MODES = {"any", "all"}
SEARCHABLE_FIELDS = ("title", "summary", "content", "fulltext_text")
MATCH_SCOPES = {"all_text", "title_summary"}
MATCH_SCOPE_FIELDS = {
    "all_text": SEARCHABLE_FIELDS,
    "title_summary": ("title", "summary"),
}


def _normalize_keywords(value: object) -> list[str]:
    if isinstance(value, str):
        values = re.split(r"[,，、;；\n\r]+", value)
    elif isinstance(value, list):
        values = value
    else:
        raise ValueError("关键词必须是列表或文本")

    keywords = []
    seen = set()
    for item in values:
        keyword = str(item).strip()
        folded = keyword.casefold()
        if keyword and folded not in seen:
            keywords.append(keyword)
            seen.add(folded)
    return keywords


def normalize(values: dict, existing: dict | None = None) -> dict:
    """Return a saved-search record with a consistent, user-facing shape."""
    if not isinstance(values, dict):
        raise ValueError("筛选条件格式无效")

    data = {**(existing or {}), **values}
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("请填写筛选名称")

    keywords = _normalize_keywords(data.get("keywords", []))
    keyword_mode = str(data.get("keyword_mode") or "any").strip()
    if keyword_mode not in KEYWORD_MATCH_MODES:
        raise ValueError("关键词匹配方式必须是 any 或 all")

    match_scope = str(data.get("match_scope") or "all_text").strip()
    if match_scope not in MATCH_SCOPES:
        raise ValueError("关键词匹配范围必须是 all_text 或 title_summary")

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
        "keywords": keywords,
        "keyword_mode": keyword_mode,
        "match_scope": match_scope,
        "feed_ids": selected_feed_ids,
        "tags": selected_tags,
        "read_status": read_status,
        "created_at": str(data.get("created_at") or now),
        "updated_at": now,
    }


def matches(search: dict, article: dict) -> bool:
    """Return whether an article satisfies a saved search's conditions."""
    keywords = search.get("keywords", [])
    if keywords:
        matched_keywords = match_evidence(search, article)
        keyword_mode = search.get("keyword_mode", "any")
        if keyword_mode == "all" and len(matched_keywords) != len(keywords):
            return False
        if keyword_mode != "all" and not matched_keywords:
            return False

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


def match_evidence(search: dict, article: dict) -> list[dict]:
    """Return each matched keyword and the searchable fields containing it."""
    keywords = search.get("keywords", [])
    if not keywords:
        query = str(search.get("query") or "").strip()
        keywords = [query] if query else []

    evidence = []
    match_scope = search.get("match_scope", "all_text")
    searchable_fields = MATCH_SCOPE_FIELDS.get(match_scope, SEARCHABLE_FIELDS)
    for keyword in keywords:
        keyword = str(keyword)
        folded_keyword = keyword.casefold()
        locations = [
            field
            for field in searchable_fields
            if folded_keyword in str(article.get(field, "")).casefold()
        ]
        if locations:
            evidence.append({"keyword": keyword, "locations": locations})
    return evidence
