# CI 功能测试修复前复现记录

- 记录日期：2026-12-16
- 失败提交：`6142388aa8cb548572f8d013933517826a9a68e6`
- 修复提交：`0278def70292f5670b9f437fe3ff8a651ae0d08d`
- 环境：Python 3.12.3；在失败提交的 detached worktree 中运行
- 复现命令：`python3 -m unittest discover -s tests -p 'test_old_unread_web.py' -v`
- 退出状态：1；`Ran 3 tests`，结果为 `FAILED (failures=3, errors=2)`

失败摘要：

```text
ERROR test_confirm_rechecks_ids_and_preserves_favorite_queue_and_schedule
ERROR test_preview_returns_scoped_inclusive_articles_and_missing_date_count
FAIL test_preview_and_confirm_reject_invalid_dates_and_unknown_articles
  invalid cutoff values expected HTTP 400, received HTTP 404
urllib.error.HTTPError: HTTP Error 404: Not Found
```

根因是该失败版本的网页已发送 `POST /api/old-unread/preview` 和
`POST /api/old-unread/confirm`，但 `feedloom/web.py` 没有注册处理器，故
所有请求都落入 HTTP 404。提交 `0278def` 增加对应服务端路由与 store 操作；
当前恢复分支基于该修复提交，并保留针对预览、确认和状态持久化的原有测试。

本记录来自上述失败 SHA 的本地实际重放，不依赖未验证的 CI 摘要；可用失败
SHA 和复现命令重新取得完整测试输出。

## 本轮阅读回放失败（修复前）

- 修复前提交：`296b05c7072b99e932a5147ef0cc58f73ae967ac`
- 复现命令：`python3 scripts/smoke_ci_recovery.py`
- 退出状态：1；订阅抓取与已读状态回放通过，旧未读清理回放在“继续阅读”断言超时
- 失败入口：`scripts/smoke_clear_old_unread.py:674`，等待较新未读文章 `RECENT_B` 展开，30 秒后超时
- 完整回放日志：`/tmp/feedloom-subscription-reading-replay.log`
- 浏览器服务日志：`/data/factory-tmp/auto-20261216-feedloom-ci-recovery/feedloom-clear-old-unread-lwbn81vq/web.log`

修复前浏览器日志显示排序请求 `GET /api/articles?sort=oldest` 后立即发送了
`POST /api/digest/read`（HTTP 200），而本次渲染对应的文章摘录请求出现在标记
已读请求之后。回放在选择“最早优先”后仅等待 `window.currentArticles` 中存在
`RECENT_A`；该文章在旧的“最新优先”列表中也存在，因此条件可能在异步排序完成
前满足，测试随即按尚未更新的列表点击。旧列表中 `RECENT_A` 后没有未读文章，
所以真实阅读状态请求成功但不会展开 `RECENT_B`。修复应等待列表确实按预期日期
顺序更新后再点击，并保留继续阅读及状态未提前变更的断言。
