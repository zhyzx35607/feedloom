"""Small JSON-backed store for subscriptions and fetched articles."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timezone
from fcntl import LOCK_EX, LOCK_UN, flock
from pathlib import Path
from threading import RLock, local
from urllib.parse import quote, urlsplit
from uuid import uuid4

from .auto_tag_rules import RULE_FIELDS, add_tag, matches
from .duplicate_articles import (
    annotate_duplicate_articles,
    article_sources,
    merge_sources,
)
from .reading_highlights import create_highlight
from .reading_calendar import validate_scheduled_date
from .reading_queue import move_queue_item, normalize_queue_order, ordered_queue_ids
from .saved_searches import matches as saved_search_matches
from .saved_searches import match_evidence as saved_search_match_evidence
from .saved_searches import normalize as normalize_saved_search
from .keyword_watch import RULE_FIELDS as KEYWORD_RULE_FIELDS, matches as keyword_rule_matches
from .mute_rules import matches as mute_rule_matches
from .subscription_opml import url_identity, valid_feed_url
from .source_health import feed_health_rows


_UNSET = object()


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
        self._feed_read_batches = data.get("feed_read_batches", {})
        self._reading_queue = data.get("reading_queue", {})
        self._reading_calendar = data.get("reading_calendar", {})
        self._topic_briefings = data.get("topic_briefings", {})
        self._tag_rules = data.get("tag_rules", {})
        self._keyword_rules = data.get("keyword_rules", {})
        self._mute_rules = data.get("mute_rules", {})
        self._mute_exceptions = data.get("mute_exceptions", {})
        self._highlights = data.get("highlights", {})
        self._bilingual_readings = data.get("bilingual_readings", {})
        self._saved_searches = data.get("saved_searches", {})
        self._article_summary_generations = data.get("article_summary_generations", {})
        if (
            not isinstance(self._feeds, dict)
            or not isinstance(self._articles, dict)
            or not isinstance(self._feed_read_batches, dict)
            or not isinstance(self._reading_queue, dict)
            or not isinstance(self._reading_calendar, dict)
            or not isinstance(self._topic_briefings, dict)
            or not isinstance(self._tag_rules, dict)
            or not isinstance(self._keyword_rules, dict)
            or not isinstance(self._mute_rules, dict)
            or not isinstance(self._mute_exceptions, dict)
            or not isinstance(self._highlights, dict)
            or not isinstance(self._bilingual_readings, dict)
            or not isinstance(self._saved_searches, dict)
            or not isinstance(self._article_summary_generations, dict)
        ):
            raise ValueError(f"本地数据文件格式无效: {self.path}")
        article_counts: dict[str, int] = {}
        for article in self._articles.values():
            if isinstance(article, dict):
                feed_id = str(article.get("feed_id", ""))
                article_counts[feed_id] = article_counts.get(feed_id, 0) + 1
        for article_id, queue_item in self._reading_queue.items():
            article = self._articles.get(article_id)
            if (
                isinstance(article, dict)
                and isinstance(queue_item, dict)
                and queue_item.get("read_at")
                and not article.get("read_at")
            ):
                article["read_at"] = queue_item["read_at"]
        normalize_queue_order(self._reading_queue, self._articles)
        for feed in self._feeds.values():
            if isinstance(feed, dict):
                feed.setdefault("category", "")
                feed.setdefault("site_url", "")
                feed.setdefault("type", "rss")
                if not feed.get("last_fetched_at"):
                    feed["last_fetched_at"] = feed.get("updated_at", "")
                if not feed.get("last_success_at"):
                    feed["last_success_at"] = feed.get("updated_at", "")
                feed.setdefault("last_attempt_status", "")
                feed.setdefault("last_error", "")
                feed.setdefault("consecutive_failures", 0)
                feed.setdefault(
                    "last_success_article_count",
                    article_counts.get(str(feed.get("id", "")), 0),
                )
        for article in self._articles.values():
            if isinstance(article, dict):
                article.setdefault("author", "")
                article.setdefault("is_favorite", False)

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
        normalize_queue_order(self._reading_queue, self._articles)
        data = {
            "feeds": self._feeds,
            "articles": self._articles,
            "feed_read_batches": self._feed_read_batches,
            "reading_queue": self._reading_queue,
            "reading_calendar": self._reading_calendar,
            "topic_briefings": self._topic_briefings,
            "tag_rules": self._tag_rules,
            "keyword_rules": self._keyword_rules,
            "mute_rules": self._mute_rules,
            "mute_exceptions": self._mute_exceptions,
            "highlights": self._highlights,
            "bilingual_readings": self._bilingual_readings,
            "saved_searches": self._saved_searches,
            "article_summary_generations": self._article_summary_generations,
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
            matching_feed = next(
                (
                    feed
                    for feed in self._feeds.values()
                    if url_identity(str(feed.get("url", ""))) == url_identity(url)
                ),
                None,
            )
            identifier = matching_feed["id"] if matching_feed else _feed_id(url)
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
                    "last_fetched_at": "",
                    "last_success_at": "",
                    "last_success_article_count": 0,
                    "last_attempt_status": "",
                    "last_error": "",
                    "consecutive_failures": 0,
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
                matched = next(
                    (
                        feed_id
                        for feed_id, feed in self._feeds.items()
                        if url_identity(str(feed.get("url", "")))
                        == url_identity(identifier)
                    ),
                    None,
                )
                identifier = matched or _feed_id(identifier)
            if identifier not in self._feeds:
                return False
            del self._feeds[identifier]
            removed_ids = set()
            for key, article in list(self._articles.items()):
                if article.get("feed_id") != identifier:
                    continue
                if article.get("duplicate_merged") and len(article_sources(article)) > 1:
                    continue
                removed_ids.add(key)
                del self._articles[key]
            for article_id in removed_ids:
                self._reading_queue.pop(article_id, None)
                self._reading_calendar.pop(article_id, None)
                self._bilingual_readings.pop(article_id, None)
                self._mute_exceptions.pop(article_id, None)
                for highlight_id, highlight in list(self._highlights.items()):
                    if highlight.get("article_id") == article_id:
                        del self._highlights[highlight_id]
            normalize_queue_order(self._reading_queue, self._articles)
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
                feed = next(
                    (
                        item
                        for item in self._feeds.values()
                        if url_identity(str(item.get("url", "")))
                        == url_identity(identifier)
                    ),
                    None,
                )
            return dict(feed) if feed else None

    def update_feed_url(self, feed_id: str, new_url: str) -> dict:
        """确认订阅源的新地址，同时保留订阅 ID 和文章关联。"""
        with self._synchronized():
            feed = self._feeds.get(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            new_url = new_url.strip()
            if not valid_feed_url(new_url):
                raise ValueError("订阅地址必须是有效的 http:// 或 https:// URL")
            new_identity = url_identity(new_url)
            for other_id, other_feed in self._feeds.items():
                if other_id == feed_id:
                    continue
                if url_identity(str(other_feed.get("url", ""))) == new_identity:
                    raise ValueError("该地址已添加为其他订阅源")
            feed["url"] = new_url
            feed["redirect_candidate_url"] = ""
            self._save()
            return dict(feed)

    def feed_health(self, stale_after_days: int = 7) -> list[dict]:
        """列出订阅源最近一次抓取结果和健康状态。"""
        with self._synchronized():
            article_counts: dict[str, int] = {}
            for article in self._articles.values():
                feed_id = str(article.get("feed_id", ""))
                article_counts[feed_id] = article_counts.get(feed_id, 0) + 1
            feeds = [
                {"category": "", "site_url": "", "type": "rss", **feed}
                for feed in self._feeds.values()
            ]
            return feed_health_rows(feeds, article_counts, stale_after_days)

    def articles(
        self,
        feed_id: str | None = None,
        query: str | None = None,
        limit: int | None = 100,
        tag: str | None = None,
        include_muted: bool = False,
        favorites_only: bool = False,
        read_status: str = "all",
    ) -> list[dict]:
        with self._synchronized():
            if read_status not in {"all", "read", "unread"}:
                raise ValueError("阅读状态应为 all、read 或 unread")
            feed_ids = None
            if feed_id:
                feed = self.get_feed(feed_id)
                feed_ids = {feed["id"]} if feed else {feed_id}
            needle = (query or "").casefold().strip()
            selected_tag = (tag or "").casefold().strip()
            feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
            feed_categories = {feed["id"]: feed.get("category", "") for feed in self._feeds.values()}
            all_articles = []
            for article in self._articles.values():
                item = dict(article)
                item.setdefault("article_summary", None)
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                item.setdefault("feed_category", feed_categories.get(item.get("feed_id"), ""))
                queued = self._reading_queue.get(item.get("id"), {})
                queued_read_at = queued.get("read_at", "") if isinstance(queued, dict) else ""
                item["read_at"] = item.get("read_at") or queued_read_at
                all_articles.append(item)
            annotated_articles = annotate_duplicate_articles(all_articles)
            found = []
            for article in annotated_articles:
                if article.get("duplicate_absorbed"):
                    continue
                if read_status != "all" and bool(article.get("read_at")) != (
                    read_status == "read"
                ):
                    continue
                if favorites_only and not article.get("is_favorite", False):
                    continue
                sources = article.get("duplicate_sources", [])
                source_feed_ids = {
                    source.get("feed_id")
                    for source in sources
                    if isinstance(source, dict)
                }
                if feed_ids is not None and article.get("feed_id") not in feed_ids and not (
                    article.get("duplicate_merged") and source_feed_ids & feed_ids
                ):
                    continue
                article_tags = article.get("tags", [])
                if not isinstance(article_tags, list):
                    article_tags = []
                if selected_tag and not any(
                    str(item).casefold() == selected_tag
                    for item in article_tags
                ):
                    continue
                if needle and not (
                    any(
                        needle in str(article.get(field, "")).casefold()
                        for field in ("title", "summary", "content", "fulltext_text")
                    )
                    or any(
                        isinstance(source, dict)
                        and needle in str(source.get("title", "")).casefold()
                        for source in sources
                    )
                ):
                    continue
                item = dict(article)
                item["tags"] = article_tags
                matched_rules = self._article_mute_rules(article)
                exceptions = self._mute_exceptions.get(str(item.get("id", "")), [])
                if not isinstance(exceptions, list):
                    exceptions = []
                item["matched_rules"] = matched_rules
                item["muted"] = bool(matched_rules) and not all(
                    rule["id"] in exceptions for rule in matched_rules
                )
                item["muted_by"] = [
                    rule for rule in matched_rules if rule["id"] not in exceptions
                ]
                if item["muted"] and not include_muted:
                    continue
                found.append(item)
            found.sort(
                key=lambda article: (article.get("published", ""), article.get("fetched_at", "")),
                reverse=True,
            )
            return found if limit is None else found[: max(0, limit)]

    def _old_unread_preview_data(
        self, feed_id: str, cutoff_date: date
    ) -> tuple[list[dict], int]:
        feed_title = self._feeds[feed_id].get("title", "")
        found = []
        excluded_missing_date_count = 0
        for article_id, article in self._articles.items():
            if not isinstance(article, dict):
                continue
            if article.get("feed_id") != feed_id or article.get("duplicate_absorbed"):
                continue
            queue_item = self._reading_queue.get(article_id, {})
            queued_read_at = queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
            if article.get("read_at") or queued_read_at:
                continue
            effective_date = _markdown_publication_date(article.get("published"))
            if effective_date is None:
                effective_date = _markdown_publication_date(article.get("fetched_at"))
            if effective_date is None:
                excluded_missing_date_count += 1
                continue
            if effective_date > cutoff_date:
                continue
            item = dict(article)
            item.setdefault("feed_title", feed_title)
            item["id"] = article_id
            item["read_at"] = ""
            item["effective_date"] = effective_date.isoformat()
            found.append(item)
        found.sort(key=lambda article: (article["effective_date"], article.get("fetched_at", "")))
        return found, excluded_missing_date_count

    def _old_unread_articles(self, feed_id: str, cutoff_date: date) -> list[dict]:
        return self._old_unread_preview_data(feed_id, cutoff_date)[0]

    def preview_old_unread(self, feed_id: str, cutoff_date: str) -> list[dict]:
        """Preview unread articles from one feed through an inclusive date."""
        with self._synchronized():
            selected_cutoff = _markdown_date_bound(cutoff_date, "截止日期")
            if selected_cutoff is None:
                raise ValueError("截止日期必须使用 YYYY-MM-DD 格式且为有效日期")
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            return self._old_unread_articles(feed["id"], selected_cutoff)

    def preview_old_unread_details(self, feed_id: str, cutoff_date: str) -> dict:
        """Return preview articles and the unread articles excluded for missing dates."""
        with self._synchronized():
            selected_cutoff = _markdown_date_bound(cutoff_date, "截止日期")
            if selected_cutoff is None:
                raise ValueError("截止日期必须使用 YYYY-MM-DD 格式且为有效日期")
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            articles, excluded_missing_date_count = self._old_unread_preview_data(
                feed["id"], selected_cutoff
            )
            return {
                "articles": articles,
                "excluded_missing_date_count": excluded_missing_date_count,
            }

    def mark_old_unread_read(
        self, feed_id: str, cutoff_date: str, article_ids: list[str]
    ) -> list[str]:
        """Mark selected preview articles read without changing other memberships."""
        with self._synchronized():
            selected_cutoff = _markdown_date_bound(cutoff_date, "截止日期")
            if selected_cutoff is None:
                raise ValueError("截止日期必须使用 YYYY-MM-DD 格式且为有效日期")
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            if not isinstance(article_ids, (list, tuple)) or any(
                not isinstance(article_id, str) or not article_id
                for article_id in article_ids
            ):
                raise ValueError("文章 ID 列表无效")
            eligible_ids = {
                item["id"]
                for item in self._old_unread_articles(feed["id"], selected_cutoff)
            }
            selected_ids = list(dict.fromkeys(article_id for article_id in article_ids if article_id in eligible_ids))
            if not selected_ids:
                return []
            read_at = _now()
            marked_ids = []
            for article_id in selected_ids:
                self._articles[article_id]["read_at"] = read_at
                queue_item = self._reading_queue.get(article_id)
                if isinstance(queue_item, dict):
                    queue_item["read_at"] = read_at
                marked_ids.append(article_id)
            self._save()
            return marked_ids

    def _feed_unread_article_ids(self, feed_id: str) -> list[str]:
        selected_ids = []
        for article_id, article in self._articles.items():
            if not isinstance(article, dict) or article.get("duplicate_absorbed"):
                continue
            source_feed_ids = {
                str(source.get("feed_id") or "")
                for source in article_sources(article)
                if source.get("feed_id")
            }
            if feed_id not in source_feed_ids or len(source_feed_ids) > 1:
                continue
            queue_item = self._reading_queue.get(article_id, {})
            queued_read_at = (
                queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
            )
            if article.get("read_at") or queued_read_at:
                continue
            selected_ids.append(article_id)
        return selected_ids

    def _undoable_feed_read_article_ids(self, feed_id: str) -> list[str]:
        batch = self._feed_read_batches.get(feed_id)
        if not isinstance(batch, dict):
            return []
        read_at = batch.get("read_at")
        article_ids = batch.get("article_ids")
        if (
            not isinstance(read_at, str)
            or not read_at
            or not isinstance(article_ids, list)
        ):
            return []

        undoable_ids = []
        for article_id in dict.fromkeys(article_ids):
            if not isinstance(article_id, str) or not article_id:
                continue
            article = self._articles.get(article_id)
            if not isinstance(article, dict) or article.get("duplicate_absorbed"):
                continue
            source_feed_ids = {
                str(source.get("feed_id") or "")
                for source in article_sources(article)
                if source.get("feed_id")
            }
            if (
                source_feed_ids != {feed_id}
                or article.get("read_at") != read_at
            ):
                continue
            queue_item = self._reading_queue.get(article_id)
            if isinstance(queue_item, dict) and queue_item.get("read_at") != read_at:
                continue
            undoable_ids.append(article_id)
        return undoable_ids

    def feed_read_status(self, feed_id: str) -> dict:
        """Return the current source-only unread count and available undo count."""
        with self._synchronized():
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            selected_feed_id = str(feed["id"])
            undoable_ids = self._undoable_feed_read_article_ids(selected_feed_id)
            batch = self._feed_read_batches.get(selected_feed_id)
            return {
                "feed_id": selected_feed_id,
                "unread_count": len(self._feed_unread_article_ids(selected_feed_id)),
                "undo_available": bool(undoable_ids),
                "undo_count": len(undoable_ids),
                "batch_id": batch.get("batch_id", "") if isinstance(batch, dict) else "",
            }

    def mark_feed_unread_read(self, feed_id: str) -> dict:
        """Mark source-only unread articles read and persist the undo receipt."""
        with self._synchronized():
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            selected_feed_id = str(feed["id"])
            selected_ids = self._feed_unread_article_ids(selected_feed_id)
            if not selected_ids:
                self._feed_read_batches.pop(selected_feed_id, None)
                self._save()
                return {
                    "feed_id": selected_feed_id,
                    "batch_id": "",
                    "read_at": "",
                    "article_ids": [],
                    "updated_count": 0,
                }

            read_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            batch_id = uuid4().hex
            for article_id in selected_ids:
                self._articles[article_id]["read_at"] = read_at
                queue_item = self._reading_queue.get(article_id)
                if isinstance(queue_item, dict):
                    queue_item["read_at"] = read_at
            self._feed_read_batches[selected_feed_id] = {
                "batch_id": batch_id,
                "read_at": read_at,
                "article_ids": selected_ids,
            }
            self._save()
            return {
                "feed_id": selected_feed_id,
                "batch_id": batch_id,
                "read_at": read_at,
                "article_ids": selected_ids,
                "updated_count": len(selected_ids),
            }

    def undo_feed_mark_read(self, feed_id: str) -> dict:
        """Consume the saved source read receipt, reverting only unchanged rows."""
        with self._synchronized():
            feed = self.get_feed(feed_id)
            if feed is None:
                raise ValueError("找不到该订阅源")
            selected_feed_id = str(feed["id"])
            batch = self._feed_read_batches.pop(selected_feed_id, None)
            if not isinstance(batch, dict):
                return {
                    "feed_id": selected_feed_id,
                    "batch_id": "",
                    "article_ids": [],
                    "updated_count": 0,
                }
            reverted_ids = self._undoable_feed_read_article_ids_for_batch(
                selected_feed_id, batch
            )
            read_at = batch.get("read_at")
            for article_id in reverted_ids:
                self._articles[article_id]["read_at"] = ""
                queue_item = self._reading_queue.get(article_id)
                if isinstance(queue_item, dict):
                    queue_item["read_at"] = ""
            self._save()
            return {
                "feed_id": selected_feed_id,
                "batch_id": batch.get("batch_id", ""),
                "article_ids": reverted_ids,
                "updated_count": len(reverted_ids),
                "read_at": read_at if isinstance(read_at, str) else "",
            }

    def _undoable_feed_read_article_ids_for_batch(
        self, feed_id: str, batch: dict
    ) -> list[str]:
        current_batch = self._feed_read_batches.get(feed_id)
        self._feed_read_batches[feed_id] = batch
        try:
            return self._undoable_feed_read_article_ids(feed_id)
        finally:
            if current_batch is None:
                self._feed_read_batches.pop(feed_id, None)
            else:
                self._feed_read_batches[feed_id] = current_batch

    def list_saved_searches(self) -> list[dict]:
        """List saved article filters, most recently edited first."""
        with self._synchronized():
            return sorted(
                (dict(search) for search in self._saved_searches.values()),
                key=lambda search: search.get("updated_at", ""),
                reverse=True,
            )

    def get_saved_search(self, search_id: str) -> dict | None:
        """Get one saved article filter by ID."""
        with self._synchronized():
            search = self._saved_searches.get(search_id)
            return dict(search) if isinstance(search, dict) else None

    def create_saved_search(self, values: dict) -> dict:
        """Save a named combination of article filters."""
        with self._synchronized():
            search_values = dict(values) if isinstance(values, dict) else values
            if isinstance(search_values, dict):
                search_values.pop("id", None)
                search_values.pop("created_at", None)
            search = normalize_saved_search(search_values)
            self._saved_searches[search["id"]] = search
            self._save()
            return dict(search)

    def update_saved_search(self, search_id: str, values: dict) -> dict:
        """Edit a saved article filter while retaining its ID and creation time."""
        with self._synchronized():
            current = self._saved_searches.get(search_id)
            if current is None:
                raise ValueError("找不到已保存筛选")
            search = normalize_saved_search(values, current)
            search["id"] = search_id
            search["created_at"] = current.get("created_at", search["created_at"])
            self._saved_searches[search_id] = search
            self._save()
            return dict(search)

    def delete_saved_search(self, search_id: str) -> bool:
        """Delete a saved article filter."""
        with self._synchronized():
            if search_id not in self._saved_searches:
                return False
            del self._saved_searches[search_id]
            self._save()
            return True

    def run_saved_search(
        self, search_id: str, limit: int | None = None
    ) -> list[dict]:
        """Run saved conditions over the current local article data."""
        with self._synchronized():
            search = self._saved_searches.get(search_id)
            if search is None:
                raise ValueError("找不到已保存筛选")
            query = None if search.get("keywords") else search.get("query")
            articles = self.articles(query=query, limit=None)
            found = []
            for article in articles:
                if not saved_search_matches(search, article):
                    continue
                item = dict(article)
                item["match_evidence"] = saved_search_match_evidence(search, article)
                found.append(item)
            return found if limit is None else found[: max(0, limit)]

    def _article_mute_rules(self, article: dict) -> list[dict]:
        feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
        found = []
        for rule in self._mute_rules.values():
            if not rule.get("enabled") or not mute_rule_matches(rule, article):
                continue
            feed_id = str(rule.get("feed_id", ""))
            found.append(
                {
                    "id": rule["id"],
                    "name": rule.get("name", ""),
                    "keyword": rule.get("keyword", ""),
                    "feed_id": feed_id,
                    "feed_title": feed_titles.get(feed_id, "") if feed_id else "全部订阅",
                }
            )
        return found

    def muted_articles(self) -> list[dict]:
        """列出当前被屏蔽的文章及每篇文章命中的规则。"""
        with self._synchronized():
            return [
                article
                for article in self.articles(limit=None, include_muted=True)
                if article.get("muted")
            ]

    def mute_rules(self) -> list[dict]:
        """列出关键词屏蔽规则。"""
        with self._synchronized():
            return sorted(
                (dict(rule) for rule in self._mute_rules.values()),
                key=lambda rule: (rule.get("created_at", ""), rule.get("name", "")),
            )

    def _normalize_mute_rule(
        self, values: dict, existing: dict | None = None
    ) -> dict:
        if not isinstance(values, dict):
            raise ValueError("规则内容格式无效")
        data = {**(existing or {}), **values}
        keyword = str(data.get("keyword") or "").strip()
        if not keyword:
            raise ValueError("请填写屏蔽关键词")
        name = str(data.get("name") or "").strip() or f"包含「{keyword}」"
        feed_value = data.get("feed_id")
        feed_id = str(feed_value or "").strip()
        if feed_id and feed_id not in self._feeds:
            raise ValueError("找不到指定订阅源")
        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("规则启用状态必须是布尔值")
        now = _now()
        return {
            "id": str(data.get("id") or uuid4().hex[:12]),
            "name": name,
            "keyword": keyword,
            "feed_id": feed_id,
            "enabled": enabled,
            "description": str(data.get("description") or "").strip(),
            "created_at": str(data.get("created_at") or now),
            "updated_at": now,
        }

    def preview_mute_rule(self, values: dict) -> list[dict]:
        """预览一条候选规则会匹配的现有文章，不修改本地数据。"""
        with self._synchronized():
            rule = self._normalize_mute_rule(values)
            rule_id = str(values.get("id") or "")
            feed_titles = {
                feed["id"]: feed.get("title", "") for feed in self._feeds.values()
            }
            candidate = {
                "id": rule_id,
                "name": rule["name"],
                "keyword": rule["keyword"],
                "feed_id": rule["feed_id"],
                "feed_title": feed_titles.get(rule["feed_id"], "")
                if rule["feed_id"]
                else "全部订阅",
            }
            found = []
            for article in self.articles(limit=None, include_muted=True):
                if not mute_rule_matches(rule, article):
                    continue
                exceptions = self._mute_exceptions.get(str(article.get("id", "")), [])
                if rule_id and isinstance(exceptions, list) and rule_id in exceptions:
                    continue
                item = dict(article)
                item["matched_rules"] = [candidate]
                found.append(item)
            return found

    def create_mute_rule(self, values: dict) -> dict:
        """保存一条关键词屏蔽规则。"""
        with self._synchronized():
            if not isinstance(values, dict):
                raise ValueError("规则内容格式无效")
            rule_values = dict(values)
            rule_values.pop("id", None)
            rule_values.pop("created_at", None)
            rule = self._normalize_mute_rule(rule_values)
            self._mute_rules[rule["id"]] = rule
            self._save()
            return dict(rule)

    def update_mute_rule(self, rule_id: str, values: dict) -> dict:
        """更新关键词屏蔽规则。"""
        with self._synchronized():
            current = self._mute_rules.get(rule_id)
            if current is None:
                raise ValueError("找不到关键词屏蔽规则")
            rule = self._normalize_mute_rule(values, current)
            rule["id"] = rule_id
            rule["created_at"] = current.get("created_at", rule["created_at"])
            self._mute_rules[rule_id] = rule
            self._save()
            return dict(rule)

    def set_mute_rule_enabled(self, rule_id: str, enabled: bool) -> dict:
        """启用或停用关键词屏蔽规则。"""
        if not isinstance(enabled, bool):
            raise ValueError("规则启用状态必须是布尔值")
        return self.update_mute_rule(rule_id, {"enabled": enabled})

    def delete_mute_rule(self, rule_id: str) -> bool:
        """删除关键词屏蔽规则及其文章例外。"""
        with self._synchronized():
            if rule_id not in self._mute_rules:
                return False
            del self._mute_rules[rule_id]
            for article_id, exceptions in list(self._mute_exceptions.items()):
                if not isinstance(exceptions, list):
                    continue
                remaining = [
                    exception_id
                    for exception_id in exceptions
                    if exception_id != rule_id
                ]
                if remaining:
                    self._mute_exceptions[article_id] = remaining
                else:
                    del self._mute_exceptions[article_id]
            self._save()
            return True

    def restore_article(self, article_id: str) -> bool:
        """为文章当前命中的屏蔽规则添加例外，让文章恢复显示。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return False
            rules = self._article_mute_rules(article)
            if not rules:
                return False
            exceptions = self._mute_exceptions.setdefault(article_id, [])
            if not isinstance(exceptions, list):
                exceptions = []
                self._mute_exceptions[article_id] = exceptions
            active_rule_ids = {rule["id"] for rule in rules}
            if active_rule_ids.issubset(exceptions):
                return False
            for rule in rules:
                if rule["id"] not in exceptions:
                    exceptions.append(rule["id"])
            self._save()
            return True

    def tags(self) -> list[str]:
        """列出文章中已保存的标签。"""
        with self._synchronized():
            found = {}
            for article in self._articles.values():
                article_tags = article.get("tags", [])
                if not isinstance(article_tags, list):
                    continue
                for value in article_tags:
                    tag = str(value).strip()
                    if tag:
                        found.setdefault(tag.casefold(), tag)
            return sorted(found.values(), key=str.casefold)

    def add_to_queue(
        self,
        article_id: str,
        topic: str | None = None,
        note: str | None | object = _UNSET,
    ) -> dict:
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            current = self._reading_queue.get(article_id, {})
            if not isinstance(current, dict):
                current = {}
            if topic is None:
                selected_topic = current.get("topic") or "未分类"
            else:
                selected_topic = topic.strip() or "未分类"
            position = current.get("position")
            if not isinstance(position, int) or position < 1:
                position = len(ordered_queue_ids(self._reading_queue, self._articles)) + 1
            selected_note = (
                current.get("note", "")
                if note is _UNSET
                else str(note or "").strip()
            )
            self._reading_queue[article_id] = {
                "topic": selected_topic,
                "note": selected_note,
                "added_at": current.get("added_at") or _now(),
                "read_at": article.get("read_at") or current.get("read_at", ""),
                "position": position,
            }
            self._save()
            return self._queue_item(article_id)

    def list_queue(
        self, topic: str | None = None, unread_only: bool = False
    ) -> list[dict]:
        with self._synchronized():
            feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
            all_articles = []
            for article in self._articles.values():
                item = dict(article)
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                queued = self._reading_queue.get(item.get("id"), {})
                queued_read_at = queued.get("read_at", "") if isinstance(queued, dict) else ""
                item["read_at"] = item.get("read_at") or queued_read_at
                all_articles.append(item)
            annotated = {
                article.get("id"): article
                for article in annotate_duplicate_articles(all_articles)
            }
            found = []
            for position, article_id in enumerate(
                ordered_queue_ids(self._reading_queue, self._articles), start=1
            ):
                queue_item = self._reading_queue[article_id]
                article = self._articles.get(article_id)
                if article is None or not isinstance(queue_item, dict):
                    continue
                annotated_article = annotated.get(article_id, article)
                if annotated_article.get("duplicate_absorbed"):
                    continue
                if topic is not None and queue_item.get("topic", "未分类") != topic:
                    continue
                read_at = article.get("read_at") or queue_item.get("read_at", "")
                if unread_only and read_at:
                    continue
                item = dict(annotated_article)
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                item.update(
                    topic=queue_item.get("topic", "未分类"),
                    note=queue_item.get("note", ""),
                    added_at=queue_item.get("added_at", ""),
                    read_at=read_at,
                    position=position,
                )
                found.append(item)
            return found

    def schedule_article(self, article_id: str, scheduled_date: str) -> dict:
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            if article.get("duplicate_absorbed"):
                raise ValueError("重复文章已归并，请为归并后的文章安排计划")
            scheduled_date = validate_scheduled_date(scheduled_date)
            current = self._reading_calendar.get(article_id)
            queue_item = self._reading_queue.get(article_id, {})
            read_at = article.get("read_at") or (
                queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
            )
            if read_at and not isinstance(current, dict):
                raise ValueError("只能为未读文章新增阅读计划")
            self._reading_calendar[article_id] = {
                "scheduled_date": scheduled_date,
            }
            self._save()
            return self._reading_calendar_item(article_id)

    def list_reading_calendar(self, scheduled_date: str | None = None) -> list[dict]:
        with self._synchronized():
            selected_date = (
                validate_scheduled_date(scheduled_date)
                if scheduled_date is not None
                else None
            )
            items = []
            for article_id, calendar_item in self._reading_calendar.items():
                if not isinstance(calendar_item, dict) or article_id not in self._articles:
                    continue
                article = self._articles[article_id]
                if article.get("duplicate_absorbed"):
                    continue
                try:
                    item_date = validate_scheduled_date(calendar_item.get("scheduled_date"))
                except ValueError:
                    continue
                if selected_date is not None and item_date != selected_date:
                    continue
                item = self._reading_calendar_item(article_id)
                if item is not None:
                    items.append(item)
            return sorted(
                items,
                key=lambda item: (
                    item.get("scheduled_date", ""),
                    str(item.get("title", "")).casefold(),
                    str(item.get("id", "")),
                ),
            )

    def list_calendar(self, date: str | None = None) -> list[dict]:
        return self.list_reading_calendar(scheduled_date=date)

    def unschedule_article(self, article_id: str) -> bool:
        with self._synchronized():
            if article_id not in self._reading_calendar:
                return False
            del self._reading_calendar[article_id]
            self._save()
            return True

    def remove_calendar_schedule(self, article_id: str) -> bool:
        return self.unschedule_article(article_id)

    def _reading_calendar_item(self, article_id: str) -> dict | None:
        article = self._articles.get(article_id)
        calendar_item = self._reading_calendar.get(article_id)
        if article is None or not isinstance(calendar_item, dict):
            return None
        item = dict(article)
        feed = self._feeds.get(str(article.get("feed_id", "")), {})
        if not isinstance(feed, dict):
            feed = {}
        item.setdefault("feed_title", feed.get("title", ""))
        item.setdefault("feed_category", feed.get("category", ""))
        item["feed_url"] = feed.get("url", "")
        item["feed_site_url"] = feed.get("site_url", "")
        item["feed_type"] = feed.get("type", "rss")
        queue_item = self._reading_queue.get(article_id, {})
        queued_read_at = queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
        item.update(
            scheduled_date=calendar_item.get("scheduled_date", ""),
            read_at=item.get("read_at") or queued_read_at,
        )
        return item

    def reorder_queue(self, article_id: str, position: int) -> list[dict]:
        """Move an item to a 1-based queue position and return the saved order."""
        with self._synchronized():
            if isinstance(position, bool) or not isinstance(position, int):
                raise ValueError("队列位置必须是正整数")
            move_queue_item(self._reading_queue, self._articles, article_id, position)
            self._save()
            return self.list_queue()

    def update_queue_note(self, article_id: str, note: str | None) -> dict | None:
        """Update an item's private reading-queue note; an empty note clears it."""
        with self._synchronized():
            queue_item = self._reading_queue.get(article_id)
            if not isinstance(queue_item, dict):
                return None
            queue_item["note"] = str(note or "").strip()
            self._save()
            return self._queue_item(article_id)

    def mark_read(self, article_id: str) -> bool:
        with self._synchronized():
            queue_item = self._reading_queue.get(article_id)
            if not isinstance(queue_item, dict):
                return False
            return self.mark_article_read(article_id)

    def mark_article_read(self, article_id: str) -> bool:
        """标记任意文章已读，并同步稍后阅读队列中的状态。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return False
            queue_item = self._reading_queue.get(article_id)
            queued_read_at = queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
            read_at = article.get("read_at") or queued_read_at or _now()
            group_ids = {article_id}
            source_ids = {article_id}
            while True:
                previous_state = (len(group_ids), len(source_ids))
                for candidate in self._articles.values():
                    candidate_id = candidate.get("id")
                    candidate_sources = article_sources(candidate)
                    candidate_source_ids = {
                        str(source.get("article_id"))
                        for source in candidate_sources
                        if source.get("article_id")
                    }
                    if candidate_id in source_ids or candidate_source_ids & source_ids:
                        if candidate_id:
                            group_ids.add(candidate_id)
                        source_ids.update(candidate_source_ids)
                if (len(group_ids), len(source_ids)) == previous_state:
                    break
            for group_id in group_ids:
                if not group_id:
                    continue
                group_article = self._articles.get(group_id)
                if group_article is not None:
                    group_article["read_at"] = read_at
                group_queue_item = self._reading_queue.get(group_id)
                if isinstance(group_queue_item, dict):
                    group_queue_item["read_at"] = read_at
            self._save()
            return True

    def mark_article_unread(self, article_id: str) -> bool:
        """标记任意文章未读，并同步重复来源及稍后阅读队列中的状态。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return False
            group_ids = {article_id}
            source_ids = {article_id}
            while True:
                previous_state = (len(group_ids), len(source_ids))
                for candidate in self._articles.values():
                    candidate_id = candidate.get("id")
                    candidate_source_ids = {
                        str(source.get("article_id"))
                        for source in article_sources(candidate)
                        if source.get("article_id")
                    }
                    if candidate_id in source_ids or candidate_source_ids & source_ids:
                        if candidate_id:
                            group_ids.add(candidate_id)
                        source_ids.update(candidate_source_ids)
                if (len(group_ids), len(source_ids)) == previous_state:
                    break
            for group_id in group_ids:
                if not group_id:
                    continue
                group_article = self._articles.get(group_id)
                if group_article is not None:
                    group_article["read_at"] = ""
                group_queue_item = self._reading_queue.get(group_id)
                if isinstance(group_queue_item, dict):
                    group_queue_item["read_at"] = ""
            self._save()
            return True

    def merge_duplicate_articles(self, article_ids: list[str]) -> dict:
        """Merge a detected duplicate group into its first requested article."""
        with self._synchronized():
            if not isinstance(article_ids, list):
                raise ValueError("文章列表格式无效")
            selected_ids = list(dict.fromkeys(str(item) for item in article_ids if item))
            if not selected_ids or any(item not in self._articles for item in selected_ids):
                raise ValueError("找不到要归并的文章")

            feed_titles = {feed["id"]: feed.get("title", "") for feed in self._feeds.values()}
            rows = []
            for article in self._articles.values():
                row = dict(article)
                row.setdefault("feed_title", feed_titles.get(row.get("feed_id"), ""))
                queued = self._reading_queue.get(row.get("id"), {})
                queued_read_at = queued.get("read_at", "") if isinstance(queued, dict) else ""
                row["read_at"] = row.get("read_at") or queued_read_at
                rows.append(row)
            annotated = annotate_duplicate_articles(rows)
            by_id = {str(row.get("id")): row for row in annotated}
            primary = by_id.get(selected_ids[0])
            group_id = primary.get("duplicate_group_id") if primary else None
            if not group_id or int(primary.get("duplicate_count", 0)) < 2:
                raise ValueError("所选文章没有可归并的重复来源")
            if any(by_id[item].get("duplicate_group_id") != group_id for item in selected_ids):
                raise ValueError("请选择同一组重复文章")

            group = [row for row in annotated if row.get("duplicate_group_id") == group_id]
            canonical_id = selected_ids[0]
            canonical = self._articles[canonical_id]
            group_ids = [str(row.get("id")) for row in group if row.get("id")]
            source_articles = [by_id[item] for item in group_ids]
            sources = merge_sources(source_articles)
            scheduled_entries = []
            for item in group_ids:
                calendar_item = self._reading_calendar.get(item)
                if not isinstance(calendar_item, dict):
                    continue
                try:
                    scheduled_date = validate_scheduled_date(
                        calendar_item.get("scheduled_date")
                    )
                except ValueError:
                    continue
                scheduled_entries.append((item, scheduled_date))
            canonical_schedule = next(
                (
                    scheduled_date
                    for item, scheduled_date in scheduled_entries
                    if item == canonical_id
                ),
                min(scheduled_entries, key=lambda entry: (entry[1], entry[0]))[1]
                if scheduled_entries
                else None,
            )
            queue_entries = [
                (item, self._reading_queue[item])
                for item in group_ids
                if isinstance(self._reading_queue.get(item), dict)
            ]
            read_timestamps = [
                str(self._articles[item].get("read_at") or self._reading_queue.get(item, {}).get("read_at", ""))
                for item in group_ids
            ]
            merged_read_at = "" if any(not value for value in read_timestamps) else max(read_timestamps)

            canonical["duplicate_sources"] = sources
            canonical["duplicate_merged"] = True
            canonical["read_at"] = merged_read_at
            if canonical_schedule is None:
                self._reading_calendar.pop(canonical_id, None)
            else:
                self._reading_calendar[canonical_id] = {
                    "scheduled_date": canonical_schedule,
                }
            if queue_entries:
                preferred_queue = next(
                    (queue for item, queue in queue_entries if item == canonical_id),
                    min(queue_entries, key=lambda entry: entry[1].get("added_at", ""))[1],
                )
                self._reading_queue[canonical_id] = {
                    "topic": preferred_queue.get("topic", "未分类"),
                    "note": preferred_queue.get("note", "")
                    or next(
                        (
                            queue.get("note", "")
                            for _, queue in queue_entries
                            if queue.get("note", "")
                        ),
                        "",
                    ),
                    "added_at": preferred_queue.get("added_at") or _now(),
                    "read_at": merged_read_at,
                    "position": preferred_queue.get("position"),
                }
            for absorbed_id in group_ids:
                if absorbed_id == canonical_id:
                    continue
                if absorbed_id in self._articles:
                    self._articles[absorbed_id]["duplicate_absorbed"] = True
                    self._articles[absorbed_id]["read_at"] = merged_read_at
                self._reading_queue.pop(absorbed_id, None)
                self._reading_calendar.pop(absorbed_id, None)

            normalize_queue_order(self._reading_queue, self._articles)

            result = annotate_duplicate_articles([{
                **canonical,
                "feed_title": feed_titles.get(canonical.get("feed_id"), canonical.get("feed_title", "")),
            }])[0]
            self._save()
            return result

    def remove_from_queue(self, article_id: str) -> bool:
        with self._synchronized():
            if article_id not in self._reading_queue:
                return False
            del self._reading_queue[article_id]
            normalize_queue_order(self._reading_queue, self._articles)
            self._save()
            return True

    def export_markdown(
        self,
        topic: str | None = None,
        unread_only: bool = False,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> str:
        with self._synchronized():
            first_date = _markdown_date_bound(date_from, "开始日期")
            last_date = _markdown_date_bound(date_to, "结束日期")
            if first_date is not None and last_date is not None and first_date > last_date:
                raise ValueError("开始日期不能晚于结束日期")
            items = self.list_queue(topic=topic, unread_only=unread_only)
            if first_date is not None or last_date is not None:
                selected_items = []
                for article in items:
                    published_date = _markdown_publication_date(article.get("published"))
                    if published_date is None:
                        continue
                    if first_date is not None and published_date < first_date:
                        continue
                    if last_date is not None and published_date > last_date:
                        continue
                    selected_items.append(article)
                items = selected_items
            lines = [
                "# 阅读清单",
                "",
                "本清单仅使用本地已保存内容；原文链接未联网验证，如已失效，可按标题和来源查找。",
                "",
            ]
            if not items:
                lines.extend(["目前没有符合条件的文章。", ""])
                return "\n".join(lines)

            last_topic = None
            for article in items:
                item_topic = str(article.get("topic") or "").strip() or "未分类"
                if item_topic != last_topic:
                    lines.extend([f"## {_markdown_text(item_topic)}", ""])
                    last_topic = item_topic
                title = str(article.get("title") or "").strip() or "（无标题）"
                lines.extend([f"### {_markdown_text(title)}", ""])
                source = str(article.get("feed_title") or "").strip() or "未知"
                lines.append(f"- 来源：{_markdown_text(source)}")
                published = str(article.get("published") or "").strip() or "未知"
                lines.append(f"- 发布日期：{_markdown_text(published)}")
                summary = str(article.get("summary") or "").strip()
                if not summary:
                    summary = str(article.get("content") or "").strip()
                excerpt = " ".join(summary.split()) or "暂无已保存摘要。"
                if len(excerpt) > 360:
                    excerpt = excerpt[:357].rstrip() + "…"
                lines.append(f"- 摘要：{_markdown_text(excerpt)}")
                link = str(article.get("link") or "").strip()
                if link and _markdown_link_usable(link):
                    lines.append(f"- 原文链接：<{_markdown_url(link)}>")
                elif link:
                    lines.append(f"- 原文链接：{_markdown_text(link)}（链接格式无效，无法直接打开）。")
                else:
                    lines.append("- 原文链接：不可用（源数据未提供链接）。")
                sources = article.get("duplicate_sources", [])
                source_count = len(sources) if isinstance(sources, list) else 0
                duplicate_count = article.get("duplicate_count", 0)
                if not isinstance(duplicate_count, int):
                    duplicate_count = 0
                duplicate_count = max(duplicate_count, source_count)
                if (
                    article.get("duplicate_group_id")
                    or article.get("duplicate_merged")
                    or duplicate_count > 1
                ):
                    notice = "已归并重复文章" if article.get("duplicate_merged") else "检测到重复文章"
                    if duplicate_count > 1:
                        notice += f"（{duplicate_count} 个订阅来源）"
                    lines.append(f"- 重复提示：{notice}。")
                note = str(article.get("note") or "").strip()
                if note:
                    lines.append(f"- 笔记：{_markdown_text(note)}")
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
            note=queue_item.get("note", ""),
            added_at=queue_item.get("added_at", ""),
            read_at=article.get("read_at") or queue_item.get("read_at", ""),
            position=queue_item.get("position", 0),
        )
        return article

    def save_feed(
        self,
        feed_id: str,
        title: str,
        site_url: str,
        articles: list[dict],
    ) -> int:
        return self.save_feed_with_result(feed_id, title, site_url, articles)["new_articles"]

    def save_feed_with_result(
        self,
        feed_id: str,
        title: str,
        site_url: str,
        articles: list[dict],
        redirect_candidate_url: str = "",
        expected_url: str | None = None,
    ) -> dict | None:
        """保存一次成功抓取，并返回新文章 ID，供结果页直接链接。"""
        with self._synchronized():
            feed = self._feeds.get(feed_id)
            if feed is None:
                raise ValueError(f"找不到订阅源: {feed_id}")
            if expected_url is not None and url_identity(expected_url) != url_identity(
                str(feed.get("url", ""))
            ):
                return None
            feed["title"] = (title or "").strip() or feed["title"]
            feed["site_url"] = site_url or feed.get("site_url", "")
            fetched_at = _now()
            feed["updated_at"] = fetched_at
            feed["last_fetched_at"] = fetched_at
            feed["last_success_at"] = fetched_at
            feed["last_success_article_count"] = len(articles)
            feed["last_attempt_status"] = "success"
            feed["last_error"] = ""
            feed["consecutive_failures"] = 0
            candidate = redirect_candidate_url.strip()
            if candidate and url_identity(candidate) != url_identity(feed["url"]):
                feed["redirect_candidate_url"] = candidate
            else:
                feed["redirect_candidate_url"] = ""
            new_articles = 0
            new_article_ids = []
            new_keyword_watch_ids = []
            for entry in articles:
                link = str(entry.get("link", "")).strip()
                identity = link or str(entry.get("title", ""))
                key = hashlib.sha256(f"{feed_id}\0{identity}".encode("utf-8")).hexdigest()[:20]
                current = self._articles.get(key, {})
                if not current:
                    new_articles += 1
                    new_article_ids.append(key)
                article = {
                    **current,
                    **entry,
                    "id": key,
                    "feed_id": feed_id,
                    "fetched_at": fetched_at,
                }
                if current:
                    article["read_at"] = current.get("read_at", "")
                    article["is_favorite"] = current.get("is_favorite", False)
                article["author"] = str(
                    entry.get("author") or current.get("author") or ""
                ).strip()
                keyword_rule_ids = current.get("keyword_rule_ids", [])
                article["keyword_rule_ids"] = (
                    list(dict.fromkeys(str(rule_id) for rule_id in keyword_rule_ids))
                    if isinstance(keyword_rule_ids, list)
                    else []
                )
                keyword_rule_snapshots = current.get("keyword_rule_matches", [])
                article["keyword_rule_matches"] = (
                    [dict(match) for match in keyword_rule_snapshots if isinstance(match, dict)]
                    if isinstance(keyword_rule_snapshots, list)
                    else []
                )
                tags = current.get("tags", [])
                article["tags"] = list(tags) if isinstance(tags, list) else []
                incoming_tags = entry.get("tags", [])
                if isinstance(incoming_tags, list):
                    for tag in incoming_tags:
                        normalized_tag = str(tag).strip()
                        if normalized_tag:
                            add_tag(article, normalized_tag)
                self._articles[key] = article
                for saved_article in self._articles.values():
                    sources = saved_article.get("duplicate_sources")
                    if not isinstance(sources, list):
                        continue
                    for source in sources:
                        if not isinstance(source, dict) or source.get("article_id") != key:
                            continue
                        source.update(
                            article_id=key,
                            feed_id=feed_id,
                            feed_title=feed.get("title", ""),
                            link=article.get("link", ""),
                            title=article.get("title", ""),
                        )
                for rule in self._tag_rules.values():
                    if rule.get("enabled") and matches(rule, article):
                        add_tag(article, str(rule["tag"]))
                if not current:
                    matching_rules = [
                        rule
                        for rule in self._keyword_rules.values()
                        if rule.get("active") and keyword_rule_matches(rule, article)
                    ]
                    article["keyword_rule_ids"] = [rule["id"] for rule in matching_rules]
                    article["keyword_rule_matches"] = [
                        {
                            "id": rule["id"],
                            "name": rule["name"],
                            "keyword": rule["keyword"],
                        }
                        for rule in matching_rules
                    ]
                    if article["keyword_rule_ids"]:
                        new_keyword_watch_ids.append(key)
            self._save()
            return {
                "new_articles": new_articles,
                "new_article_ids": new_article_ids,
                "new_keyword_watch_ids": new_keyword_watch_ids,
                "articles": len(articles),
                "last_success_article_count": len(articles),
                "fetched_at": fetched_at,
            }

    def record_feed_failure(
        self,
        feed_id: str,
        error: str,
        redirect_candidate_url: str = "",
        expected_url: str | None = None,
    ) -> bool:
        """记录订阅源最近一次失败，同时保留上次成功抓取数据。"""
        with self._synchronized():
            feed = self._feeds.get(feed_id)
            if feed is None:
                return False
            if expected_url is not None and url_identity(expected_url) != url_identity(
                str(feed.get("url", ""))
            ):
                return False
            feed["last_fetched_at"] = _now()
            feed["last_attempt_status"] = "failure"
            feed["last_error"] = str(error).strip() or "抓取失败"
            feed["consecutive_failures"] = int(feed.get("consecutive_failures", 0)) + 1
            candidate = redirect_candidate_url.strip()
            if candidate and url_identity(candidate) != url_identity(feed["url"]):
                feed["redirect_candidate_url"] = candidate
            else:
                feed["redirect_candidate_url"] = ""
            self._save()
            return True

    def tag_rules(self) -> list[dict]:
        """列出自动标签规则。"""
        with self._synchronized():
            return sorted(
                (dict(rule) for rule in self._tag_rules.values()),
                key=lambda rule: (rule.get("created_at", ""), rule.get("name", "")),
            )

    def keyword_rules(self) -> list[dict]:
        """列出关键词关注规则。"""
        with self._synchronized():
            return sorted(
                (dict(rule) for rule in self._keyword_rules.values()),
                key=lambda rule: (rule.get("created_at", ""), rule.get("name", "")),
            )

    def _normalize_keyword_rule(
        self, values: dict, existing: dict | None = None
    ) -> dict:
        data = {**(existing or {}), **values}
        name = str(data.get("name") or "").strip()
        keyword = str(data.get("keyword") or "").strip()
        if not name:
            raise ValueError("请填写规则名称")
        if not keyword:
            raise ValueError("请填写关注关键词")
        fields = data.get("fields", ["title", "summary", "content", "author"])
        if fields is None:
            fields = ["title", "summary", "content", "author"]
        if not isinstance(fields, list):
            raise ValueError("关键词匹配范围必须是列表")
        fields = list(dict.fromkeys(str(field) for field in fields))
        if not fields or any(field not in KEYWORD_RULE_FIELDS for field in fields):
            raise ValueError("关键词匹配范围仅支持标题、摘要、正文和作者")
        active = data.get("active", True)
        if not isinstance(active, bool):
            raise ValueError("规则启用状态必须是布尔值")
        now = _now()
        return {
            "id": str(data.get("id") or uuid4().hex[:12]),
            "name": name,
            "keyword": keyword,
            "fields": fields,
            "active": active,
            "created_at": str(data.get("created_at") or now),
            "updated_at": now,
        }

    def create_keyword_rule(self, values: dict) -> dict:
        """创建一条关键词关注规则。"""
        with self._synchronized():
            if not isinstance(values, dict):
                raise ValueError("规则内容格式无效")
            rule_values = dict(values)
            rule_values.pop("id", None)
            rule_values.pop("created_at", None)
            rule = self._normalize_keyword_rule(rule_values)
            self._keyword_rules[rule["id"]] = rule
            self._save()
            return dict(rule)

    def update_keyword_rule(self, rule_id: str, values: dict) -> dict:
        """更新关键词关注规则。"""
        with self._synchronized():
            current = self._keyword_rules.get(rule_id)
            if current is None:
                raise ValueError("找不到关键词关注规则")
            if not isinstance(values, dict):
                raise ValueError("规则内容格式无效")
            rule = self._normalize_keyword_rule(values, current)
            rule["id"] = rule_id
            rule["created_at"] = current.get("created_at", rule["created_at"])
            self._keyword_rules[rule_id] = rule
            self._save()
            return dict(rule)

    def set_keyword_rule_active(self, rule_id: str, active: bool) -> dict:
        """启用或停用规则，已有关注记录继续保留。"""
        if not isinstance(active, bool):
            raise ValueError("规则启用状态必须是布尔值")
        return self.update_keyword_rule(rule_id, {"active": active})

    def keyword_watch_articles(self, limit: int | None = None) -> list[dict]:
        """列出命中关键词规则的文章，并附带命中的规则详情。"""
        with self._synchronized():
            feed_titles = {
                feed["id"]: feed.get("title", "") for feed in self._feeds.values()
            }
            found = []
            for article in self._articles.values():
                rule_ids = article.get("keyword_rule_ids", [])
                if not isinstance(rule_ids, list) or not rule_ids:
                    continue
                snapshots = article.get("keyword_rule_matches", [])
                snapshots_by_id = {
                    str(match.get("id")): match
                    for match in snapshots
                    if isinstance(match, dict) and match.get("id")
                } if isinstance(snapshots, list) else {}
                matched_rules = []
                for rule_id in rule_ids:
                    rule = self._keyword_rules.get(rule_id, {})
                    snapshot = snapshots_by_id.get(str(rule_id), {})
                    matched_rules.append(
                        {
                            "id": rule_id,
                            "name": snapshot.get("name") or rule.get("name", rule_id),
                            "keyword": snapshot.get("keyword") or rule.get("keyword", ""),
                            "active": rule.get("active", False),
                        }
                    )
                item = dict(article)
                item["keyword_rule_ids"] = list(rule_ids)
                item["matched_rules"] = matched_rules
                item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                found.append(item)
            found.sort(
                key=lambda article: (article.get("published", ""), article.get("fetched_at", "")),
                reverse=True,
            )
            return found if limit is None else found[: max(0, limit)]

    def _normalize_tag_rule(
        self, values: dict, existing: dict | None = None
    ) -> dict:
        data = {**(existing or {}), **values}
        feed_id = str(data.get("feed_id") or "").strip()
        if feed_id and feed_id not in self._feeds:
            if existing and feed_id == existing.get("feed_id"):
                # Keep the original scope so existing rules remain editable after a feed is removed.
                pass
            else:
                matching_feed = next(
                    (
                        feed
                        for feed in self._feeds.values()
                        if url_identity(str(feed.get("url", "")))
                        == url_identity(feed_id)
                    ),
                    None,
                )
                feed_id = matching_feed["id"] if matching_feed else _feed_id(feed_id)
                if feed_id not in self._feeds:
                    raise ValueError("规则指定的订阅源不存在")

        keyword = str(data.get("keyword") or "").strip()
        if not feed_id and not keyword:
            raise ValueError("规则至少需要指定订阅来源或关键词")
        tag = str(data.get("tag") or "").strip()
        if not tag:
            raise ValueError("请填写要添加的标签")

        fields = data.get("fields", ["title", "content"])
        if fields is None:
            fields = ["title", "content"]
        if not isinstance(fields, list):
            raise ValueError("关键词匹配范围必须是列表")
        fields = list(dict.fromkeys(str(field) for field in fields))
        if any(field not in RULE_FIELDS for field in fields):
            raise ValueError("关键词匹配范围仅支持 title 和 content")
        if keyword and not fields:
            raise ValueError("关键词至少需要一个匹配范围")

        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("规则启用状态必须是布尔值")
        name = str(data.get("name") or tag).strip()
        now = _now()
        return {
            "id": str(data.get("id") or uuid4().hex[:12]),
            "name": name,
            "feed_id": feed_id,
            "keyword": keyword,
            "fields": fields,
            "tag": tag,
            "enabled": enabled,
            "created_at": str(data.get("created_at") or now),
            "updated_at": now,
        }

    def create_tag_rule(self, values: dict) -> dict:
        """创建一条自动标签规则。"""
        with self._synchronized():
            if not isinstance(values, dict):
                raise ValueError("规则内容格式无效")
            rule_values = dict(values)
            rule_values.pop("id", None)
            rule_values.pop("created_at", None)
            rule = self._normalize_tag_rule(rule_values)
            self._tag_rules[rule["id"]] = rule
            self._save()
            return dict(rule)

    def update_tag_rule(self, rule_id: str, values: dict) -> dict:
        """更新自动标签规则的条件、标签或启用状态。"""
        with self._synchronized():
            current = self._tag_rules.get(rule_id)
            if current is None:
                raise ValueError("找不到自动标签规则")
            if not isinstance(values, dict):
                raise ValueError("规则内容格式无效")
            rule = self._normalize_tag_rule(values, current)
            rule["id"] = rule_id
            rule["created_at"] = current.get("created_at", rule["created_at"])
            self._tag_rules[rule_id] = rule
            self._save()
            return dict(rule)

    def delete_tag_rule(self, rule_id: str) -> bool:
        """删除自动标签规则，已添加到文章的标签保持不变。"""
        with self._synchronized():
            if rule_id not in self._tag_rules:
                return False
            del self._tag_rules[rule_id]
            self._save()
            return True

    def preview_tag_rule(self, rule_or_id: dict | str) -> list[dict]:
        """预览规则命中的现有文章，不抓取网页。"""
        with self._synchronized():
            if isinstance(rule_or_id, dict):
                rule = self._normalize_tag_rule(rule_or_id)
            else:
                rule = self._tag_rules.get(rule_or_id)
                if rule is None:
                    raise ValueError("找不到自动标签规则")
            feed_titles = {
                feed["id"]: feed.get("title", "") for feed in self._feeds.values()
            }
            found = []
            for article in self._articles.values():
                if matches(rule, article):
                    item = dict(article)
                    tags = item.get("tags", [])
                    item["tags"] = tags if isinstance(tags, list) else []
                    item.setdefault("feed_title", feed_titles.get(item.get("feed_id"), ""))
                    found.append(item)
            found.sort(
                key=lambda article: (article.get("published", ""), article.get("fetched_at", "")),
                reverse=True,
            )
            return found

    def apply_tag_rule(self, rule_id: str) -> int:
        """将一条规则应用到已保存的文章，并返回发生变化的篇数。"""
        with self._synchronized():
            rule = self._tag_rules.get(rule_id)
            if rule is None:
                raise ValueError("找不到自动标签规则")
            changed = sum(
                1
                for article in self._articles.values()
                if matches(rule, article) and add_tag(article, str(rule["tag"]))
            )
            self._save()
            return changed

    def get_article(self, article_id: str) -> dict | None:
        """按标识读取文章，并补上所属订阅名称。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return None
            result = dict(article)
            result.setdefault("article_summary", None)
            result.setdefault(
                "feed_title", self._feeds.get(result.get("feed_id"), {}).get("title", "")
            )
            queue_item = self._reading_queue.get(article_id, {})
            queued_read_at = (
                queue_item.get("read_at", "") if isinstance(queue_item, dict) else ""
            )
            result["read_at"] = result.get("read_at") or queued_read_at
            return result

    def get_article_summary(self, article_id: str) -> dict | None:
        """读取单篇文章保存的摘要卡片。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return None
            summary = article.get("article_summary")
            return dict(summary) if isinstance(summary, dict) else None

    def begin_article_summary_generation(self, article_id: str) -> str:
        """标记一轮摘要生成，避免较旧请求覆盖后续删除或生成结果。"""
        with self._synchronized():
            if article_id not in self._articles:
                raise ValueError(f"找不到文章: {article_id}")
            generation = uuid4().hex
            self._article_summary_generations[article_id] = generation
            self._save()
            return generation

    def save_article_summary(
        self, article_id: str, summary: dict, *, generation: str | None = None
    ) -> dict | None:
        """将摘要卡片保存在所属文章记录中。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            if (
                generation is not None
                and self._article_summary_generations.get(article_id) != generation
            ):
                current = article.get("article_summary")
                return dict(current) if isinstance(current, dict) else None
            saved = dict(summary)
            saved.setdefault("generated_at", _now())
            article["article_summary"] = saved
            self._article_summary_generations.pop(article_id, None)
            self._save()
            return dict(saved)

    def finish_article_summary_generation(self, article_id: str, generation: str) -> None:
        """清理已结束或已取消的摘要生成标记。"""
        with self._synchronized():
            current = self._article_summary_generations.get(article_id)
            if current == generation or (article_id in self._article_summary_generations and current is None):
                del self._article_summary_generations[article_id]
                self._save()

    def delete_article_summary(self, article_id: str) -> bool:
        """删除一篇文章已保存的摘要卡片。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                return False
            if self._article_summary_generations.get(article_id) is not None:
                self._article_summary_generations[article_id] = None
            removed = "article_summary" in article
            article.pop("article_summary", None)
            if removed or article_id in self._article_summary_generations:
                self._save()
            return removed

    def toggle_article_favorite(self, article_id: str) -> bool:
        """切换文章的收藏状态，并返回切换后的状态。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            article["is_favorite"] = not bool(article.get("is_favorite", False))
            self._save()
            return article["is_favorite"]

    def set_article_favorite(self, article_id: str, is_favorite: bool) -> bool:
        """设置文章收藏状态，并返回设置后的状态。"""
        with self._synchronized():
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError(f"找不到文章: {article_id}")
            favorite = bool(is_favorite)
            if bool(article.get("is_favorite", False)) != favorite:
                article["is_favorite"] = favorite
                self._save()
            return favorite

    def add_highlight(
        self,
        article_id: str,
        quote: str,
        note: str = "",
        start_offset: int | None = None,
        end_offset: int | None = None,
        context_before: str = "",
        context_after: str = "",
        source: str | None = None,
    ) -> dict:
        """为已保存文章添加一条摘录。"""
        with self._synchronized():
            if article_id not in self._articles:
                raise ValueError(f"找不到文章: {article_id}")
            highlight = create_highlight(
                article_id,
                quote,
                note,
                start_offset,
                end_offset,
                context_before,
                context_after,
                source,
            )
            self._highlights[highlight["id"]] = highlight
            self._save()
            return self._highlight_item(highlight)

    def update_highlight(self, highlight_id: str, note: str) -> dict | None:
        """更新摘录备注，不改变所选文字和正文位置。"""
        with self._synchronized():
            highlight = self._highlights.get(highlight_id)
            if highlight is None:
                return None
            highlight["note"] = str(note).strip()
            highlight["updated_at"] = _now()
            self._save()
            return self._highlight_item(highlight)

    def delete_highlight(self, highlight_id: str) -> bool:
        """删除一条摘录。"""
        with self._synchronized():
            if highlight_id not in self._highlights:
                return False
            del self._highlights[highlight_id]
            self._save()
            return True

    def list_highlights(
        self,
        query: str | None = None,
        feed_id: str | None = None,
        tag: str | None = None,
        article_id: str | None = None,
    ) -> list[dict]:
        """按关键词、订阅源、文章标签或文章筛选摘录。"""
        with self._synchronized():
            needle = (query or "").casefold().strip()
            selected_tag = (tag or "").casefold().strip()
            found = []
            for highlight in self._highlights.values():
                if article_id and highlight.get("article_id") != article_id:
                    continue
                article = self._articles.get(highlight.get("article_id"))
                if article is None:
                    continue
                if feed_id:
                    source_ids = {article.get("feed_id", "")}
                    duplicate_sources = article.get("duplicate_sources", [])
                    if isinstance(duplicate_sources, list):
                        source_ids.update(
                            source.get("feed_id", "")
                            for source in duplicate_sources
                            if isinstance(source, dict)
                        )
                    if feed_id not in source_ids:
                        continue
                article_tags = article.get("tags", [])
                if not isinstance(article_tags, list):
                    article_tags = []
                if selected_tag and not any(
                    str(value).casefold() == selected_tag for value in article_tags
                ):
                    continue
                item = self._highlight_item(highlight)
                if needle and not any(
                    needle in str(item.get(field, "")).casefold()
                    for field in ("quote", "note", "title")
                ):
                    continue
                found.append(item)
            found.sort(key=lambda item: item.get("created_at", ""), reverse=True)
            return found

    def _highlight_item(self, highlight: dict) -> dict:
        article = self._articles.get(highlight.get("article_id"), {})
        feed = self._feeds.get(article.get("feed_id"), {})
        return {
            **highlight,
            "source": highlight.get("source"),
            "context_before": highlight.get("context_before", ""),
            "context_after": highlight.get("context_after", ""),
            "title": article.get("fulltext_title") or article.get("title", ""),
            "link": article.get("link", ""),
            "feed_id": article.get("feed_id", ""),
            "feed_title": feed.get("title", ""),
            "tags": list(article.get("tags", []))
            if isinstance(article.get("tags", []), list)
            else [],
        }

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

    def get_bilingual_reading(self, article_id: str) -> dict | None:
        """读取文章已保存的双语阅读稿。"""
        with self._synchronized():
            reading = self._bilingual_readings.get(article_id)
            return dict(reading) if isinstance(reading, dict) else None

    def save_bilingual_reading(
        self, article_id: str, paragraphs: list[dict], model: str
    ) -> dict:
        """保存文章的原文与译文段落，供后续阅读复用。"""
        with self._synchronized():
            if article_id not in self._articles:
                raise ValueError(f"找不到文章: {article_id}")
            if not isinstance(paragraphs, list) or not paragraphs:
                raise ValueError("双语稿至少需要一个段落")
            pairs = []
            for item in paragraphs:
                if not isinstance(item, dict):
                    raise ValueError("双语段落格式无效")
                original = str(item.get("original", "")).strip()
                translation = str(item.get("translation", "")).strip()
                if not original or not translation:
                    raise ValueError("双语段落必须同时包含原文和译文")
                pairs.append({"original": original, "translation": translation})
            reading = {
                "article_id": article_id,
                "paragraphs": pairs,
                "model": str(model or "").strip(),
                "created_at": _now(),
            }
            self._bilingual_readings[article_id] = reading
            self._save()
            return dict(reading)


def _markdown_date_bound(value: str | None, label: str) -> date | None:
    if value is None:
        return None
    try:
        parsed = date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError as exc:
        raise ValueError(f"{label}必须使用 YYYY-MM-DD 格式且为有效日期") from exc
    if parsed is None or parsed.isoformat() != value:
        raise ValueError(f"{label}必须使用 YYYY-MM-DD 格式且为有效日期")
    return parsed


def _markdown_publication_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.strip()).date()
    except ValueError:
        return None


def _markdown_link_usable(value: str) -> bool:
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        return False
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        parts.port
    except ValueError:
        return False
    return (
        parts.scheme.casefold() in {"http", "https"}
        and bool(hostname)
        and not any(character.isspace() or character in "\\<>\"'`" for character in parts.netloc)
    )


def _markdown_text(value: str) -> str:
    special = r"\`*_{}[]()#+-.!|<>"
    value = " ".join(value.split())
    return "".join(
        f"\\{character}" if character in special else character for character in value
    )


def _markdown_url(value: str) -> str:
    return quote(value, safe=":/?#[]@!$&'()*+,;=%")
