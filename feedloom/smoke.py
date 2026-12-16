"""使用仓库样例验证 OPML、订阅、网页阅读清单及导出。"""

from __future__ import annotations

from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from xml.etree import ElementTree
from urllib.error import URLError
from urllib.request import Request, urlopen

from .briefing import generate_briefing
from .store import Store
from .subscription_opml import parse_opml


ROOT = Path(__file__).resolve().parent.parent


def _request(url: str, method: str = "GET", payload: dict | None = None) -> bytes:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = Request(url, data=data, headers=headers, method=method)
    with urlopen(request, timeout=5) as response:
        return response.read()


def _free_port() -> int:
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def _start_web(db_path: Path, port: int) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "feedloom",
            "--db",
            str(db_path),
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


def _wait_for_web(process: subprocess.Popen, url: str) -> None:
    timeout = 15
    deadline = time.monotonic() + timeout
    last_error: OSError | URLError | None = None
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"网页应用提前退出，状态码：{process.returncode}")
        try:
            _request(url)
            return
        except (OSError, URLError) as exc:
            last_error = exc
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.1, remaining))
    raise RuntimeError(
        f"网页应用未能在 {timeout} 秒内启动；最后一次请求失败：{last_error}"
    )


def _stop_web(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _verify_opml_cli() -> None:
    """Exercise OPML preview, import, process restart, and export through the CLI."""
    source = """<?xml version="1.0" encoding="UTF-8"?>
    <opml version="2.0">
      <head><title>Feedloom OPML 样例</title></head>
      <body>
        <outline text="技术" title="技术">
          <outline type="rss" text="本地 RSS 示例" title="本地 RSS 示例"
                   xmlUrl="https://example.com/technology.xml"
                   htmlUrl="https://example.com/technology" />
        </outline>
        <outline text="研究" title="研究">
          <outline type="atom" text="本地 Atom 示例" title="本地 Atom 示例"
                   xmlUrl="https://example.org/research.atom"
                   htmlUrl="https://example.org/research" />
        </outline>
      </body>
    </opml>"""
    expected = {
        "https://example.com/technology.xml": ("本地 RSS 示例", "技术", "rss"),
        "https://example.org/research.atom": ("本地 Atom 示例", "研究", "atom"),
    }

    def run_cli(db_path: Path, *arguments: str, input_text: str | None = None) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "feedloom", "--db", str(db_path), *arguments],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            input=input_text,
        )
        return result.stdout

    with tempfile.TemporaryDirectory(prefix="feedloom-opml-smoke-") as directory:
        work = Path(directory)
        db_path = work / "feedloom.json"
        source_path = work / "subscriptions.opml"
        output_path = work / "exported.opml"
        source_path.write_text(source, encoding="utf-8")

        preview = run_cli(db_path, "import-opml", str(source_path), input_text="n\n")
        for value in (
            "OPML 统计：2 个可新增，0 个重复（文件内重复 0 个，当前清单已有 0 个），0 个无效。",
            "本地 RSS 示例（分组：技术；将新增）",
            "本地 Atom 示例（分组：研究；将新增）",
            "已取消导入",
        ):
            if value not in preview:
                raise RuntimeError(f"OPML 导入预览缺少内容：{value}")
        if "还没有订阅源" not in run_cli(db_path, "list"):
            raise RuntimeError("取消 OPML 预览后不应添加订阅源")

        imported = run_cli(db_path, "import-opml", str(source_path), "--yes")
        if "成功新增 2 个订阅源，跳过重复 0 个，忽略无效 0 个" not in imported:
            raise RuntimeError("CLI 未按确认导入两条 OPML 订阅")

        # Each invocation starts a new process and Store, proving persisted reads.
        listing = run_cli(db_path, "list")
        for url, (title, _category, _feed_type) in expected.items():
            if title not in listing or url not in listing:
                raise RuntimeError(f"重启后的 CLI 订阅列表缺少内容：{title} {url}")

        run_cli(db_path, "export-opml", "--output", str(output_path))
        try:
            root = ElementTree.parse(output_path).getroot()
        except (OSError, ElementTree.ParseError) as exc:
            raise RuntimeError(f"CLI 导出的 OPML 无法读取：{exc}") from exc
        if root.tag.casefold() != "opml" or root.get("version") != "2.0":
            raise RuntimeError("CLI 导出内容不是 OPML 2.0")

        exported: dict[str, tuple[str, str, str]] = {}

        def visit(parent: ElementTree.Element, categories: tuple[str, ...] = ()) -> None:
            for outline in parent:
                if outline.tag.casefold() != "outline":
                    continue
                url = outline.get("xmlUrl", "").strip()
                title = outline.get("text") or outline.get("title") or url
                category_path = categories
                if not url:
                    name = outline.get("text") or outline.get("title") or ""
                    if name:
                        category_path = (*categories, name)
                else:
                    exported[url] = (
                        title,
                        " / ".join(categories),
                        outline.get("type", "").casefold(),
                    )
                visit(outline, category_path)

        body = next((node for node in root if node.tag.casefold() == "body"), None)
        if body is None:
            raise RuntimeError("CLI 导出的 OPML 缺少订阅清单内容")
        visit(body)
        if exported != expected:
            raise RuntimeError(f"OPML 导出订阅或分类不一致：{exported!r}")


