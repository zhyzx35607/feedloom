#!/usr/bin/env python3
"""Exercise OPML portability through real Feedloom CLI commands."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "opml_portability" / "subscriptions.opml"
PLACEHOLDER_ORIGIN = "https://example.invalid"
RSS_PATH = "/feeds/technology.xml"
ATOM_PATH = "/feeds/reading.xml"
RSS_URL = PLACEHOLDER_ORIGIN + RSS_PATH
ATOM_URL = PLACEHOLDER_ORIGIN + ATOM_PATH
RSS_SITE_URL = PLACEHOLDER_ORIGIN + "/technology/"
ATOM_SITE_URL = PLACEHOLDER_ORIGIN + "/reading/"
RSS_TITLE = "本地科技订阅"
ATOM_TITLE = "本地阅读订阅"

sys.path.insert(0, str(ROOT))

from feedloom.opml_portability import parse_opml  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def generate_certificate(directory: Path) -> tuple[Path, Path]:
    certificate = directory / "example.invalid.crt"
    private_key = directory / "example.invalid.key"
    command = [
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(private_key),
        "-out",
        str(certificate),
        "-days",
        "1",
        "-subj",
        "/CN=example.invalid",
        "-addext",
        "subjectAltName=DNS:example.invalid",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    require(
        result.returncode == 0,
        f"无法生成本地 HTTPS 证书：{result.stderr or result.stdout}",
    )
    return certificate, private_key


def feed_document(path: str) -> bytes:
    if path == RSS_PATH:
        root = ElementTree.Element("rss", {"version": "2.0"})
        channel = ElementTree.SubElement(root, "channel")
        ElementTree.SubElement(channel, "title").text = RSS_TITLE
        ElementTree.SubElement(channel, "link").text = RSS_SITE_URL
        item = ElementTree.SubElement(channel, "item")
        ElementTree.SubElement(item, "title").text = "本地科技文章"
        ElementTree.SubElement(item, "link").text = PLACEHOLDER_ORIGIN + "/articles/technology-1"
        ElementTree.SubElement(item, "description").text = "本地 RSS 烟测文章摘要"
        ElementTree.SubElement(item, "pubDate").text = "Mon, 01 Jan 2024 12:00:00 +0000"
    elif path == ATOM_PATH:
        namespace = "http://www.w3.org/2005/Atom"
        root = ElementTree.Element(f"{{{namespace}}}feed")
        ElementTree.SubElement(root, f"{{{namespace}}}title").text = ATOM_TITLE
        ElementTree.SubElement(
            root,
            f"{{{namespace}}}link",
            {"href": ATOM_SITE_URL, "rel": "alternate"},
        )
        entry = ElementTree.SubElement(root, f"{{{namespace}}}entry")
        ElementTree.SubElement(entry, f"{{{namespace}}}title").text = "本地阅读文章"
        ElementTree.SubElement(
            entry,
            f"{{{namespace}}}link",
            {
                "href": PLACEHOLDER_ORIGIN + "/articles/reading-1",
                "rel": "alternate",
            },
        )
        ElementTree.SubElement(entry, f"{{{namespace}}}id").text = (
            PLACEHOLDER_ORIGIN + "/articles/reading-1"
        )
        ElementTree.SubElement(entry, f"{{{namespace}}}updated").text = (
            "2024-01-01T12:00:00Z"
        )
        ElementTree.SubElement(entry, f"{{{namespace}}}summary").text = (
            "本地 Atom 烟测文章摘要"
        )
    else:
        raise RuntimeError(f"Unexpected local feed path: {path}")
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def make_feed_server(
    certificate: Path, private_key: Path
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    class FeedHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            self.server.requested_paths.append(self.path)
            try:
                document = feed_document(self.path)
            except RuntimeError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
    server.daemon_threads = True
    server.requested_paths = []
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, private_key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def make_connect_proxy(
    feed_server: ThreadingHTTPServer,
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    class ConnectProxyHandler(BaseHTTPRequestHandler):
        def do_CONNECT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            if self.path != "example.invalid:443":
                self.send_error(502, "Unexpected CONNECT target")
                return
            try:
                upstream = socket.create_connection(
                    ("127.0.0.1", feed_server.server_port), timeout=10
                )
            except OSError:
                self.send_error(502, "Local feed server unavailable")
                return

            try:
                self.send_response(200, "Connection Established")
                self.end_headers()
                self.connection.setblocking(False)
                upstream.setblocking(False)
                sockets = (self.connection, upstream)
                destinations = {self.connection: upstream, upstream: self.connection}
                while True:
                    readable, _, _ = select.select(sockets, (), (), 30)
                    if not readable:
                        return
                    for source in readable:
                        try:
                            payload = source.recv(65536)
                        except OSError:
                            return
                        if not payload:
                            return
                        destination = destinations[source]
                        try:
                            destination.sendall(payload)
                        except OSError:
                            return
            finally:
                upstream.close()

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), ConnectProxyHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def run_cli(
    database: Path,
    *arguments: str,
    proxy_url: str | None = None,
    certificate: Path | None = None,
) -> str:
    command = [sys.executable, "-m", "feedloom", "--db", str(database), *arguments]
    environment = {
        **os.environ,
        "TMPDIR": str(database.parent),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    for variable in (
        "ALL_PROXY",
        "all_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "HTTPS_PROXY",
        "https_proxy",
        "NO_PROXY",
        "no_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    ):
        environment.pop(variable, None)
    if proxy_url:
        environment["HTTPS_PROXY"] = proxy_url
        environment["https_proxy"] = proxy_url
        environment["NO_PROXY"] = ""
        environment["no_proxy"] = ""
    if certificate:
        environment["SSL_CERT_FILE"] = str(certificate)

    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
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


def read_database(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def feed_values(feeds: list[dict]) -> dict[str, tuple[str, str, str, str]]:
    return {
        str(feed["url"]): tuple(
            str(feed.get(field) or "")
            for field in ("title", "category", "site_url", "type")
        )
        for feed in feeds
    }


def check_preview(preview: dict) -> None:
    expected_feeds = {
        RSS_URL: ("科技资讯示例", "示例订阅 / 科技", RSS_SITE_URL, "rss"),
        ATOM_URL: ("阅读动态示例", "示例订阅 / 阅读", ATOM_SITE_URL, "atom"),
    }
    feeds = preview.get("feeds")
    entries = preview.get("entries")
    require(isinstance(feeds, list), f"OPML 预览缺少唯一订阅清单：{preview}")
    require(feed_values(feeds) == expected_feeds, f"OPML 预览内容不符：{feeds}")
    require(all(feed.get("exists") is False for feed in feeds), f"新数据库预览误报已有订阅：{feeds}")
    require(isinstance(entries, list) and len(entries) == 4, f"OPML 预览逐项结果不符：{entries}")
    expected_entries = [
        ("科技资讯示例", RSS_URL, "示例订阅 / 科技", True, False),
        ("重复订阅示例", RSS_URL, "示例订阅 / 科技", True, True),
        ("阅读动态示例", ATOM_URL, "示例订阅 / 阅读", True, False),
        ("缺少地址的无效订阅", "", "示例订阅 / 阅读", False, False),
    ]
    for entry, expected in zip(entries, expected_entries):
        title, url, category, valid, duplicate = expected
        require(
            (
                entry.get("title"),
                entry.get("url"),
                entry.get("category"),
                entry.get("valid"),
                entry.get("duplicate"),
                entry.get("exists"),
            )
            == (title, url, category, valid, duplicate, False),
            f"OPML 预览条目不符：{entry}",
        )
    require((preview.get("duplicates"), preview.get("invalid")) == (1, 1), f"OPML 预览统计不符：{preview}")


def check_import(report: dict, statuses: list[str], added: int, skipped: int, invalid: int) -> None:
    require(
        (report.get("added"), report.get("skipped"), report.get("invalid"))
        == (added, skipped, invalid),
        f"OPML 导入统计不符：{report}",
    )
    entries = report.get("entries")
    require(isinstance(entries, list) and len(entries) == len(statuses), f"OPML 导入逐项结果数量不符：{report}")
    expected_entries = [
        ("科技资讯示例", RSS_URL, "示例订阅 / 科技"),
        ("重复订阅示例", RSS_URL, "示例订阅 / 科技"),
        ("阅读动态示例", ATOM_URL, "示例订阅 / 阅读"),
        ("缺少地址的无效订阅", "", "示例订阅 / 阅读"),
    ][: len(statuses)]
    for entry, expected, status in zip(entries, expected_entries, statuses):
        title, url, category = expected
        require(
            (entry.get("title"), entry.get("url"), entry.get("category"), entry.get("status"))
            == (title, url, category, status),
            f"OPML 逐项导入结果不符：{entry}",
        )


def run_smoke(directory: Path, certificate: Path, proxy_url: str, feed_server: ThreadingHTTPServer) -> None:
    sample = SAMPLE.read_text(encoding="utf-8")
    require(PLACEHOLDER_ORIGIN in sample, "样例未包含脱敏订阅地址占位符")
    require(sample.count(RSS_URL) == 2 and sample.count(ATOM_URL) == 1, "样例 URL 或重复项不符")

    imported_opml = directory / "subscriptions.opml"
    exported_opml = directory / "exported.opml"
    first_database = directory / "first.json"
    second_database = directory / "second.json"
    imported_opml.write_text(sample, encoding="utf-8")

    preview = json.loads(run_cli(first_database, "opml", "preview", str(imported_opml), "--json"))
    check_preview(preview)
    require(not first_database.exists(), "只读 OPML 预览意外创建或修改了数据库")

    imported = json.loads(
        run_cli(first_database, "opml", "import", str(imported_opml), "--confirm", "--json")
    )
    check_import(imported, ["added", "duplicate", "added", "invalid"], 2, 1, 1)
    imported_data = read_database(first_database)
    imported_feeds = list(imported_data["feeds"].values())
    require(len(imported_feeds) == 2, f"导入后订阅数量不符：{imported_feeds}")
    require(
        feed_values(imported_feeds)
        == {
            RSS_URL: ("科技资讯示例", "示例订阅 / 科技", RSS_SITE_URL, "rss"),
            ATOM_URL: ("阅读动态示例", "示例订阅 / 阅读", ATOM_SITE_URL, "atom"),
        },
        f"导入后数据库中的订阅数据不符：{imported_feeds}",
    )
    require(imported_data["articles"] == {}, "订阅导入阶段意外写入文章")

    update_output = run_cli(
        first_database,
        "update",
        proxy_url=proxy_url,
        certificate=certificate,
    )
    require(
        "更新完成：处理 2 个订阅源，获取 2 篇文章。" in update_output,
        f"真实 RSS/Atom 抓取结果不符：{update_output}",
    )
    require(
        sorted(feed_server.requested_paths) == sorted([RSS_PATH, ATOM_PATH]),
        f"本地 RSS/Atom 服务收到的请求不符：{feed_server.requested_paths}",
    )

    first_data = read_database(first_database)
    expected_feeds = {
        RSS_URL: (RSS_TITLE, "示例订阅 / 科技", RSS_SITE_URL, "rss"),
        ATOM_URL: (ATOM_TITLE, "示例订阅 / 阅读", ATOM_SITE_URL, "atom"),
    }
    actual_feeds = list(first_data["feeds"].values())
    require(len(actual_feeds) == 2, f"抓取后订阅数量不符：{actual_feeds}")
    require(feed_values(actual_feeds) == expected_feeds, f"抓取后订阅元数据不符：{actual_feeds}")
    article_titles = {str(article.get("title", "")) for article in first_data["articles"].values()}
    require(article_titles == {"本地科技文章", "本地阅读文章"}, f"抓取后文章不符：{article_titles}")

    articles_output = run_cli(first_database, "articles")
    for title in ("本地科技文章", "本地阅读文章"):
        require(title in articles_output, f"articles CLI 缺少文章 {title}：{articles_output}")

    run_cli(first_database, "opml", "export", "--output", str(exported_opml))
    exported_records = parse_opml(exported_opml.read_text(encoding="utf-8"))
    require(len(exported_records) == 2, f"OPML 导出订阅数量不符：{exported_records}")
    require(
        feed_values(exported_records) == expected_feeds,
        f"OPML 导出未保留唯一订阅、分组、站点地址和类型：{exported_records}",
    )

    reimported = json.loads(
        run_cli(
            second_database,
            "opml",
            "import",
            str(exported_opml),
            "--confirm",
            "--json",
        )
    )
    expected_roundtrip = [
        ("本地科技订阅", RSS_URL, "示例订阅 / 科技"),
        ("本地阅读订阅", ATOM_URL, "示例订阅 / 阅读"),
    ]
    entries = reimported.get("entries")
    require(
        (reimported.get("added"), reimported.get("skipped"), reimported.get("invalid"))
        == (2, 0, 0),
        f"导出 OPML 的二次导入统计不符：{reimported}",
    )
    require(isinstance(entries, list) and len(entries) == 2, f"二次导入逐项结果数量不符：{entries}")
    for entry, expected in zip(entries, expected_roundtrip):
        require(
            (entry.get("title"), entry.get("url"), entry.get("category"), entry.get("status"))
            == (*expected, "added"),
            f"OPML 往返导入结果不符：{entry}",
        )
    second_data = read_database(second_database)
    second_feeds = list(second_data["feeds"].values())
    require(len(second_feeds) == 2, f"OPML 往返后订阅数量不符：{second_feeds}")
    require(feed_values(second_feeds) == expected_feeds, f"OPML 往返后订阅元数据不符：{second_feeds}")


def main() -> int:
    require(SAMPLE.is_file(), f"找不到 portability 样例：{SAMPLE}")
    with tempfile.TemporaryDirectory(
        prefix="feedloom-opml-portability-", dir=os.environ.get("TMPDIR")
    ) as directory:
        working = Path(directory)
        certificate, private_key = generate_certificate(working)
        feed_server, feed_thread = make_feed_server(certificate, private_key)
        proxy_server, proxy_thread = make_connect_proxy(feed_server)
        try:
            proxy_url = f"http://127.0.0.1:{proxy_server.server_port}"
            run_smoke(working, certificate, proxy_url, feed_server)
        finally:
            proxy_server.shutdown()
            proxy_server.server_close()
            proxy_thread.join(timeout=5)
            feed_server.shutdown()
            feed_server.server_close()
            feed_thread.join(timeout=5)

    print(
        "OPML portability smoke passed: previewed and imported sanitized RSS/Atom URLs, "
        "skipped duplicate/invalid entries, fetched both local feeds, and preserved grouped "
        "subscriptions through CLI export and re-import."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"OPML portability smoke failed: {error}", file=sys.stderr)
        raise
