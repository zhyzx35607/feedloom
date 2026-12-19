#!/usr/bin/env python3
"""用本地 RSS 服务和真实 CLI 验证订阅源批量标记已读及撤销恢复。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(
    database: Path,
    *arguments: str,
    expected_returncode: int = 0,
    step_name: str,
    steps: list[dict[str, object]],
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    require(
        result.returncode == expected_returncode,
        f"CLI {' '.join(arguments)} 退出码应为 {expected_returncode}，"
        f"实际为 {result.returncode}\n{result.stdout.strip()}\n{result.stderr.strip()}",
    )
    steps.append(
        {
            "name": step_name,
            "arguments": list(arguments),
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    )
    return result


def rss_document(origin: str) -> bytes:
    articles = (
        ("订阅源撤销验证文章甲", "source-undo-one"),
        ("订阅源撤销验证文章乙", "source-undo-two"),
    )
    items = "".join(
        f"<item><title>{title}</title>"
        f"<link>{origin}/article/{slug}</link>"
        f"<guid>{origin}/article/{slug}</guid>"
        f"<description>{title}摘要。</description></item>"
        for title, slug in articles
    )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        f"<rss version='2.0'><channel><title>本地撤销验证源</title>"
        f"<link>{origin}/</link>{items}</channel></rss>"
    ).encode("utf-8")


def extract_feed_id(output: str) -> str:
    match = re.search(r"已添加：.*?（([^（）]+)）", output)
    require(match is not None, f"无法从添加订阅源结果中读取 ID：{output.strip()}")
    return match.group(1)


def article_ids(output: str, titles: tuple[str, ...]) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in output.splitlines():
        match = re.match(r"\[([^\]]+)\]\s+(.+?)(?:（(?:已读|未读)）)?$", line)
        if match and match.group(2) in titles:
            found[match.group(2)] = match.group(1)
    require(
        set(found) == set(titles),
        f"文章列表 ID 与预期标题不符，找到 {found!r}\n{output.strip()}",
    )
    require(len(set(found.values())) == len(titles), "RSS 文章 ID 不唯一")
    return found


def require_status(output: str, unread_count: int, undo_count: int) -> None:
    require("未读" in output, f"阅读状态未显示未读数量：{output.strip()}")
    require(
        re.search(rf"未读\s*[:：]\s*{unread_count}\s*篇", output) is not None,
        f"未读数量应为 {unread_count}：{output.strip()}",
    )
    require("可撤销" in output, f"阅读状态未显示可撤销数量：{output.strip()}")
    require(
        re.search(rf"可撤销\s*[:：]?\s*{undo_count}\s*篇", output) is not None,
        f"可撤销数量应为 {undo_count}：{output.strip()}",
    )


def public_trace(
    steps: list[dict[str, object]],
    database: Path,
    directory: Path,
    source_base: str,
    feed_id: str,
    article_ids_by_title: dict[str, str],
) -> list[dict[str, object]]:
    replacements = {
        str(database): "<临时数据库>",
        str(directory): "<临时目录>",
        source_base: "http://127.0.0.1:<端口>",
        feed_id: "<订阅源ID>",
        "missing-feed-for-source-undo-smoke": "<不存在订阅源ID>",
        **{
            article_id: f"<文章{index}ID>"
            for index, article_id in enumerate(
                article_ids_by_title.values(), start=1
            )
        },
    }

    def redact(value: str) -> str:
        sanitized = re.sub(
            r"http://127\.0\.0\.1:\d+", "http://127.0.0.1:<端口>", value
        )
        for original, replacement in sorted(
            replacements.items(), key=lambda pair: len(pair[0]), reverse=True
        ):
            sanitized = sanitized.replace(original, replacement)
        return sanitized

    trace = []
    for step in steps:
        arguments = step["arguments"]
        command = shlex.join(
            [
                "python3",
                "-m",
                "feedloom",
                "--db",
                "<临时数据库>",
                *arguments,
            ]
        )
        trace.append(
            {
                "name": step["name"],
                "command": redact(command),
                "exit_code": step["returncode"],
                "stdout": redact(str(step["stdout"])),
                "stderr": redact(str(step["stderr"])),
            }
        )
    return trace


def run() -> None:
    titles = ("订阅源撤销验证文章甲", "订阅源撤销验证文章乙")
    request_count = 0
    steps: list[dict[str, object]] = []
    server: ThreadingHTTPServer | None = None
    thread: threading.Thread | None = None

    class SourceHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            nonlocal request_count
            if self.path != "/feed.xml":
                self.send_error(404)
                return
            request_count += 1
            body = rss_document(source_base)
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    with tempfile.TemporaryDirectory(prefix="feedloom-source-undo-smoke-") as directory:
        database = Path(directory) / "feedloom.json"
        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
            server.daemon_threads = True
            source_base = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            added = run_cli(
                database,
                "add",
                f"{source_base}/feed.xml",
                step_name="添加本地订阅源",
                steps=steps,
            )
            feed_id = extract_feed_id(added.stdout)
            require(feed_id, "订阅源 ID 为空")

            fetched = run_cli(
                database, "update", step_name="首次读取 RSS", steps=steps
            )
            require("更新成功：" in fetched.stdout, f"RSS 抓取未成功：{fetched.stdout.strip()}")
            require(request_count == 1, f"首次抓取请求数应为 1，实际为 {request_count}")

            before = run_cli(
                database,
                "feed",
                "status",
                feed_id,
                step_name="读取前查看状态",
                steps=steps,
            )
            require_status(before.stdout, unread_count=2, undo_count=0)
            unread_before = run_cli(
                database,
                "articles",
                "--feed",
                feed_id,
                "--status",
                "unread",
                step_name="读取初始未读文章",
                steps=steps,
            )
            initial_ids = article_ids(unread_before.stdout, titles)
            require("已读" not in unread_before.stdout, "初始未读列表包含已读标记")

            marked = run_cli(
                database,
                "feed",
                "mark-read",
                feed_id,
                step_name="批量标记已读",
                steps=steps,
            )
            require(
                re.search(r"已将\s+2\s+篇文章标记为已读", marked.stdout) is not None,
                f"批量标记结果不符合预期：{marked.stdout.strip()}",
            )
            require(
                re.search(r"可撤销\s+2\s+篇", marked.stdout) is not None,
                f"批量标记结果未显示可撤销数量：{marked.stdout.strip()}",
            )

            status_after_mark = run_cli(
                database,
                "feed",
                "status",
                feed_id,
                step_name="标记后立即查看状态",
                steps=steps,
            )
            require_status(status_after_mark.stdout, unread_count=0, undo_count=2)
            read_after_mark = run_cli(
                database,
                "articles",
                "--feed",
                feed_id,
                "--status",
                "read",
                step_name="标记后读取已读文章",
                steps=steps,
            )
            marked_ids = article_ids(read_after_mark.stdout, titles)
            require(marked_ids == initial_ids, "批量标记前后文章 ID 发生变化")

            undone = run_cli(
                database,
                "feed",
                "undo-read",
                feed_id,
                step_name="撤销批量标记",
                steps=steps,
            )
            require(
                re.search(r"已撤销\s+2\s+篇文章的已读状态", undone.stdout) is not None,
                f"撤销结果未恢复两篇文章：{undone.stdout.strip()}",
            )
            require(
                re.search(r"当前未读\s+2\s+篇", undone.stdout) is not None,
                f"撤销结果未显示当前未读数量：{undone.stdout.strip()}",
            )

            status_after_undo = run_cli(
                database,
                "feed",
                "status",
                feed_id,
                step_name="撤销后立即确认状态已恢复",
                steps=steps,
            )
            require_status(status_after_undo.stdout, unread_count=2, undo_count=0)
            unread_after_undo = run_cli(
                database,
                "articles",
                "--feed",
                feed_id,
                "--status",
                "unread",
                step_name="撤销后立即重新读取未读文章",
                steps=steps,
            )
            restored_ids = article_ids(unread_after_undo.stdout, titles)
            require(restored_ids == initial_ids, "撤销后未恢复原 RSS 文章")

            refetched = run_cli(
                database,
                "update",
                f"{source_base}/feed.xml",
                step_name="撤销后再次读取 RSS",
                steps=steps,
            )
            require("更新成功：" in refetched.stdout, f"撤销后的 RSS 重抓取失败：{refetched.stdout.strip()}")
            require(request_count == 2, f"RSS 重抓取请求数应为 2，实际为 {request_count}")
            status_after_refetch = run_cli(
                database,
                "feed",
                "status",
                feed_id,
                step_name="再次读取后查看状态",
                steps=steps,
            )
            require_status(status_after_refetch.stdout, unread_count=2, undo_count=0)
            unread_after_refetch = run_cli(
                database,
                "articles",
                "--feed",
                feed_id,
                "--status",
                "unread",
                step_name="再次读取后核对未读文章",
                steps=steps,
            )
            require(
                article_ids(unread_after_refetch.stdout, titles) == initial_ids,
                "RSS 重抓取后文章阅读状态或 ID 未保持",
            )

            missing_feed = "missing-feed-for-source-undo-smoke"
            for command in ("status", "mark-read", "undo-read"):
                result = run_cli(
                    database,
                    "feed",
                    command,
                    missing_feed,
                    expected_returncode=2,
                    step_name=f"缺失订阅源错误提示：{command}",
                    steps=steps,
                )
                require(
                    "找不到该订阅源" in result.stderr,
                    f"{command} 对缺失订阅源的错误消息不符合预期：{result.stderr.strip()}",
                )
                require(not result.stdout.strip(), f"{command} 错误输出写入了 stdout：{result.stdout.strip()}")
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            if thread is not None:
                thread.join(timeout=5)

    print(
        json.dumps(
            {
                "result": "passed",
                "isolated_temporary_database": True,
                "feed_fixture": "loopback_http_rss",
                "batch_mark_read": 2,
                "undo_restored_unread": 2,
                "refetch_requests": request_count,
                "cli_trace": public_trace(
                    steps,
                    database,
                    Path(directory),
                    source_base,
                    feed_id,
                    initial_ids,
                ),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        flush=True,
    )


if __name__ == "__main__":
    run()
