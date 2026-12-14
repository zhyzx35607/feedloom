#!/usr/bin/env python3
"""Run the web/CLI OPML transfer smoke test."""

from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).with_name("smoke_opml_roundtrip.py")),
        run_name="__main__",
    )
