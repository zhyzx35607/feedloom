# 专题阅读链接：Round 3 审查证据

本目录补充原两次提交的完整差异和正式网页入口浏览器烟测证据。产品网页实现未在本轮证据补充中改写；唯一的代码改动是增强浏览器烟测的证据采集与安全断言。

## 两次提交的完整差异

- `a8316ee.patch` 是提交 `a8316ee` 的完整二进制安全 Git 补丁，SHA-256：`f13e6f14a73affbc9adeb7ed9363677f61a95e0d924d7cd3cafdaa666efd830f`。覆盖 `.github/workflows/ci.yml`、`README.md`、`feedloom/web.py`、原有专题阅读烟测（Python 与 shell）、新增链接烟测及其测试。
- `a28c122.patch` 是提交 `a28c122` 的完整二进制安全 Git 补丁，SHA-256：`f599a78106d9a280e3923e354ba25d182cc9557f2d586ca78dc5310179bc2365`。覆盖后续网页实现及链接烟测差异。
- 两份归档文件均已与 `git show --format= --binary <提交>` 逐字节比较，一致；不是摘要或截断 diff。

## 工作流复跑

- `ci-exact.log` 按 `.github/workflows/ci.yml` 的顺序逐条运行工作流命令，使用 Python 3.12 隔离虚拟环境；结尾为 `ALL_GREEN: 20/20 workflow commands passed`。
- 日志包含原有端到端烟测、专题阅读链接浏览器烟测、单元测试、语法检查和 JavaScript 测试，没有跳过原有烟测。

## 浏览器烟测

- `smoke.log` 是简体中文通过摘要；`results-redacted.json` 是机器可读结果，状态为 `passed`。
- 烟测通过正式网页的“更新订阅”入口刷新两个独立本地 RSS 来源，导入 7 篇新文章且错误为 0；不是通过测试专用导入 API 注入文章。
- 结果记录中文关键词筛选，并逐步组合来源与已读/未读条件；还覆盖复制链接、刷新恢复、新页面打开、浏览器后退以及阅读后返回未读列表。
- `states-before-redacted.json` 与 `states-after-redacted.json` 保留逐文章 ID 的阅读、收藏和全文抓取时间快照。结果断言前后状态相同、数据库字节不变、写入请求为 0、全文抓取请求为 0。
- 刷新时每个来源仅收到 `GET /feed.xml`。全程来源请求记录仅在显式打开原文后增加一次 `/articles/wetland`；搜索和组合筛选没有额外请求 RSS 或全文。

## 复核记录

- `evidence-checks.log` 记录两份补丁与提交对象逐字节一致、状态快照/链接安全字段断言、`git diff --check` 以及凭据扫描结果。
- 凭据扫描使用 Gitleaks 扫描本目录证据、改动后的烟测脚本和六张关键截图的 OCR 文本；报告为 0 项发现。OCR 文本仅用于临时扫描，没有写入仓库。
- CI 工作流逐条复跑结果仍以 `ci-exact.log` 为准：`20/20` 命令通过。

## 链接与脱敏

- 复制链接检查要求 URL 参数恰为 `q`、`feed`、`read`，且与当前中文筛选条件完全一致；断言 URL 无用户名/密码、片段、订阅源 URL 或文章正文。精确参数集合也排除了额外凭据参数。
- 脱敏结果将应用地址和原文地址替换为本地占位名；状态快照只包含文章 ID、标题、来源 ID、阅读/收藏状态和全文抓取时间，不含正文或 `fulltext_text`。
- 截图中的订阅地址来自烟测启动的 `127.0.0.1` 临时回环服务器及随机端口，仅为合成 RSS 来源；没有真实订阅凭据或外部来源内容。
- 对新增证据与改动执行了差异检查及凭据/正文字段扫描；没有发现真实密钥、认证头/ Cookie、远端订阅凭据或文章正文被写入链接或脱敏结果。

## 关键截图

- `screenshots/00-official-refresh-multiple-sources.png`：正式刷新后显示两个订阅来源及导入文章。
- `screenshots/01-filtered-reading-link.png`：中文关键词、来源和未读组合筛选及复制链接状态。
- `screenshots/02-reopened-reading-link.png`：新页面打开复制链接后恢复相同筛选。
- `screenshots/03-saved-fulltext-reader.png`：站内阅读入口。
- `screenshots/04-real-original-page.png`：显式打开的本地原文页。
- `screenshots/05-reading-returned-to-unread-list.png`：阅读后返回，原筛选与未读列表保持。
