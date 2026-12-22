#!/usr/bin/env python3
"""Smoke-test the daily digest CLI against an offline JSON fixture."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TARGET_DATE = "2026-12-20"
OTHER_DATE = "2026-12-19"
SOURCE_A_ID = "daily-digest-source-a"
SOURCE_B_ID = "daily-digest-source-b"
SOURCE_A_TITLE = "Daily Digest Source A"
SOURCE_B_TITLE = "Daily Digest Source B"
UNREAD_A_TITLE = "Daily Digest Unread Source A"
READ_TITLE = "Daily Digest Read Source A"
UNREAD_B_TITLE = "Daily Digest Unread Source B"
OTHER_DATE_TITLE = "Daily Digest Other Date Sentinel"

ARTICLES = (
    {
        "id": "daily-digest-unread-a",
        "feed_id": SOURCE_A_ID,
        "title": UNREAD_A_TITLE,
        "summary": "Source A reports a local software update with practical details.",
        "published": f"{TARGET_DATE}T10:00:00+00:00",
        "link": "https://articles.example.invalid/source-a-unread",
        "read_at": "",
    },
    {
        "id": "daily-digest-read-a",
        "feed_id": SOURCE_A_ID,
        "title": READ_TITLE,
        "summary": "Source A reviews a community technology research project.",
        "published": f"{TARGET_DATE}T11:00:00+00:00",
        "link": "https://articles.example.invalid/source-a-read",
        "read_at": f"{TARGET_DATE}T12:00:00+00:00",
    },
    {
        "id": "daily-digest-other-date-a",
        "feed_id": SOURCE_A_ID,
        "title": OTHER_DATE_TITLE,
        "summary": "This article is outside the selected publication date.",
        "published": f"{OTHER_DATE}T10:00:00+00:00",
        "link": "https://articles.example.invalid/source-a-other-date",
        "read_at": "",
    },
    {
        "id": "daily-digest-unread-b",
        "feed_id": SOURCE_B_ID,
        "title": UNREAD_B_TITLE,
        "summary": "Source B covers a new product and its user experience.",
        "published": f"{TARGET_DATE}T13:00:00+00:00",
        "link": "https://articles.example.invalid/source-b-unread",
        "read_at": "",
    },
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> str:
    environment = os.environ.copy()
    environment.pop("FEEDLOOM_SUMMARY_MODEL", None)
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == 0,
        f"CLI {' '.join(arguments)} failed with exit code {result.returncode}\n"
        f"{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result.stdout


def seed_fixture(database: Path) -> None:
    feeds = {
        SOURCE_A_ID: {
            "id": SOURCE_A_ID,
            "url": "https://feeds.example.invalid/source-a.xml",
            "title": SOURCE_A_TITLE,
            "category": "Technology",
            "site_url": "https://source-a.example.invalid/",
            "type": "rss",
        },
        SOURCE_B_ID: {
            "id": SOURCE_B_ID,
            "url": "https://feeds.example.invalid/source-b.xml",
            "title": SOURCE_B_TITLE,
            "category": "Culture",
            "site_url": "https://source-b.example.invalid/",
            "type": "rss",
        },
    }
    payload = {
        "feeds": feeds,
        "articles": {article["id"]: article for article in ARTICLES},
    }
    database.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="feedloom-daily-digest-smoke-") as directory:
        database = Path(directory) / "feedloom.json"
        seed_fixture(database)
        database_state = database.read_bytes()

        terminal_digest = run_cli(
            database, "digest", "--date", TARGET_DATE, "--group-by", "source"
        )
        require(
            f"# 每日阅读摘要 · {TARGET_DATE}\n" in terminal_digest,
            "terminal digest has an incorrect heading or date",
        )
        require("> 共 2 篇 · 本地摘录" in terminal_digest, "default digest count is incorrect")
        require(UNREAD_A_TITLE in terminal_digest, "default digest omitted source A unread article")
        require(UNREAD_B_TITLE in terminal_digest, "default digest omitted source B unread article")
        require(READ_TITLE not in terminal_digest, "default digest included a read article")
        require(OTHER_DATE_TITLE not in terminal_digest, "digest included an article from another date")
        require(terminal_digest.count("\n## ") == 2, "digest did not group both sources")
        require("- 发布时间：2026-12-20T13:00:00+00:00" in terminal_digest, "digest omitted publication time")
        require("- 状态：未读" in terminal_digest, "digest omitted unread status")

        all_digest = run_cli(
            database,
            "digest",
            "--date",
            TARGET_DATE,
            "--all",
            "--group-by",
            "source",
        )
        require("# 每日阅读简报" in all_digest, "--all did not select the review heading")
        require("> 共 3 篇 · 本地摘录" in all_digest, "--all digest count is incorrect")
        require(READ_TITLE in all_digest, "--all digest omitted the read article")
        require(OTHER_DATE_TITLE not in all_digest, "--all digest included another date")
        require("- 状态：已读" in all_digest, "--all digest omitted read status")
        require(
            all_digest.index(UNREAD_B_TITLE) < all_digest.index(READ_TITLE) < all_digest.index(UNREAD_A_TITLE),
            "articles are not ordered newest-first by publication time",
        )

        read_digest = run_cli(
            database,
            "digest",
            "--date",
            TARGET_DATE,
            "--status",
            "read",
            "--group-by",
            "source",
        )
        require("> 共 1 篇 · 本地摘录" in read_digest, "read-only digest count is incorrect")
        require(READ_TITLE in read_digest, "read-only digest omitted the read article")
        require(UNREAD_A_TITLE not in read_digest, "read-only digest included an unread article")

        unread_digest = run_cli(
            database,
            "digest",
            "--date",
            TARGET_DATE,
            "--status",
            "unread",
            "--group-by",
            "source",
        )
        require(unread_digest == terminal_digest, "explicit unread status differs from the default")

        source_digest = run_cli(
            database,
            "digest",
            "--date",
            TARGET_DATE,
            "--feed",
            SOURCE_A_ID,
            "--all",
            "--group-by",
            "source",
        )
        require("> 共 2 篇 · 本地摘录" in source_digest, "source-filtered digest count is incorrect")
        require(SOURCE_A_TITLE in source_digest, "source-filtered digest omitted the requested source")
        require(SOURCE_B_TITLE not in source_digest, "source filter included another source")
        require(OTHER_DATE_TITLE not in source_digest, "source-filtered digest ignored the date")

        for article in ARTICLES:
            if article["published"].startswith(TARGET_DATE):
                require(article["link"] in all_digest, f"digest omitted original link: {article['title']}")
                require(
                    f"- 原文：<{article['link']}>" in all_digest,
                    f"digest formatted original link incorrectly: {article['title']}",
                )

        markdown_path = Path(directory) / "exports" / "daily-digest.md"
        run_cli(
            database,
            "digest",
            "--date",
            TARGET_DATE,
            "--all",
            "--group-by",
            "source",
            "--output",
            str(markdown_path),
        )
        require(
            markdown_path.read_text(encoding="utf-8") == all_digest,
            "terminal digest and Markdown export differ",
        )
        require(database.read_bytes() == database_state, "digest generation modified the fixture database")

        empty_digest = run_cli(
            database, "digest", "--date", "2026-12-18", "--status", "all"
        )
        require("> 共 0 篇" in empty_digest, "empty digest count is incorrect")
        require("2026-12-18 没有符合条件的文章。" in empty_digest, "empty digest message is incorrect")

    print(
        "Daily digest smoke passed: date/source/status filters, publication order, "
        "original links, empty results, and Markdown export."
    )


if __name__ == "__main__":
    run()
