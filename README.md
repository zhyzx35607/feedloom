# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器：抓取订阅文章，按来源、关键词和阅读状态筛选，再把想读的文章放进「稍后阅读」队列。队列可排序、连续阅读，并支持将全部文章或指定发布日期范围内的文章导出为带原文链接的 Markdown 阅读清单。

## 开始使用

需要 Python 3.11 或更高版本。项目没有第三方 Python 运行依赖。在仓库根目录可直接运行 `python3 -m feedloom`，无需先安装；安装项目后也可以使用 `feedloom` 命令。`uv` 为可选工具。

### 安装

先设置临时目录。虚拟环境、pip 缓存和其他安装临时文件都放在 `$TMPDIR` 下，仓库目录不会创建虚拟环境：

```sh
: "${TMPDIR:?请先设置 TMPDIR}"
export XDG_CACHE_HOME="$TMPDIR/feedloom-cache"
export PIP_CACHE_DIR="$XDG_CACHE_HOME/pip"
export PYTHONPYCACHEPREFIX="$TMPDIR/feedloom-pycache"
feedloom_venv="$TMPDIR/feedloom-venv"
python3 -m venv "$feedloom_venv"
. "$feedloom_venv/bin/activate"
python3 -m pip install -e .
```

### 一键验证

内置冒烟命令会在临时目录中启动本地样例并检查订阅刷新、网页接口、OPML 和清单导出。它不需要 Playwright 或浏览器：

```sh
python3 -m feedloom smoke
```

### 一键启动本地演示

下面整段命令会在后台启动样例 RSS 服务，使用临时数据库添加并刷新样例订阅，显示订阅源状态，然后启动网页应用。复制整段到仓库根目录执行即可：

```sh
set -eu
: "${TMPDIR:?请先设置 TMPDIR}"
export PYTHONPYCACHEPREFIX="$TMPDIR/feedloom-pycache"
feedloom_demo_dir="$(mktemp -d "$TMPDIR/feedloom-demo.XXXXXX")"
feedloom_feed_pid=""
cleanup() {
  if [ -n "$feedloom_feed_pid" ]; then
    kill "$feedloom_feed_pid" 2>/dev/null || true
    wait "$feedloom_feed_pid" 2>/dev/null || true
  fi
  rm -rf "$feedloom_demo_dir"
}
trap cleanup EXIT INT TERM

export FEEDLOOM_DB="$feedloom_demo_dir/feedloom.json"
python3 -m http.server --bind 127.0.0.1 --directory examples 8766 &
feedloom_feed_pid="$!"
feed_url="http://127.0.0.1:8766/sample-feed.xml"
python3 -m feedloom add "$feed_url"
python3 -m feedloom update
python3 -m feedloom source-health list
python3 -m feedloom web
```

网页启动后在浏览器打开 <http://127.0.0.1:8000>。按 `Ctrl+C` 停止网页应用，脚本会同时停止样例 RSS 服务并删除临时数据库。

### 用本地样例启动

