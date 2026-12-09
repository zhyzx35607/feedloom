"""OPML import and export for Feedloom subscriptions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].casefold()


def _attribute(element: ET.Element, name: str) -> str:
    wanted = name.casefold()
    for key, value in element.attrib.items():
        if key.casefold() == wanted:
            return value.strip()
    return ""


def parse_opml(content: str | bytes) -> list[dict[str, str]]:
    """Parse an OPML document into feed entries, preserving folder paths."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"OPML 文件格式无效：{exc}") from exc

    if _local_name(root.tag) != "opml":
        raise ValueError("文件根元素不是 OPML。")
    body = next((child for child in root if _local_name(child.tag) == "body"), None)
    if body is None:
        raise ValueError("OPML 文件缺少 body 元素。")

    entries: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def visit(outline: ET.Element, folders: tuple[str, ...]) -> None:
        url = _attribute(outline, "xmlUrl")
        label = _attribute(outline, "title") or _attribute(outline, "text")
        if url:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError(f"OPML 中包含无效订阅地址：{url}")
            if url not in seen_urls:
                category = " / ".join(folders)
                entries.append({"title": label or url, "url": url, "category": category})
                seen_urls.add(url)
            return

        child_folders = folders + ((label,) if label else ())
        for child in outline:
            if _local_name(child.tag) == "outline":
                visit(child, child_folders)

    for child in body:
        if _local_name(child.tag) == "outline":
            visit(child, ())
    return entries


def export_opml(
    feeds: Iterable[Mapping[str, object]], title: str = "Feedloom 订阅清单"
) -> str:
    """Serialize subscription dictionaries as portable OPML 2.0 XML."""
    root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = title
    body = ET.SubElement(root, "body")

    # A small ordered tree keeps folder outlines together and output stable.
    tree: dict[str, object] = {"children": {}, "feeds": []}
    for feed in feeds:
        url = str(feed.get("url", "")).strip()
        if not url:
            continue
        category = str(feed.get("category", "") or "").strip()
        parts = tuple(part.strip() for part in category.split("/") if part.strip())
        node = tree
        for part in parts:
            children = node["children"]
            assert isinstance(children, dict)
            node = children.setdefault(part, {"children": {}, "feeds": []})
        target = node["feeds"]
        assert isinstance(target, list)
        target.append(feed)

    def write_node(parent: ET.Element, node: dict[str, object]) -> None:
        children = node["children"]
        assert isinstance(children, dict)
        for folder, child_node in children.items():
            folder_outline = ET.SubElement(
                parent,
                "outline",
                {"text": folder, "title": folder},
            )
            assert isinstance(child_node, dict)
            write_node(folder_outline, child_node)

        entries = node["feeds"]
        assert isinstance(entries, list)
        for feed in entries:
            assert isinstance(feed, Mapping)
            url = str(feed.get("url", "")).strip()
            feed_title = str(feed.get("title", "") or url).strip() or url
            attributes = {
                "text": feed_title,
                "title": feed_title,
                "type": "rss",
                "xmlUrl": url,
            }
            site_url = str(feed.get("site_url", "") or "").strip()
            if site_url:
                attributes["htmlUrl"] = site_url
            ET.SubElement(parent, "outline", attributes)

    write_node(body, tree)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


__all__ = ["parse_opml", "export_opml"]
