# OPML 导出第三轮验收证据

本目录包含 Chromium 驱动的真实网页下载产物、下载后页面截图及 SHA-256 校验记录。烟测于 2026-12-21 运行；浏览器使用本机 Google Chrome 159.0.8154.112，并通过 Playwright 在 Feedloom 网页点击“导出 OPML”后接收下载，不是直接调用导出函数生成文件。

## 产物核验

- `subscriptions-export.opml`：浏览器实际下载的完整 OPML 2.0 文件，XML 可解析，含 2 条订阅；RSS 与 Atom 均保留，分类层级为“文化”和“科技 / 人工智能”。
- `export-downloaded.png`：接收并核验 OPML 下载后截取的 Feedloom 页面。
- `download-evidence.json`：浏览器建议文件名及下载产物 SHA-256（`9f89ba8571c4ce9f5bd11c2e3aa70df546e311551efbc65008526dbe50700132`）。

此轮使用隔离的合成 RSS/Atom fixture，因此文件里的订阅地址是已停止的 `127.0.0.1` 临时端口，网站地址使用 `example.invalid`；它证明下载链路和 OPML 结构可验收，不代表用户自己的订阅数据。数据库、输入文件、运行日志及浏览器 profile 均未放入证据目录。

## 工作区清理

删除了误纳入版本控制的零字节 `.feedloom-queue-2x8laz97/feedloom.json.lock`。它是运行时锁文件而非产品数据，仓库内没有功能依赖；同目录被忽略的 `feedloom.json` 保持不变，也未加入证据或提交。
