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

    opml = commands.add_parser("opml", help="导入或导出 OPML 订阅清单")
    opml_commands = opml.add_subparsers(dest="opml_command", required=True)

    opml_import = opml_commands.add_parser("import", help="预览或导入 OPML 订阅清单")
    opml_import.add_argument("file", help="OPML 文件路径")
    opml_import.add_argument(
        "--confirm", action="store_true", help="确认并添加预览中的新订阅"
    )

    opml_export = opml_commands.add_parser("export", help="导出现有订阅为 OPML 文件")
    opml_export.add_argument(
        "--output", "-o", help="输出文件路径；省略时输出到终端"
    )

    articles = commands.add_parser("articles", help="列出文章，可按来源和关键词筛选")
    articles.add_argument("--feed", help="订阅源 ID")
    articles.add_argument("--search", help="搜索标题与正文")
    articles.add_argument("--limit", type=int, default=50, help="最多显示篇数（默认 50）")

    brief = commands.add_parser("brief", help="生成简报并可导出 Markdown 或本机音频")
    brief.add_argument("--output", "-o", help="Markdown 输出文件；省略时打印到终端")
    brief.add_argument("--audio", help="可选：将简报合成为本机音频文件")

    queue = commands.add_parser("queue", help="管理稍后阅读清单")
    queue_commands = queue.add_subparsers(dest="queue_command", required=True)

    queue_add = queue_commands.add_parser("add", help="将文章加入主题清单")
    queue_add.add_argument("article_id", help="文章 ID，可从 articles 命令查看")
    queue_add.add_argument(
        "--topic", default="未分类", help="主题名称（默认：未分类）"
    )

    queue_list = queue_commands.add_parser("list", help="查看稍后阅读文章")
    queue_list.add_argument("--topic", help="只查看指定主题")
    queue_list.add_argument(
        "--unread-only", action="store_true", help="只显示未读文章"
    )

    queue_read = queue_commands.add_parser("read", help="将文章标记为已读")
    queue_read.add_argument("article_id", help="文章 ID")

    queue_remove = queue_commands.add_parser("remove", help="从稍后阅读清单移除文章")
    queue_remove.add_argument("article_id", help="文章 ID")

    queue_export = queue_commands.add_parser("export", help="导出 Markdown 阅读清单")
    queue_export.add_argument("--topic", help="只导出指定主题")
    queue_export.add_argument(
        "--unread-only", action="store_true", help="只导出未读文章"
    )
    queue_export.add_argument(
        "--output", "-o", help="写入指定文件；省略时输出到终端"
    )

    web = commands.add_parser("web", help="启动网页阅读界面")
    web.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    web.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")

    commands.add_parser("smoke", help="用本地样例验证 OPML 导入导出和网页阅读清单")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "smoke":
        from .smoke import run_smoke

        run_smoke()
        print("冒烟验证通过：OPML 已导入、重启读取并导出；网页阅读清单也已完成验证。")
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
            print(
                f"{feed.get('id', '')}\t{feed.get('category') or '未分类'}\t"
                f"{feed.get('title') or feed.get('url', '')}\t{feed.get('url', '')}"
            )
        return 0
    if args.command == "opml":
        from .subscription_opml import export_opml, parse_opml

        if args.opml_command == "import":
            source = Path(args.file).expanduser()
            try:
                entries = parse_opml(source.read_bytes())
            except (OSError, UnicodeError, ValueError) as exc:
                print(f"无法读取 OPML 文件：{exc}", file=sys.stderr)
                return 1

            existing_urls = {feed.get("url", "") for feed in store.feeds()}
            seen_urls: set[str] = set()
            pending: list[dict[str, str]] = []
            print("状态\t分类\t标题\t订阅地址")
            for entry in entries:
                url = entry["url"]
                if url in existing_urls:
                    status = "已存在"
                elif url in seen_urls:
                    status = "文件内重复"
                else:
                    status = "待添加"
                    pending.append(entry)
                seen_urls.add(url)
                print(
                    f"{status}\t{entry.get('category') or '未分类'}\t"
                    f"{entry.get('title') or url}\t{url}"
                )

            if not pending:
                print("没有需要添加的新订阅。")
                return 0
            if not args.confirm:
                print(
                    f"预览完成：{len(pending)} 个新订阅待添加。"
                    f"确认后运行：feedloom --db {store.path} opml import {source} --confirm"
                )
                return 0

            try:
                for entry in pending:
                    store.add_feed(
                        entry["url"],
                        title=entry.get("title"),
                        category=entry.get("category"),
                    )
            except ValueError as exc:
                print(f"导入 OPML 失败：{exc}", file=sys.stderr)
                return 1
            print(f"已导入 {len(pending)} 个订阅源。")
            return 0

        if args.opml_command == "export":
            feeds = store.feeds()
            opml_text = export_opml(feeds)
            if args.output:
                target = Path(args.output).expanduser()
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(opml_text, encoding="utf-8")
                except OSError as exc:
                    print(f"无法写入 OPML 文件：{exc}", file=sys.stderr)
                    return 1
                print(f"已导出 {len(feeds)} 个订阅源：{target}")
            else:
                sys.stdout.write(opml_text)
            return 0
    if args.command == "articles":
        found = store.articles(feed_id=args.feed, query=args.search, limit=args.limit)
        for article in found:
            title = article.get("title", "（无标题）")
            link = article.get("link", "")
            print(f"[{article.get('id', '')}] {title}\n{link}\n")
            summary = article.get("summary") or article.get("content", "")
            if summary:
                print(f"{summary[:400]}\n")
        if not found:
            print("没有找到文章。可先运行 `feedloom update` 抓取订阅源。")
        return 0
    if args.command == "queue":
        if args.queue_command == "add":
            store.add_to_queue(args.article_id, topic=args.topic)
            print(f"已加入稍后阅读：文章 {args.article_id}（主题：{args.topic}）")
            return 0
        if args.queue_command == "list":
            entries = store.list_queue(topic=args.topic, unread_only=args.unread_only)
            if not entries:
                print("阅读清单为空。")
                return 0
            for entry in entries:
                status = "已读" if entry.get("read_at") else "未读"
                title = entry.get("title", "（无标题）")
                topic = entry.get("topic", "未分类")
                print(f"[{status}] [{entry.get('id', '')}] {title}（{topic}）")
                print(f"  {entry.get('link', '')}")
            return 0
        if args.queue_command == "read":
            if store.mark_read(args.article_id):
                print(f"已标记文章 {args.article_id} 为已读。")
                return 0
            print(f"阅读清单中没有文章：{args.article_id}", file=sys.stderr)
            return 1
        if args.queue_command == "remove":
            if store.remove_from_queue(args.article_id):
                print(f"已从阅读清单移除文章 {args.article_id}。")
                return 0
            print(f"阅读清单中没有文章：{args.article_id}", file=sys.stderr)
            return 1
        if args.queue_command == "export":
            markdown = store.export_markdown(topic=args.topic, unread_only=args.unread_only)
            if args.output:
                target = Path(args.output).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(markdown, encoding="utf-8")
                print(f"阅读清单已导出：{target}")
            else:
                sys.stdout.write(markdown)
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
