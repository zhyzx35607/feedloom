"""Feedloom 的命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .briefing import generate_briefing
from .feeds import refresh
from .store import Store


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="feedloom",
        description="在本机管理订阅源、阅读文章并生成每日简报。",
    )
    parser.add_argument("--db", help="本地数据文件路径（默认使用用户数据目录）")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="添加 RSS/Atom 订阅源")
    add.add_argument("url", help="订阅源网址")
    add.add_argument("--title", help="自定义显示名称")

    remove = commands.add_parser("remove", help="移除订阅源")
    remove.add_argument("identifier", help="订阅源网址或 ID（可用 list 查看）")

    update = commands.add_parser("update", help="抓取全部订阅源或指定订阅源")
    update.add_argument("url", nargs="?", help="订阅源网址；省略时更新全部")

    commands.add_parser("list", help="列出订阅源")

    articles = commands.add_parser("articles", help="列出文章，可按来源和关键词筛选")
    articles.add_argument("--feed", help="订阅源 ID")
    articles.add_argument("--search", help="搜索标题与正文")
    articles.add_argument("--limit", type=int, default=50, help="最多显示篇数（默认 50）")

    brief = commands.add_parser("brief", help="生成简报并可导出 Markdown 或本机音频")
    brief.add_argument("--output", "-o", help="Markdown 输出文件；省略时打印到终端")
    brief.add_argument("--audio", help="可选：将简报合成为本机音频文件")

    web = commands.add_parser("web", help="启动网页阅读界面")
    web.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    web.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")

    commands.add_parser("smoke", help="用本地样例执行抓取、简报和 Markdown 导出冒烟验证")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "smoke":
        from .smoke import run_smoke

        run_smoke()
        print("冒烟验证通过：本地样例已抓取，简报已生成并导出为 Markdown。")
        return 0

    store = Store(args.db)
    if args.command == "add":
        feed = store.add_feed(args.url, title=args.title)
        print(f"已添加：{feed.get('title') or args.title or args.url}（{feed.get('id')}）")
        return 0
    if args.command == "remove":
        if store.remove_feed(args.identifier):
            print(f"已移除订阅源：{args.identifier}")
        else:
            print(f"未找到订阅源：{args.identifier}", file=sys.stderr)
            return 1
        return 0
    if args.command == "update":
        result = refresh(store, args.url)
        feeds_count = result.get("updated", 0)
        articles_count = result.get("articles", 0)
        print(f"更新完成：处理 {feeds_count} 个订阅源，获取 {articles_count} 篇文章。")
        for error in result.get("errors", []):
            print(f"更新失败：{error.get('url', '')} {error.get('error', error)}", file=sys.stderr)
        return 1 if result.get("errors") else 0
    if args.command == "list":
        feeds = store.feeds()
        if not feeds:
            print("还没有订阅源。使用 `feedloom add <网址>` 添加一个。")
        for feed in feeds:
            print(f"{feed.get('id', '')}\t{feed.get('title') or feed.get('url', '')}\t{feed.get('url', '')}")
        return 0
    if args.command == "articles":
        found = store.articles(feed_id=args.feed, query=args.search, limit=args.limit)
        for article in found:
            print(f"{article.get('title', '（无标题）')}\n{article.get('link', '')}\n")
            summary = article.get("summary") or article.get("content", "")
            if summary:
                print(f"{summary[:400]}\n")
        if not found:
            print("没有找到文章。可先运行 `feedloom update` 抓取订阅源。")
        return 0
    if args.command == "brief":
        markdown = generate_briefing(store)
        if args.output:
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding="utf-8")
            print(f"简报已导出：{target}")
        else:
            print(markdown)
        if args.audio:
            from .audio import synthesize

            synthesize(markdown, args.audio)
            print(f"音频已生成：{args.audio}")
        return 0
    if args.command == "web":
        from .web import serve

        serve(host=args.host, port=args.port, db_path=args.db)
        return 0
    return 2
