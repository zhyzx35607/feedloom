# Feedloom

Feedloom 是一个本地 RSS/Atom 阅读器，用于抓取订阅文章、筛选和管理阅读状态，并整理稍后阅读清单、简报与 Markdown 导出。

## 开始使用

需要 Python 3.11 或更高版本。项目没有第三方 Python 运行依赖。在仓库根目录可直接启动网页应用：

```sh
python3 -m feedloom web
```

浏览器打开 <http://127.0.0.1:8000>。默认数据保存在 `${XDG_DATA_HOME:-~/.local/share}/feedloom/feedloom.json`。可用 `FEEDLOOM_DB` 或全局选项 `--db` 指定其他 JSON 数据文件：

```sh
FEEDLOOM_DB=/path/to/feedloom.json python3 -m feedloom web
python3 -m feedloom --db /path/to/feedloom.json articles
```

需要安装 `feedloom` 命令行入口时，可在虚拟环境中以可编辑模式安装：

```sh
python3 -m venv "${TMPDIR:-/tmp}/feedloom-venv"
. "${TMPDIR:-/tmp}/feedloom-venv/bin/activate"
python3 -m pip install -e .
```

### 本地样例

在一个终端启动仓库内的样例 RSS 服务：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples 8766
```

在另一个终端使用独立数据库添加样例订阅、抓取文章并启动网页应用：

```sh
feedloom_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$feedloom_demo_dir/feedloom.json"
python3 -m feedloom add http://127.0.0.1:8766/sample-feed.xml
python3 -m feedloom update
python3 -m feedloom web
```

浏览器打开 <http://127.0.0.1:8000>。完成后在两个终端分别按 `Ctrl+C` 停止应用和样例服务，再运行 `unset FEEDLOOM_DB` 恢复默认数据位置。

## 常用操作

文章列表会显示后续命令使用的文章 ID。CLI 可按阅读状态、订阅源、关键词和收藏状态筛选：

```sh
python3 -m feedloom articles --status unread
python3 -m feedloom articles --feed <订阅源ID> --search "本地软件"
python3 -m feedloom article read <文章ID>
python3 -m feedloom article unread <文章ID>
```

网页的「订阅文章」页面支持关键词、来源、日期、阅读状态、标签和收藏筛选。文章详情可以标记阅读状态、收藏文章或加入稍后阅读；阅读页可按当前列表顺序继续打开下一篇未读文章。首页还提供按订阅源和截止日期预览、确认清理旧未读文章的入口。

稍后阅读队列可按主题整理、重排和添加笔记，也可以导出 Markdown：

```sh
python3 -m feedloom queue add --topic "本周待读" --note "稍后核对来源" <文章ID>
python3 -m feedloom queue list --topic "本周待读"
python3 -m feedloom queue move <文章ID> 1
python3 -m feedloom queue note <文章ID> "整理核心观点"
python3 -m feedloom queue export --output 阅读清单.md
```

还可使用 `favorite` 管理收藏，`calendar` 安排阅读日期，`mute` 管理屏蔽关键词，`health` 检查或重试订阅源。各命令的选项可通过 `python3 -m feedloom <命令> --help` 查看。

## 简报与导出

`digest` 按日期生成阅读简报，默认只包含未读文章，添加 `--all` 可包括已读文章。可按订阅源、主题或标签分组，并保存为 Markdown：

```sh
python3 -m feedloom digest --date 2026-12-17 --all --group-by source --output 每日简报.md
python3 -m feedloom unread-digest --output 未读文章.md
python3 -m feedloom reading-summary <文章ID1> <文章ID2> --output 选读文章.md
```

网页还支持生成邮件简报、离线 HTML 阅读包和 EPUB。简报和清单导出使用本地已有文章，不会自动刷新订阅或更改文章阅读状态。

## OPML 备份与迁移

OPML 用于导出和迁移订阅清单。先预览，再确认导入：

```sh
python3 -m feedloom opml export --output subscriptions.opml
python3 -m feedloom opml preview subscriptions.opml
python3 -m feedloom opml import subscriptions.opml
python3 -m feedloom update
```

CLI 导入会等待交互确认；无人值守时可加 `--confirm`。网页可从首页导入 `.opml` 或 `.xml` 文件，并预览后选择要导入的订阅。OPML 包含订阅信息和分组，不包含文章、阅读状态、收藏、队列或笔记，因此不能替代数据库备份。

## 排查与验证

如果导入订阅后文章列表为空，先确认网页和 CLI 使用同一个数据库。清除网页筛选，并检查订阅源状态、普通文章和关键词屏蔽文章：

```sh
python3 -m feedloom health list
python3 -m feedloom articles
python3 -m feedloom mute hidden
```

订阅源抓取失败时可按 URL 或 ID 单独重试：

```sh
python3 -m feedloom health retry <订阅源网址或ID>
```

在本地验证基本功能和订阅导入链路：

```sh
python3 -m feedloom smoke
python3 scripts/smoke_feed_import_ci_recovery.py
python3 -m unittest discover -s tests
```

网页端到端冒烟脚本需要 Playwright Python 包和可用的 Chromium。可用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向已有浏览器。测试和冒烟脚本使用临时数据目录。