在仓库根目录打开两个终端。终端一启动样例 RSS 服务并保持运行：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples 8766
```

终端二创建独立的演示数据库，添加样例订阅、抓取文章并启动网页应用：

```sh
feedloom_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$feedloom_demo_dir/feedloom.json"
feed_url=http://127.0.0.1:8766/sample-feed.xml
python3 -m feedloom add "$feed_url"
python3 -m feedloom update
python3 -m feedloom health list
python3 -m feedloom health retry "$feed_url"
python3 -m feedloom web
```

在浏览器打开 <http://127.0.0.1:8000>，即可按来源或阅读状态浏览两篇样例文章。终端二按 `Ctrl+C` 可停止网页应用；终端一按 `Ctrl+C` 可停止 RSS 服务。演示后运行 `unset FEEDLOOM_DB` 可恢复默认数据位置。

### 下载并离线阅读所选文章

在网页「订阅文章」中逐篇勾选「加入离线阅读包」，或用「选择当前筛选结果」批量选择。选择会跨筛选保留，可在阅读包清单中用「上移」「下移」调整顺序。选择「保留摘要」或「跳过摘要」，填写书名后，点击「下载网页」生成单文件 `.html`，或点击「下载 EPUB」生成 `.epub`。

阅读包优先使用本地已保存的全文，其次使用已保存的订阅正文。只有订阅摘要的文章会标为「订阅摘要（非全文）」，可按设置保留或跳过。导出预览会列出可纳入的文章，以及因缺少内容或摘要设置而排除的文章。两种格式都只读取本地已保存内容。

已保存在本地的图片会嵌入阅读包，HTML 阅读包会为未保存的图片显示离线不可见提示并保留文字。导出不会补下载图片，也不打包外部音视频或嵌入页面；这些内容需联网查看原文。HTML 内含样式和已保存图片，可离线阅读。两种格式都保留可用的原文链接，访问原文需要联网。

断网后，已下载的 HTML 可直接用浏览器打开，EPUB 可用兼容的电子书阅读器打开。要继续从已有数据库制作阅读包，在仓库根目录执行以下命令，并将路径替换为此前使用的数据文件。

```sh
python3 -m feedloom --db "/实际路径/feedloom.json" web
```

使用默认数据位置时，可直接运行 `python3 -m feedloom web`。保持终端运行，在浏览器打开 <http://127.0.0.1:8000>，再选择文章并下载。若端口被占用，可在命令末尾添加 `--port 8001`，并打开 <http://127.0.0.1:8001>。

- 文章列表为空时，核对本次启动使用的数据文件路径，并点击「清除筛选」。
- 下载按钮不可用时，检查已选文章和预览中的排除原因。仅有摘要时可选择「保留摘要」。
- 下载失败时，先查看页面显示的错误，并确认启动网页应用的终端仍在运行，再重试。
- 正文或摘要缺失时，恢复联网后刷新订阅，或在文章阅读页点击「获取全文」，成功保存后重新选择并导出。

## 筛选文章并加入队列

也可以在命令行中查看文章。文章列表会显示每篇文章的 ID；后续队列和导出命令都使用该 ID。

```sh
python3 -m feedloom articles --status unread
python3 -m feedloom articles --search "本地软件"
python3 -m feedloom queue add --topic "本周待读" --note "稍后核对来源" <文章ID>
python3 -m feedloom queue list --topic "本周待读"
```

在网页中，可通过文章列表的关键词搜索，并组合来源、已读状态和队列状态筛选文章；队列状态可设为已加入队列或未加入队列。搜索结果会安全高亮标题中的匹配词，或显示摘要中的匹配上下文片段，并列出来源、日期和原文链接。文章列表 API 也支持组合这些筛选条件，例如 `GET /api/articles?q=...&feed=...&read=unread&queue=queued`；`queue` 可设为 `queued` 或 `not-queued`。从列表或文章详情可将文章加入稍后阅读。打开「稍后阅读」即可调整顺序、按主题查看，并从队列连续打开文章。

也可以从「订阅文章」列表打开文章阅读页。阅读页的范围取自打开前文章列表的当前筛选结果，包括订阅源、关键词、日期、阅读状态、已读统计周、标签和收藏筛选；阅读顺序沿用列表的「最新优先」「最早优先」或「标题排序」。点击「标为已读并读下一篇」会将当前文章标为已读，并按该顺序前往范围内下一篇未读文章，跳过已读文章。当前范围内没有下一篇未读文章时，阅读页会提示已读完；使用返回列表操作可回到打开阅读页前的文章列表。

调整队列顺序时，位置从 1 开始计数；完成阅读后可标记文章已读，或将其移出队列：

```sh
python3 -m feedloom queue move <文章ID> 1
python3 -m feedloom queue note <文章ID> "整理核心观点"
python3 -m feedloom queue read <文章ID>
python3 -m feedloom queue remove <文章ID>
```

`queue list` 会显示非空阅读笔记；可用 `queue note <文章ID> ""` 清除笔记。再次加入已有队列文章时，省略 `--note` 会保留原笔记。

### 屏蔽关键词

在网页的「关键词屏蔽」中可创建规则、设置适用订阅源，并在保存前预览受影响文章。关键词会匹配标题、摘要及本地已有的正文或已抓取全文；屏蔽规则不会为了匹配而额外抓取原文。当前规则不提供字段选择。规则命中后，文章会从普通文章列表和每日摘要中隐藏，但不会删除文章或改变已读状态；可在「已隐藏文章」中查看命中的规则并恢复显示。

也可用 `mute` 子命令在终端预览和管理规则。省略 `--feed` 时规则适用于所有订阅源；创建、编辑和启用前会显示匹配预览，并要求确认，`--yes` 可用于直接确认：

```sh
# 预览关键词在所有来源中的影响，再确认创建
python3 -m feedloom mute preview "限时优惠"
python3 -m feedloom mute create "限时优惠" --yes

# 仅作用于指定订阅源；用规则 ID 查看、编辑或切换规则
python3 -m feedloom mute create "招聘" --feed <订阅源ID> --yes
python3 -m feedloom mute list
python3 -m feedloom mute edit <规则ID> --keyword "实习" --yes
python3 -m feedloom mute disable <规则ID>
python3 -m feedloom mute enable <规则ID> --yes

