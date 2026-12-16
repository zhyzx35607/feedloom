#!/usr/bin/env python3
"""Smoke-test importing and exporting OPML through the CLI only."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]

SOURCE_OPML = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>CLI 导出冒烟样例</title></head>
  <body>
    <outline text="技术" title="技术">
      <outline type="rss" text="技术 &amp; &quot;快讯&quot;" title="技术 &amp; &quot;快讯&quot;"
               xmlUrl="https://example.com/technology.xml?lang=zh&amp;mode=full"
               htmlUrl="https://example.com/technology?lang=zh&amp;mode=full" />
      <outline text="研究" title="研究">
        <outline type="atom" text="研究动态" title="研究动态"
                 xmlUrl="https://example.org/research.atom"
                 htmlUrl="https://example.org/research" />
      </outline>
    </outline>
    <outline text="文化" title="文化">
      <outline type="rss" text="文化周刊" title="文化周刊"
               xmlUrl="https://example.net/culture.xml"
               htmlUrl="https://example.net/culture" />
    </outline>
    <outline type="atom" text="未分组动态" title="未分组动态"
             xmlUrl="https://example.edu/updates.atom"
             htmlUrl="https://example.edu/" />
  </body>
</opml>"""

EXPECTED = {
    "https://example.com/technology.xml?lang=zh&mode=full": (
        '技术 & "快讯"',
        "技术",
        "https://example.com/technology?lang=zh&mode=full",
        "rss",
    ),
    "https://example.org/research.atom": (
        "研究动态",
        "技术 / 研究",
        "https://example.org/research",
        "atom",
    ),
    "https://example.net/culture.xml": (
        "文化周刊",
        "文化",
        "https://example.net/culture",
        "rss",
    ),
    "https://example.edu/updates.atom": (
        "未分组动态",
        "",
        "https://example.edu/",
        "atom",
    ),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> str:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            f"CLI 命令失败：{' '.join(arguments)}\n{error.stderr.strip()}"
        ) from error
    return result.stdout


def verify_export(path: Path, expected: dict[str, tuple[str, str, str, str]]) -> None:
    root = ElementTree.parse(path).getroot()
    require(
        root.tag == "opml" and root.get("version") == "2.0",
        "CLI 导出内容不是 OPML 2.0",
    )
    records: list[tuple[str, str, str, str, str, str]] = []

    def collect(parent: ElementTree.Element, groups: tuple[str, ...]) -> None:
        for outline in parent.findall("outline"):
            if outline.get("xmlUrl") is None:
                group = outline.get("text", "")
                require(group == outline.get("title"), "CLI 导出分组的 text/title 不一致")
                collect(outline, (*groups, group))
            else:
                records.append(
                    (
                        outline.get("xmlUrl", ""),
                        outline.get("text", ""),
                        outline.get("title", ""),
                        " / ".join(groups),
                        outline.get("htmlUrl", ""),
                        outline.get("type", ""),
                    )
                )

    for body in root.findall("body"):
        collect(body, ())
    expected_records = [
        (url, title, title, group, site_url, feed_type)
        for url, (title, group, site_url, feed_type) in expected.items()
    ]
    require(
        sorted(records) == sorted(expected_records),
        f"CLI 导出的订阅数量、分组或元数据不正确：{path.name}",
    )


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="feedloom-opml-export-smoke-") as directory:
        work = Path(directory)
        database = work / "feedloom.json"
        source = work / "source.opml"
        full_export = work / "exported.opml"
        grouped_export = work / "technology.opml"
        source.write_text(SOURCE_OPML, encoding="utf-8")

        imported = run_cli(database, "import-opml", str(source), "--yes")
        require(
            "成功新增 4 个订阅源，跳过重复 0 个，忽略无效 0 个" in imported,
            "CLI 未按预期导入四条 OPML 订阅",
        )

        full_status = run_cli(database, "export-opml", "--output", str(full_export))
        require(
            "成功 4 个，重复 0 个，无效 0 个" in full_status,
            "CLI 全量导出状态或数量不正确",
        )
        verify_export(full_export, EXPECTED)

        grouped_status = run_cli(
            database,
            "opml",
            "export",
            "--group",
            "技术",
            "--output",
            str(grouped_export),
        )
        require(
            "成功 2 个，重复 0 个，无效 0 个" in grouped_status,
            "CLI 分组导出状态或数量不正确",
        )
        verify_export(
            grouped_export,
            {
                url: record
                for url, record in EXPECTED.items()
                if record[1] == "技术" or record[1].startswith("技术 / ")
            },
        )

    print(
        "OPML CLI 导出冒烟通过：本地导入、全量导出、嵌套分组导出及订阅元数据均已验证。"
    )


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print(f"OPML CLI 导出冒烟失败：{error}", file=sys.stderr)
        raise
