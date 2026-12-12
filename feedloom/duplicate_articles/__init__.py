"""Duplicate article matching helpers for the reading list."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


_TRACKING_PARAMETERS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
}


def normalize_link(value: object) -> str:
    """Return a stable identity for an HTTP article URL."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return ""
    scheme = parts.scheme.casefold()
    if scheme not in {"http", "https"} or not hostname:
        return ""

    host = hostname.casefold()
    if ":" in host:
        host = f"[{host}]"
    if port and not (scheme == "http" and port == 80) and not (
        scheme == "https" and port == 443
    ):
        host = f"{host}:{port}"

    path = parts.path or "/"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.casefold() not in _TRACKING_PARAMETERS
        and not key.casefold().startswith("utm_")
    ]
    query.sort()
    return urlunsplit((scheme, host, path, urlencode(query, doseq=True), ""))


def normalize_title(value: object) -> str:
    """Normalize a title for exact, cross-feed duplicate matching."""
    title = unicodedata.normalize("NFKC", str(value or "")).casefold()
    characters = [
        " " if unicodedata.category(char).startswith(("Z", "C")) else char
        for char in title
    ]
    normalized = re.sub(r"\s+", " ", "".join(characters)).strip()
    # The parser uses this placeholder when a feed omits its title. Treating
    # placeholders as real titles would merge unrelated untitled entries.
    if normalized.strip(" .:：()[]（）【】") in {"无标题", "untitled", "no title"}:
        return ""
    return normalized


def article_sources(article: dict) -> list[dict]:
    """Return the original feed records represented by one saved article."""
    saved_sources = article.get("duplicate_sources")
    if isinstance(saved_sources, list) and saved_sources:
        return [dict(source) for source in saved_sources if isinstance(source, dict)]
    return [
        {
            "article_id": article.get("id", ""),
            "feed_id": article.get("feed_id", ""),
            "feed_title": article.get("feed_title", ""),
            "link": article.get("link", ""),
            "title": article.get("title", ""),
        }
    ]


def merge_sources(articles: list[dict]) -> list[dict]:
    """Collect original feed links from articles, retaining their input order."""
    sources: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for article in articles:
        for source in article_sources(article):
            feed_id = str(source.get("feed_id") or "")
            article_id = str(source.get("article_id") or "")
            identity = (feed_id, article_id or normalize_link(source.get("link")))
            if identity in seen:
                continue
            seen.add(identity)
            sources.append(source)
    return sources


def _source_scope(source: dict) -> str:
    return str(source.get("feed_id") or source.get("article_id") or "")


def find_duplicate_groups(articles: list[dict]) -> list[list[dict]]:
    """Find connected cross-feed groups by normalized URL or exact title."""
    parents = list(range(len(articles)))

    def root(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for normalize, field in ((normalize_link, "link"), (normalize_title, "title")):
        matches: dict[str, dict[str, set[int]]] = {}
        for index, article in enumerate(articles):
            if article.get("duplicate_absorbed"):
                continue
            for source in article_sources(article):
                key = normalize(source.get(field))
                if key:
                    matches.setdefault(key, {}).setdefault(_source_scope(source), set()).add(index)
        for by_scope in matches.values():
            # If one subscription has multiple entries with the same title,
            # there is no reliable way to know which one matches another feed.
            # Leave that key ungrouped instead of merging every same-feed row.
            ambiguous = any(len(indices) > 1 for indices in by_scope.values())
            if len(by_scope) < 2 or ambiguous:
                continue
            indices = [next(iter(scope_indices)) for scope_indices in by_scope.values()]
            first_index = indices[0]
            for index in indices[1:]:
                first_root = root(first_index)
                current_root = root(index)
                if first_root != current_root:
                    parents[current_root] = first_root

    grouped: dict[int, list[dict]] = {}
    for index, article in enumerate(articles):
        if article.get("duplicate_absorbed"):
            continue
        grouped.setdefault(root(index), []).append(article)

    groups = [
        group
        for group in grouped.values()
        if len({_source_scope(source)
                for article in group
                for source in article_sources(article)}) > 1
    ]
    grouped_ids = {
        str(article.get("id") or "")
        for group in groups
        for article in group
    }
    groups.extend(
        [article]
        for article in articles
        if article.get("duplicate_merged")
        and str(article.get("id") or "") not in grouped_ids
        and len({_source_scope(source) for source in article_sources(article)}) > 1
    )
    return groups


def _group_id(group: list[dict]) -> str:
    identities = sorted(
        str(source.get("article_id") or source.get("link") or "")
        for article in group
        for source in article_sources(article)
    )
    digest = hashlib.sha256("\0".join(identities).encode("utf-8")).hexdigest()
    return digest[:12]


def annotate_duplicate_articles(articles: list[dict]) -> list[dict]:
    """Add duplicate group id, source count, and links to copied article rows."""
    result = [dict(article) for article in articles]
    for article in result:
        article.pop("duplicate_group_id", None)
        article.pop("duplicate_count", None)
        article["duplicate_merged"] = bool(article.get("duplicate_merged"))

    groups = find_duplicate_groups(result)
    by_id = {str(article.get("id") or ""): article for article in result}
    for group in groups:
        sources = merge_sources(group)
        feed_count = len({_source_scope(source) for source in sources})
        group_id = _group_id(group)
        for item in group:
            article_id = str(item.get("id") or "")
            annotated = by_id.get(article_id)
            if annotated is not None:
                annotated["duplicate_group_id"] = group_id
                annotated["duplicate_count"] = feed_count
                annotated["duplicate_sources"] = [dict(source) for source in sources]
    return result


annotate_articles = annotate_duplicate_articles


__all__ = [
    "annotate_articles",
    "annotate_duplicate_articles",
    "article_sources",
    "find_duplicate_groups",
    "merge_sources",
    "normalize_link",
    "normalize_title",
]