# 查看被屏蔽文章，并按文章 ID 恢复其中一篇
python3 -m feedloom mute hidden
python3 -m feedloom mute restore <文章ID>
```

规则也会作用于已有文章。普通文章列表默认排除命中启用规则的文章；调整来源、搜索、日期、阅读状态、标签或收藏筛选不会显示被屏蔽文章。网页列表中的搜索是临时检索，可查找标题及本地可用摘要、正文；它与持久的关键词屏蔽规则相互独立。CLI 的 `articles` 列表同样默认排除被屏蔽文章；用 `mute hidden` 查看隐藏项。恢复显示只对该文章当前命中的规则添加例外，文章仍保留在本地。

## 收藏文章

先用 `articles` 查看文章 ID，再通过 `favorite` 子命令收藏、取消收藏或查看全部收藏文章：

```sh
python3 -m feedloom articles --search "本地软件"
python3 -m feedloom favorite add <文章ID>
python3 -m feedloom favorite list
python3 -m feedloom favorite remove <文章ID>
python3 -m feedloom articles --favorite --status unread --search "本地软件"
```

`favorite list` 会列出已收藏文章的 ID、标题、来源、可用日期和原文链接；可用其中的 ID 取消收藏。收藏和取消收藏都不会更改文章的已读状态。`articles --favorite` 只显示已收藏文章，还可与 `--feed`、`--search` 和 `--status` 组合筛选。在网页「订阅文章」列表中，收藏筛选可与来源、关键词、日期、阅读状态和标签筛选组合使用；文章卡片显示来源和日期，优先显示发布时间，缺失时显示抓取时间。点击文章标题可在新标签页打开原文。

## 清理旧未读文章

网页首页导航提供唯一的「清理旧未读」入口。选择订阅源和截止日期后，先预览符合条件的未读文章，再显式确认是否将其标记为已读。截止日期包含当天；筛选日期优先使用文章发布日期，发布日期缺失时回退到抓取日期。两种日期都缺失的文章会排除，预览会显示排除数量。仅预览或取消操作不会改变文章状态。

清理不会移除文章的收藏状态或稍后阅读队列条目；若文章已在队列中，其阅读状态会随文章更新。

## 生成每日阅读简报

使用 `digest` 将指定日期的本地文章整理成阅读摘要；默认只显示未读文章。通过 `--status` 可选择 `unread`（未读，默认）、`read`（已读）或 `all`（全部），并按发布时间从新到旧排列。通过 `--group-by source` 按订阅来源分组；也可选择 `topic`（默认，按主题分组）或 `tag`（按标签分组）：

```sh
python3 -m feedloom digest --date 2026-12-17 --all --group-by source
python3 -m feedloom digest --date 2026-12-17 --status unread --group-by source
python3 -m feedloom digest --date 2026-12-17 --status read --group-by source
python3 -m feedloom digest --date 2026-12-17 --status all --group-by source
```

省略 `--output` 时，Markdown 简报打印到终端；添加 `--output` 可保存为文件。每篇文章会显示来源、发布时间（缺失时回退到抓取时间）、阅读状态和原文链接。`--feed` 按订阅源 ID 筛选，`--tag` 按文章标签筛选，并可与日期和分组方式组合：

```sh
python3 -m feedloom digest --date 2026-12-17 --all --group-by source --output 每日阅读简报.md
python3 -m feedloom digest --date 2026-12-17 --all --group-by tag --feed <订阅源ID> --tag "本地软件" --output 本地软件简报.md
```

`--date` 使用 `YYYY-MM-DD` 格式，按文章发布日期筛选；没有可用发布日期时回退到抓取日期，两种日期都不可用的文章不匹配指定日期。这是文章的日期，与「阅读日历」中安排的计划阅读日期不同。所选日期没有符合筛选条件的文章时，简报会显示明确提示，例如「2026-12-17 没有符合条件的文章。」。

简报直接读取本地已有文章，不会自动刷新订阅或抓取原文，也不会改变文章的已读状态。摘要默认从本地已有摘要或正文提取；若配置了 `FEEDLOOM_SUMMARY_MODEL`，会尝试调用模型接口生成摘要，未成功生成的部分回退到本地摘录。

旧参数 `--all` 仍可使用，等同于 `--status all`。简报从本地已有文章生成，不要求在线摘要服务；默认从已有摘要或正文提取本地摘录。只有显式配置 `FEEDLOOM_SUMMARY_MODEL` 时才会尝试调用模型接口，未生成的部分回退到本地摘录。它与下方 `unread-digest` 的全部未读文章清单、`topic-digest` 的关键词近期简报用途不同。

仓库中的 [`examples/daily_digest/`](examples/daily_digest/) 提供两份脱敏 RSS 样例，覆盖两个来源和 2026-12-16、2026-12-17 两个发布日期。可在仓库根目录打开两个终端，先在终端一启动只服务这些样例的本地 HTTP 服务：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples/daily_digest 8767
```

终端二使用独立数据库添加并抓取样例源，再查看订阅源 ID 和文章 ID：

```sh
digest_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$digest_demo_dir/feedloom.json"
python3 -m feedloom add http://127.0.0.1:8767/engineering.xml
python3 -m feedloom add http://127.0.0.1:8767/product.xml
python3 -m feedloom update
python3 -m feedloom list
python3 -m feedloom articles --status all
```

从 `articles` 输出中选一篇文章 ID 标为已读；随后可对比只含未读文章的默认输出与通过 `--all` 包含全部文章的输出。将尖括号中的占位符替换为前面列出的实际 ID：

```sh
python3 -m feedloom article read <文章ID>
python3 -m feedloom digest --date 2026-12-17 --group-by source
python3 -m feedloom digest --date 2026-12-17 --all --group-by source
python3 -m feedloom digest --date 2026-12-17 --all --feed <订阅源ID>
python3 -m feedloom digest --date 2026-12-17 --all --output 每日阅读简报.md
python3 -m feedloom digest --date 2026-12-15 --all
```

省略 `--output` 的命令会把 Markdown 打印到终端；最后一条使用样例中没有的日期，可查看无匹配提示。演示结束后可在终端二运行 `unset FEEDLOOM_DB` 恢复默认数据位置，并在终端一按 `Ctrl+C` 停止样例服务。

## 查看未读文章清单

`unread-digest` 按订阅源分组列出当前所有未读文章，显示标题、可用的发布时间和原文链接；没有发布时间时显示抓取时间。默认将 Markdown 输出到终端，也可用 `--output` 保存为文件，并可用 `--feed` 限定订阅源 ID：

