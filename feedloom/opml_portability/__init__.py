"""Feedloom OPML parsing, preview, import, and export helpers.

Subscriptions have one category field, so nested OPML folders are stored as a
slash-separated category path (for example, ``科技 / 人工智能``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlsplit
from xml.etree import ElementTree


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].casefold()


def _attribute(element: ElementTree.Element, name: str) -> str:
    wanted = name.casefold()
    return next(
        (value.strip() for key, value in element.attrib.items() if key.casefold() == wanted),
        "",
    )


def _has_attribute(element: ElementTree.Element, name: str) -> bool:
    wanted = name.casefold()
    return any(key.casefold() == wanted for key in element.attrib)


def valid_feed_url(url: str) -> bool:
    """Return whether *url* is an HTTP(S) URL usable as a feed address."""
    if any(character.isspace() for character in url):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme.casefold() in {"http", "https"} and bool(parts.hostname) and (
        port is None or 0 < port <= 65535
    )


# Query parameter names that commonly carry credentials or bearer tokens.  The
# comparison below removes separators, so ``api-key`` and ``api_key`` are
# handled consistently while ordinary parameters such as ``topic`` remain
# exportable.
_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "accesstoken",
        "apikey",
        "auth",
        "authorization",
        "password",
        "passwd",
        "pwd",
        "secret",
        "clientsecret",
        "refreshtoken",
        "credential",
        "credentials",
        "session",
        "sessionid",
        "jwt",
        "signature",
        "sig",
        "key",
    }
)
_SENSITIVE_QUERY_SUFFIXES = (
    "token",
    "apikey",
    "password",
    "passwd",
    "secret",
    "credential",
    "signature",
)


def _normalized_query_key(key: str) -> str:
    return "".join(character for character in key.casefold() if character.isalnum())


def url_has_credentials(url: str) -> bool:
    """Return whether *url* contains URL userinfo or a sensitive query key.

    This helper intentionally does not decide whether a URL is otherwise valid.
    It lets export code omit unsafe addresses without changing the validation
    contract used when subscriptions are imported or added to a store.
    """
    try:
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            return True
        for key, _value in parse_qsl(parts.query, keep_blank_values=True):
            normalized = _normalized_query_key(key)
            if normalized in _SENSITIVE_QUERY_KEYS or any(
                normalized.endswith(suffix) for suffix in _SENSITIVE_QUERY_SUFFIXES
            ):
                return True
    except (TypeError, ValueError):
        # Invalid URLs are reported by valid_feed_url.  Credential detection
        # should remain a safe predicate and never make export fail.
        return False
    return False


def url_identity(url: str) -> str:
    """Return a comparison key while preserving the original saved URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    return f"{parts.scheme.casefold()}://{parts.netloc.casefold()}{parts.path}?{parts.query}#{parts.fragment}"


