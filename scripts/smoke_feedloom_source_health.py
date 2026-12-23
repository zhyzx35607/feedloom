#!/usr/bin/env python3
"""通过本地确定性源冒烟验证订阅源健康状态和重试。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from examples.source_health.fixture_server import running_server  # noqa: E402
from feedloom.store import Store  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(
    database: Path,
    *arguments: str,
    expected_returncode: int = 0,
    process_timeout: float = 30,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "feedloom", "--db", str(database), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=process_timeout,
    )
    if result.returncode != expected_returncode:
        output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
        raise RuntimeError(
            f"CLI {' '.join(arguments)} 退出码应为 {expected_returncode}，"
            f"实际为 {result.returncode}\n{output}"
        )
    return result


def run() -> None:
    # Keep the database outside the repository so this check leaves no state behind.
    temporary_root = os.environ.get("TMPDIR") or None
    with running_server(timeout_delay=1.0) as fixture:
        with tempfile.TemporaryDirectory(
            prefix="feedloom-source-health-", dir=temporary_root
        ) as directory:
            database = Path(directory) / "feedloom.json"
            healthy_url = fixture.urls["healthy"]
            unavailable_url = fixture.urls["http_503"]
            timeout_url = fixture.urls["timeout"]
            invalid_url = fixture.urls["invalid"]
            recovering_url = fixture.urls["recovering"]

            named_sources = (
                (healthy_url, "Feedloom 脱敏健康源"),
                (unavailable_url, "本地不可用源"),
                (timeout_url, "本地超时源"),
                (invalid_url, "本地无效订阅"),
                (recovering_url, "本地恢复源"),
            )
            for url, title in named_sources:
                run_cli(database, "add", url, "--title", title)

            for url, title in named_sources:
                timeout_options = ("--timeout", "0.1") if url == timeout_url else ()
                result = run_cli(
                    database,
                    "source-health",
                    "retry",
                    url,
                    *timeout_options,
                    expected_returncode=0 if url == healthy_url else 1,
                    process_timeout=10,
                )
                combined = "\n".join((result.stdout, result.stderr))
                require(title in combined, f"正式重试结果未展示源名称：{title}")
                require(
                    ("抓取成功：" in combined) == (url == healthy_url),
                    f"正式重试结果未正确报告成功或失败：{title}",
                )
                if url == timeout_url:
                    require("请求超时" in combined, "正式重试未说明请求超时")
                elif url == invalid_url:
                    require("不是有效的 RSS/Atom XML" in combined, "正式重试未说明订阅内容无效")
                elif url == unavailable_url or url == recovering_url:
                    require("503" in combined, f"正式重试未报告 HTTP 503：{title}")
            health_by_url = {
                row["url"]: row for row in Store(database).feed_health()
            }
            require(
                health_by_url[healthy_url]["status"] == "success",
                "健康源状态未记录为成功",
            )
            for url in (unavailable_url, timeout_url, invalid_url, recovering_url):
                row = health_by_url[url]
                require(row["status"] == "failure", f"{url} 未记录为失败")
                require(row["retry_pending"] is True, f"{url} 未标记为待重试")

            listed = run_cli(database, "source-health", "list")
            require(health_by_url[healthy_url]["title"] in listed.stdout, "健康源未出现在状态列表")
            require(listed.stdout.count("失败（待重试）") == 4, "状态列表未展示四个待重试源")
            require("最近错误：" in listed.stdout, "状态列表未展示最近错误")
            require("503" in listed.stdout, "状态列表未展示 HTTP 503")
            require("请求超时" in listed.stdout, "状态列表未展示请求超时原因")
            require("不是有效的 RSS/Atom XML" in listed.stdout, "状态列表未展示无效 XML")

            abnormal = run_cli(database, "source-health", "list", "--abnormal")
            health_id = health_by_url[healthy_url]["id"]
            require(health_id not in abnormal.stdout, "健康源错误地出现在异常列表")
            for url in (unavailable_url, timeout_url, invalid_url, recovering_url):
                require(
                    health_by_url[url]["id"] in abnormal.stdout,
                    f"{url} 未出现在异常列表",
                )

            duplicate_refresh = run_cli(database, "source-health", "retry", healthy_url)
            require("Feedloom 脱敏健康源" in duplicate_refresh.stdout, "再次检查未展示健康源名称")
            require("抓取成功：" in duplicate_refresh.stdout, "健康源再次检查未成功")
            require("新增：0 篇" in duplicate_refresh.stdout, "健康源再次检查产生重复文章")
            healthy_after_retry = {
                row["url"]: row for row in Store(database).feed_health()
            }[healthy_url]
            require(healthy_after_retry["article_count"] == 2, "健康源重复刷新后文章数量不正确")

            for url, title in ((timeout_url, "本地超时源"), (invalid_url, "本地无效订阅")):
                timeout_options = ("--timeout", "0.1") if url == timeout_url else ()
                retried_failure = run_cli(
                    database,
                    "source-health",
                    "retry",
                    url,
                    *timeout_options,
                    expected_returncode=1,
                    process_timeout=10,
                )
                combined = "\n".join((retried_failure.stdout, retried_failure.stderr))
                require(title in combined, f"失败源再次检查未展示名称：{title}")
                require("抓取失败：" in combined, f"失败源再次检查未报告失败：{title}")
                require(
                    ("请求超时" in combined) if url == timeout_url else
                    ("不是有效的 RSS/Atom XML" in combined),
                    f"失败源再次检查未保留可理解的原因：{title}",
                )

            fixture.set_recovery_available(True)
            retried = run_cli(database, "source-health", "retry", recovering_url)
            require("抓取成功：" in retried.stdout, "恢复源重试未报告成功")
            require("新增：2 篇" in retried.stdout, "恢复源首次重试未保存两篇文章")

            recovered = {
                row["url"]: row for row in Store(database).feed_health()
            }[recovering_url]
            require(recovered["status"] == "success", "恢复源重试后状态仍为失败")
            require(recovered["consecutive_failures"] == 0, "恢复源失败次数未清零")
            require(recovered["retry_pending"] is False, "恢复源仍标记为待重试")

            recovered_again = run_cli(database, "source-health", "retry", recovering_url)
            require("抓取成功：" in recovered_again.stdout, "恢复源重复刷新未成功")
            require("新增：0 篇" in recovered_again.stdout, "恢复源重复刷新产生重复文章")
            recovered_after_retry = {
                row["url"]: row for row in Store(database).feed_health()
            }[recovering_url]
            require(
                recovered_after_retry["article_count"] == 2,
                "恢复源重复刷新后文章数量不正确",
            )

            abnormal_after_retry = run_cli(
                database, "source-health", "list", "--abnormal"
            )
            require(
                recovered["id"] not in abnormal_after_retry.stdout,
                "恢复源重试后仍出现在异常列表",
            )
            require(
                health_id not in abnormal_after_retry.stdout,
                "健康源出现在恢复后的异常列表",
            )
            after_retry_by_url = {
                row["url"]: row for row in Store(database).feed_health()
            }
            for url in (unavailable_url, timeout_url, invalid_url):
                require(
                    after_retry_by_url[url]["id"] in abnormal_after_retry.stdout,
                    f"持续失败源 {url} 从异常列表消失",
                )

            rechecked = {row["url"]: row for row in Store(database).feed_health()}
            require(rechecked[timeout_url]["consecutive_failures"] == 2, "超时源再次检查未累计失败次数")
            require(rechecked[invalid_url]["consecutive_failures"] == 2, "无效源再次检查未累计失败次数")

    print("Feedloom source-health smoke test passed.")


if __name__ == "__main__":
    try:
        run()
    except (OSError, RuntimeError, ValueError) as error:
        print(f"source-health smoke test failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