```sh
# 查看全部未读文章
python3 -m feedloom unread-digest

# 只查看指定订阅源，并保存 Markdown
python3 -m feedloom unread-digest --feed <订阅源ID> --output 未读文章.md
```

此清单直接使用本地文章数据，不调用外部摘要服务，也不会更改文章的已读状态。

## 查看关键词近期简报

`topic-digest` 根据关键词和回看天数，从本地已保存文章中生成 Markdown 专题简报。网页启动后，在首页导航中打开「近期关键词简报」，输入关键词和回看天数（默认 7 天），点击「生成简报」即可查看匹配文章。命令行的 `--days` 也默认回看 7 天；省略 `--output` 时将 Markdown 简报打印到终端：

```sh
python3 -m feedloom topic-digest "人工智能" --days 7
python3 -m feedloom topic-digest "人工智能" --days 7 --output 人工智能简报.md
```

简报包含匹配文章的标题、订阅源、日期、摘要和原文链接。所选时间范围内没有匹配文章时，网页会显示无匹配提示且不列出文章；命令行仍会生成包含无匹配提示的 Markdown。此功能仅使用本地文章数据，不需要外部模型或摘要服务，也不会更改文章的阅读状态。

## 安排阅读日期

除了「稍后阅读」队列，也可以将文章安排到具体日期。省略 `--date` 时使用当天日期；再次安排同一篇文章会更新其计划日期：

```sh
python3 -m feedloom calendar add <文章ID> --date 2026-12-20
python3 -m feedloom calendar list --date 2026-12-20
python3 -m feedloom calendar remove <文章ID>
```

网页首页的「阅读日历」入口可以按日期查看计划、安排未读文章或取消计划。

## 导出 Markdown

`queue export` 默认导出队列中的全部文章（已读和未读），并保留队列顺序；可按主题、阅读状态和发布日期筛选。不提供日期参数时不限制发布日期；提供日期参数时使用 `YYYY-MM-DD` 格式，范围包含起始和结束日期，依据文章的发布日期筛选。默认输出到终端，也可用 `--output` 保存到文件：

```sh
# 导出全部队列文章
python3 -m feedloom queue export --output 全部阅读清单.md

# 导出包含 2026-12-01 和 2026-12-31 的日期范围
python3 -m feedloom queue export --date-from 2026-12-01 --date-to 2026-12-31 --output 12月阅读清单.md

# 组合主题、未读状态和日期范围筛选
python3 -m feedloom queue export --topic "本周待读" --unread-only --date-from 2026-12-01 --date-to 2026-12-31 --output 本周待读.md
```

Markdown 按队列顺序列出文章，并在主题变化处添加主题标题；每篇文章依次列出来源、发布日期、摘要、原文链接、阅读笔记和阅读状态。缺少来源或发布日期时显示“未知”，无阅读笔记时省略笔记字段；摘要优先使用已保存摘要，没有摘要时使用正文，并将内容缩短至最多 360 个字符。摘要和正文均为空、原文链接缺失或格式无效时，会显示可读提示；已识别的重复文章也会给出提示，导出本身不会合并或删除文章。缺少主题时归入“未分类”，缺少标题时显示“（无标题）”。指定日期范围时，缺少或无法解析发布日期的文章不匹配该范围；若无文章符合条件，会输出“目前没有符合条件的文章。”。

导出仅使用本地保存的数据，不抓取原文，也不联网检查链接是否失效；格式有效的链接不代表原网页仍可访问，文档中会提示可按标题和来源查找失效链接对应的文章。阅读状态按文章当前状态显示为“已读”或“未读”；导出和筛选不会更改阅读状态、队列顺序或阅读笔记。

网页应用的「稍后阅读」和独立清单页均可下载同一份 Markdown 清单；日期导出表单会沿用当前已应用的主题和未读筛选。也可直接请求 `/queue.md` 下载 Markdown 附件：`topic` 指定主题，`unread=1` 只导出未读文章，`date_from` 和 `date_to` 设置含首尾日期的发布日期范围。

```text
http://127.0.0.1:8000/queue.md
http://127.0.0.1:8000/queue.md?topic=本周待读&unread=1&date_from=2026-12-01&date_to=2026-12-31
```

如果要从文章列表中自行挑选文章，可按 `articles` 输出中的 ID 指定顺序导出：

```sh
python3 -m feedloom reading-summary <文章ID1> <文章ID2> --output 选读文章.md
```

两种 Markdown 导出用途不同：`queue export` 按队列顺序导出稍后阅读文章，包含标题、来源、发布日期、摘要、原文链接和非空阅读笔记；`reading-summary` 按命令中给定的文章 ID 顺序导出标题、来源、日期和原文链接，不要求文章已加入队列。

网页的「稍后阅读」页也提供 Markdown 导出。邮件简报页可筛选并勾选文章，生成包含已保存摘要的邮件简报或选读 Markdown；这与命令行 `reading-summary` 的元数据清单不同。

## OPML 备份与迁移

在源实例中导出全部订阅，或只导出指定分组及其下级分组：

```sh
python3 -m feedloom opml export --output subscriptions.opml
python3 -m feedloom opml export --group "新闻" --output news-subscriptions.opml
python3 -m feedloom opml export --title "新闻订阅备份" --output news-subscriptions.opml
```

