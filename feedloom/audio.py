"""Optional speech output using speech tools already installed on this machine."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def synthesize(text: str, destination: str | Path) -> Path:
    """Save speech locally as WAV (eSpeak) or WAV/AIFF (macOS ``say``).

    This function invokes only a local executable and never contacts a service.
    """
    if not text.strip():
        raise ValueError("待朗读文本不能为空")

    output = Path(destination).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    suffix = output.suffix.lower()

    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    say = shutil.which("say")
    if suffix == ".wav" and espeak:
        command = [espeak, "-v", "zh", "-w", str(output), text]
    elif suffix == ".wav" and say:
        command = [say, "-o", str(output), "--file-format=WAVE", text]
    elif suffix in {".aiff", ".aif"} and say:
        command = [say, "-o", str(output), "--file-format=AIFF", text]
    elif suffix in {".aiff", ".aif"} and espeak:
        raise ValueError("eSpeak 音频文件请使用 .wav 扩展名")
    elif suffix not in {".wav", ".aiff", ".aif"}:
        raise ValueError("音频文件请使用 .wav、.aiff 或 .aif 扩展名")
    else:
        raise RuntimeError(
            "未找到本机语音合成程序。Linux 请安装 espeak-ng；macOS 可直接使用 say。"
        )

    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"本机语音合成失败：{error}") from error
    return output
