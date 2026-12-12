# 真实 RSS 文章摘要端到端验证记录

- 验证日期：2026-12-12（UTC）
- 总体结果：通过
- 真实订阅源：NPR Topics: News（`https://feeds.npr.org/1001/rss.xml`）
- 验证文章：Data centers are eyesores. Better design could help more than just their looks（`https://www.npr.org/2026/12/12/nx-s1-6068166/ai-data-center-design-architecture`）
- 隔离方式：临时数据库和本机 Feedloom 网页进程；摘要接口使用本机 OpenAI-compatible fixture，不读取或发送环境中的 API 密钥。

## 验证步骤与结果

1. 通过 Feedloom CLI 添加 NPR RSS 并抓取，真实 feed 返回 HTTP 200，共读取 10 篇文章，并选取上述真实文章继续验证。
2. 调用 `POST /api/articles/{id}/fulltext` 抓取原站正文，接口返回成功并将 8,638 个字符保存到临时数据库。
3. 调用 `POST /api/articles/{id}/summary` 生成摘要；本机 fixture 收到 8,638 个正文字符，接口成功保存含 3 条要点、适合人群和阅读时长的摘要卡片。请求未携带 `Authorization`，未使用 API 密钥。
4. 调用 `POST /api/refresh` 重新刷新真实订阅源，1 个订阅源更新成功且无错误；随后从文章列表和摘要读取接口重新读取，摘要内容与已保存结果一致。
5. 使用同一临时数据库重启网页进程，再次读取文章列表，摘要仍可查看。原文链接返回 HTTP 200、`text/html`，最终地址仍为文章原地址。

验证仅记录公开订阅/文章标识、状态和字符数；未将抓取的文章正文、模型请求正文或任何凭据写入仓库。本次验证覆盖真实 RSS 抓取、正文提取、摘要接口与本地保存、订阅刷新后的读取、应用重启后的持久性及原文目标可达性；摘要模型使用本机 fixture，未验证真实远程模型服务或其摘要质量。
