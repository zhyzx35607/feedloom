"""RSS and Atom retrieval using only Python's standard library."""

from __future__ import annotations

import re
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin
from xml.etree import ElementTree


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def _plain(value: str) -> str:
    parser = _Text()
    try:
        parser.feed(value)
        return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    except Exception:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", value)).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].casefold()


def _child_text(element: ElementTree.Element, *names: str) -> str:
    wanted = {name.casefold() for name in names}
    for child in element:
        if _local(child.tag) in wanted:
            if child.text and child.text.strip():
                return child.text.strip()
            # Atom content can contain nested XHTML.
            return " ".join(part.strip() for part in child.itertext() if part.strip())
    return ""


def _entry_author(element: ElementTree.Element, atom: bool) -> str:
    """Extract RSS author/creator text or Atom author names."""
    names: list[str] = []
    for child in element:
        tag = _local(child.tag)
        if atom and tag == "author":
            value = _child_text(child, "name")
        elif not atom and tag in {"creator", "author"}:
            value = " ".join(part.strip() for part in child.itertext() if part.strip())
        else:
            continue
        value = _plain(value)
        if value and value not in names:
            names.append(value)
    return "、".join(names)


def _date(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return value.strip()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_feed(data: bytes, source_url: str) -> tuple[str, str, list[dict]]:
    """Parse RSS 2.x or Atom and return feed title, site URL, and entries."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise ValueError(f"订阅内容不是有效的 RSS/Atom XML: {exc}") from exc

    root_name = _local(root.tag)
    if root_name == "rss":
        channel = next((node for node in root if _local(node.tag) == "channel"), root)
        feed_title = _child_text(channel, "title")
        site_url = _child_text(channel, "link")
        nodes = [node for node in channel if _local(node.tag) == "item"]
    elif root_name == "feed":
        channel = root
        feed_title = _child_text(channel, "title")
        site_url = ""
        for node in channel:
            if _local(node.tag) == "link":
                rel = node.attrib.get("rel", "alternate")
                if rel == "alternate" and node.attrib.get("href"):
                    site_url = node.attrib["href"]
                    break
        nodes = [node for node in channel if _local(node.tag) == "entry"]
    else:
        raise ValueError("订阅内容不是受支持的 RSS 或 Atom 源")

    site_url = urljoin(source_url, site_url) if site_url else source_url
    entries: list[dict] = []
    for node in nodes:
        link = _child_text(node, "link")
        if root_name == "feed":
            for candidate in node:
                if _local(candidate.tag) == "link" and candidate.attrib.get("href"):
                    if candidate.attrib.get("rel", "alternate") == "alternate":
                        link = candidate.attrib["href"]
                        break
        link = urljoin(source_url, link) if link else ""
        title = _child_text(node, "title") or "（无标题）"
        summary = _child_text(node, "description", "summary", "subtitle")
        content = _child_text(node, "encoded", "content")
        if not summary:
            summary = content
        entries.append(
            {
                "title": _plain(title),
                "link": link,
                "author": _entry_author(node, root_name == "feed"),
                "summary": _plain(summary),
                "content": _plain(content),
                "published": _date(_child_text(node, "pubdate", "published", "updated", "date")),
            }
        )
    return _plain(feed_title), site_url, entries


def refresh(store, url: str | None = None, timeout: float = 20.0) -> dict:
    """Fetch selected subscriptions and save new articles locally."""
    if url:
        feed = store.get_feed(url)
        feeds = [feed] if feed else []
    else:
        feeds = store.feeds()
    result = {
        "updated": 0,
        "articles": 0,
        "new_articles": 0,
        "new_article_ids": [],
        "new_keyword_watch_articles": 0,
        "new_keyword_watch_article_ids": [],
        "feeds": [],
        "errors": [],
    }
    if url and not feeds:
        result["errors"].append({"url": url, "error": "找不到该订阅源"})
        return result

    for feed in feeds:
        final_url = feed["url"]
        try:
            request = urllib.request.Request(
                feed["url"],
                headers={"User-Agent": "Feedloom/1.0 (+https://github.com/zhyzx35607/feedloom)"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                final_url = response.geturl()
                data = response.read(5_000_001)
            if len(data) > 5_000_000:
                raise ValueError("订阅内容超过 5 MB")
            title, site_url, articles = parse_feed(data, final_url)
            saved = store.save_feed_with_result(
                feed["id"],
                title,
                site_url,
                articles,
                redirect_candidate_url=final_url,
                expected_url=feed["url"],
            )
            if saved is None:
                continue
            result["updated"] += 1
            result["articles"] += len(articles)
            result["new_articles"] += saved["new_articles"]
            result["new_article_ids"].extend(saved["new_article_ids"])
            new_watch_ids = saved.get("new_keyword_watch_ids", [])
            result["new_keyword_watch_articles"] += len(new_watch_ids)
            result["new_keyword_watch_article_ids"].extend(new_watch_ids)
            feed_result = {
                "id": feed["id"],
                "title": title or feed["title"],
                "articles": len(articles),
                "new_articles": saved["new_articles"],
                "new_article_ids": saved["new_article_ids"],
                "new_keyword_watch_articles": len(new_watch_ids),
                "new_keyword_watch_article_ids": new_watch_ids,
                "last_fetched_at": saved["fetched_at"],
                "last_success_article_count": saved["last_success_article_count"],
            }
            if final_url != feed["url"]:
                feed_result["redirect_url"] = final_url
            result["feeds"].append(feed_result)
        except Exception as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
                error = f"请求超时（超过 {timeout:g} 秒）"
            else:
                error = str(exc)
            if hasattr(exc, "geturl"):
                final_url = exc.geturl()
            recorded = store.record_feed_failure(
                feed["id"],
                error,
                redirect_candidate_url=final_url,
                expected_url=feed["url"],
            )
            if not recorded:
                continue
            error_result = {"id": feed["id"], "url": feed["url"], "error": error}
            if final_url != feed["url"]:
                error_result["redirect_url"] = final_url
            result["errors"].append(error_result)
    return result