def run_smoke() -> None:
    _verify_opml_cli()
    sample = ROOT / "examples" / "sample-feed.xml"
    opml_sample = ROOT / "examples" / "sample-subscriptions.opml"
    if not sample.is_file():
        raise RuntimeError(f"找不到本地样例订阅：{sample}")
    if not opml_sample.is_file():
        raise RuntimeError(f"找不到本地样例 OPML：{opml_sample}")
    payload = sample.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    feed_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    feed_thread = threading.Thread(target=feed_server.serve_forever, daemon=True)
    feed_thread.start()
    web_process: subprocess.Popen | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="feedloom-smoke-") as directory:
            db_path = Path(directory) / "feedloom.json"
            cli_db_path = Path(directory) / "cli.json"
            opml_db_path = Path(directory) / "subscriptions.json"

            def run_cli(
                database: Path, *args: str, input_text: str | None = None
            ) -> str:
                result = subprocess.run(
                    [sys.executable, "-m", "feedloom", "--db", str(database), *args],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    input=input_text,
                )
                return result.stdout

            preview = run_cli(
                opml_db_path,
                "import-opml",
                str(opml_sample),
                input_text="n\n",
            )
            if "机器学习周刊" not in preview or "将新增" not in preview:
                raise RuntimeError("OPML 预览未显示示例订阅")
            if "https://example.com/machine-learning.xml" in run_cli(opml_db_path, "list"):
                raise RuntimeError("OPML 预览不应修改本地订阅")
            run_cli(opml_db_path, "import-opml", str(opml_sample), "--yes")

            # A fresh CLI process confirms persistence before exporting the list.
            listing = run_cli(opml_db_path, "list")
            expected_feeds = {
                "https://example.com/machine-learning.xml": "科技 / 人工智能",
                "https://example.org/local-reading.xml": "",
            }
            for url, category in expected_feeds.items():
                if url not in listing:
                    raise RuntimeError(f"重启后的订阅列表缺少地址：{url}")
                matching_line = next(line for line in listing.splitlines() if url in line)
                if category not in matching_line:
                    raise RuntimeError(f"重启后的订阅列表分类不一致：{url}")
            opml_export_path = Path(directory) / "subscriptions.opml"
            run_cli(opml_db_path, "export-opml", "--output", str(opml_export_path))
            exported_feeds = {
                entry["url"]: entry.get("category", "")
                for entry in parse_opml(opml_export_path.read_bytes())
            }
            if any(exported_feeds.get(url) != category for url, category in expected_feeds.items()):
                raise RuntimeError("OPML 导出后的订阅地址或分类与样例不一致")

            feed_url = f"http://127.0.0.1:{feed_server.server_port}/sample-feed.xml"
            for command in ("add", feed_url), ("update",):
                run_cli(cli_db_path, *command)

            store = Store(cli_db_path)
            articles = store.articles()
            if not articles:
                raise RuntimeError("本地订阅没有抓取到文章")
            briefing = generate_briefing(store)
            if not briefing.strip() or not any(
                article.get("title", "") in briefing for article in articles
            ):
                raise RuntimeError("生成的简报未包含抓取到的文章标题")
            briefing_path = Path(directory) / "briefing.md"
            briefing_path.write_text(briefing, encoding="utf-8")
            if briefing_path.read_text(encoding="utf-8") != briefing:
                raise RuntimeError("Markdown 简报导出内容不一致")

            selected_articles = articles[:2]
            reading_summary_path = Path(directory) / "reading-summary.md"
            run_cli(
                cli_db_path,
                "reading-summary",
                *(article["id"] for article in selected_articles),
                "--output",
                str(reading_summary_path),
            )
            reading_summary = reading_summary_path.read_text(encoding="utf-8")
            for selected_article in selected_articles:
                for value in (
                    selected_article.get("title", ""),
                    selected_article.get("feed_title", ""),
                    selected_article.get("published", ""),
                    selected_article.get("link", ""),
                ):
                    if value and value not in reading_summary:
                        raise RuntimeError(f"Markdown 阅读摘要缺少文章信息：{value}")

            article = articles[0]
            run_cli(db_path, "add", feed_url)
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            web_process = _start_web(db_path, port)
            _wait_for_web(web_process, base_url)
            page = _request(base_url + "/").decode("utf-8")
            if any(
                value not in page
                for value in ("稍后阅读", "文章详情", "导入 OPML", "导出 OPML", "阅读日历")
            ):
                raise RuntimeError("网页缺少阅读清单、日历或 OPML 操作入口")

            refreshed = json.loads(_request(base_url + "/api/refresh", "POST"))
            if (
                refreshed.get("updated") != 1
                or refreshed.get("new_articles") != 2
                or refreshed.get("errors") != []
            ):
                raise RuntimeError(f"网页刷新未成功抓取 1 个订阅源的 2 篇文章：{refreshed!r}")

            scheduled_date = date.today().isoformat()
            _request(
                base_url + "/api/reading-calendar",
                "POST",
                {"article_id": article["id"], "scheduled_date": scheduled_date},
            )
            calendar = json.loads(
                _request(base_url + f"/api/reading-calendar?date={scheduled_date}")
            )
            calendar_articles = calendar.get("articles", [])
            calendar_article = next(
                (item for item in calendar_articles if item.get("id") == article["id"]),
                None,
            )
            if (
                calendar.get("date") != scheduled_date
                or not calendar_article
                or calendar_article.get("title") != article.get("title")
                or calendar_article.get("scheduled_date") != scheduled_date
                or calendar_article.get("read_at")
            ):
                raise RuntimeError("阅读日历接口未返回已安排的样例文章")
            calendar_page = _request(
                base_url + f"/calendar?date={scheduled_date}"
            ).decode("utf-8")
            if "阅读日历" not in calendar_page:
                raise RuntimeError("阅读日历日期页面入口不可用")
            opened_articles = json.loads(
                _request(base_url + f"/api/articles?id={article['id']}")
            ).get("articles", [])
            opened_article = next(
                (item for item in opened_articles if item.get("id") == article["id"]),
                None,
            )
            if (
                not opened_article
                or opened_article.get("title") != article.get("title")
                or opened_article.get("link") != article.get("link")
                or (opened_article.get("content") or opened_article.get("summary"))
                != "本文介绍如何用本地优先的方式整理每日信息。"
            ):
                raise RuntimeError("无法通过网页文章接口打开日历中的样例文章并读取订阅内容")

            web_opml = """<opml version="2.0"><head><title>网页样例</title></head><body>
              <outline text="迁移"><outline text="网页"><outline type="atom" title="网页 OPML 示例"
                xmlUrl="https://example.net/web.atom" htmlUrl="https://example.net/" /></outline></outline>
            </body></opml>"""
            web_preview = json.loads(
                _request(base_url + "/api/opml/preview", "POST", {"xml": web_opml})
            ).get("feeds", [])
            if len(web_preview) != 1 or web_preview[0].get("category") != "迁移 / 网页" or web_preview[0].get("exists"):
                raise RuntimeError("网页 OPML 预览未显示待导入的分类订阅")
            web_import = json.loads(
                _request(base_url + "/api/opml/import", "POST", {"feeds": web_preview})
            )
            if web_import.get("added") != 1 or web_import.get("skipped") != 0:
                raise RuntimeError("网页 OPML 确认导入未添加预览中的订阅")

            api_articles = json.loads(_request(base_url + "/api/articles"))
            if not any(item.get("id") == article["id"] for item in api_articles["articles"]):
                raise RuntimeError("网页文章接口未返回样例订阅文章")
            brief_articles = json.loads(
                _request(base_url + "/api/brief", "POST")
            ).get("articles", [])
            brief_article = next(
                (item for item in brief_articles if item.get("id") == article["id"]),
                None,
            )
            if not brief_article or brief_article.get("title") != article.get("title"):
                raise RuntimeError("每日简报接口未返回可整理的样例文章")
            _request(
                base_url + "/api/queue",
                "POST",
                {"article_id": brief_article["id"], "topic": "本地阅读"},
            )
            queued = json.loads(
                _request(base_url + "/api/queue?topic=%E6%9C%AC%E5%9C%B0%E9%98%85%E8%AF%BB&unread=1")
            )["articles"]
            if len(queued) != 1 or queued[0].get("id") != article["id"]:
                raise RuntimeError("主题和未读筛选未返回已加入的文章")
            _request(
                base_url + "/api/queue/read",
                "POST",
                {"article_id": article["id"]},
            )
            unread = json.loads(
                _request(base_url + "/api/queue?unread=1")
            )["articles"]
            if unread:
                raise RuntimeError("文章标记已读后仍出现在未读筛选中")
            article_state = json.loads(
                _request(base_url + f"/api/articles?id={article['id']}")
            ).get("articles", [])
            article_state = next(
                (item for item in article_state if item.get("id") == article["id"]),
                None,
            )
            queue_state = json.loads(
                _request(base_url + "/api/queue?topic=%E6%9C%AC%E5%9C%B0%E9%98%85%E8%AF%BB")
            )["articles"]
            queue_state = next(
                (item for item in queue_state if item.get("id") == article["id"]),
                None,
            )
            calendar = json.loads(
                _request(base_url + f"/api/reading-calendar?date={scheduled_date}")
            )
            calendar_article = next(
                (
                    item
                    for item in calendar.get("articles", [])
                    if item.get("id") == article["id"]
                ),
                None,
            )
            read_timestamps = [
                item.get("read_at")
                for item in (article_state, queue_state, calendar_article)
                if item is not None
            ]
            if (
                article_state is None
                or queue_state is None
                or calendar_article is None
                or len(read_timestamps) != 3
                or not read_timestamps[0]
                or len(set(read_timestamps)) != 1
            ):
                raise RuntimeError("文章标记已读后，文章、清单和日历状态不一致")
            _stop_web(web_process)
            web_process = None

            web_process = _start_web(db_path, port)
            _wait_for_web(web_process, base_url)
            web_export = _request(base_url + "/subscriptions.opml").decode("utf-8")
            persisted = next(
                (feed for feed in parse_opml(web_export) if feed["url"] == "https://example.net/web.atom"),
                None,
            )
            if persisted is None or any(
                persisted.get(key) != value
                for key, value in {
                    "title": "网页 OPML 示例",
                    "category": "迁移 / 网页",
                    "site_url": "https://example.net/",
                    "type": "atom",
                }.items()
            ):
                raise RuntimeError("网页重启后的 OPML 导出未保留地址、分类或订阅信息")
            exported = _request(
                base_url + "/queue.md?topic=%E6%9C%AC%E5%9C%B0%E9%98%85%E8%AF%BB"
            ).decode("utf-8")
            for value in (
                "本地阅读",
                article.get("title", ""),
                article.get("summary") or article.get("content", ""),
                article.get("link", ""),
                "已读",
            ):
                if value and value not in exported:
                    raise RuntimeError(f"重启后的 Markdown 清单缺少内容：{value}")
    finally:
        if web_process is not None:
            _stop_web(web_process)
        feed_server.shutdown()
        feed_server.server_close()
        feed_thread.join(timeout=2)
