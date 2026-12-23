"""Feedloom 的命令行入口。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from .briefing import generate_briefing
from .feeds import refresh
from .opml_portability import (
    export_opml,
    import_selected,
    parse_opml,
    preview_opml_report,
)
from .daily_digest import export_digest_markdown, generate_digest
from .newsletter_export import generate_newsletter
from .reading_summary import generate_reading_summary
from .store import Store
from .topic_digest import generate_topic_digest
from .unread_digest import export_unread_digest_markdown, generate_unread_digest


class _ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix=None):
        if prefix is None or prefix == "usage: ":
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)


class _ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs["formatter_class"] = _ChineseHelpFormatter
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = "位置参数"
        self._optionals.title = "选项"
        self.add_argument(
            "-h", "--help", action="help", help="显示此帮助信息并退出"
        )


def _positive_timeout(value: str) -> float:
    try:
        timeout = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("超时秒数必须是正数") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise argparse.ArgumentTypeError("超时秒数必须是正数")
    return timeout


def _parser() -> argparse.ArgumentParser:
    parser = _ChineseArgumentParser(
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

    health = commands.add_parser(
        "source-health", aliases=["health"], help="查看订阅源状态并重试抓取"
    )
    health_commands = health.add_subparsers(
        dest="health_command", required=True
    )
    health_list = health_commands.add_parser(
        "list", help="查看抓取状态、最近成功时间、失败次数和错误摘要"
    )
    health_list.add_argument(
        "--abnormal", action="store_true", help="只显示待抓取、长期未更新或抓取失败的订阅源"
    )
    health_retry = health_commands.add_parser("retry", help="立即重试单个订阅源")
    health_retry.add_argument("identifier", help="订阅源网址或 ID（可用 list 查看）")
    health_retry.add_argument(
        "--timeout",
        type=_positive_timeout,
        default=20.0,
        help="单源抓取超时秒数（默认 20）",
    )

    import_opml = commands.add_parser(
        "import-opml", help="预览并导入 OPML 订阅清单"
    )
    import_opml.add_argument("file", help="OPML 文件路径")
    import_opml.add_argument(
        "--yes", "--confirm", "-y", dest="yes", action="store_true",
        help="确认并导入预览中的新订阅",
    )
    import_opml.add_argument("--json", action="store_true", help="以 JSON 输出逐项导入结果")

    export_opml = commands.add_parser("export-opml", help="导出 OPML 订阅清单")
    export_opml.add_argument(
        "--output", "-o", help="输出文件路径；省略时输出到终端"
    )
    export_opml.add_argument(
        "--title", default="Feedloom 订阅清单", help="OPML 文档标题"
    )
    export_opml.add_argument(
        "--group", help="只导出指定分组及其下级分组（例如：科技 / 人工智能）"
    )

    opml = commands.add_parser("opml", help="管理 OPML 订阅清单")
    opml_commands = opml.add_subparsers(dest="opml_command", required=True)
    opml_preview = opml_commands.add_parser("preview", help="预览 OPML 订阅和分组映射")
    opml_preview.add_argument("file", help="OPML 文件路径")
    opml_preview.add_argument("--json", action="store_true", help="以 JSON 输出订阅预览")
    opml_import = opml_commands.add_parser("import", help="预览并导入 OPML 订阅")
    opml_import.add_argument("file", help="OPML 文件路径")
    opml_import.add_argument(
        "--confirm", "--yes", "-y", dest="yes", action="store_true",
        help="确认并导入预览中的新订阅",
    )
    opml_import.add_argument("--json", action="store_true", help="以 JSON 输出逐项导入结果")
    opml_export = opml_commands.add_parser("export", help="导出 OPML 订阅清单")
    opml_export.add_argument(
        "--output", "-o", help="输出文件路径；省略时输出到终端"
    )
    opml_export.add_argument(
        "--title", default="Feedloom 订阅清单", help="OPML 文档标题"
    )
    opml_export.add_argument(
        "--group", help="只导出指定分组及其下级分组（例如：科技 / 人工智能）"
    )

    articles = commands.add_parser("articles", help="列出文章，可按来源和关键词筛选")
    articles.add_argument("--feed", help="订阅源 ID")
    articles.add_argument("--search", help="搜索标题与正文")
    articles.add_argument(
        "--status", choices=["all", "unread", "read"], default="all",
        help="阅读状态：all 全部、unread 未读、read 已读（默认 all）",
    )
    articles.add_argument(
        "--favorite", action="store_true", help="只显示已收藏文章"
    )
    articles.add_argument("--limit", type=int, default=50, help="最多显示篇数（默认 50）")

    article = commands.add_parser("article", help="更新文章阅读状态")
    article_commands = article.add_subparsers(dest="article_command", required=True)
    article_read = article_commands.add_parser("read", help="将文章标记为已读")
    article_read.add_argument("article_id", help="文章 ID，可从 articles 命令查看")
    article_unread = article_commands.add_parser("unread", help="将文章标记为未读")
    article_unread.add_argument("article_id", help="文章 ID，可从 articles 命令查看")

    brief = commands.add_parser("brief", help="生成简报并可导出 Markdown 或本机音频")
    brief.add_argument("--output", "-o", help="Markdown 输出文件；省略时打印到终端")
    brief.add_argument("--audio", help="可选：将简报合成为本机音频文件")

    digest = commands.add_parser("digest", help="按日期生成阅读简报，可按主题、来源或标签分组")
    digest.add_argument("--date", help="按发布日期筛选（格式：YYYY-MM-DD）")
    digest.add_argument("--feed", help="按订阅源 ID 筛选")
    digest.add_argument("--tag", help="按文章标签筛选")
    digest_status = digest.add_mutually_exclusive_group()
    digest_status.add_argument(
        "--all", action="store_true", dest="include_read",
        help="兼容旧用法：包含指定日期的全部文章",
    )
    digest_status.add_argument(
        "--status", choices=["all", "unread", "read"],
        help="阅读状态：all 全部、unread 未读、read 已读（默认 unread）",
    )
    digest.add_argument(
        "--group-by", choices=["topic", "source", "tag"], default="topic",
        help="分组方式：topic（主题）、source（来源）、tag（标签），默认 topic",
    )
    digest.add_argument("--output", "-o", help="Markdown 输出文件；省略时打印到终端")

    topic_digest = commands.add_parser(
        "topic-digest", help="按关键词生成近期专题简报"
    )
    topic_digest.add_argument("keyword", help="专题关键词")
    topic_digest.add_argument(
        "--days", type=int, default=7, help="回看天数（默认 7）"
    )
    topic_digest.add_argument(
        "--output", "-o", help="Markdown 输出文件；省略时打印到终端"
    )

    unread = commands.add_parser(
        "unread", aliases=["unread-digest"], help="按来源查看未读文章并导出 Markdown"
    )
    unread.add_argument("--feed", help="只查看指定订阅源 ID")
    unread.add_argument("--output", "-o", help="Markdown 输出文件；省略时打印到终端")

    newsletter = commands.add_parser(
        "newsletter", aliases=["export-newsletter"],
        help="按筛选条件生成可发送的 HTML 和纯文本邮件简报",
    )
    newsletter.add_argument("--date", help="只包含指定日期的文章（格式：YYYY-MM-DD）")
    newsletter.add_argument("--from-date", help="起始日期（含当天，格式：YYYY-MM-DD）")
    newsletter.add_argument("--to-date", help="结束日期（含当天，格式：YYYY-MM-DD）")
    newsletter.add_argument("--feed", help="按订阅源 ID 筛选")
    newsletter.add_argument(
        "--status", choices=["all", "unread", "read"], default="all",
        help="阅读状态：all 全部、unread 未读、read 已读（默认 all）",
    )
    newsletter.add_argument(
        "--sort", choices=["newest", "oldest", "title"], default="newest",
        help="排序方式：newest 最新、oldest 最早、title 标题（默认 newest）",
    )
    newsletter.add_argument("--title", default="订阅简报", help="简报标题")
    newsletter.add_argument(
        "--format", choices=["html", "text", "both"], default="both",
        help="输出格式（默认同时生成 html 和 text）",
    )
    newsletter.add_argument(
        "--output", "-o", help="输出文件；both 格式会生成同名 .html 和 .txt 文件",
    )

    reading_summary = commands.add_parser(
        "reading-summary", aliases=["summary"], help="将选中的文章导出为 Markdown 阅读摘要"
    )
    reading_summary.add_argument(
        "article_ids", nargs="*", help="文章 ID，可从 articles 命令查看；按输入顺序导出"
    )
    reading_summary.add_argument(
        "--output", "-o", required=True, help="Markdown 输出文件路径"
    )

    epub = commands.add_parser("epub", help="将指定文章按给定顺序导出为离线 EPUB 阅读包")
    epub.add_argument(
        "article_ids", nargs="+", help="文章 ID，按输入顺序编排；可从 articles 命令查看"
    )
    epub.add_argument("--title", default="Feedloom 离线阅读包", help="阅读包书名")
    epub.add_argument("--output", "-o", required=True, help="EPUB 输出文件路径")
    epub.add_argument(
        "--summary-policy",
        choices=["keep", "skip"],
        default="keep",
        help="摘要处理方式：keep 保留并标注订阅摘要，skip 跳过只有摘要的文章（默认 keep）",
    )

    queue = commands.add_parser("queue", help="管理稍后阅读清单")
    queue_commands = queue.add_subparsers(dest="queue_command", required=True)

    queue_add = queue_commands.add_parser("add", help="将文章加入稍后阅读队列")
    queue_add.add_argument("article_id", help="文章 ID，可从 articles 命令查看")
    queue_add.add_argument(
        "--topic", help="主题名称；新文章默认归入“未分类”"
    )
    queue_add.add_argument("--note", help="为文章添加阅读笔记")

    queue_note = queue_commands.add_parser("note", help="更新队列文章的阅读笔记")
    queue_note.add_argument("article_id", help="文章 ID")
    queue_note.add_argument("text", help="笔记内容；传入空字符串可清除笔记")

    queue_list = queue_commands.add_parser("list", help="查看稍后阅读文章")
    queue_list.add_argument("--topic", help="只查看指定主题")
    queue_list.add_argument(
        "--unread-only", action="store_true", help="只显示未读文章"
    )

    queue_move = queue_commands.add_parser(
        "move", help="调整文章在稍后阅读清单中的顺序"
    )
    queue_move.add_argument("article_id", help="文章 ID")
    queue_move.add_argument("position", type=int, help="新的位置，从 1 开始计数")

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
        "--date-from", help="发布日期起始日期（含当天，格式：YYYY-MM-DD）"
    )
    queue_export.add_argument(
        "--date-to", help="发布日期结束日期（含当天，格式：YYYY-MM-DD）"
    )
    queue_export.add_argument(
        "--output", "-o", help="写入指定文件；省略时输出到终端"
    )

    calendar = commands.add_parser("calendar", help="管理按日期安排的阅读清单")
    calendar_commands = calendar.add_subparsers(
        dest="calendar_command", required=True
    )
    calendar_list = calendar_commands.add_parser(
        "list", help="查看指定日期的阅读计划（默认今天）"
    )
    calendar_list.add_argument(
        "--date", help="计划日期，格式 YYYY-MM-DD（默认今天）"
    )
    calendar_add = calendar_commands.add_parser(
        "add", help="将文章加入指定日期的阅读计划（默认今天）"
    )
    calendar_add.add_argument("article_id", help="文章 ID，可从 articles 命令查看")
    calendar_add.add_argument(
        "--date", help="计划日期，格式 YYYY-MM-DD（默认今天）"
    )
    calendar_remove = calendar_commands.add_parser(
        "remove", help="从阅读计划中移除文章"
    )
    calendar_remove.add_argument("article_id", help="文章 ID")

    favorite = commands.add_parser("favorite", help="管理收藏文章")
    favorite_commands = favorite.add_subparsers(
        dest="favorite_command", required=True
    )
    favorite_add = favorite_commands.add_parser(
        "add", help="收藏一篇文章", description="收藏一篇文章。"
    )
    favorite_add.add_argument("article_id", help="文章 ID，可从 articles 命令查看")
    favorite_remove = favorite_commands.add_parser(
        "remove", help="取消收藏一篇文章", description="取消收藏一篇文章。"
    )
    favorite_remove.add_argument("article_id", help="文章 ID，可从 favorite list 查看")
    favorite_commands.add_parser(
        "list", help="查看已收藏文章", description="查看已收藏文章。"
    )

    keyword = commands.add_parser("keyword", help="管理关键词关注规则")
    keyword_commands = keyword.add_subparsers(dest="keyword_command", required=True)
    keyword_add = keyword_commands.add_parser(
        "create", aliases=["add"], help="新增关键词关注规则"
    )
    keyword_add.add_argument("name", help="规则名称，例如：Python 发布")
    keyword_add.add_argument("keyword", help="匹配关键词，例如：Python")
    keyword_edit = keyword_commands.add_parser("edit", help="编辑关键词关注规则")
    keyword_edit.add_argument("rule_id", help="规则 ID，可用 keyword list 查看")
    keyword_edit.add_argument("--name", help="新的规则名称")
    keyword_edit.add_argument(
        "--keyword", "--match", dest="keyword", help="新的匹配关键词"
    )
    keyword_disable = keyword_commands.add_parser("disable", help="停用关键词关注规则")
    keyword_disable.add_argument("rule_id", help="规则 ID，可用 keyword list 查看")
    keyword_commands.add_parser("list", help="查看关键词关注规则")

    watch = commands.add_parser("watch", help="查看关键词命中的关注文章")
    watch.add_argument("--limit", type=int, default=50, help="最多显示篇数（默认 50）")

    mute = commands.add_parser(
        "mute", help="按标题、摘要或本地正文关键词屏蔽订阅文章"
    )
    mute_commands = mute.add_subparsers(dest="mute_command", required=True)
    mute_commands.add_parser("list", help="查看关键词屏蔽规则")
    mute_preview = mute_commands.add_parser("preview", help="预览关键词将命中的文章")
    mute_preview.add_argument("keyword", help="标题中需要屏蔽的关键词")
    mute_preview_scope = mute_preview.add_mutually_exclusive_group()
    mute_preview_scope.add_argument("--feed", help="只作用于指定订阅源 ID；省略时适用于全部来源")

    mute_create = mute_commands.add_parser("create", aliases=["add"], help="预览并新建关键词屏蔽规则")
    mute_create.add_argument("keyword", help="标题中需要屏蔽的关键词")
    mute_create_scope = mute_create.add_mutually_exclusive_group()
    mute_create_scope.add_argument("--feed", help="只作用于指定订阅源 ID；省略时适用于全部来源")
    mute_create.add_argument("--disabled", action="store_true", help="新规则先以停用状态保存")
    mute_create.add_argument("--yes", "-y", action="store_true", help="确认预览结果并保存规则")

    mute_edit = mute_commands.add_parser("edit", help="预览并编辑关键词屏蔽规则")
    mute_edit.add_argument("rule_id", help="规则 ID，可用 mute list 查看")
    mute_edit.add_argument("--keyword", help="新的屏蔽关键词")
    mute_edit_scope = mute_edit.add_mutually_exclusive_group()
    mute_edit_scope.add_argument("--feed", help="限定到指定订阅源 ID")
    mute_edit_scope.add_argument("--all-feeds", action="store_true", help="将范围改为全部订阅源")
    mute_edit.add_argument("--yes", "-y", action="store_true", help="确认预览结果并保存规则")

    mute_remove = mute_commands.add_parser(
        "remove",
        aliases=["delete"],
        help="永久删除关键词屏蔽规则",
        description="永久删除关键词屏蔽规则。",
    )
    mute_remove.add_argument("rule_id", help="规则 ID，可用 mute list 查看")

    for command, help_text in (("enable", "预览并启用屏蔽规则"), ("disable", "停用屏蔽规则")):
        mute_toggle = mute_commands.add_parser(command, help=help_text)
        mute_toggle.add_argument("rule_id", help="规则 ID，可用 mute list 查看")
        if command == "enable":
            mute_toggle.add_argument("--yes", "-y", action="store_true", help="确认预览结果并启用规则")

    mute_commands.add_parser("hidden", help="查看已隐藏文章及其命中规则")
    mute_restore = mute_commands.add_parser("restore", help="恢复单篇已隐藏文章的显示")
    mute_restore.add_argument("article_id", help="文章 ID，可从 mute hidden 查看")

    web = commands.add_parser(
        "web", help="启动网页阅读界面，可在文章详情获取公开网页全文"
    )
    web.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    web.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")

    commands.add_parser("smoke", help="用本地样例验证订阅刷新、文章阅读、OPML 和清单导出")
    return parser


def _article_day(article: dict) -> str:
    """返回文章的可筛选日期，优先使用发布时间。"""
    for value in (article.get("published"), article.get("fetched_at")):
        candidate = str(value or "")[:10]
        try:
            return date.fromisoformat(candidate).isoformat()
        except ValueError:
            continue
    return ""


def _print_mute_matches(articles: list[dict]) -> None:
    print(f"预览命中 {len(articles)} 篇文章：")
    for article in articles:
        title = article.get("title") or "（无标题）"
        source = article.get("feed_title") or article.get("feed_id") or "未知来源"
        rule_names = [
            str(rule.get("keyword") or rule.get("name") or "关键词规则")
            for rule in article.get("matched_rules", [])
            if isinstance(rule, dict)
        ]
        suffix = f"，命中规则：{', '.join(rule_names)}" if rule_names else ""
        print(f"  [{article.get('id', '')}] {title}（来源：{source}）{suffix}")


def _confirm_mute_save(confirmed: bool, count: int, action: str = "保存并隐藏") -> bool:
    if confirmed:
        return True
    try:
        answer = input(f"确认{action}（当前预览命中 {count} 篇）？[y/N] ").strip().casefold()
    except EOFError:
        answer = ""
    return answer in {"y", "yes", "是"}


def _newsletter_sort_datetime(value: object, fallback: object = "") -> datetime:
    for candidate in (value, fallback):
        try:
            parsed = datetime.fromisoformat(str(candidate or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _newsletter_export(store: Store, args: argparse.Namespace) -> int:
    """筛选文章并写出邮件简报文件。"""
    try:
        selected_date = date.fromisoformat(args.date).isoformat() if args.date else None
        from_date = date.fromisoformat(args.from_date).isoformat() if args.from_date else None
        to_date = date.fromisoformat(args.to_date).isoformat() if args.to_date else None
    except ValueError:
        print("日期必须使用 YYYY-MM-DD 格式。", file=sys.stderr)
        return 1
    if from_date and to_date and from_date > to_date:
        print("起始日期不能晚于结束日期。", file=sys.stderr)
        return 1

    articles = store.articles(feed_id=args.feed, limit=None)
    filtered = []
    for article in articles:
        article_day = _article_day(article)
        if selected_date and article_day != selected_date:
            continue
        if from_date and (not article_day or article_day < from_date):
            continue
        if to_date and (not article_day or article_day > to_date):
            continue
        is_read = bool(article.get("read_at"))
        if args.status == "read" and not is_read:
            continue
        if args.status == "unread" and is_read:
            continue
        filtered.append(article)

    if args.sort == "title":
        filtered.sort(key=lambda item: str(item.get("title") or "").casefold())
    else:
        filtered.sort(
            key=lambda item: (
                _newsletter_sort_datetime(item.get("published"), item.get("fetched_at")),
                _newsletter_sort_datetime(item.get("fetched_at")),
            ),
            reverse=args.sort == "newest",
        )

    result = generate_newsletter(filtered, title=args.title)
    formats = {args.format} if args.format != "both" else {"html", "text"}
    if args.output:
        target = Path(args.output).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        targets = {}
        if args.format == "both":
            stem = target.with_suffix("") if target.suffix else target
            targets = {"html": stem.with_suffix(".html"), "text": stem.with_suffix(".txt")}
        else:
            targets = {args.format: target}
        for output_format in ("html", "text"):
            if output_format not in formats:
                continue
            output_path = targets[output_format]
            output_path.write_text(result[output_format], encoding="utf-8")
            print(f"简报 {output_format.upper()} 已导出：{output_path}")
        return 0

    if args.format == "both":
        sys.stdout.write("===== HTML 简报 =====\n")
        sys.stdout.write(result["html"])
        sys.stdout.write("\n===== 纯文本简报 =====\n")
        sys.stdout.write(result["text"])
    else:
        sys.stdout.write(result[args.format])
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "smoke":
        from .smoke import run_smoke

        run_smoke()
        print(
            "冒烟验证通过：网页刷新 1 个订阅源并新增 2 篇文章，已打开样例文章并核对订阅内容。"
            "OPML 已往返核对，样例文章已入队、标记已读，并在网页应用重启后导出 Markdown。"
        )
        return 0

    store = Store(args.db)
    if args.command == "mute":
        if args.mute_command == "list":
            rules = store.mute_rules()
            if not rules:
                print("还没有关键词屏蔽规则。使用 `feedloom mute create <关键词>` 新建。")
                return 0
            feeds_by_id = {feed["id"]: feed for feed in store.feeds()}
            for rule in rules:
                status = "启用" if rule.get("enabled", True) else "已停用"
                feed_id = rule.get("feed_id")
                if feed_id:
                    feed = feeds_by_id.get(feed_id, {})
                    scope = f"仅 {feed.get('title') or feed_id}（{feed_id}）"
                else:
                    scope = "全部订阅源"
                print(
                    f"[{status}] [{rule.get('id', '')}] 标题含「{rule.get('keyword', '')}」"
                    f"（范围：{scope}）"
                )
            return 0

        if args.mute_command == "preview":
            try:
                matches = store.preview_mute_rule(
                    {"keyword": args.keyword, "feed_id": args.feed}
                )
            except ValueError as exc:
                print(f"无法预览关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            _print_mute_matches(matches)
            return 0

        if args.mute_command in {"create", "add"}:
            values = {
                "keyword": args.keyword,
                "feed_id": args.feed,
                "enabled": not args.disabled,
            }
            try:
                matches = store.preview_mute_rule(values)
            except ValueError as exc:
                print(f"无法预览关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            if args.disabled:
                print("新规则将保持停用，以下是启用时会命中的文章。")
            _print_mute_matches(matches)
            action = "保存为停用规则" if args.disabled else "保存并启用规则"
            if not _confirm_mute_save(args.yes, len(matches), action):
                print("已取消保存。")
                return 0
            try:
                rule = store.create_mute_rule(values)
            except ValueError as exc:
                print(f"无法保存关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            print(f"已保存关键词屏蔽规则：{rule.get('keyword', args.keyword)}（ID：{rule.get('id', '')}）。")
            return 0

        if args.mute_command == "edit":
            current = next(
                (rule for rule in store.mute_rules() if rule.get("id") == args.rule_id),
                None,
            )
            if current is None:
                print(f"没有找到关键词屏蔽规则：{args.rule_id}", file=sys.stderr)
                return 1
            values = {}
            if args.keyword is not None:
                values["keyword"] = args.keyword
            if args.feed is not None:
                values["feed_id"] = args.feed
            elif args.all_feeds:
                values["feed_id"] = None
            if not values:
                print("请至少提供 --keyword、--feed 或 --all-feeds。", file=sys.stderr)
                return 2
            preview_values = {**current, **values, "enabled": True}
            try:
                matches = store.preview_mute_rule(preview_values)
            except ValueError as exc:
                print(f"无法预览关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            if not current.get("enabled", True):
                print("该规则目前停用，以下是启用时会命中的文章。")
            _print_mute_matches(matches)
            action = "保存并启用规则" if current.get("enabled", True) else "保存停用规则"
            if not _confirm_mute_save(args.yes, len(matches), action):
                print("已取消保存。")
                return 0
            try:
                rule = store.update_mute_rule(args.rule_id, values)
            except ValueError as exc:
                print(f"无法编辑关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            print(f"已更新关键词屏蔽规则：{rule.get('keyword', '')}（ID：{args.rule_id}）。")
            return 0

        if args.mute_command in {"remove", "delete"}:
            current = next(
                (rule for rule in store.mute_rules() if rule.get("id") == args.rule_id),
                None,
            )
            if current is None:
                print(f"没有找到关键词屏蔽规则：{args.rule_id}", file=sys.stderr)
                return 1
            try:
                removed = store.delete_mute_rule(args.rule_id)
            except ValueError as exc:
                print(f"无法删除关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            if not removed:
                print(f"没有找到关键词屏蔽规则：{args.rule_id}", file=sys.stderr)
                return 1
            print(
                f"已删除关键词屏蔽规则：{current.get('keyword', '')}"
                f"（ID：{args.rule_id}）。"
            )
            return 0

        if args.mute_command in {"enable", "disable"}:
            current = next(
                (rule for rule in store.mute_rules() if rule.get("id") == args.rule_id),
                None,
            )
            if current is None:
                print(f"没有找到关键词屏蔽规则：{args.rule_id}", file=sys.stderr)
                return 1
            enabled = args.mute_command == "enable"
            if enabled:
                try:
                    matches = store.preview_mute_rule({**current, "enabled": True})
                except ValueError as exc:
                    print(f"无法预览关键词屏蔽规则：{exc}", file=sys.stderr)
                    return 1
                _print_mute_matches(matches)
                if not _confirm_mute_save(args.yes, len(matches), "启用规则并隐藏匹配文章"):
                    print("已取消启用。")
                    return 0
            try:
                rule = store.set_mute_rule_enabled(args.rule_id, enabled)
            except ValueError as exc:
                print(f"无法更新关键词屏蔽规则：{exc}", file=sys.stderr)
                return 1
            print(
                f"关键词屏蔽规则已{'启用' if enabled else '停用'}："
                f"{rule.get('keyword', current.get('keyword', ''))}。"
            )
            return 0

        if args.mute_command == "hidden":
            articles = store.muted_articles()
            if not articles:
                print("当前没有被屏蔽的文章。")
                return 0
            for article in articles:
                print(f"[{article.get('id', '')}] {article.get('title') or '（无标题）'}")
                print(f"  来源：{article.get('feed_title') or '未知来源'}")
                rules = article.get("muted_by", article.get("matched_rules", []))
                descriptions = []
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    identifier = rule.get("id") or "未知 ID"
                    keyword = rule.get("keyword") or rule.get("name") or "关键词规则"
                    scope = rule.get("feed_title") or rule.get("feed_id") or "全部订阅源"
                    descriptions.append(f"[{identifier}] 标题含「{keyword}」（范围：{scope}）")
                print(f"  隐藏规则：{', '.join(descriptions) if descriptions else '未知规则'}")
            return 0

        if args.mute_command == "restore":
            try:
                restored = store.restore_article(args.article_id)
            except ValueError as exc:
                print(f"无法恢复文章：{exc}", file=sys.stderr)
                return 1
            if not restored:
                print(f"文章不存在或当前未被屏蔽：{args.article_id}", file=sys.stderr)
                return 1
            print(f"文章已恢复显示：{args.article_id}。原文仍保存在本地。")
            return 0

    if args.command == "keyword":
        if args.keyword_command in {"create", "add"}:
            try:
                rule = store.create_keyword_rule({"name": args.name, "keyword": args.keyword})
            except ValueError as exc:
                print(f"无法新增关键词规则：{exc}", file=sys.stderr)
                return 1
            print(
                f"已新增关注规则：{rule.get('name', args.name)}（匹配："
                f"{rule.get('keyword', args.keyword)}；ID：{rule.get('id', '')}）"
            )
            return 0
        if args.keyword_command == "edit":
            values = {}
            if args.name is not None:
                values["name"] = args.name
            if args.keyword is not None:
                values["keyword"] = args.keyword
            if not values:
                print("请至少提供 --name 或 --keyword。", file=sys.stderr)
                return 2
            try:
                rule = store.update_keyword_rule(args.rule_id, values)
            except ValueError as exc:
                print(f"无法编辑关键词规则：{exc}", file=sys.stderr)
                return 1
            if rule is None:
                print(f"没有找到关键词规则：{args.rule_id}", file=sys.stderr)
                return 1
            print(f"已更新关注规则：{rule.get('name', args.rule_id)}（匹配：{rule.get('keyword', '')}）")
            return 0
        if args.keyword_command == "disable":
            try:
                store.set_keyword_rule_active(args.rule_id, False)
            except ValueError as exc:
                print(f"无法停用关键词规则：{exc}", file=sys.stderr)
                return 1
            print(f"已停用关键词规则：{args.rule_id}。此前命中的文章仍保留在关注列表。")
            return 0
        rules = store.keyword_rules()
        if not rules:
            print("还没有关键词规则。使用 `feedloom keyword create <名称> <关键词>` 新增。")
            return 0
        for rule in rules:
            status = "启用" if rule.get("active", True) else "已停用"
            print(
                f"[{status}] [{rule.get('id', '')}] {rule.get('name', '')}"
                f"（匹配：{rule.get('keyword', '')}）"
            )
        return 0
    if args.command == "watch":
        found = store.keyword_watch_articles(limit=args.limit)
        if not found:
            print("关注列表为空。新增关键词规则后，命中的新文章会自动出现在这里。")
            return 0
        for article in found:
            title = article.get("title", "（无标题）")
            link = article.get("link", "")
            rules = article.get("matched_rules", [])
            rule_names = ", ".join(
                str(rule.get("name") or rule.get("keyword") or "关键词规则")
                if isinstance(rule, dict)
                else str(rule)
                for rule in rules
            )
            print(f"[{article.get('id', '')}] {title}")
            if rule_names:
                print(f"  命中规则：{rule_names}")
            print(f"  {link}\n")
        return 0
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
        followed_count = result.get("new_keyword_watch_articles", 0)
        followed_summary = f"新加入关注 {followed_count} 篇。" if followed_count else ""
        print(
            f"更新完成：处理 {feeds_count} 个订阅源，获取 {articles_count} 篇文章。"
            f"{followed_summary}"
        )
        health_by_id = {
            str(feed.get("id", "")): feed for feed in store.feed_health()
        }
        for feed_result in result.get("feeds", []):
            feed_id = str(feed_result.get("id", ""))
            health_feed = health_by_id.get(feed_id, {})
            title = feed_result.get("title") or health_feed.get("title") or feed_id
            last_success_at = (
                health_feed.get("last_success_at")
                or feed_result.get("last_fetched_at")
                or "时间未知"
            )
            print(
                f"更新成功：{title} [{feed_id}]；最近成功：{last_success_at}；"
                f"本次文章：{feed_result.get('articles', 0)} 篇；累计文章："
                f"{health_feed.get('article_count', feed_result.get('articles', 0))} 篇"
            )
        for error in result.get("errors", []):
            feed_id = str(error.get("id", ""))
            health_feed = health_by_id.get(feed_id, {})
            title = health_feed.get("title") or error.get("url") or feed_id or "未知订阅源"
            last_success_at = health_feed.get("last_success_at") or "从未成功"
            article_count = health_feed.get("article_count", 0)
            print(
                f"更新失败：{title} [{feed_id}]；最近成功：{last_success_at}；"
                f"文章数：{article_count} 篇；错误：{error.get('error', error)}",
                file=sys.stderr,
            )
        return 1 if result.get("errors") else 0
    if args.command == "list":
        feeds = store.feeds()
        if not feeds:
            print("还没有订阅源。使用 `feedloom add <网址>` 添加一个。")
        health_by_id = {
            str(feed.get("id", "")): feed for feed in store.feed_health()
        }
        for feed in feeds:
            print(
                f"{feed.get('id', '')}\t{feed.get('category') or '未分类'}\t"
                f"{feed.get('title') or feed.get('url', '')}\t{feed.get('url', '')}"
            )
            health_feed = health_by_id.get(str(feed.get("id", "")), {})
            status_labels = {
                "success": "成功",
                "failure": "失败",
                "pending": "待抓取",
                "stale": "长期未更新",
            }
            status = status_labels.get(health_feed.get("status"), "待抓取")
            print(
                f"  状态：{status}；最近成功："
                f"{health_feed.get('last_success_at') or '从未成功'}；最近成功获取："
                f"{health_feed.get('last_success_article_count', 0)} 篇；累计文章："
                f"{health_feed.get('article_count', 0)} 篇"
            )
            if health_feed.get("error_summary"):
                print(f"  最近错误：{health_feed['error_summary']}")
        return 0
    if args.command in {"source-health", "health"}:
        if args.health_command == "list":
            status_labels = {
                "success": "成功",
                "failure": "失败",
                "pending": "待抓取",
                "stale": "长期未更新",
            }
            rows = store.feed_health()
            if args.abnormal:
                rows = [
                    feed
                    for feed in rows
                    if feed.get("status") != "success"
                    or feed.get("redirect_candidate_url")
                ]
            if not rows:
                if args.abnormal:
                    print("没有待处理的异常订阅源。")
                else:
                    print("还没有订阅源。使用 `feedloom add <网址>` 添加一个。")
                return 0
            for feed in rows:
                title = feed.get("title") or feed.get("url", "")
                status = status_labels.get(feed.get("status"), "待重试")
                if feed.get("status") == "failure":
                    details = []
                    if feed.get("retry_pending"):
                        details.append("待重试")
                    if feed.get("is_stale"):
                        details.append("长期未更新")
                    if details:
                        status = f"失败（{'、'.join(details)}）"
                last_success_at = feed.get("last_success_at") or "从未成功"
                last_fetched_at = feed.get("last_fetched_at") or "从未尝试"
                print(f"{title} [{feed.get('id', '')}]")
                print(
                    f"  状态：{status}；最近成功：{last_success_at}；"
                    f"最近尝试：{last_fetched_at}；连续失败："
                    f"{feed.get('consecutive_failures', 0)} 次；文章数："
                    f"{feed.get('article_count', 0)}"
                )
                if feed.get("error_summary"):
                    print(f"  最近错误：{feed['error_summary']}")
                if feed.get("redirect_candidate_url"):
                    print(f"  跳转候选地址：{feed['redirect_candidate_url']}")
            return 0

        current_feed = store.get_feed(args.identifier) or {}
        result = refresh(store, args.identifier, timeout=args.timeout)
        errors = result.get("errors", [])
        feed_result = next(iter(result.get("feeds", [])), {})
        redirect_error = next(
            (error for error in errors if error.get("redirect_url")), {}
        )
        redirect_url = (
            feed_result.get("redirect_url")
            or redirect_error.get("redirect_url")
            or current_feed.get("redirect_candidate_url")
        )
        redirect_feed_id = (
            feed_result.get("id")
            or redirect_error.get("id")
            or current_feed.get("id")
        )
        if errors:
            for error in errors:
                title = current_feed.get("title") or error.get("url") or args.identifier
                feed_id = current_feed.get("id")
                source_label = f"{title} [{feed_id}]" if feed_id else str(title)
                print(
                    f"抓取失败：{source_label}；错误："
                    f"{error.get('error', '未知错误')}"
                )
        if redirect_url:
            print(f"检测到订阅源跳转到新地址：{redirect_url}")
            try:
                answer = input("确认将订阅地址更新为新地址？[y/N] ").strip().casefold()
            except EOFError:
                answer = ""
            if answer in {"y", "yes", "是"}:
                try:
                    store.update_feed_url(redirect_feed_id, redirect_url)
                except ValueError as exc:
                    print(f"无法更新订阅地址：{exc}", file=sys.stderr)
                    return 1
                print(f"已将订阅地址更新为：{redirect_url}")
            else:
                print("已保留原订阅地址。")
        if errors:
            return 1
        title = feed_result.get("title") or args.identifier
        fetched_at = feed_result.get("last_fetched_at") or "时间未知"
        print(f"抓取成功：{title}")
        print(
            f"最近成功：{fetched_at}；本次文章：{feed_result.get('articles', 0)} 篇；"
            f"新增：{result.get('new_articles', 0)} 篇"
            + (
                f"；新加入关注：{result.get('new_keyword_watch_articles')} 篇"
                if result.get("new_keyword_watch_articles")
                else ""
            )
        )
        for article_id in result.get("new_article_ids", []):
            article = store.get_article(article_id)
            if article is None:
                continue
            title = article.get("title", "（无标题）")
            link = article.get("link", "")
            print(f"  [{article_id}] {title}\n  {link}")
        return 0
    if args.command == "import-opml" or (
        args.command == "opml" and args.opml_command in {"preview", "import"}
    ):
        source = Path(args.file).expanduser()
        try:
            preview = preview_opml_report(
                source.read_text(encoding="utf-8-sig"), store.feeds()
            )
        except (OSError, ValueError) as exc:
            if args.json:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            else:
                print(f"无法读取 OPML 文件：{exc}", file=sys.stderr)
            return 1

        parsed = preview["feeds"]
        entries = preview["entries"]
        new_feeds = [feed for feed in parsed if not feed["exists"]]
        existing_count = len(parsed) - len(new_feeds)
        file_duplicate_count = preview["duplicates"]
        duplicate_count = file_duplicate_count + existing_count
        invalid_count = preview["invalid"]
        preview_only = args.command == "opml" and args.opml_command == "preview"
        if not args.json:
            print(
                f"OPML 统计：{len(new_feeds)} 个可新增，{duplicate_count} 个重复"
                f"（文件内重复 {file_duplicate_count} 个，当前清单已有 {existing_count} 个），"
                f"{invalid_count} 个无效。"
            )
            if invalid_count and not preview_only:
                print(f"将忽略 {invalid_count} 个无效条目，继续导入其余有效的新订阅。")
            print("订阅预览：")
            for feed in entries:
                title = feed.get("title") or feed.get("url") or "（无标题）"
                category = feed.get("category") or "未分类"
                if not feed["valid"]:
                    status = f"无法导入：{feed.get('error') or '订阅地址无效'}"
                elif feed["duplicate"]:
                    status = "文件内重复，导入时跳过"
                elif feed["exists"]:
                    status = "已存在，导入时跳过"
                else:
                    status = "将新增"
                print(f"  - {title}（分组：{category}；{status}）\n    {feed.get('url', '')}")
            if file_duplicate_count:
                print(f"文件内有 {file_duplicate_count} 个重复地址，将只保留首次出现的项目。")
            if existing_count:
                print(f"当前清单中已有 {existing_count} 个订阅源，导入时将跳过。")
        if preview_only:
            if args.json:
                print(json.dumps(preview, ensure_ascii=False))
            return 0
        if not new_feeds and not args.json:
            print(
                f"没有需要导入的新订阅源（跳过重复 {duplicate_count} 个，"
                f"忽略无效 {invalid_count} 个）。"
            )

        confirmed = args.yes or not new_feeds
        if not confirmed:
            try:
                prompt = f"确认添加这 {len(new_feeds)} 个订阅源？[y/N] "
                if args.json:
                    print(prompt, end="", file=sys.stderr, flush=True)
                    answer = input().strip().casefold()
                else:
                    answer = input(prompt).strip().casefold()
            except EOFError:
                answer = ""
            confirmed = answer in {"y", "yes", "是"}
        if not confirmed:
            if args.json:
                print(json.dumps({"cancelled": True, "preview": preview}, ensure_ascii=False))
            else:
                print("已取消导入。")
            return 0

        try:
            result = import_selected(store, entries)
        except ValueError as exc:
            if args.json:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            else:
                print(f"无法导入 OPML 订阅：{exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
            return 0
        print(
            f"OPML 导入完成：已导入 {result['added']} 个订阅源，"
            f"成功新增 {result['added']} 个订阅源，"
            f"跳过重复 {result['skipped']} 个，忽略无效 {result['invalid']} 个。"
        )
        print("逐项导入结果：")
        statuses = {
            "added": "新增",
            "existing": "已存在，已跳过",
            "duplicate": "重复，已跳过",
            "invalid": "无法导入",
        }
        for entry in result["entries"]:
            title = entry.get("title") or entry.get("url") or "（无标题）"
            category = entry.get("category") or "未分类"
            status = statuses[entry["status"]]
            if entry["status"] == "invalid":
                status += f"：{entry['message']}"
            print(f"  - [{status}] {title}（分组：{category}）\n    {entry.get('url', '')}")
        return 0
    if args.command == "export-opml" or (
        args.command == "opml" and args.opml_command == "export"
    ):
        group = args.group
        opml = export_opml(store, title=args.title, group=group)
        if args.output:
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(opml, encoding="utf-8")
            exported_count = len(parse_opml(opml))
            print(
                f"订阅清单已导出：{target}（成功 {exported_count} 个，重复 0 个，无效 0 个）"
            )
        else:
            sys.stdout.write(opml)
        return 0
    if args.command == "articles":
        found = store.articles(
            feed_id=args.feed,
            query=args.search,
            limit=max(0, args.limit),
            favorites_only=args.favorite,
            read_status=args.status,
        )
        for article in found:
            title = article.get("title", "（无标题）")
            link = article.get("link", "")
            duplicate_count = int(article.get("duplicate_count", 0) or 0)
            marker = f"（重复，{duplicate_count} 个订阅来源）" if duplicate_count > 1 else ""
            status = "已读" if article.get("read_at") else "未读"
            source = article.get("feed_title") or article.get("feed_id") or "未知来源"
            print(f"[{article.get('id', '')}] {title}{marker}（{status}）")
            print(f"来源：{source}")
            print(f"原文链接：{link or '（无链接）'}")
            if duplicate_count > 1:
                for source in article.get("duplicate_sources", []):
                    source_title = source.get("feed_title") or source.get("feed_id") or "未知来源"
                    source_link = source.get("link", "")
                    print(f"  来源：{source_title} {source_link}".rstrip())
            print()
            summary = article.get("summary") or article.get("content", "")
            if summary:
                print(f"{summary[:400]}\n")
        if not found:
            print("没有找到文章。可先运行 `feedloom update` 抓取订阅源。")
        return 0
    if args.command == "article":
        is_read = args.article_command == "read"
        updated = (
            store.mark_article_read(args.article_id)
            if is_read
            else store.mark_article_unread(args.article_id)
        )
        if not updated:
            print(f"找不到文章：{args.article_id}", file=sys.stderr)
            return 1
        status = "已读" if is_read else "未读"
        print(f"已将文章 {args.article_id} 标记为{status}。")
        return 0
    if args.command in {"newsletter", "export-newsletter"}:
        return _newsletter_export(store, args)
    if args.command in {"reading-summary", "summary"}:
        if not args.article_ids:
            print("请先选择至少一篇文章，再导出阅读摘要。", file=sys.stderr)
            return 1
        selected = []
        for article_id in args.article_ids:
            article = store.get_article(article_id)
            if article is None:
                print(f"找不到文章：{article_id}", file=sys.stderr)
                return 1
            selected.append(article)
        try:
            markdown = generate_reading_summary(selected)
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding="utf-8")
        except (OSError, ValueError) as exc:
            print(
                f"无法写入阅读摘要，请检查目标路径和写入权限：{args.output}（{exc}）",
                file=sys.stderr,
            )
            return 1
        print(f"阅读摘要已导出：{target}（{len(selected)} 篇）")
        return 0
    if args.command == "queue":
        if args.queue_command == "add":
            try:
                if args.note is None:
                    entry = store.add_to_queue(args.article_id, topic=args.topic)
                else:
                    entry = store.add_to_queue(
                        args.article_id, topic=args.topic, note=args.note
                    )
            except ValueError as exc:
                print(f"无法加入稍后阅读：{exc}", file=sys.stderr)
                return 1
            print(
                f"已加入稍后阅读：文章 {args.article_id}"
                f"（主题：{entry.get('topic', '未分类')}）"
            )
            return 0
        if args.queue_command == "note":
            entry = store.update_queue_note(args.article_id, args.text)
            if entry is None:
                print(f"阅读清单中没有文章：{args.article_id}", file=sys.stderr)
                return 1
            if entry.get("note"):
                print(f"已更新文章 {args.article_id} 的阅读笔记。")
            else:
                print(f"已清除文章 {args.article_id} 的阅读笔记。")
            return 0
        if args.queue_command == "list":
            entries = store.list_queue(topic=args.topic, unread_only=args.unread_only)
            if not entries:
                print("阅读清单为空。")
                return 0
            for index, entry in enumerate(entries, start=1):
                status = "已读" if entry.get("read_at") else "未读"
                title = entry.get("title", "（无标题）")
                topic = entry.get("topic", "未分类")
                position = entry.get("position", index)
                print(
                    f"{position}. [{status}] [{entry.get('id', '')}] "
                    f"{title}（{topic}）"
                )
                print(f"  {entry.get('link', '')}")
                note = entry.get("note", "")
                if note:
                    print(f"  笔记：{note}")
            return 0
        if args.queue_command == "move":
            try:
                entries = store.reorder_queue(args.article_id, args.position)
            except ValueError as exc:
                print(f"无法调整阅读顺序：{exc}", file=sys.stderr)
                return 1
            moved = next(
                (entry for entry in entries if entry.get("id") == args.article_id),
                None,
            )
            if moved is None:
                print(f"阅读清单中没有文章：{args.article_id}", file=sys.stderr)
                return 1
            position = moved.get("position", args.position)
            print(f"已将文章 {args.article_id} 调整到第 {position} 位。")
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
            try:
                markdown = store.export_markdown(
                    topic=args.topic,
                    unread_only=args.unread_only,
                    date_from=args.date_from,
                    date_to=args.date_to,
                )
                if args.output:
                    target = Path(args.output).expanduser()
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(markdown, encoding="utf-8")
            except (OSError, ValueError) as exc:
                print(f"无法导出阅读清单：{exc}", file=sys.stderr)
                return 1
            if args.output:
                print(f"阅读清单已导出：{target}")
            else:
                sys.stdout.write(markdown)
            return 0
    if args.command == "calendar":
        if args.calendar_command == "list":
            selected_date = args.date or date.today().isoformat()
            try:
                entries = store.list_reading_calendar(selected_date)
            except ValueError as exc:
                print(f"无法查看阅读计划：{exc}", file=sys.stderr)
                return 1
            if not entries:
                print(f"{selected_date} 的阅读计划为空。")
                return 0
            print(f"{selected_date} 的阅读计划：")
            for index, entry in enumerate(entries, start=1):
                status = "已读" if entry.get("read_at") else "未读"
                title = entry.get("title") or "（无标题）"
                source = entry.get("feed_title") or "未知来源"
                published = entry.get("published") or "未知"
                print(
                    f"{index}. [{status}] [{entry.get('id', '')}] {title}"
                    f"（来源：{source}）"
                )
                print(f"  发布时间：{published}")
                print(f"  {entry.get('link', '')}")
            return 0
        if args.calendar_command == "add":
            selected_date = args.date or date.today().isoformat()
            try:
                entry = store.schedule_article(args.article_id, selected_date)
            except ValueError as exc:
                print(f"无法加入阅读计划：{exc}", file=sys.stderr)
                return 1
            print(
                f"已将文章加入 {entry.get('scheduled_date', selected_date)} 的阅读计划："
                f"{args.article_id}"
            )
            return 0
        if args.calendar_command == "remove":
            if store.remove_calendar_schedule(args.article_id):
                print(f"已从阅读计划移除文章 {args.article_id}。")
                return 0
            print(f"阅读计划中没有文章：{args.article_id}", file=sys.stderr)
            return 1
    if args.command == "favorite":
        if args.favorite_command in {"add", "remove"}:
            is_favorite = args.favorite_command == "add"
            try:
                store.set_article_favorite(args.article_id, is_favorite)
            except ValueError as exc:
                action = "收藏" if is_favorite else "取消收藏"
                print(f"无法{action}文章：{exc}", file=sys.stderr)
                return 1
            if is_favorite:
                print(f"已收藏文章：{args.article_id}。")
            else:
                print(f"已取消收藏文章：{args.article_id}。")
            return 0

        articles = store.articles(favorites_only=True, limit=None)
        if not articles:
            print("收藏列表为空。使用 `feedloom favorite add <文章 ID>` 收藏文章。")
            return 0
        for index, article in enumerate(articles, start=1):
            title = article.get("title") or "（无标题）"
            source = article.get("feed_title") or article.get("feed_id") or "未知来源"
            published = article.get("published")
            date_label = "发布时间" if published else "抓取时间"
            available_date = published or article.get("fetched_at")
            print(f"{index}. [{article.get('id', '')}] {title}")
            print(f"  来源：{source}")
            if available_date:
                print(f"  {date_label}：{available_date}")
            print(f"  原文链接：{article.get('link') or '（无链接）'}")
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
    if args.command == "digest":
        try:
            digest_data = generate_digest(
                store, target_date=args.date, feed_id=args.feed, tag=args.tag,
                include_read=args.include_read, read_status=args.status,
                group_by=args.group_by,
            )
        except ValueError as exc:
            print(f"无法生成摘要：{exc}", file=sys.stderr)
            return 1
        method = {
            "local": "本地提取",
            "model": "模型生成",
            "mixed": "模型生成与本地提取",
        }.get(digest_data.get("method"), "本地提取")
        print(f"摘要生成方式：{method}", file=sys.stderr)
        for warning in digest_data.get("warnings", []):
            print(str(warning), file=sys.stderr)
        markdown = export_digest_markdown(digest_data)
        if args.output:
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding="utf-8")
            print(f"阅读简报已导出：{target}")
        else:
            sys.stdout.write(markdown)
        return 0
    if args.command == "topic-digest":
        try:
            digest_data = generate_topic_digest(
                store, args.keyword, days=args.days
            )
        except ValueError as exc:
            print(f"无法生成专题简报：{exc}", file=sys.stderr)
            return 1
        articles = digest_data["articles"]
        markdown = digest_data["markdown"]
        if args.output:
            try:
                target = Path(args.output).expanduser()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(markdown, encoding="utf-8")
            except OSError as exc:
                print(
                    f"无法导出专题简报，请检查目标路径和写入权限：{args.output}（{exc}）",
                    file=sys.stderr,
                )
                return 1
            print(f"专题简报已导出：{target}（{len(articles)} 篇）")
        else:
            sys.stdout.write(markdown)
        return 0
    if args.command in {"unread", "unread-digest"}:
        unread_data = generate_unread_digest(store, feed_id=args.feed)
        markdown = export_unread_digest_markdown(unread_data)
        if args.output:
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding="utf-8")
            print(f"未读文章已导出：{target}")
        else:
            sys.stdout.write(markdown)
        return 0
    if args.command == "epub":
        from .epub_reading_pack import article_reading_status, generate_epub

        selected = []
        for article_id in args.article_ids:
            article = store.get_article(article_id)
            if article is None:
                print(f"找不到文章：{article_id}", file=sys.stderr)
                return 1
            selected.append(article)
        statuses = [article_reading_status(article) for article in selected]
        try:
            contents = generate_epub(
                selected,
                title=args.title,
                image_root=store.path.parent,
                summary_policy=args.summary_policy,
            )
            target = Path(args.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
        except (OSError, ValueError) as exc:
            print(f"无法导出 EPUB：{exc}", file=sys.stderr)
            return 1
        saved_content_count = sum(status["kind"] in ("全文", "订阅正文") for status in statuses)
        summary_count = sum(status["kind"] == "摘要" for status in statuses)
        included_summary_count = summary_count if args.summary_policy == "keep" else 0
        skipped_count = len(selected) - saved_content_count - included_summary_count
        print(
            f"EPUB 阅读包已导出：{target}（{saved_content_count + included_summary_count} 篇；"
            f"{saved_content_count} 篇使用已保存正文，{included_summary_count} 篇使用摘要，"
            f"{skipped_count} 篇已跳过）"
        )
        return 0
    if args.command == "web":
        from .web import serve

        serve(host=args.host, port=args.port, db_path=args.db)
        return 0
    return 2
