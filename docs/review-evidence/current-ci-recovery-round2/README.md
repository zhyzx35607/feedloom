# 当前 CI 恢复实跑证据（Round 2）

本目录附带可独立审阅的失败、复现、修复和最终检查材料。所有命令均在仓库
`/data/factory-workspaces/auto-20261221-feedloom-current-e2e-root-repair` 实跑。

## 提交与首个异常

- 基准失败提交：`21a949c0673a775372f989c516d20ee8ea78af5b`。
- 当前修复提交：`2e456f77e8d63b038e3615e784babc676d47cdb1`。
- 首个有效异常：Chromium 启动时输出 `FATAL ... process_singleton_posix.cc:315 Socket path too long`，随后 Playwright 只包装成 `TargetClosedError`。失败路径是长 `TMPDIR` 下的 `org.chromium.Chromium.../SingletonSocket`。
- 异常归因：既有冒烟脚本缺少 Linux 长 `TMPDIR` 的环境适配；不是 Feedloom 应用缺陷，也不是 Playwright/Chromium 依赖缺陷。基准日志中此前的 `python3 -m feedloom smoke` 已通过，异常发生在真实浏览器启动阶段。
- 最小修复：`scripts/smoke_feedloom_opml_export.py` 和 `scripts/smoke_saved_reading_list.py` 在 Linux 检测过长 `TMPDIR`，通过 `/proc/<pid>/fd/<fd>` 短别名传给 Chromium 的 `TMPDIR`；两脚本原有断言全部保留，详见 `assertion-audit.log`。

## 证据索引

- `failure-before-fix-full.log`：基准提交的完整失败日志，包含 Python traceback、Playwright 调用链和 Chromium 原始 `Socket path too long` 日志。
- `failure-before-fix-smoke.log`：基准提交中先通过的本地端到端烟测记录。
- `local-reproduction.log`：本地恢复烟测记录。
- `local-reproduction-post-fix.log`：修复提交的本地复现、运行地址和退出状态。
- `long-tmpdir-replay.log`：用长 `TMPDIR` 直接回放两个被修改的既有冒烟脚本，退出状态为 `0`。
- `ci-exact-post-fix.log`：按 `.github/workflows/ci.yml` 的完整命令链复跑；Python 单测 145 个通过、JavaScript 测试 6 个通过、语法检查通过，末尾为 `ALL_CI_COMMANDS_EXIT_STATUS=0`。
- `browser-install.log`、`browser-install-network-attempt.log`：Playwright/Chromium 依赖安装尝试记录。
- `assertion-audit.log`：基准与当前版本的断言计数和归一化 AST 审计。
- `secret-scan.log`：高风险凭据扫描及合成测试数据说明。
- `final-check.log`：最终 `git diff --check`、状态、哈希、`cmp` 和证据目录检查。

## 修复后实跑

- 运行地址：`http://127.0.0.1:36441`。
- 产物目录：`run-post-fix-20261221T131251Z/`；完整地址也记录在 `latest-artifacts-dir.txt`。
- 执行命令：`python3 scripts/smoke_feedloom_current_ci_recovery.py --artifacts-dir docs/review-evidence/current-ci-recovery-round2/run-post-fix-20261221T131251Z`。
- `result.json` 状态为 `passed`，覆盖网页 OPML 导入、本地 RSS 刷新、文章详情和离线 HTML 下载。
- 浏览器截图：`run-post-fix-20261221T131251Z/article-detail.png`、`run-post-fix-20261221T131251Z/html-downloaded.png`。
- 实际下载 HTML：`run-post-fix-20261221T131251Z/offline-reading.html`，`3600` 字节，SHA-256 为 `3be0fee0c5c134f4cc83417455aad070200cd6cdc7caaa1599220973c5495ec0`。
- 下载前后状态文件 `state-before-download.json` 与 `state-after-download.json` 的 SHA-256 均为 `219f8b39306a46ab1d9e43e766c4c742bf32fdf77df86e1d4b0fb52952ca09be`，并已用 `cmp -s` 验证完全相同。

## CI 调用链

`.github/workflows/ci.yml` 的本地复跑严格按以下顺序执行（日志见
`ci-exact-post-fix.log`）：

```sh
python3 -m pip install playwright
python3 -m playwright install --with-deps chromium
python3 -m feedloom smoke
python3 scripts/smoke_feedloom_opml_export.py
python3 scripts/smoke_reading_queue.py
python3 scripts/smoke_reading_list_markdown.py
python3 scripts/smoke_reading_list.py
python3 scripts/smoke_saved_articles.py
python3 scripts/smoke_saved_reading_list.py
python3 scripts/smoke_opml_transfer.py
python3 scripts/smoke_feed_import_ci_recovery.py
python3 scripts/smoke_opml_export.py
python3 scripts/smoke_unread_articles.py
python3 scripts/smoke_feed_health_retry.py
python3 scripts/smoke_topic_digest.py
python3 scripts/smoke_daily_reading_digest.py
python3 -m unittest discover -s tests -v
python3 -m compileall -q feedloom tests
node --test tests/test_keyboard_reading.js tests/test_article_highlights_anchors.js
```

新增恢复烟测的独立安装与执行命令也已写入根目录 `README.md`：

```sh
python3 -m pip install playwright
python3 -m playwright install --with-deps chromium
python3 scripts/smoke_feedloom_current_ci_recovery.py
```

