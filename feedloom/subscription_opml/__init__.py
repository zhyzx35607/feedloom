"""OPML import and export for Feedloom subscriptions."""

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


def valid_feed_url(url: str) -> bool:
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
    """Return a stable comparison key without changing the saved URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    return f"{parts.scheme.casefold()}://{parts.netloc.casefold()}{parts.path}?{parts.query}#{parts.fragment}"


def parse_opml(source: str | bytes) -> list[dict[str, str]]:
    """Parse an OPML document into unique feed records with inherited categories."""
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
    seen: set[str] = set()

    def visit(nodes: Iterable[ElementTree.Element], parent_categories: tuple[str, ...]) -> None:
        for node in nodes:
            if _local(node.tag) != "outline":
                continue
            url = _attribute(node, "xmlUrl")
            text = _attribute(node, "text") or _attribute(node, "title")
            category = _attribute(node, "category")
            categories = parent_categories
            if category:
                categories = tuple(part.strip() for part in category.split(",") if part.strip())
            elif not url and text:
                categories = (*parent_categories, text)

            if url:
                if not valid_feed_url(url):
                    raise ValueError(f"OPML 中包含无效订阅地址：{url}")
                # Match URL identity without changing the URL saved to the store.
                identity = url_identity(url)
                if identity not in seen:
                    seen.add(identity)
                    feeds.append(
                        {
                            "url": url,
                            "title": text or url,
                            "category": " / ".join(categories),
                            "site_url": _attribute(node, "htmlUrl"),
                            "type": _attribute(node, "type").casefold(),
                        }
                    )
            visit(list(node), categories)

    visit(list(body), ())
    return feeds


def to_opml(feeds: Iterable[Mapping[str, object]], title: str = "Feedloom 订阅") -> str:
    """Create an OPML 2.0 document from subscription dictionaries."""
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
        attributes = {"type": str(feed.get("type", "rss") or "rss"), "text": name, "title": name, "xmlUrl": url}
        site_url = str(feed.get("site_url", "") or "").strip()
        if site_url:
            attributes["htmlUrl"] = site_url
        ElementTree.SubElement(parent, "outline", attributes)

    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


export_opml = to_opml
