"""Small JSON-backed store for subscriptions and fetched articles."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from fcntl import LOCK_EX, LOCK_UN, flock
from pathlib import Path
from threading import RLock, local
from urllib.parse import quote
from uuid import uuid4

from .subscription_opml import valid_feed_url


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
        self._lock = RLock()
        self._sync_state = local()
        self.path = Path(path) if path is not None else default_store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                raise ValueError(f"无法读取本地数据文件 {self.path}: {exc}") from exc
        else:
            data = {}
        self._feeds = data.get("feeds", {})
        self._articles = data.get("articles", {})
        self._reading_queue = data.get("reading_queue", {})
        self._topic_briefings = data.get("topic_briefings", {})
        if (
            not isinstance(self._feeds, dict)
            or not isinstance(self._articles, dict)
            or not isinstance(self._reading_queue, dict)
            or not isinstance(self._topic_briefings, dict)
        ):
            raise ValueError(f"本地数据文件格式无效: {self.path}")
        for feed in self._feeds.values():
            if isinstance(feed, dict):
                feed.setdefault("category", "")
                feed.setdefault("site_url", "")
                feed.setdefault("type", "rss")

    @contextmanager
    def _synchronized(self):
        with self._lock:
            depth = getattr(self._sync_state, "depth", 0)
            if depth:
                self._sync_state.depth = depth + 1
                try:
                    yield
                finally:
                    self._sync_state.depth = depth
                return

            with self._lock_path.open("a", encoding="utf-8") as lock_file:
                flock(lock_file.fileno(), LOCK_EX)
                self._sync_state.depth = 1
                try:
                    self._load()
                    yield
                finally:
                    del self._sync_state.depth
                    flock(lock_file.fileno(), LOCK_UN)

    def _save(self) -> None:
        data = {
            "feeds": self._feeds,
            "articles": self._articles,
            "reading_queue": self._reading_queue,
            "topic_briefings": self._topic_briefings,
        }
        fd, name = tempfile.mkstemp(prefix=".feedloom-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def add_feed(
        self,
        url: str,
        title: str | None = None,
        category: str | None = None,
        site_url: str | None = None,
        feed_type: str | None = None,
    ) -> dict:
        with self._synchronized():
            url = url.strip()
            if not valid_feed_url(url):
                raise ValueError("订阅地址必须是有效的 http:// 或 https:// URL")
            identifier = _feed_id(url)
            feed = self._feeds.get(identifier)
            selected_category = (category or "").strip()
            if feed is None:
                feed = {
                    "id": identifier,
                    "url": url,
                    "title": (title or "").strip() or url,
                    "category": (category or "").strip(),
                    "site_url": (site_url or "").strip(),
                    "type": (feed_type or "rss").strip().casefold() or "rss",
                    "added_at": _now(),
                    "updated_at": "",
                }
                self._feeds[identifier] = feed
            elif title and title.strip():
                feed["title"] = title.strip()
            if category is not None:
                feed["category"] = category.strip()
            if site_url is not None:
                feed["site_url"] = site_url.strip()
            if feed_type is not None and feed_type.strip():
                feed["type"] = feed_type.strip().casefold()
            self._save()
            return dict(feed)

    def remove_feed(self, identifier: str) -> bool:
        with self._synchronized():
            identifier = identifier.strip()
            if identifier not in self._feeds:
                identifier = _feed_id(identifier)
            if identifier not in self._feeds:
                return False
            del self._feeds[identifier]
            removed_ids = {
                key
                for key, article in self._articles.items()
                if article.get("feed_id") == identifier
            }
            self._articles = {
                key: article
                for key, article in self._articles.items()
                if article.get("feed_id") != identifier
            }
            for article_id in removed_ids:
                self._reading_queue.pop(article_id, None)
            self._save()
            return True

    def feeds(self) -> list[dict]:
        with self._synchronized():
            return sorted(
                (
                    {
                        "category": "",
                        "site_url": "",
                        "type": "rss",
                        **feed,
                    }
                    for feed in self._feeds.values()
                ),
                key=lambda feed: (feed.get("title", "").casefold(), feed.get("url", "")),
            )

    def get_feed(self, identifier: str) -> dict | None:
        with self._synchronized():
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
        with self._synchronized():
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

    def add_to_queue(self, article_id: str, topic: str | None = None) -> dict:
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            current = self._reading_queue.get(article_id, {})
            if topic is None:
                selected_topic = current.get("topic") or "未分类"
            else:
                selected_topic = topic.strip() or "未分类"
            self._reading_queue[article_id] = {
                "topic": selected_topic,
                "added_at": current.get("added_at") or _now(),
                "read_at": current.get("read_at", ""),
            }
            self._save()
            return self._queue_item(article_id)

    def list_queue(
        self, topic: str | None = None, unread_only: bool = False
    ) -> list[dict]:
        with self._synchronized():
            feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
            found = []
            for article_id, queue_item in self._reading_queue.items():
                article = self._articles.get(article_id)
                if article is None or not isinstance(queue_item, dict):
                    continue
                if topic is not None and queue_item.get("topic", "未分类") != topic:
                    continue
                if unread_only and queue_item.get("read_at"):
                    continue
                item = dict(article)
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                item.update(
                    topic=queue_item.get("topic", "未分类"),
                    added_at=queue_item.get("added_at", ""),
                    read_at=queue_item.get("read_at", ""),
                )
                found.append(item)
            found.sort(
                key=lambda article: (article.get("published", ""), article.get("fetched_at", "")),
                reverse=True,
            )
            return found

    def mark_read(self, article_id: str) -> bool:
        with self._synchronized():
            queue_item = self._reading_queue.get(article_id)
            if not isinstance(queue_item, dict):
                return False
            if not queue_item.get("read_at"):
                queue_item["read_at"] = _now()
                self._save()
            return True

    def remove_from_queue(self, article_id: str) -> bool:
        with self._synchronized():
            if article_id not in self._reading_queue:
                return False
            del self._reading_queue[article_id]
            self._save()
            return True

    def export_markdown(
        self, topic: str | None = None, unread_only: bool = False
    ) -> str:
        with self._synchronized():
            items = self.list_queue(topic=topic, unread_only=unread_only)
            lines = ["# 阅读清单", ""]
            if not items:
                lines.extend(["目前没有符合条件的文章。", ""])
                return "\n".join(lines)

            grouped: dict[str, list[dict]] = {}
            for item in items:
                grouped.setdefault(item.get("topic") or "未分类", []).append(item)
            for item_topic, entries in grouped.items():
                lines.extend([f"## {_markdown_text(item_topic)}", ""])
                for article in entries:
                    title = article.get("title") or "（无标题）"
                    lines.extend([f"### {_markdown_text(title)}", ""])
                    summary = (article.get("summary") or article.get("content") or "").strip()
                    if summary:
                        excerpt = " ".join(summary.split())
                        if len(excerpt) > 360:
                            excerpt = excerpt[:357].rstrip() + "…"
                        lines.extend([f"- 摘要：{_markdown_text(excerpt)}"])
                    link = article.get("link", "")
                    if link:
                        lines.append(f"- 原文链接：<{_markdown_url(link)}>")
                    lines.append(f"- 状态：{'已读' if article.get('read_at') else '未读'}")
                    lines.append("")
            return "\n".join(lines).rstrip() + "\n"

    def list_topic_briefings(self) -> list[dict]:
        """列出已保存的专题简报，按最近编辑时间排序。"""
        with self._synchronized():
            return sorted(
                (
                    {
                        key: value
                        for key, value in briefing.items()
                        if key != "articles"
                    }
                    for briefing in self._topic_briefings.values()
                    if isinstance(briefing, dict)
                ),
                key=lambda briefing: briefing.get("updated_at", ""),
                reverse=True,
            )

    def get_topic_briefing(self, brief_id: str) -> dict | None:
        """读取专题简报及其文章；文章顺序与创建时的选择顺序一致。"""
        with self._synchronized():
            briefing = self._topic_briefings.get(brief_id)
            if not isinstance(briefing, dict):
                return None
            result = dict(briefing)
            article_ids = result.get("article_ids", [])
            snapshots = {
                item.get("id"): item
                for item in result.get("articles", [])
                if isinstance(item, dict) and item.get("id")
            }
            feed_titles = {
                feed["id"]: feed.get("title", "")
                for feed in self._feeds.values()
                if isinstance(feed, dict) and feed.get("id")
            }
            result["article_ids"] = list(article_ids)
            result["articles"] = []
            for article_id in article_ids:
                article = self._articles.get(article_id) or snapshots.get(article_id)
                if article:
                    item = dict(article)
                    item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                    result["articles"].append(item)
            return result

    def save_topic_briefing(
        self,
        title: str,
        article_ids: list[str],
        brief_id: str | None = None,
    ) -> dict:
        """创建或更新专题简报，并保存文章快照以便长期留档。"""
        with self._synchronized():
            selected_title = str(title or "").strip()
            if not selected_title:
                raise ValueError("专题名称不能为空")
            if not isinstance(article_ids, list):
                raise ValueError("文章列表格式无效")
            selected_ids = list(dict.fromkeys(str(item) for item in article_ids))
            if not selected_ids:
                raise ValueError("请至少选择一篇文章")
            if brief_id and brief_id not in self._topic_briefings:
                raise ValueError("找不到要编辑的专题简报")

            previous = self._topic_briefings.get(brief_id, {}) if brief_id else {}
            snapshots = {
                item["id"]: item
                for item in previous.get("articles", [])
                if isinstance(item, dict) and item.get("id")
            }
            if any(
                article_id not in self._articles and article_id not in snapshots
                for article_id in selected_ids
            ):
                raise ValueError("部分文章已不存在，请刷新文章列表后重试")
            feed_titles = {
                feed["id"]: feed.get("title", "")
                for feed in self._feeds.values()
                if isinstance(feed, dict) and feed.get("id")
            }
            articles = []
            for article_id in selected_ids:
                item = dict(self._articles.get(article_id) or snapshots[article_id])
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                articles.append(item)
            saved = {
                "id": brief_id or uuid4().hex[:12],
                "title": selected_title,
                "article_ids": selected_ids,
                "articles": articles,
                "created_at": previous.get("created_at") or _now(),
                "updated_at": _now(),
            }
            self._topic_briefings[saved["id"]] = saved
            self._save()
            return dict(saved)

    def delete_topic_briefing(self, brief_id: str) -> bool:
        with self._synchronized():
            if brief_id not in self._topic_briefings:
                return False
            del self._topic_briefings[brief_id]
            self._save()
            return True

    def export_topic_briefing_markdown(self, brief_id: str) -> str:
        briefing = self.get_topic_briefing(brief_id)
        if briefing is None:
            raise ValueError("找不到专题简报")
        from .briefing import generate_topic_briefing

        return generate_topic_briefing(briefing)

    def _queue_item(self, article_id: str) -> dict:
        article = dict(self._articles[article_id])
        feed = self._feeds.get(article.get("feed_id"), {})
        article.setdefault("feed_title", feed.get("title", ""))
        queue_item = self._reading_queue[article_id]
        article.update(
            topic=queue_item.get("topic", "未分类"),
            added_at=queue_item.get("added_at", ""),
            read_at=queue_item.get("read_at", ""),
        )
        return article

    def save_feed(
        self,
        feed_id: str,
        title: str,
        site_url: str,
        articles: list[dict],
    ) -> int:
        with self._synchronized():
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

    def get_article(self, article_id: str) -> dict | None:
        """按标识读取文章，并补上所属订阅名称。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return None
            result = dict(article)
            result.setdefault(
                "feed_title", self._feeds.get(result.get("feed_id"), {}).get("title", "")
            )
            return result

    def save_fulltext(
        self, article_id: str, title: str, content_html: str, content_text: str
    ) -> dict:
        """保存提取后的网页正文，不改动订阅摘要和原文链接。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            article["fulltext_title"] = title.strip() or article.get("title", "")
            article["fulltext_html"] = content_html
            article["fulltext_text"] = content_text
            article["fulltext_fetched_at"] = _now()
            self._save()
            result = dict(article)
            result.setdefault(
                "feed_title", self._feeds.get(result.get("feed_id"), {}).get("title", "")
            )
            return result


def _markdown_text(value: str) -> str:
    special = r"\`*_{}[]()#+-.!|>"
    value = " ".join(value.split())
    return "".join(
        f"\\{character}" if character in special else character for character in value
    )


def _markdown_url(value: str) -> str:
    return quote(value, safe=":/?#[]@!$&'()*+,;=%")
