from __future__ import annotations

import json
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from feedloom.store import Store


ROOT = Path(__file__).parents[1]
SAMPLE_OPML = ROOT / "examples" / "sample-subscriptions.opml"


class SubscriptionOpmlTest(unittest.TestCase):
    def test_cli_json_preview_and_both_import_entry_points(self) -> None:
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "subscriptions.json"
            opml_path = Path(directory) / "subscriptions.opml"
            existing_url = "https://example.com/existing.xml"
            new_url = "HTTPS://Example.org/feed.xml?edition=weekly&lang=zh#最新"
            Store(db_path).add_feed(existing_url, title="Original", category="Saved")
            opml_path.write_text(
                f'''<opml version="2.0"><body><outline text="科技">
                  <outline type="rss" text="每周 &amp; 阅读"
                    xmlUrl="HTTPS://Example.org/feed.xml?edition=weekly&amp;lang=zh#最新" />
                  <outline type="rss" text="Repeated"
                    xmlUrl="HTTPS://Example.org/feed.xml?edition=weekly&amp;lang=zh#最新" />
                  <outline type="rss" text="Existing" xmlUrl="{existing_url}" />
                  <outline type="rss" text="Invalid" xmlUrl="file:///tmp/feed.xml" />
                  <outline type="rss" text="Missing" />
                </outline></body></opml>''',
                encoding="utf-8",
            )

            def run_cli_json(*args: str) -> dict:
                result = subprocess.run(
                    [sys.executable, "-m", "feedloom", "--db", str(db_path), *args],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
                return json.loads(result.stdout)

            before_preview = db_path.read_bytes()
            preview = run_cli_json("opml", "preview", str(opml_path), "--json")
            self.assertEqual((preview["duplicates"], preview["invalid"]), (1, 2))
            self.assertEqual(
                [
                    (entry["title"], entry["url"], entry["duplicate"], entry["exists"])
                    for entry in preview["entries"]
                ],
                [
                    ("每周 & 阅读", new_url, False, False),
                    ("Repeated", new_url, True, False),
                    ("Existing", existing_url, False, True),
                    ("Invalid", "file:///tmp/feed.xml", False, False),
                    ("Missing", "", False, False),
                ],
            )
            self.assertEqual(db_path.read_bytes(), before_preview)

            expected_entries = [
                {
                    "status": "added",
                    "title": "每周 & 阅读",
                    "url": new_url,
                    "category": "科技",
                    "message": "已新增订阅",
                },
                {
                    "status": "duplicate",
                    "title": "Repeated",
                    "url": new_url,
                    "category": "科技",
                    "message": "文件内重复，已跳过",
                },
                {
                    "status": "existing",
                    "title": "Existing",
                    "url": existing_url,
                    "category": "科技",
                    "message": "预览时已存在，已跳过",
                },
                {
                    "status": "invalid",
                    "title": "Invalid",
                    "url": "file:///tmp/feed.xml",
                    "category": "科技",
                    "message": "订阅地址无效，仅支持 HTTP 或 HTTPS 地址",
                },
                {
                    "status": "invalid",
                    "title": "Missing",
                    "url": "",
                    "category": "科技",
                    "message": "缺少订阅地址",
                },
            ]
            imported = run_cli_json("import-opml", str(opml_path), "--yes", "--json")
            self.assertEqual(
                imported,
                {"added": 1, "skipped": 2, "invalid": 2, "entries": expected_entries},
            )
            persisted = Store(db_path)
            self.assertEqual(
                {
                    feed["url"]: (feed["title"], feed["category"])
                    for feed in persisted.feeds()
                },
                {
                    existing_url: ("Original", "Saved"),
                    new_url: ("每周 & 阅读", "科技"),
                },
            )
            self.assertEqual(persisted.articles(), [])
            before_repeat = db_path.read_bytes()
            expected_entries[0] = {
                **expected_entries[0],
                "status": "existing",
                "message": "预览时已存在，已跳过",
            }
            repeated = run_cli_json(
                "opml", "import", str(opml_path), "--confirm", "--json"
            )
            self.assertEqual(
                repeated,
                {"added": 0, "skipped": 3, "invalid": 2, "entries": expected_entries},
            )
            self.assertEqual(db_path.read_bytes(), before_repeat)

    def test_cli_preview_confirm_restart_and_export(self) -> None:
        with TemporaryDirectory() as directory:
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

            def run_cli_result(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-m", "feedloom", "--db", str(db_path), *args],
                    cwd=ROOT,
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )

            preview = run_cli("import-opml", str(SAMPLE_OPML), input_text="n\n")
            self.assertIn("机器学习周刊", preview)
            self.assertIn("本地阅读", preview)
            self.assertEqual(run_cli("list").count("https://"), 0)

            run_cli("import-opml", str(SAMPLE_OPML), "--yes")
            # A fresh CLI process reads persisted subscriptions and exports them.
            listing = run_cli("list")
            self.assertIn("https://example.com/machine-learning.xml", listing)
            self.assertIn("https://example.org/local-reading.xml", listing)
            export_status = run_cli("export-opml", "--output", str(export_path))
            self.assertIn("订阅清单已导出：", export_status)
            self.assertIn("成功 2 个，重复 0 个，无效 0 个", export_status)
            preview = run_cli("opml", "preview", str(SAMPLE_OPML))
            self.assertIn("分组：科技 / 人工智能", preview)
            self.assertIn("已存在，导入时跳过", preview)

            grouped_path = Path(directory) / "grouped.opml"
            grouped_status = run_cli(
                "opml", "export", "--group", "科技", "--output", str(grouped_path)
            )
            self.assertIn("成功 1 个，重复 0 个，无效 0 个", grouped_status)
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

            invalid_path = Path(directory) / "invalid.opml"
            invalid_path.write_text(
                """<opml version="2.0"><body>
                  <outline type="rss" text="不得部分导入" xmlUrl="https://example.net/new.xml" />
                  <outline type="rss" text="无效地址" xmlUrl="file:///new.xml" />
                </body></opml>""",
                encoding="utf-8",
            )
            mixed_import = run_cli_result("import-opml", str(invalid_path), "--yes")
            self.assertEqual(mixed_import.returncode, 0, mixed_import.stderr)
            self.assertIn("1 个可新增，0 个重复（文件内重复 0 个，当前清单已有 0 个），1 个无效", mixed_import.stdout)
            self.assertIn("将忽略 1 个无效条目", mixed_import.stdout)
            self.assertIn("成功新增 1 个订阅源，跳过重复 0 个，忽略无效 1 个", mixed_import.stdout)
            self.assertIn("https://example.net/new.xml", run_cli("list"))
            self.assertNotIn("file:///new.xml", run_cli("list"))


if __name__ == "__main__":
    unittest.main()
