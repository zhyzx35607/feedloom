#!/usr/bin/env python3
"""用本地 RSS 和真实 CLI 验证关键词屏蔽的完整生命周期。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from feedloom.store import Store


HIDDEN_TITLE = "端到端正文命中样例文章"
VISIBLE_TITLE = "端到端普通样例文章"
KEYWORD = "屏蔽标记"
RAW_FIELDS = ("title", "summary", "content", "link")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(database: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == 0,
        f"CLI {' '.join(arguments)} 应成功，实际退出码为 {result.returncode}\n"
        f"{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    return result


def main() -> None:
    tmp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="feedloom-keyword-filter-", dir=tmp_root
    ) as directory:
        workdir = Path(directory)
        fixture = workdir / "feed.xml"
        fixture.write_text(
            """<?xml version='1.0' encoding='UTF-8'?>
<rss version='2.0'><channel>
  <title>关键词屏蔽本地验证源</title>
  <link>https://example.test/</link>
  <item>
    <title>端到端正文命中样例文章</title>
    <link>https://example.test/articles/hidden</link>
    <description>隐藏文章正文包含屏蔽标记，原始摘要应始终保留。</description>
    <guid>https://example.test/articles/hidden</guid>
  </item>
  <item>
    <title>端到端普通样例文章</title>
    <link>https://example.test/articles/visible</link>
    <description>普通文章的原始摘要也应保留。</description>
    <guid>https://example.test/articles/visible</guid>
  </item>
</channel></rss>
""",
            encoding="utf-8",
        )
        database = workdir / "feedloom.json"

        class FeedHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
                if self.path != "/feed.xml":
                    self.send_error(404)
                    return
                body = fixture.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), FeedHandler)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            feed_url = f"http://127.0.0.1:{server.server_port}/feed.xml"
            added = run_cli(database, "add", feed_url)
            require("已添加：" in added.stdout, "CLI 未确认添加本地验证订阅源")
            listed_feeds = run_cli(database, "list").stdout
            require(feed_url in listed_feeds, "订阅源列表中找不到本地 RSS 源")

            updated = run_cli(database, "update")
            require("更新成功：" in updated.stdout, "CLI 未确认本地 RSS 更新成功")

            before = Store(database).articles(limit=None, include_muted=True)
            require(len(before) == 2, f"初次抓取应保存两篇文章，实际为 {len(before)} 篇")
            original_by_title = {article["title"]: article for article in before}
            require(set(original_by_title) == {HIDDEN_TITLE, VISIBLE_TITLE}, "RSS 文章标题不符")
            require(KEYWORD not in HIDDEN_TITLE, "隐藏样例标题不能包含屏蔽关键词")
            require(
                KEYWORD in original_by_title[HIDDEN_TITLE].get("summary", ""),
                "隐藏样例必须只在摘要中包含屏蔽关键词",
            )
            original_fields = {
                title: {field: article.get(field, "") for field in RAW_FIELDS}
                for title, article in original_by_title.items()
            }

            created = run_cli(database, "mute", "create", KEYWORD, "--yes")
            require(HIDDEN_TITLE in created.stdout, "规则新增预览未命中目标文章")
            rule_match = re.search(r"ID：([^）]+)", created.stdout)
            require(rule_match is not None, "规则新增结果中缺少规则 ID")
            rule_id = rule_match.group(1)

            listed_rules = run_cli(database, "mute", "list").stdout
            require(rule_id in listed_rules, "规则列表中找不到新建规则")
            require(KEYWORD in listed_rules, "规则列表未显示屏蔽关键词")

            listed_articles = run_cli(database, "articles").stdout
            require(VISIBLE_TITLE in listed_articles, "未屏蔽文章没有出现在文章列表")
            require(HIDDEN_TITLE not in listed_articles, "匹配文章未从文章列表中过滤")
            hidden_articles = run_cli(database, "mute", "hidden").stdout
            require(HIDDEN_TITLE in hidden_articles, "隐藏文章列表中找不到匹配文章")
            require(KEYWORD in hidden_articles, "隐藏文章列表未显示命中规则")
            require(VISIBLE_TITLE not in hidden_articles, "隐藏列表包含未匹配文章")

            while_muted = Store(database).articles(limit=None, include_muted=True)
            require(len(while_muted) == 2, "屏蔽规则不应删除文章原始记录")
            for article in while_muted:
                expected = original_fields[article["title"]]
                actual = {field: article.get(field, "") for field in RAW_FIELDS}
                require(actual == expected, f"屏蔽期间文章原始字段发生变化：{article['title']}")
                require(
                    article.get("muted") is (article["title"] == HIDDEN_TITLE),
                    f"文章屏蔽状态不正确：{article['title']}",
                )

            removed = run_cli(database, "mute", "remove", rule_id)
            require("已删除关键词屏蔽规则" in removed.stdout, "CLI 未确认删除屏蔽规则")
            require(rule_id in removed.stdout, "删除结果未显示已删除的规则 ID")
            remaining_rules = run_cli(database, "mute", "list").stdout
            require("还没有关键词屏蔽规则" in remaining_rules, "删除后规则仍出现在列表中")
            restored_articles = run_cli(database, "articles").stdout
            require(HIDDEN_TITLE in restored_articles, "删除规则后匹配文章未恢复显示")
            require(VISIBLE_TITLE in restored_articles, "删除规则后普通文章从列表消失")
            no_hidden_articles = run_cli(database, "mute", "hidden").stdout
            require("当前没有被屏蔽的文章" in no_hidden_articles, "删除规则后仍有隐藏文章")

            after = Store(database).articles(limit=None, include_muted=True)
            require(len(after) == 2, "删除规则后原始文章记录数量发生变化")
            for article in after:
                expected = original_fields[article["title"]]
                actual = {field: article.get(field, "") for field in RAW_FIELDS}
                require(actual == expected, f"删除规则后文章原始字段发生变化：{article['title']}")

            print(
                "关键词屏蔽冒烟验证通过：CLI 新增、查看、列表过滤、隐藏列表和删除均正常；"
                "屏蔽前后两篇文章的标题、摘要、内容和链接均保留。"
            )
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=2)


if __name__ == "__main__":
    main()
