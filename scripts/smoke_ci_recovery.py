#!/usr/bin/env python3
"""Replay the real subscription and article-reading user flows."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SMOKES = (
    ("CLI 订阅、抓取及网页已读状态", "scripts/smoke_unread_articles.py"),
    ("网页旧未读预览、确认及状态持久化", "scripts/smoke_clear_old_unread.py"),
    ("网页筛选及下一篇未读阅读", "scripts/smoke_next_unread.py"),
)


def main() -> int:
    for label, script in SMOKES:
        command = [sys.executable, script]
        print(f"开始验证：{label}（{' '.join(command)}）", flush=True)
        subprocess.run(command, cwd=ROOT, check=True)
    print("订阅与文章阅读恢复回放全部通过。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
