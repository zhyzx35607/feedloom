#!/usr/bin/env python3
"""Import the sanitized OPML example through the real Feedloom CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "opml_import" / "subscriptions.opml"
NEW_URL = "https://example.invalid/technology/rss.xml"
EXISTING_URL = "https://example.invalid/reading/atom.xml"
EXISTING_TITLE = "导入前保留的订阅标题"
EXPECTED_ENTRIES = [
    ("新订阅示例", NEW_URL, "示例订阅 / 技术"),
    ("文件内重复示例", NEW_URL, "示例订阅 / 技术"),
    ("已有订阅示例", EXISTING_URL, "示例订阅 / 阅读"),
    ("无效订阅示例", "", "示例订阅 / 阅读"),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> str:
    command = [sys.executable, "-m", "feedloom", "--db", str(database), *arguments]
    environment = {
        **os.environ,
        "TMPDIR": str(database.parent),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == 0,
        f"CLI 命令失败 {shlex.join(command)}\n{result.stdout}\n{result.stderr}",
    )
    return result.stdout


def check_report(report: dict, statuses: list[str], added: int, skipped: int) -> None:
    for field, expected in {"added": added, "skipped": skipped, "invalid": 1}.items():
        require(report.get(field) == expected, f"导入统计 {field} 不符 {report}")
    entries = report.get("entries")
    require(isinstance(entries, list), f"导入结果缺少逐条清单 {report}")
    require(len(entries) == len(EXPECTED_ENTRIES), f"逐条导入结果数量不符 {entries}")
    for entry, expected, status in zip(entries, EXPECTED_ENTRIES, statuses):
        title, url, category = expected
        require(entry.get("status") == status, f"条目最终状态不符 {entry}")
        require(
            (entry.get("title"), entry.get("url"), entry.get("category"))
            == (title, url, category),
            f"条目标题、地址或中文嵌套分组不符 {entry}",
        )
        require(bool(entry.get("message")), f"条目缺少结果说明 {entry}")


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="feedloom-opml-import-", dir=os.environ.get("TMPDIR")
    ) as directory:
        database = Path(directory) / "feedloom.json"
        run_cli(database, "add", EXISTING_URL, "--title", EXISTING_TITLE)
        before = json.loads(database.read_text(encoding="utf-8"))
        existing_before = next(iter(before["feeds"].values()))

        first = json.loads(
            run_cli(database, "import-opml", str(SAMPLE), "--yes", "--json")
        )
        check_report(first, ["added", "duplicate", "existing", "invalid"], 1, 2)

        listing = run_cli(database, "list")
        rows = [line.split("\t") for line in listing.splitlines() if "\t" in line]
        require(len(rows) == 2, f"正式订阅列表数量不符\n{listing}")
        require(all(len(row) == 4 for row in rows), f"订阅列表字段不符\n{listing}")
        listed = {row[3]: (row[1], row[2]) for row in rows}
        require(
            listed
            == {
                NEW_URL: ("示例订阅 / 技术", "新订阅示例"),
                EXISTING_URL: ("未分类", EXISTING_TITLE),
            },
            f"正式订阅列表内容不符\n{listing}",
        )

        saved = database.read_bytes()
        data = json.loads(saved)
        feeds = {feed["url"]: feed for feed in data["feeds"].values()}
        require(set(feeds) == {NEW_URL, EXISTING_URL}, f"持久化订阅地址不符 {feeds}")
        require(feeds[EXISTING_URL] == existing_before, "已有订阅的元数据被覆盖")
        for field, expected in {
            "title": "新订阅示例",
            "category": "示例订阅 / 技术",
            "site_url": "https://example.invalid/technology/",
            "type": "rss",
        }.items():
            require(feeds[NEW_URL].get(field) == expected, f"新增订阅 {field} 保存不符")
        require(data["articles"] == {}, "导入阶段意外写入文章")

        repeated = json.loads(
            run_cli(database, "opml", "import", str(SAMPLE), "--confirm", "--json")
        )
        check_report(repeated, ["existing", "duplicate", "existing", "invalid"], 0, 3)
        require(database.read_bytes() == saved, "第二次导入更改了持久化数据")
        require(run_cli(database, "list") == listing, "第二次导入更改了正式订阅列表")

    print("通过 真实 CLI 导入脱敏 OPML，新增 1、已存在 1、文件内重复 1、无效 1。")
    for entry in first["entries"]:
        print(f"  {entry['title']} → {entry['status']}")
    print("通过 正式订阅列表包含 2 个唯一地址，中文分组、站点地址及既有元数据均已核对。")
    print("通过 opml import 第二次导入新增 0，逐条结果正确，持久化数据和订阅列表均一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