`--group` 也接受 `新闻 / 国际` 这样的分组路径；`--title` 设置 OPML 文档标题，默认是「Feedloom 订阅清单」；省略 `--output` 时，OPML 输出到终端。旧命令 `export-opml` 和 `import-opml` 仍可使用。

网页首页订阅管理栏提供真实的「导出范围」和「导出 OPML」入口：默认导出全部订阅；选择某个分组后，点击按钮即可下载 `feedloom-subscriptions.opml`。下载按钮调用 `/subscriptions.opml`；分组导出使用 `/subscriptions.opml?group=新闻`，并包含该分组及其下级分组。CI 冒烟会启动本地网页服务，实际请求全量和分组下载路由，并核对导出的订阅标题与地址。

OPML 用于在 Feedloom 和其他 RSS/Atom 阅读器之间迁移订阅。文件保存订阅标题、订阅地址、站点链接、订阅类型和分组。Feedloom 用 `新闻 / 国际` 这样的路径显示嵌套分组，导出时还原分组层级。要备份文章、已读状态、收藏、稍后阅读队列和阅读笔记，还需备份本地数据库文件。

仓库提供脱敏 portability 样例 `examples/opml_portability/subscriptions.opml`，包含中文标题、嵌套分组、RSS/Atom、重复项和无效项。运行 `python3 scripts/smoke_feedloom_opml.py` 可使用本地订阅服务，通过真实 CLI 验证 OPML 导入、抓取和导出往返。

### 导入订阅

将源阅读器导出的 `subscriptions.opml` 复制到目标实例，先预览，再确认导入。

```sh
python3 -m feedloom opml preview subscriptions.opml
python3 -m feedloom opml import subscriptions.opml
```

预览会区分可新增订阅、文件内重复、已存在和无效条目。`import` 会再次显示预览，在 `[y/N]` 提示处输入 `y` 即可添加有效的新订阅。确认后，终端会逐条显示订阅标题、地址、分组和导入结果。

自动化脚本可用 `--confirm` 直接确认，用 `--json` 获取最终结果。

```sh
python3 -m feedloom opml import subscriptions.opml --confirm --json
```

`added` 是新增数，`skipped` 包含已存在和文件内重复，`invalid` 是无法导入的条目数。`entries` 按文件顺序给出每条记录的标题 `title`、地址 `url`、分组 `category`、状态 `status` 和说明 `message`。状态包括 `added`、`existing`、`duplicate` 和 `invalid`。旧命令 `python3 -m feedloom import-opml subscriptions.opml --yes --json` 提供相同的结果。

在网页首页点击「导入 OPML」，选择 `.opml` 或 `.xml` 文件。核对预览并勾选需要新增的订阅，然后点击「确认导入所选订阅」。网页会打开「订阅文章」，并逐条显示「新增」「已存在」「重复」或「无法导入」及对应说明。未勾选的可新增条目计为「未选择」。

预览和导入均在本地完成。预览只读取文件和已有订阅，确认导入时才写入有效的新订阅。导入后运行 `python3 -m feedloom update`，或在网页上点击「更新订阅源」，即可抓取订阅源当前提供的文章。

### 用脱敏示例练习导入

脱敏示例包含中文标题、嵌套分组，以及 RSS 和 Atom 条目。示例使用保留域名 `example.invalid`，用于练习预览和导入。若要在导入后抓取文章，可使用下文的本地 RSS 示例。[查看脱敏 OPML 示例](examples/opml_import/subscriptions.opml)

在仓库根目录运行以下命令。先在临时数据库中添加一条已有订阅，再预览和导入示例。在 `[y/N]` 提示处输入 `y` 确认。

```sh
(
  opml_import_demo_dir=$(mktemp -d "${TMPDIR:-/tmp}/feedloom-opml-import.XXXXXX")
  trap 'rm -rf "$opml_import_demo_dir"' EXIT
  export FEEDLOOM_DB="$opml_import_demo_dir/feedloom.json"
  python3 -m feedloom add https://example.invalid/reading/atom.xml --title "演示预存订阅"
  python3 -m feedloom opml preview examples/opml_import/subscriptions.opml
  python3 -m feedloom opml import examples/opml_import/subscriptions.opml
  python3 -m feedloom list
)
```

确认后预期看到以下结果。

| 文件中的标题 | 导入结果 | 说明 |
| --- | --- | --- |
| 新订阅示例 | 新增 | 保存到 `示例订阅 / 技术` 分组 |
| 文件内重复示例 | 重复 | 地址与第一条相同 |
| 已有订阅示例 | 已存在 | 地址已订阅，订阅列表中的标题是「演示预存订阅」 |
| 无效订阅示例 | 无法导入 | 缺少 `xmlUrl` 地址 |

`list` 会列出「新订阅示例」和「演示预存订阅」两条订阅。

也可在另一个临时数据库中添加同一条已有订阅，再启动网页。

```sh
(
  opml_web_demo_dir=$(mktemp -d "${TMPDIR:-/tmp}/feedloom-opml-web.XXXXXX")
  trap 'rm -rf "$opml_web_demo_dir"' EXIT
  export FEEDLOOM_DB="$opml_web_demo_dir/feedloom.json"
  python3 -m feedloom add https://example.invalid/reading/atom.xml --title "演示预存订阅"
  python3 -m feedloom web
)
```

