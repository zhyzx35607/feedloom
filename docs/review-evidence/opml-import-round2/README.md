# OPML 订阅迁移审查证据

本目录补充审查提交 `dd1ac99`（`feat(standalone_products): 导入 OPML 订阅清单，预览后迁入现有阅读器`）的可复核代码差异与端到端验证材料。功能代码没有在本轮重写；烟测脚本的本轮差异只增加请求、数据库哈希、迁移状态及页面截图证据。

## 验证结果

- `feature-commit.diff`：提交 `dd1ac99` 的实际完整代码差异，可用 `git show dd1ac99` 对照。
- `ci-exact.log`：按 `.github/workflows/ci.yml` 原顺序执行的 16 条命令，末尾为 `ALL_GREEN: 16/16 workflow commands passed`。
- `smoke.log`：2026-12-20 在仅有 loopback 接口、无 IPv4/IPv6 外部路由的 network namespace 中运行浏览器烟测，退出码为 0。导入预览、取消、确认均未请求 RSS/Atom；浏览器 HTTP 请求限定于本地 Feedloom 服务。刷新阶段只访问本地合成 RSS/Atom fixture。
- `opml-preview-result.json`：预览识别 2 条新增、1 条已存在、1 条文件内重复、2 条无效；只有 2 条新增项默认勾选。
- `opml-import-result.json`：确认结果为 HTTP 200、新增 2 条、跳过 0 条。
- `refresh-result.json`：通过现有 `/api/refresh` 入口刷新 3 个订阅，写入 2 篇新文章，错误数为 0。

## 数据库对照

`database-before-preview.json`、`database-after-cancel.json`、`database-after-import.json`、`database-after-refresh.json` 和 `database-final.json` 是同一轮烟测中的应用数据库状态快照，数据均来自本地合成 fixture。

- 预览前与取消后均为 1 条订阅、1 篇文章，数据库 SHA-256 相同（`d06ea1ef957ed8ee5cdd9a5a25a9826d704cdfd79cb6e95e709e11c6ee8b75ec`），证明取消零写入。
- 确认后变为 3 条订阅、1 篇文章；原订阅 URL、标题、分组及原文章 `read_at` 保持不变，证明导入只新增订阅且没有绕过刷新拉取文章。
- 现有刷新入口后为 3 条订阅、3 篇文章；最终快照中原文章的 `read_at` 仍保留，新文章已在网页打开并标记已读。

`network-evidence.json` 保存浏览器请求、RSS/Atom fixture 请求阶段记录和数据库哈希。导入阶段没有访问订阅源；外部路由在隔离网络命名空间中不可用，且浏览器请求断言只允许本地 Feedloom origin。订阅源请求仅出现在之后的刷新阶段，目标均为 loopback fixture。

## 截图索引

- `screenshots/01-preview.png`：预览结果及新增、已存在、重复、无效条目区分。
- `screenshots/02-after-cancel.png`：取消后提示与未变更的阅读器页面。
- `screenshots/03-after-confirm.png`：确认成功后两条新增订阅。
- `screenshots/04-refreshed-article-open.png`：经现有刷新入口获取后打开的文章。
- `screenshots/05-final-state.png`：新文章已标记已读的最终页面状态。
