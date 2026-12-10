from __future__ import annotations

import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).parents[1]
SAMPLE_OPML = ROOT / "examples" / "sample-subscriptions.opml"


class SubscriptionOpmlTest(unittest.TestCase):
    def test_cli_preview_confirm_restart_and_export(self) -> None:
        with TemporaryDirectory(dir=ROOT) as directory:
            db_path = Path(directory) / "subscriptions.json"
            export_path = Path(directory) / "exported.opml"

            def run_cli(*args: str, input_text: str | None = None) -> str:
                result = subprocess.run(
                    [sys.executable, "-m", "feedloom", "--db", str(db_path), *args],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    input=input_text,
                )
                return result.stdout

            preview = run_cli("import-opml", str(SAMPLE_OPML), input_text="n\n")
            self.assertIn("机器学习周刊", preview)
            self.assertIn("本地阅读", preview)
            self.assertEqual(run_cli("list").count("https://"), 0)

            run_cli("import-opml", str(SAMPLE_OPML), "--yes")
            # A fresh CLI process reads persisted subscriptions and exports them.
            listing = run_cli("list")
            self.assertIn("https://example.com/machine-learning.xml", listing)
            self.assertIn("https://example.org/local-reading.xml", listing)
            run_cli("export-opml", "--output", str(export_path))
            preview = run_cli("opml", "preview", str(SAMPLE_OPML))
            self.assertIn("分组：科技 / 人工智能", preview)
            self.assertIn("已存在，导入时跳过", preview)

            grouped_path = Path(directory) / "grouped.opml"
            run_cli("opml", "export", "--group", "科技", "--output", str(grouped_path))
            grouped = ET.parse(grouped_path).getroot()
            group_urls = [node.attrib["xmlUrl"] for node in grouped.iter() if "xmlUrl" in node.attrib]
            self.assertEqual(group_urls, ["https://example.com/machine-learning.xml"])

            root = ET.parse(export_path).getroot()
            feeds: dict[str, str] = {}

            def visit(node: ET.Element, folders: tuple[str, ...] = ()) -> None:
                if node.get("xmlUrl"):
                    feeds[node.attrib["xmlUrl"]] = " / ".join(folders)
                    return
                label = node.get("title") or node.get("text")
                for child in node:
                    visit(child, folders + ((label,) if label else ()))

            body = root.find("body")
            self.assertIsNotNone(body)
            if body is not None:
                for outline in body:
                    visit(outline)

            self.assertEqual(
                feeds,
                {
                    "https://example.com/machine-learning.xml": "科技 / 人工智能",
                    "https://example.org/local-reading.xml": "",
                },
            )


if __name__ == "__main__":
    unittest.main()