def _inspect_opml(source: str | bytes) -> dict[str, object]:
    try:
        root = ElementTree.fromstring(source)
    except ElementTree.ParseError as exc:
        raise ValueError(f"OPML 文件格式无效：{exc}") from exc
    if _local(root.tag) != "opml":
        raise ValueError("文件不是有效的 OPML 订阅清单")

    body = next((node for node in root if _local(node.tag) == "body"), None)
    if body is None:
        raise ValueError("OPML 文件缺少订阅清单内容")

    feeds: list[dict[str, str]] = []
    entries: list[dict[str, object]] = []
    seen: set[str] = set()
    duplicates = 0
    invalid = 0

    def visit(nodes: Iterable[ElementTree.Element], parent_categories: tuple[str, ...]) -> None:
        nonlocal duplicates, invalid
        for node in nodes:
            if _local(node.tag) != "outline":
                continue
            url = _attribute(node, "xmlUrl")
            title = _attribute(node, "text") or _attribute(node, "title")
            feed_type = _attribute(node, "type").casefold()
            missing_feed_url = _has_attribute(node, "xmlUrl") or (
                feed_type in {"rss", "atom", "rdf", "json"} and not list(node)
            )
            category = _attribute(node, "category")
            categories = parent_categories
            if category:
                # OPML defines category as a comma-separated category list.
                # Feedloom stores that list in its single category path field.
                categories = tuple(part.strip() for part in category.split(",") if part.strip())
            elif not url and title and not missing_feed_url:
                categories = (*parent_categories, title)

            if url:
                if not valid_feed_url(url):
                    invalid += 1
                    entries.append(
                        {
                            "url": url,
                            "title": title or url,
                            "category": " / ".join(categories),
                            "site_url": _attribute(node, "htmlUrl"),
                            "type": feed_type,
                            "valid": False,
                            "duplicate": False,
                            "error": "订阅地址无效，仅支持 HTTP 或 HTTPS 地址",
                        }
                    )
                else:
                    identity = url_identity(url)
                    duplicate = identity in seen
                    entries.append(
                        {
                            "url": url,
                            "title": title or url,
                            "category": " / ".join(categories),
                            "site_url": _attribute(node, "htmlUrl"),
                            "type": feed_type,
                            "valid": True,
                            "duplicate": duplicate,
                            "error": "",
                        }
                    )
                    if duplicate:
                        duplicates += 1
                    else:
                        seen.add(identity)
                        feeds.append(
                            {
                                "url": url,
                                "title": title or url,
                                "category": " / ".join(categories),
                                "site_url": _attribute(node, "htmlUrl"),
                                "type": feed_type,
                            }
                        )
            elif missing_feed_url:
                invalid += 1
                entries.append(
                    {
                        "url": "",
                        "title": title or "（无标题）",
                        "category": " / ".join(categories),
                        "site_url": _attribute(node, "htmlUrl"),
                        "type": feed_type,
                        "valid": False,
                        "duplicate": False,
                        "error": "缺少订阅地址",
                    }
                )
            visit(list(node), categories)

    visit(list(body), ())
    return {"feeds": feeds, "entries": entries, "duplicates": duplicates, "invalid": invalid}


def inspect_opml(source: str | bytes) -> dict[str, object]:
    """Parse OPML and report unique feeds, repeated addresses, and invalid entries."""
    result = _inspect_opml(source)
    return {key: result[key] for key in ("feeds", "duplicates", "invalid")}


def parse_opml(source: str | bytes) -> list[dict[str, str]]:
    """Parse valid OPML into unique feed records with nested category paths."""
    result = inspect_opml(source)
    if result["invalid"]:
        raise ValueError(f"OPML 中包含 {result['invalid']} 个无效订阅项目")
    return result["feeds"]


def _prepare_export_feeds(
    feeds: Iterable[Mapping[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, str]], int, int]:
    """Filter, normalize, and deduplicate records before OPML serialization.

    The returned values are safe records, credential exclusions, a count of all
    excluded invalid records, and a count of duplicate valid records.  A shallow
    copy gives the serializer a trimmed URL without mutating store data.
    """
    safe_feeds: list[dict[str, object]] = []
    excluded_credentials: list[dict[str, str]] = []
    excluded_invalid = 0
    duplicates = 0
    seen: set[str] = set()

    for feed in feeds:
        raw_value = feed.get("url", "")
        raw_url = "" if raw_value is None else str(raw_value)
        url = raw_url.strip()
        title_value = feed.get("title", "")
        title = "" if title_value is None else str(title_value).strip()
        display_title = title or url

        if url_has_credentials(url):
            excluded_credentials.append(
                {
                    "url": raw_url,
                    "title": display_title,
                    "reason": "订阅地址包含凭据（用户名、密码或敏感查询参数）",
                }
            )
            excluded_invalid += 1
            continue
        if not url or not valid_feed_url(url):
            excluded_invalid += 1
            continue

        identity = url_identity(url)
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)

        normalized = dict(feed)
        normalized["url"] = url
        safe_feeds.append(normalized)

    return safe_feeds, excluded_credentials, excluded_invalid, duplicates


