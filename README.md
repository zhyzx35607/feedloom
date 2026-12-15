# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器：抓取订阅文章，按来源、关键词和阅读状态筛选，再把想读的文章放进「稍后阅读」队列。队列可排序、连续阅读，并导出为 Markdown 阅读清单。

## 开始使用

需要 Python 3.11 或更高版本。项目没有第三方 Python 运行依赖；在仓库根目录可直接运行 `python3 -m feedloom`，无需先安装。若已安装项目，也可以使用 `feedloom` 命令。`uv` 为可选工具。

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

## 筛选文章并加入队列

也可以在命令行中查看文章。文章列表会显示每篇文章的 ID；后续队列和导出命令都使用该 ID。

```sh
python3 -m feedloom articles --status unread
python3 -m feedloom articles --search "本地软件"
python3 -m feedloom queue add --topic "本周待读" --note "稍后核对来源" <文章ID>
python3 -m feedloom queue list --topic "本周待读"
```

在网页中，可通过文章列表的关键词搜索、来源和已读状态筛选文章，再从列表或文章详情加入稍后阅读。打开「稍后阅读」可调整顺序、按主题筛选；点击「开始阅读」进入连续阅读，用「上一篇」「下一篇」浏览队列，或用「读完并继续」标记当前文章已读并前往下一篇未读文章。阅读位置会按文章保存在当前浏览器中，关闭文章、刷新页面或重启浏览器后可继续；选择「从头阅读」可重置位置。

调整队列顺序时，位置从 1 开始计数；完成阅读后可标记文章已读，或将其移出队列：

```sh
python3 -m feedloom queue move <文章ID> 1
python3 -m feedloom queue note <文章ID> "整理核心观点"
python3 -m feedloom queue read <文章ID>
python3 -m feedloom queue remove <文章ID>
```

`queue list` 会显示非空阅读笔记；可用 `queue note <文章ID> ""` 清除笔记。再次加入已有队列文章时，省略 `--note` 会保留原笔记。
启动时，Feedloom 会整理稍后阅读队列的位置并重新连续编号，同时移除不再对应文章的队列项。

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

- 通过 `import-opml` 预览并导入 OPML 订阅，或用 `export-opml` 备份订阅清单。
- 通过 `brief` 将未读文章整理为每日简报，可导出 Markdown；也可生成按主题归类的未读摘要。
- 在网页中制作可离线打开的 HTML 阅读包或 EPUB；命令行 `epub` 也可按指定文章 ID 和顺序导出 EPUB。
- 在网页中收藏文章、查看阅读笔记、设置阅读日期，以及筛选、搜索和管理阅读状态。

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

订阅、文章和阅读队列保存在本机 JSON 文件中，不会自动同步到云端。默认路径为 `${XDG_DATA_HOME:-~/.local/share}/feedloom/feedloom.json`；设置 `FEEDLOOM_DB`，或在子命令前添加全局 `--db <路径>`，可改用其他数据库文件。刷新订阅时，Feedloom 会访问对应的 RSS/Atom 地址；使用模型摘要等功能时，文章内容会发送到 `FEEDLOOM_API_BASE` 指定的服务。

Feedloom 本身以及内置样例和稍后阅读队列冒烟检查不依赖浏览器。阅读位置恢复和订阅源重试的浏览器冒烟检查需要 Playwright Python 包及 Playwright 管理的 Chromium；若当前环境尚未安装，可运行：

```sh
python3 -m pip install playwright
python3 -m playwright install chromium
```

运行内置冒烟检查验证本地样例；稍后阅读队列还有独立的端到端检查，会使用临时 RSS 服务、网页应用和数据库：

```sh
python3 -m feedloom smoke
python3 scripts/smoke_reading_queue.py
python3 scripts/smoke_reading_position_recovery.py --launch
python3 -m unittest discover -s tests -p 'test_source_health_smoke.py'
```

要验证订阅源状态和单源重试，可运行完整的真实入口冒烟脚本。脚本会启动本地 RSS 服务，依次返回成功、503 和恢复响应，并同时检查网页与 CLI 的逐源状态、失败原因、异常筛选、按 ID/URL 单独重试，以及失败期间文章、已读时间和稍后阅读队列保持不变：

```sh
python3 scripts/smoke_source_retry.py
```