打开 <http://127.0.0.1:8000>，通过首页的「导入 OPML」选择 `examples/opml_import/subscriptions.opml`。核对预览中的四条记录，勾选「新订阅示例」，点击「确认导入所选订阅」，再核对上表的四种结果。

### 本地中文 OPML 示例

仓库中的 `examples/opml_export/subscriptions.opml` 使用 `http://127.0.0.1:8766/sample-feed.xml`，包含「本地示例 / 中文阅读」嵌套分组和中文订阅标题。先在仓库根目录启动本地 RSS 服务，命令如下。

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples 8766
```

在另一个终端使用独立数据库预览、确认导入并抓取本地文章，命令如下。

```sh
opml_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$opml_demo_dir/feedloom.json"
python3 -m feedloom opml preview examples/opml_export/subscriptions.opml
python3 -m feedloom opml import examples/opml_export/subscriptions.opml --confirm
python3 -m feedloom update
python3 -m feedloom list
```

导入后的订阅也可按全量或分组再次导出，检查标题、地址和分组层级，命令如下。

```sh
python3 -m feedloom opml export --output "$opml_demo_dir/exported.opml"
python3 -m feedloom opml export --group "本地示例 / 中文阅读" \
  --output "$opml_demo_dir/中文阅读.opml"
```

导入和导出使用本地文件，`update` 访问该地址获取文章。演示结束后运行 `unset FEEDLOOM_DB` 恢复默认数据库位置。

### 导入失败或没有文章时

先确认诊断命令与网页进程使用同一个数据库：沿用启动网页时的 `FEEDLOOM_DB`，或在子命令前指定同一个 `--db <路径>`。无需删除数据库或重复导入来重试抓取。

1. 预览失败时，按错误提示检查 OPML 文件格式及订阅地址，修正后重新预览；预览中查看无效项、重复项和可新增订阅数量，并确认已完成导入。
2. 导入成功仅表示订阅已保存。CLI 导入后执行 `python3 -m feedloom update`；网页导入后点击「更新订阅源」，若抓取失败可在「订阅源状态」查看错误并单独重试。
3. 文章列表为空时，打开「订阅文章」并清除来源、搜索、日期、阅读状态、标签和收藏等筛选，再用下列命令核对抓取状态、普通文章及被关键词屏蔽的文章：

   ```sh
   python3 -m feedloom health list
   python3 -m feedloom articles
   python3 -m feedloom mute hidden
   ```

抓取失败时按「订阅源状态与重试」中的 `health retry <订阅源网址或ID>` 重试；若来源请求成功但没有提供文章，重试不会恢复它未提供的历史内容。可先运行下文的本地导入回放，区分本地导入链路与具体来源的抓取问题，无须依赖公网订阅源验证。

## 其他功能

- 通过 `import-opml` 预览并导入 OPML 订阅，或用 `export-opml` 备份订阅清单。
- 通过 `brief` 将未读文章整理为每日简报，可导出 Markdown；也可生成按主题归类的未读摘要。
- 在网页中制作可离线打开的 HTML 阅读包或 EPUB；命令行 `epub` 也可按指定文章 ID 和顺序导出 EPUB。
- 在网页中收藏文章、查看阅读笔记，以及筛选、搜索和管理阅读状态。

## 订阅源状态与重试

### 检查订阅源状态

使用 `source-health list` 查看所有订阅源的状态、最近成功时间、最近尝试时间、连续失败次数、已收录文章总数和最近错误摘要。`source-health` 也可以写成别名 `health`。检测到重定向时，输出会附带候选新地址；订阅概览另外区分「最近成功获取」的篇数和「累计文章」数：

```sh
python3 -m feedloom source-health list
python3 -m feedloom source-health list --abnormal
# 等价的简写
python3 -m feedloom health list
```

`--abnormal` 只显示状态异常或有待确认重定向地址的订阅源。网页的「订阅源状态」页也支持切换到「仅显示异常订阅」并逐个重试。

### 状态结果含义

- `成功` 表示最近一次抓取成功，且距最近成功时间不足 7 天。
- `待抓取` 表示尚未成功抓取过，最近一次尝试也没有记录失败。
- `失败` 表示最近一次尝试失败。输出中的「待重试」表示需要再次执行抓取；如果最近成功时间也已超过 7 天，状态会同时显示「长期未更新」。
- `长期未更新` 表示距最近一次成功抓取已满 7 天。该状态会在下一次成功抓取后恢复为 `成功`。

### 重试单个订阅源

按订阅源网址或 ID 立即抓取单个来源，不会刷新其他来源：

```sh
python3 -m feedloom source-health retry <订阅源网址或 ID>
python3 -m feedloom source-health retry <订阅源网址或 ID> --timeout 5
```

成功时命令以退出码 0 结束，展示订阅源名称、更新最近成功时间并清除失败计数与错误摘要，同时列出本次抓取文章数和新增文章。失败时以退出码 1 结束，展示订阅源名称和失败原因，保留已有文章、已读状态、收藏及稍后阅读队列，只记录最近尝试时间、错误原因和连续失败次数。CLI 默认请求超时为 20 秒，可用 `--timeout` 调整；网页单源重试使用默认超时，并遵循相同的状态记录规则。

来源跳转到新地址时，CLI 会询问是否更新订阅地址，输入 `y`、`yes` 或 `是` 才会更新，其他输入会保留原地址；网页中点击「确认并更新地址」才会保存候选地址。

前文的一键演示也可用于手动验证。保持样例 RSS 服务运行，在另一个终端中沿用 `$feed_url` 和 `$FEEDLOOM_DB`。初次抓取后，`source-health list` 应显示 `成功`。停止 RSS 服务，再执行以下命令，预期会报告连接失败并以退出码 1 结束，同时异常列表显示该来源待重试：

```sh
python3 -m feedloom source-health retry "$feed_url"
python3 -m feedloom source-health list --abnormal
```

重新启动本地 RSS 服务后，再次重试并检查状态：

```sh
python3 -m feedloom source-health retry "$feed_url"
python3 -m feedloom source-health list
```

自动回放可运行 `python3 scripts/smoke_feed_health_retry.py`，无需 Playwright 或浏览器，覆盖范围见「数据与验证」。CLI/网页路由测试可运行 `python3 -m unittest discover -s tests -p 'test_source_health_smoke.py'`。

查看完整命令选项：

```sh
python3 -m feedloom --help
python3 -m feedloom queue --help
```

## 数据与验证

订阅、文章和阅读队列保存在本机 JSON 文件中。默认路径为 `${XDG_DATA_HOME:-~/.local/share}/feedloom/feedloom.json`；设置 `FEEDLOOM_DB`，或在子命令前添加全局 `--db <路径>`，可改用其他数据库文件。刷新订阅时，Feedloom 会访问对应的 RSS/Atom 地址。

GitHub Actions 使用 Python 3.12，并按以下顺序安装浏览器依赖、运行冒烟检查、功能测试、语法检查和 JavaScript 测试。网页浏览器冒烟依赖 Playwright 与 Chromium；本地复现 CI 时先将 `TMPDIR` 设为可写目录（例如 `export TMPDIR=$(mktemp -d)`），再运行：

```sh
python3 -m pip install playwright
python3 -m playwright install --with-deps chromium
python3 -m feedloom smoke
python3 scripts/smoke_feedloom_opml_export.py
python3 scripts/smoke_feedloom_opml_import.py
python3 scripts/smoke_feedloom_opml.py
python3 scripts/smoke_feedloom_reading_queue.py
python3 scripts/smoke_feedloom_offline_reading.py
python3 scripts/smoke_reading_list_markdown.py
python3 scripts/smoke_reading_list.py
python3 scripts/smoke_saved_articles.py
python3 scripts/smoke_saved_reading_list.py
python3 scripts/smoke_opml_transfer.py
python3 scripts/smoke_feed_import_ci_recovery.py
python3 scripts/smoke_opml_export.py
python3 scripts/smoke_unread_articles.py
python3 scripts/smoke_feed_health_retry.py
python3 scripts/smoke_feedloom_source_health.py
python3 scripts/smoke_topic_digest.py
python3 scripts/smoke_daily_reading_digest.py
python3 scripts/smoke_feedloom_daily_digest.py
python3 -m unittest discover -s tests -v
python3 -m compileall -q feedloom scripts tests examples/source_health
node --test tests/test_keyboard_reading.js tests/test_article_highlights_anchors.js
```

独立运行网页浏览器检查时，也可只安装 Playwright Python 包并复用本机已有的 Chromium；若浏览器不在默认位置，可通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定可执行文件。

要独立回放网页订阅导入、刷新、文章阅读及离线 HTML 下载，可按 CI 安装真实浏览器依赖后运行新增恢复烟测：

```sh
python3 -m pip install playwright
python3 -m playwright install --with-deps chromium
python3 scripts/smoke_feedloom_current_ci_recovery.py
```

脚本使用临时 RSS 服务、独立数据库和真实 Chromium；结束时输出网页运行地址及产物目录，并保留文章详情/下载完成截图、实际下载的 `offline-reading.html`、网页日志和状态快照。可传入 `--artifacts-dir <目录>` 指定产物位置。若本机已安装 Playwright 与其兼容的 Chromium，可省略浏览器安装命令。

独立验证 CLI 导入只需 Python 标准库。脚本使用真实的 `import-opml` 和 `opml import` 命令，在临时数据库导入上面的脱敏示例，核对四种逐条结果、订阅列表和中文分组，并确认重复导入时新增数量为零。

```sh
python3 scripts/smoke_feedloom_opml_import.py
```

要独立验证网页 OPML 导入与抓取链路，可运行：

```sh
python3 scripts/smoke_feed_import_ci_recovery.py
```

该脚本仅使用 Python 标准库，在 `127.0.0.1` 启动临时 RSS 服务与网页应用，使用独立临时数据库；检查首页导入控件，再通过真实 HTTP API 依次回放预览、确认导入、刷新和读取文章列表，并核对文章标题、链接及本地 RSS 请求。它不自动操作浏览器，不需要 Playwright，也不依赖公网；结束后清理临时服务与数据，不修改用户数据库。

要单独回放 OPML 订阅导入并查看截图和结果文件，可运行：

```sh
python3 -m pip install playwright
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chromium python3 scripts/smoke_opml_subscription_import.py
```

将 `/path/to/chromium` 替换为本机已安装的 Chromium 可执行文件；若 Playwright 自带浏览器版本与环境一致，也可直接运行：

```sh
python3 scripts/smoke_opml_subscription_import.py
```

脚本会在终端打印本次运行的产物目录；截图和结果文件保存在该目录。默认目录位于系统临时目录下，可通过 `TMPDIR` 指定临时目录。

要回放订阅抓取与文章阅读入口，可运行专用脚本。它会依次执行真实 CLI 添加和抓取本地 RSS、网页已读/未读筛选与状态持久化、旧未读预览和确认，以及阅读页跳过已读文章并继续阅读；临时数据库、RSS 服务和浏览器产物均放在 `$TMPDIR` 下：

```sh
python3 scripts/smoke_ci_recovery.py
```

该回放复用下面的独立冒烟脚本，不替代或跳过功能测试。网页阅读部分需要已安装的 Playwright Python 包和可用的 Chromium；可通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向已有浏览器。

`python3 scripts/smoke_clear_old_unread.py` 会启动本地 RSS 服务和网页应用，并使用 Chromium 端到端验证清理流程：取消不改变状态，确认只将旧未读标记为已读，较新文章和收藏保持不变。运行该脚本需要 Playwright Python 包和可用的 Chromium。

下一篇未读阅读页的冒烟脚本验证从筛选后的文章列表进入阅读、按列表排序继续阅读、末篇提示，以及返回原文章列表。

Markdown 清单脚本通过真实 CLI 和网页入口验证本地 RSS、队列重排、默认及发布日期范围导出、文件回读、导出前后状态和数据库内容不变，以及日期无匹配和空清单。

离线 HTML 阅读包烟测使用 `examples/offline_reading/` 中的本地 RSS、Atom 和中文正文样例，通过正式 `python3 -m feedloom … web` 入口启动应用。Chromium 从空数据库开始，通过网页导入并刷新订阅。重启后确认中文订阅正文已保存，再搜索、筛选并下载。缓存回归样例检查已保存全文优先、未缓存图片占位、仅摘要导出，以及跳过摘要后的中文空结果提示。

烟测核对导出前后的已读、收藏状态及数据库内容。随后停止应用和订阅源，在全新断网浏览器上下文中打开三个下载文件，检查中文正文、目录跳转、文章选择范围和链接净化，并确认外部请求数为零。

运行前需设置 `$TMPDIR`，在当前 Python 环境中预装 Playwright，并准备本机可用的 Chromium。包装脚本与底层烟测使用同一个 Python 解释器，运行时复用已有依赖和浏览器，依赖准备完成后可断网执行。在仓库根目录运行以下命令。

```sh
: "${TMPDIR:?请先设置 TMPDIR}"
python3 scripts/smoke_feedloom_offline_reading.py
```

若 `import playwright` 失败，请在联网时用运行烟测的同一解释器执行 `python3 -m pip install playwright`，完成后再重试。若提示浏览器缓存缺失或指定文件不可执行，请将 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 设为本机已有、可执行且与 Playwright 兼容的 Chromium 路径后重试。这些依赖用于浏览器烟测，已下载的阅读包可按上文直接打开。

包装脚本和底层烟测会在终端打印各自的产物目录，均位于 `$TMPDIR` 下。

- `feedloom-offline-reading-run-…/smoke.log` 保存完整烟测输出。浏览器查找等启动预检失败会直接显示在终端。
- `feedloom-offline-reading-…/` 保存下载的 `subscription-reading.html`、`summary-only.html` 和 `offline-reading.html`，以及截图、应用日志 `web.log`、浏览器错误 `browser-errors.json` 和离线请求记录 `offline-network-requests.json`。失败时可先查看 `smoke.log` 中的首个异常，再打开产物目录中已生成的截图和应用日志。

也可在已准备好环境时直接运行底层烟测。

```sh
: "${TMPDIR:?请先设置 TMPDIR}"
bash scripts/smoke_offline_reading.sh
```

中文订阅正文通过 RSS `content:encoded` 获取，与抓取原文网页的“获取全文”不同。正式入口仍拒绝私网/环回原文地址；`tests/test_fulltext_reading_smoke.py` 使用已有、仅限精确本地源的内部测试钩子，独立验证原文全文获取、保存、失败回退和重启离线阅读，不将该钩子当作正式启动方式。HTML 净化、缺图安全链接、无联网及数据库字节不变的测试位于 `tests/test_offline_reading.py`。

EPUB 导出由专用单元烟测验证，覆盖阅读包结构、章节顺序、中文内容、摘要跳过及网页下载接口；运行：

```sh
python3 -m unittest discover -s tests -p 'test_reading_epub_smoke.py' -v
```

要验证订阅源状态和单源重试，可运行以下冒烟脚本。它使用临时数据库和本地 HTTP RSS 服务，通过真实 CLI 与运行中的网页 HTTP API 回放成功 → HTTP 503 失败 → 恢复；检查状态、错误原因、异常筛选、单源重试不影响其他来源、恢复后新增文章和列表更新，以及失败、恢复和再次刷新后已有文章的 ID、已读时间与收藏保持不变。无需 Playwright 或浏览器：

```sh
python3 scripts/smoke_feedloom_source_health.py
python3 scripts/smoke_feed_health_retry.py
```

若要额外验证浏览器中的单源重试交互及稍后阅读队列保留，可运行下面的脚本；此脚本需要 Playwright Python 包和可用的 Chromium：

```sh
python3 scripts/smoke_source_retry.py
```
