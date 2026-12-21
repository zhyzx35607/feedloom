# 选中订阅文章离线阅读：Round 2 审查证据

运行日期：2026-12-21（UTC）。本目录保留上一轮三个变更文件的真实补丁、Round 2 安全烟测差异、中文本地 RSS/OPML 样例、正式应用访问日志、真实 Chromium 烟测记录、导出 HTML 和离线截图。

## 复现实验

执行命令：

```sh
TMPDIR=/tmp/flor2 \
FEEDLOOM_SMOKE_ARTIFACT_ROOT=/data/factory-tmp/auto-20261221-feedloom-selected-offline-reading \
bash scripts/smoke_offline_reading.sh
```

这是浏览器实测：两个 RSS 服务绑定 `127.0.0.1` 临时端口，正式应用由 `python -m feedloom ... web` 启动，浏览器使用 Playwright 驱动本机 Chromium。`真实浏览器烟测记录.log` 保存脚本完整 stdout；`正式应用访问日志.log` 保存真实应用的 HTTP 访问记录。

## 实际流程与结果

1. 通过真实应用网页上传并预览 `导入清单.opml`，确认后导入两个本地中文 RSS 源。应用日志记录 `/api/opml/preview`、`/api/opml/import` 均返回 HTTP 200；随后真实刷新从两个本地 RSS 获取三篇文章。
2. A 源含已保存全文文章和未选哨兵文章；B 源含仅有订阅摘要的文章。浏览器只勾选“离线正文：中文标题 & 标点「优先」”及“仅有摘要的文章：不是全文（已明确标注）”，断言选择数为两篇、顺序正确，未选哨兵未加入导出。
3. 浏览器从正式应用下载 `通勤阅读 · 离线简报（2026）.html`。应用访问日志记录 `POST /api/reading-html` 返回 HTTP 200；脚本断言请求体只含上述选中文章 ID、下载响应为 HTML，并比较下载前后订阅源请求记录，确认导出期间无额外订阅或图片补抓。
4. 下载完成后关闭正式应用及两个 RSS HTTP 服务，再由设置为离线模式的全新 Chromium 上下文打开本地 HTML。断言目录、顺序、章节跳转/返回、作者/日期/原文链接、保存全文、摘要正文及“订阅摘要（非全文）”标识正确；未缓存图片以离线占位提示呈现。
5. 安全断言确认订阅脚本既未请求也未执行，HTML 不含合成凭据 canary、不含脚本或外部依赖，离线浏览器网络请求列表为空，在线和离线浏览器错误列表均为空。导出前后文章已读/收藏快照完全一致。

## 安全与脱敏

恶意订阅样例仅包含合成值 `FEEDLOOM_SYNTHETIC_CREDENTIAL_CANARY_NOT_A_SECRET`，不是真实凭据；它只用于验证输入订阅中的脚本 URL 不会进入导出文件。该值存在于附带的恶意输入样例及烟测源代码中，**不**存在于导出 HTML。`本地订阅请求.json` 不含 `/malicious.js` 请求；`离线网络请求.json` 为 `[]`；`浏览器错误.json` 的所有错误数组均为空。未复制运行数据库、用户配置或任何真实凭据。

对最终工作区执行 `gitleaks detect --no-git --source . --redact`，扫描结果为 `no leaks found`；合成 canary 为明确标注的非秘密测试值。

HTML 中保留的原文地址只是本地测试文章链接，页面明确提示“访问原文需要联网”；浏览器离线打开时未访问这些链接，也未发出任何 HTTP(S)/WebSocket 请求。

## 测试完整性

- `CI工作流命令记录.log` 保存 `.github/workflows/ci.yml` 的 16 条原样命令执行结果：16/16 通过，其中 Python unittest 138 项全过、JavaScript 测试 6 项全过、Python compileall 通过。
- 对照基线 `731852e` 与上一轮提交 `3a65009` 执行 `git diff --exit-code 731852e..3a65009 -- tests`，无差异；当前工作区 `git diff --exit-code -- tests` 也无差异。原有测试文件及断言没有被修改、删除或放宽。
- `上一轮三文件实际差异.patch` 是 `731852e` 到 `3a65009` 对 `README.md`、`scripts/smoke_feedloom_offline_reading.py`、`scripts/smoke_offline_reading.sh` 的完整 Git 补丁。
- `本轮安全烟测实际差异.patch` 记录 Round 2 对真实烟测增加的恶意脚本执行/请求和合成凭据泄漏断言；本轮未改生产功能，仅新增安全烟测断言，未删改或放宽既有断言。

## 附件

- 本地输入：`导入清单.opml`、`本地订阅-A.xml`、`本地订阅-B-含合成恶意载荷.xml`。
- 可离线复核的导出件：`离线阅读导出.html`。
- 实际运行记录：`真实浏览器烟测记录.log`、`正式应用访问日志.log`、`本地订阅请求.json`、`离线网络请求.json`、`浏览器错误.json`、`导出前文章状态.json`、`导出后文章状态.json`。
- CI 记录与差异：`CI工作流命令记录.log`、`上一轮三文件实际差异.patch`、`本轮安全烟测实际差异.patch`。

![真实 Chromium 离线打开导出页](离线打开截图.png)