def _serialize_opml(feeds: Iterable[Mapping[str, object]], title: str = "Feedloom 订阅") -> str:
    """Serialize already-filtered, unique feed records into OPML 2.0."""
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = title
    ElementTree.SubElement(head, "dateCreated").text = datetime.now(timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S +0000"
    )
    body = ElementTree.SubElement(root, "body")

    groups: dict[tuple[str, ...], ElementTree.Element] = {(): body}
    for feed in feeds:
        url = str(feed.get("url", "")).strip()

        category = str(feed.get("category", "") or "").strip()
        path = tuple(part.strip() for part in category.split("/") if part.strip())
        parent = body
        prefix: tuple[str, ...] = ()
        for part in path:
            prefix = (*prefix, part)
            group = groups.get(prefix)
            if group is None:
                group = ElementTree.SubElement(parent, "outline", {"text": part, "title": part})
                groups[prefix] = group
            parent = group

        name = str(feed.get("title", "") or url).strip() or url
        attributes = {
            "type": str(feed.get("type", "rss") or "rss"),
            "text": name,
            "title": name,
            "xmlUrl": url,
        }
        site_url = str(feed.get("site_url", "") or "").strip()
        if site_url:
            attributes["htmlUrl"] = site_url
        ElementTree.SubElement(parent, "outline", attributes)

    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def to_opml(feeds: Iterable[Mapping[str, object]], title: str = "Feedloom 订阅") -> str:
    """Create an OPML 2.0 document while preserving titles, URLs, and groups."""
    safe_feeds, _excluded_credentials, _excluded_invalid, _duplicates = _prepare_export_feeds(feeds)
    return _serialize_opml(safe_feeds, title=title)


def preview_opml(
    source: str | bytes, existing_feeds: Iterable[Mapping[str, object]]
) -> list[dict[str, object]]:
    """Return parsed feeds with ``exists`` set for addresses already subscribed."""
    existing_urls = {
        url_identity(str(feed.get("url", "")))
        for feed in existing_feeds
        if feed.get("url")
    }
    return [
        {**feed, "exists": url_identity(feed["url"]) in existing_urls}
        for feed in parse_opml(source)
    ]


def preview_opml_report(
    source: str | bytes, existing_feeds: Iterable[Mapping[str, object]]
) -> dict[str, object]:
    """Return an import preview with feed entries and aggregate counts."""
    result = _inspect_opml(source)
    existing_urls = {
        url_identity(str(feed.get("url", "")))
        for feed in existing_feeds
        if feed.get("url")
    }
    result["feeds"] = [
        {**feed, "exists": url_identity(feed["url"]) in existing_urls}
        for feed in result["feeds"]
    ]
    result["entries"] = [
        {
            **entry,
            "exists": bool(entry["valid"] and url_identity(str(entry["url"])) in existing_urls),
        }
        for entry in result["entries"]
    ]
    return result


def _feeds_in_group(
    feeds: Iterable[Mapping[str, object]], group: str | None
) -> list[Mapping[str, object]]:
    """Return records in *group* and all descendant category paths."""
    selected = list(feeds)
    if not group:
        return selected

    selected_path = tuple(part.strip().casefold() for part in group.split("/") if part.strip())

    def belongs_to_group(feed: Mapping[str, object]) -> bool:
        path = tuple(
            part.strip().casefold()
            for part in str(feed.get("category", "") or "").split("/")
            if part.strip()
        )
        return len(path) >= len(selected_path) and path[: len(selected_path)] == selected_path

    return [feed for feed in selected if belongs_to_group(feed)]


