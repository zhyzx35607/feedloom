#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
SMOKE_SCRIPT = ROOT / "scripts" / "smoke_offline_reading.sh"
DEFAULT_BROWSER_CACHE = Path.home() / ".cache" / "ms-playwright"
MAX_BROWSER_TMPDIR_BYTES = 48


def choose_tmp_root() -> Path:
    configured_tmpdir = os.environ.get("TMPDIR")
    if not configured_tmpdir:
        raise RuntimeError("请先设置 TMPDIR；所有临时文件必须位于指定目录中。")
    requested = Path(configured_tmpdir).expanduser()
    requested.mkdir(parents=True, exist_ok=True)
    return requested.resolve()


def open_chromium_tmp_alias(temporary_root: Path) -> tuple[int, str]:
    descriptor = os.open(temporary_root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    alias = f"/proc/{os.getpid()}/fd/{descriptor}"
    if not Path(alias).is_dir():
        os.close(descriptor)
        raise RuntimeError("无法通过 /proc 创建指向 TMPDIR 的 Chromium 短路径别名。")
    if len(os.fsencode(alias)) > MAX_BROWSER_TMPDIR_BYTES:
        os.close(descriptor)
        raise RuntimeError(
            f"Chromium 的 TMPDIR 短路径别名超过 {MAX_BROWSER_TMPDIR_BYTES} 字节：{alias}"
        )
    return descriptor, alias


def find_chromium(browser_cache: Path) -> Path:
    override = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if override:
        executable = Path(override).expanduser()
        if not executable.is_absolute():
            executable = (Path.cwd() / executable).resolve()
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise RuntimeError(f"PLAYWRIGHT_CHROMIUM_EXECUTABLE 不可执行：{executable}")
        return executable

    if not browser_cache.is_dir():
        raise RuntimeError(
            f"未找到 Playwright 浏览器缓存：{browser_cache}；请单独安装 Chromium，或设置 "
            "PLAYWRIGHT_CHROMIUM_EXECUTABLE。"
        )

    candidates: list[tuple[int, Path]] = []
    for pattern in ("chromium-*/chrome-linux64/chrome", "chromium-*/chrome-linux/chrome"):
        for executable in browser_cache.glob(pattern):
            match = re.fullmatch(r"chromium-(\d+)", executable.parents[1].name)
            if match and executable.is_file() and os.access(executable, os.X_OK):
                candidates.append((int(match.group(1)), executable.resolve()))

    if not candidates:
        raise RuntimeError(
            f"在 {browser_cache} 中未找到已安装的 Playwright Chromium；脚本不会下载浏览器。"
        )
    return max(candidates, key=lambda candidate: candidate[0])[1]


def run_logged(command: list[str], env: dict[str, str], log_path: Path) -> int:
    with log_path.open("w", encoding="utf-8") as log:
        log.write("$ " + " ".join(command) + "\n")
        log.flush()
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            log.write(line)
            log.flush()
        return process.wait()


def main() -> int:
    run_directory: Path | None = None
    temporary_root_descriptor: int | None = None
    try:
        temporary_root = choose_tmp_root()
        temporary_root_descriptor, chromium_tmpdir = open_chromium_tmp_alias(temporary_root)
        browser_cache = Path(
            os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or DEFAULT_BROWSER_CACHE
        ).expanduser().resolve()
        chromium = find_chromium(browser_cache)

        run_directory = Path(
            tempfile.mkdtemp(prefix="feedloom-offline-reading-run-", dir=temporary_root)
        )
        staged_source = run_directory / "source"
        staged_source.mkdir()
        shutil.copy2(ROOT / "pyproject.toml", staged_source / "pyproject.toml")
        shutil.copy2(ROOT / "README.md", staged_source / "README.md")
        shutil.copytree(ROOT / "feedloom", staged_source / "feedloom")
        venv_path = run_directory / "venv"
        venv.EnvBuilder(with_pip=True).create(venv_path)
        python = venv_path / "bin" / "python"

        environment = os.environ.copy()
        environment.update(
            {
                "PATH": str(venv_path / "bin") + os.pathsep + os.environ.get("PATH", ""),
                "VIRTUAL_ENV": str(venv_path),
                "TMPDIR": chromium_tmpdir,
                "FEEDLOOM_SMOKE_ARTIFACT_ROOT": str(temporary_root),
                "PLAYWRIGHT_BROWSERS_PATH": str(browser_cache),
                "PLAYWRIGHT_CHROMIUM_EXECUTABLE": str(chromium),
                "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
                "PIP_CACHE_DIR": str(run_directory / "pip-cache"),
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "PIP_PROGRESS_BAR": "off",
            }
        )

        print(f"隔离 Python 环境：{venv_path}", flush=True)
        print(f"使用现有 Chromium：{chromium}", flush=True)
        print("正在安装 Python 依赖；不会下载浏览器。", flush=True)
        install_status = run_logged(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-input",
                "playwright",
                str(staged_source),
            ],
            environment,
            run_directory / "install.log",
        )
        if install_status:
            print(
                f"Playwright 安装失败；详细记录保留在 {run_directory / 'install.log'}",
                file=sys.stderr,
            )
            return install_status

        print("正在运行真实浏览器离线阅读包烟测。", flush=True)
        smoke_status = run_logged(
            ["bash", str(SMOKE_SCRIPT)],
            environment,
            run_directory / "smoke.log",
        )
        print(f"运行日志保留在：{run_directory}", flush=True)
        print(f"烟测产物保留在：{temporary_root}", flush=True)
        if smoke_status:
            print(
                f"离线阅读包烟测失败；详细记录保留在 {run_directory / 'smoke.log'}",
                file=sys.stderr,
            )
        return smoke_status
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"无法运行离线阅读包烟测：{error}", file=sys.stderr)
        if run_directory is not None:
            print(f"部分运行文件保留在：{run_directory}", file=sys.stderr)
        return 1
    finally:
        if temporary_root_descriptor is not None:
            os.close(temporary_root_descriptor)


if __name__ == "__main__":
    sys.exit(main())
