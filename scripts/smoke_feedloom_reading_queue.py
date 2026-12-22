#!/usr/bin/env python3
"""Run the real Feedloom reading-queue end-to-end smoke test."""

from __future__ import annotations

from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).resolve().with_name("smoke_reading_queue.py")),
        run_name="__main__",
    )
