"""Feedloom OPML parsing, preview, import, and export helpers.

Subscriptions have one category field, so nested OPML folders are stored as a
slash-separated category path (for example, ``科技 / 人工智能``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from urllib.parse import urlsplit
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
            category = _attribute(node, "category")
            categories = parent_categories
            if category:
                # OPML defines category as a comma-separated category list.
                # Feedloom stores that list in its single category path field.
                categories = tuple(part.strip() for part in category.split(",") if part.strip())
            elif not url and title:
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
            elif _has_attribute(node, "xmlUrl") or (
                feed_type in {"rss", "atom", "rdf", "json"} and not list(node)
            ):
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


def to_opml(feeds: Iterable[Mapping[str, object]], title: str = "Feedloom 订阅") -> str:
    """Create an OPML 2.0 document while preserving titles, URLs, and groups."""
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = title
    ElementTree.SubElement(head, "dateCreated").text = datetime.now(timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S +0000"
    )
    body = ElementTree.SubElement(root, "body")

    groups: dict[tuple[str, ...], ElementTree.Element] = {(): body}
    seen: set[str] = set()
    for feed in feeds:
        url = str(feed.get("url", "")).strip()
        if not url or not valid_feed_url(url):
            continue
        identity = url_identity(url)
        if identity in seen:
            continue
        seen.add(identity)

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


def import_selected(store, feeds: Iterable[Mapping[str, object]]) -> dict[str, int]:
    """Add selected preview entries, skipping existing and repeated addresses."""
    selected = []
    for feed in feeds:
        url = str(feed.get("url", "")).strip()
        if not valid_feed_url(url):
            raise ValueError(f"无效订阅地址：{url}")
        selected.append((feed, url, url_identity(url)))

    existing = {url_identity(str(feed["url"])) for feed in store.feeds()}
    added = 0
    skipped = 0
    for feed, url, identity in selected:
        if identity in existing:
            skipped += 1
            continue
        store.add_feed(
            url,
            title=str(feed.get("title", "")).strip() or None,
            category=str(feed.get("category", "")).strip() or None,
            site_url=str(feed.get("site_url", "")).strip() or None,
            feed_type=str(feed.get("type", "")).strip() or None,
        )
        existing.add(identity)
        added += 1

    return {"added": added, "skipped": skipped}


def export_opml(
    store,
    title: str = "Feedloom 订阅清单",
    group: str | None = None,
) -> str:
    """Export all feeds or a category and all of its descendant groups."""
    feeds = store.feeds()
    if group:
        selected_path = tuple(part.strip().casefold() for part in group.split("/") if part.strip())

        def belongs_to_group(feed: Mapping[str, object]) -> bool:
            path = tuple(
                part.strip().casefold()
                for part in str(feed.get("category", "") or "").split("/")
                if part.strip()
            )
            return len(path) >= len(selected_path) and path[: len(selected_path)] == selected_path

        feeds = [feed for feed in feeds if belongs_to_group(feed)]
    return to_opml(feeds, title=title)


__all__ = [
    "export_opml",
    "inspect_opml",
    "import_selected",
    "parse_opml",
    "preview_opml",
    "preview_opml_report",
    "to_opml",
    "url_identity",
    "valid_feed_url",
]
