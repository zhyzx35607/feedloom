# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器：抓取订阅文章，按来源、关键词和阅读状态筛选，再把想读的文章放进「稍后阅读」队列。队列可排序、连续阅读，并导出为 Markdown 阅读清单。

## 开始使用

需要 Python 3.11 或更高版本。项目没有第三方 Python 运行依赖；在仓库根目录可直接运行 `python3 -m feedloom`，无需先安装。若已安装项目，也可以使用 `feedloom` 命令。`uv` 为可选工具。

如需安装命令行入口，可创建虚拟环境并以可编辑模式安装项目：

```sh
venv_dir="${TMPDIR:-/tmp}/feedloom-venv"
python3 -m venv "$venv_dir"
source "$venv_dir/bin/activate"
python -m pip install -e .
feedloom --help
```

也可以使用 `uv` 同步环境并运行命令：

```sh
export UV_CACHE_DIR="${TMPDIR:-/tmp}/feedloom-uv-cache"
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/feedloom-uv-venv"
uv sync
uv run feedloom --help
```

### 用本地样例启动

在仓库根目录打开两个终端。终端一启动样例 RSS 服务并保持运行：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples 8766
```

终端二创建独立的演示数据库，添加样例订阅、抓取文章并启动网页应用：

```sh
feedloom_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$feedloom_demo_dir/feedloom.json"
python3 -m feedloom add http://127.0.0.1:8766/sample-feed.xml
python3 -m feedloom update
python3 -m feedloom web
```

在浏览器打开 <http://127.0.0.1:8000>，即可按来源或阅读状态浏览两篇样例文章。终端二按 `Ctrl+C` 可停止网页应用；终端一按 `Ctrl+C` 可停止 RSS 服务。演示后运行 `unset FEEDLOOM_DB` 可恢复默认数据位置。

## 阅读位置保存与恢复

网页会在浏览器本地保存文章的阅读位置。重新打开文章时，可以选择“继续阅读”或“从头阅读”；如果文章正文内容发生变化，Feedloom 会自动从头开始。阅读页提供“清除阅读位置”操作，也可以清除浏览器中该站点的数据来移除保存的位置。

阅读位置保存在浏览器的站点数据中，与 Feedloom 本机 JSON 数据文件分开管理。

## 筛选文章并加入队列

也可以在命令行中查看文章。文章列表会显示每篇文章的 ID；后续队列和导出命令都使用该 ID。

```sh
python3 -m feedloom articles --status unread
python3 -m feedloom articles --search "本地软件"
python3 -m feedloom queue add --topic "本周待读" --note "稍后核对来源" <文章ID>
python3 -m feedloom queue list --topic "本周待读"
```

在网页中，可通过文章列表的关键词搜索、来源和已读状态筛选文章，再从列表或文章详情加入稍后阅读。打开「稍后阅读」即可调整顺序、按主题查看，并从队列连续打开文章。

调整队列顺序时，位置从 1 开始计数；完成阅读后可标记文章已读，或将其移出队列：

```sh
python3 -m feedloom queue move <文章ID> 1
python3 -m feedloom queue note <文章ID> "整理核心观点"
python3 -m feedloom queue read <文章ID>
python3 -m feedloom queue remove <文章ID>
```

`queue list` 会显示非空阅读笔记；可用 `queue note <文章ID> ""` 清除笔记。再次加入已有队列文章时，省略 `--note` 会保留原笔记。

## 安排阅读日期

除了「稍后阅读」队列，也可以将文章安排到具体日期。省略 `--date` 时使用当天日期；再次安排同一篇文章会更新其计划日期：

```sh
python3 -m feedloom calendar add <文章ID> --date 2026-12-20
python3 -m feedloom calendar list --date 2026-12-20
python3 -m feedloom calendar remove <文章ID>
```

网页首页的「阅读日历」入口可以按日期查看计划、安排未读文章或取消计划。

## 导出 Markdown

导出队列时会按队列顺序写入文章，可按主题或未读状态筛选。默认输出到终端，也可用 `--output` 保存到文件：

```sh
python3 -m feedloom queue export --topic "本周待读" --unread-only --output 本周待读.md
```

如果要从文章列表中自行挑选文章，可按 `articles` 输出中的 ID 指定顺序导出：

```sh
python3 -m feedloom reading-summary <文章ID1> <文章ID2> --output 选读文章.md
```

两种 Markdown 导出用途不同：`queue export` 按队列顺序导出稍后阅读文章，包含标题、来源、发布日期、摘要、原文链接和非空阅读笔记；`reading-summary` 按命令中给定的文章 ID 顺序导出标题、来源、日期和原文链接，不要求文章已加入队列。

网页的「稍后阅读」页也提供 Markdown 导出。邮件简报页可筛选并勾选文章，生成包含已保存摘要的邮件简报或选读 Markdown；这与命令行 `reading-summary` 的元数据清单不同。

## 其他功能

- 通过 `add`、`update` 和订阅管理页面添加、刷新和管理 RSS/Atom 订阅，并可按关键词、来源、日期、标签和阅读状态筛选文章。
- 通过 `import-opml` 预览并导入 OPML 订阅，或用 `export-opml` 备份订阅清单。
- 稍后阅读队列支持主题、排序、连续阅读和笔记；「阅读日历」可按日期安排文章，网页和命令行都能管理队列与日历。
- 在文章详情中抓取公开网页全文，网页可制作离线 HTML 阅读包或 EPUB；命令行 `epub` 也可按指定文章 ID 和顺序导出 EPUB。
- 在网页中收藏文章、查看阅读笔记，以及搜索和管理阅读状态。
- 通过 `brief` 将未读文章整理为每日简报，可导出 Markdown；`digest` 和邮件简报功能可生成按主题归类的摘要。

## 订阅源状态与重试

用 `health list` 查看每个订阅源的抓取状态、最近成功时间、最近尝试时间、连续失败次数、文章数和最近错误原因。`待抓取` 表示尚无成功抓取记录；`失败` 表示最近一次抓取未成功；`长期未更新` 表示最近一次成功抓取已超过 7 天。可用 `--abnormal` 仅查看待处理的异常订阅源：

```sh
python3 -m feedloom health list
python3 -m feedloom health list --abnormal
```

可按订阅源网址或 ID 单独重试。网页的「订阅源状态」页也支持筛选异常来源并逐个重试；如果来源跳转到新地址，确认后才会更新订阅地址：

```sh
python3 -m feedloom health retry <订阅源网址或ID>
```

抓取失败会保留该来源已有的文章和阅读状态，修复来源后重试即可继续更新。

查看完整命令选项：

```sh
python3 -m feedloom --help
python3 -m feedloom queue --help
```

## 数据与验证

订阅、文章、稍后阅读队列和其他应用数据保存在本机 JSON 文件中。默认路径为 `${XDG_DATA_HOME:-~/.local/share}/feedloom/feedloom.json`；设置 `FEEDLOOM_DB`，或在子命令前添加全局 `--db <路径>`，可改用其他数据库文件。阅读位置单独保存在浏览器的站点数据中，不包含在 JSON 文件里。刷新订阅时，Feedloom 会访问对应的 RSS/Atom 地址。

运行内置冒烟检查验证本地样例；稍后阅读队列还有独立的端到端检查，会使用临时 RSS 服务、网页应用和数据库：

```sh
python3 -m feedloom smoke
python3 scripts/smoke_reading_queue.py
python3 scripts/smoke_reading_position_resume.py
python3 -m unittest discover -s tests -p 'test_source_health_smoke.py'
```

要验证订阅源状态和单源重试，可运行完整的真实入口冒烟脚本。脚本会启动本地 RSS 服务，依次返回成功、503 和恢复响应，并同时检查网页与 CLI 的逐源状态、失败原因、异常筛选、按 ID/URL 单独重试，以及失败期间文章、已读时间和稍后阅读队列保持不变：

```sh
python3 scripts/smoke_source_retry.py
```
