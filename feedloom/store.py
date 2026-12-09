"""Small JSON-backed store for subscriptions and fetched articles."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_store_path() -> Path:
    configured = os.environ.get("FEEDLOOM_DB")
    if configured:
        return Path(configured).expanduser()
    data_home = os.environ.get("XDG_DATA_HOME")
    root = Path(data_home).expanduser() if data_home else Path.home() / ".local" / "share"
    return root / "feedloom" / "feedloom.json"


def _feed_id(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


class Store:
    """Persist feeds and their articles in one local JSON file."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else default_store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                raise ValueError(f"无法读取本地数据文件 {self.path}: {exc}") from exc
        else:
            data = {}
        self._feeds = data.get("feeds", {})
        self._articles = data.get("articles", {})
        if not isinstance(self._feeds, dict) or not isinstance(self._articles, dict):
            raise ValueError(f"本地数据文件格式无效: {self.path}")

    def _save(self) -> None:
        data = {"feeds": self._feeds, "articles": self._articles}
        fd, name = tempfile.mkstemp(prefix=".feedloom-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def add_feed(self, url: str, title: str | None = None) -> dict:
        url = url.strip()
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("订阅地址必须是有效的 http:// 或 https:// URL")
        identifier = _feed_id(url)
        feed = self._feeds.get(identifier)
        if feed is None:
            feed = {
                "id": identifier,
                "url": url,
                "title": (title or "").strip() or url,
                "site_url": "",
                "added_at": _now(),
                "updated_at": "",
            }
            self._feeds[identifier] = feed
        elif title and title.strip():
            feed["title"] = title.strip()
        self._save()
        return dict(feed)

    def remove_feed(self, identifier: str) -> bool:
        identifier = identifier.strip()
        if identifier not in self._feeds:
            identifier = _feed_id(identifier)
        if identifier not in self._feeds:
            return False
        del self._feeds[identifier]
        self._articles = {
            key: article
            for key, article in self._articles.items()
            if article.get("feed_id") != identifier
        }
        self._save()
        return True

    def feeds(self) -> list[dict]:
        return sorted(
            (dict(feed) for feed in self._feeds.values()),
            key=lambda feed: (feed.get("title", "").casefold(), feed.get("url", "")),
        )

    def get_feed(self, identifier: str) -> dict | None:
        feed = self._feeds.get(identifier)
        if feed is None:
            feed_id = _feed_id(identifier)
            feed = self._feeds.get(feed_id)
        return dict(feed) if feed else None

    def articles(
        self,
        feed_id: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        feed_ids = None
        if feed_id:
            feed = self.get_feed(feed_id)
            feed_ids = {feed["id"]} if feed else {feed_id}
        needle = (query or "").casefold().strip()
        feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
        found = []
        for article in self._articles.values():
            if feed_ids is not None and article.get("feed_id") not in feed_ids:
                continue
            if needle and not any(
                needle in str(article.get(field, "")).casefold()
                for field in ("title", "summary", "content")
            ):
                continue
            item = dict(article)
            item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
            found.append(item)
        found.sort(
            key=lambda article: (article.get("published", ""), article.get("fetched_at", "")),
            reverse=True,
        )
        return found[: max(0, limit)]

    def save_feed(
        self,
        feed_id: str,
        title: str,
        site_url: str,
        articles: list[dict],
    ) -> int:
        feed = self._feeds.get(feed_id)
        if feed is None:
            raise ValueError(f"找不到订阅源: {feed_id}")
        feed["title"] = (title or "").strip() or feed["title"]
        feed["site_url"] = site_url or feed.get("site_url", "")
        feed["updated_at"] = _now()
        new_articles = 0
        for entry in articles:
            link = str(entry.get("link", "")).strip()
            identity = link or str(entry.get("title", ""))
            key = hashlib.sha256(f"{feed_id}\0{identity}".encode("utf-8")).hexdigest()[:20]
            current = self._articles.get(key, {})
            if not current:
                new_articles += 1
            self._articles[key] = {
                **current,
                **entry,
                "id": key,
                "feed_id": feed_id,
                "fetched_at": _now(),
            }
        self._save()
        return new_articles
