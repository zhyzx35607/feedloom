#!/usr/bin/env python3
"""Exercise OPML export through Feedloom's real CLI and web UI entry points."""

from __future__ import annotations

from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen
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


def verify_export(
    document: str,
    expected: dict[str, tuple[str, str, str, str]],
    source: str,
    title: str = "Feedloom 订阅清单",
) -> None:
    root = ElementTree.fromstring(document)
    require(
        root.tag == "opml" and root.get("version") == "2.0",
        f"{source} 导出内容不是 OPML 2.0",
    )
    document_title = root.findtext("head/title", default="")
    require(document_title == title, f"{source} 导出的 OPML 文档标题不正确")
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
        f"{source} 导出的订阅标题、地址、分组或元数据不正确",
    )


def free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def start_web(database: Path, port: int) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "feedloom",
            "--db",
            str(database),
            "web",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def wait_for_web(process: subprocess.Popen, base_url: str) -> str:
    deadline = time.monotonic() + 15
    last_error: OSError | URLError | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出，状态码：{process.returncode}")
        try:
            with urlopen(f"{base_url}/", timeout=2) as response:
                return response.read().decode("utf-8")
        except (OSError, URLError) as error:
            last_error = error
            time.sleep(0.1)
    raise RuntimeError(f"网页服务启动失败：{last_error}")


def stop_web(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="feedloom-opml-export-smoke-") as directory:
        work = Path(directory)
        database = work / "feedloom.json"
        source = work / "source.opml"
        full_export = work / "exported.opml"
        grouped_export = work / "technology.opml"
        source.write_text(SOURCE_OPML, encoding="utf-8")
        document_title = '技术 & "快讯" · Feedloom 导出'

        imported = run_cli(database, "import-opml", str(source), "--yes")
        require(
            "成功新增 4 个订阅源，跳过重复 0 个，忽略无效 0 个" in imported,
            "CLI 未按预期导入四条 OPML 订阅",
        )

        full_status = run_cli(
            database,
            "opml",
            "export",
            "--title",
            document_title,
            "--output",
            str(full_export),
        )
        require(
            "成功 4 个，重复 0 个，无效 0 个" in full_status,
            "CLI 全量导出状态或数量不正确",
        )
        verify_export(
            full_export.read_text(encoding="utf-8"),
            EXPECTED,
            "CLI",
            title=document_title,
        )

        grouped_status = run_cli(
            database,
            "opml",
            "export",
            "--group",
            "技术",
            "--title",
            document_title,
            "--output",
            str(grouped_export),
        )
        require(
            "成功 2 个，重复 0 个，无效 0 个" in grouped_status,
            "CLI 分组导出状态或数量不正确",
        )
        verify_export(
            grouped_export.read_text(encoding="utf-8"),
            {
                url: record
                for url, record in EXPECTED.items()
                if record[1] == "技术" or record[1].startswith("技术 / ")
            },
            "CLI 分组",
            title=document_title,
        )

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        web_process = start_web(database, port)
        try:
            page = wait_for_web(web_process, base_url)
            require(
                'id="opmlExportGroup"' in page
                and 'id="opmlExportLink"' in page
                and 'href="/subscriptions.opml"' in page
                and "导出 OPML" in page,
                "网页订阅管理页未展示 OPML 导出入口",
            )
            with urlopen(f"{base_url}/subscriptions.opml", timeout=5) as response:
                require(
                    "feedloom-subscriptions.opml"
                    in response.headers.get("Content-Disposition", ""),
                    "网页全量导出未返回 OPML 下载响应",
                )
                web_full_export = response.read().decode("utf-8")
            verify_export(web_full_export, EXPECTED, "网页全量")

            group_query = urlencode({"group": "技术"})
            with urlopen(
                f"{base_url}/subscriptions.opml?{group_query}", timeout=5
            ) as response:
                web_group_export = response.read().decode("utf-8")
            verify_export(
                web_group_export,
                {
                    url: record
                    for url, record in EXPECTED.items()
                    if record[1] == "技术" or record[1].startswith("技术 / ")
                },
                "网页分组",
            )
        finally:
            stop_web(web_process)

    print(
        "OPML 导出冒烟通过：真实 CLI 与网页入口的全量/分组导出及标题、地址均已验证。"
    )


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print(f"OPML CLI 导出冒烟失败：{error}", file=sys.stderr)
        raise