def import_selected(store, feeds: Iterable[Mapping[str, object]]) -> dict[str, object]:
    """Import selected feeds and report each entry's final outcome.

    Invalid preview entries carry ``valid=False`` and are reported individually.
    Raw feed records retain validation before any subscription is written.
    Preview rows marked existing or duplicate remain skipped.
    """
    selected = []
    for feed in feeds:
        if not isinstance(feed, Mapping):
            raise ValueError("订阅项目格式无效")
        url = str(feed.get("url") or "").strip()
        invalid = feed.get("valid") is False
        if not invalid and not valid_feed_url(url):
            raise ValueError(f"无效订阅地址：{url}")
        identity = "" if invalid else url_identity(url)
        selected.append((feed, url, invalid, identity))

    added = 0
    skipped = 0
    invalid_count = 0
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    with store._synchronized():
        existing = {url_identity(str(feed["url"])) for feed in store.feeds()}
        for feed, url, invalid, identity in selected:
            title = str(feed.get("title") or "").strip() or url or "（无标题）"
            category = str(feed.get("category") or "").strip()
            if invalid:
                status = "invalid"
                message = str(feed.get("error") or "").strip() or (
                    "缺少订阅地址" if not url else "订阅地址无效，仅支持 HTTP 或 HTTPS 地址"
                )
                invalid_count += 1
            elif feed.get("duplicate") is True or identity in seen:
                status = "duplicate"
                message = "文件内重复，已跳过"
                skipped += 1
            elif feed.get("exists") is True or identity in existing:
                status = "existing"
                message = "预览时已存在，已跳过" if feed.get("exists") is True else "订阅已存在，已跳过"
                skipped += 1
            else:
                store.add_feed(
                    url,
                    title=title,
                    category=category or None,
                    site_url=str(feed.get("site_url") or "").strip() or None,
                    feed_type=str(feed.get("type") or "").strip() or None,
                )
                existing.add(identity)
                status = "added"
                message = "已新增订阅"
                added += 1
            if not invalid:
                seen.add(identity)
            entries.append(
                {
                    "status": status,
                    "title": title,
                    "url": url,
                    "category": category,
                    "message": message,
                }
            )

    return {"added": added, "skipped": skipped, "invalid": invalid_count, "entries": entries}


def export_opml_report(
    store,
    title: str = "Feedloom 订阅清单",
    group: str | None = None,
) -> dict[str, object]:
    """Export subscriptions and report records omitted from the document.

    ``total`` counts records after optional group filtering and before URL
    validation or deduplication.  ``included_count`` counts unique safe records
    serialized into ``xml``.  Credential-bearing records are listed in
    ``excluded_credentials`` with their original URL and a reason.  Invalid
    records, including credential-bearing ones, contribute to
    ``excluded_invalid`` and are never serialized or redacted.
    """
    feeds = _feeds_in_group(store.feeds(), group)
    safe_feeds, excluded_credentials, excluded_invalid, duplicates = _prepare_export_feeds(feeds)
    xml = _serialize_opml(safe_feeds, title=title)
    included_count = len(safe_feeds)
    excluded_credentials_count = len(excluded_credentials)
    if excluded_credentials_count:
        message = (
            f"已导出 {included_count} 个订阅，排除 "
            f"{excluded_credentials_count} 个包含凭据的地址"
        )
    elif excluded_invalid:
        message = f"已导出 {included_count} 个订阅，排除 {excluded_invalid} 个无效地址"
    else:
        message = f"已导出 {included_count} 个订阅"

    return {
        "xml": xml,
        # ``opml`` is retained as a convenient alias for clients that used the
        # operation name as the payload key.  ``xml`` is the canonical field.
        "opml": xml,
        "total": len(feeds),
        "included_count": included_count,
        "exported": included_count,
        "excluded_credentials_count": excluded_credentials_count,
        "excluded_credentials": excluded_credentials,
        "excluded_invalid": excluded_invalid,
        "duplicates": duplicates,
        "empty": included_count == 0,
        "group": group,
        "message": message,
    }


def export_opml(
    store,
    title: str = "Feedloom 订阅清单",
    group: str | None = None,
) -> str:
    """Export all feeds or a category and all of its descendant groups."""
    return str(export_opml_report(store, title=title, group=group)["xml"])


__all__ = [
    "export_opml",
    "export_opml_report",
    "inspect_opml",
    "import_selected",
    "parse_opml",
    "preview_opml",
    "preview_opml_report",
    "to_opml",
    "url_identity",
    "url_has_credentials",
    "valid_feed_url",
]
