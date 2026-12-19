# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器：抓取订阅文章，按来源、关键词和阅读状态筛选，再把想读的文章放进「稍后阅读」队列。队列可排序、连续阅读，并支持将全部文章或指定发布日期范围内的文章导出为带原文链接的 Markdown 阅读清单。

## 开始使用

需要 Python 3.11 或更高版本。项目没有第三方 Python 运行依赖；在仓库根目录可直接运行 `python3 -m feedloom`，无需先安装。若已安装项目，也可以使用 `feedloom` 命令。`uv` 为可选工具。

本地开发如需安装命令行入口，在仓库根目录创建并激活虚拟环境，再以可编辑模式安装：

```sh
python3 -m venv "${TMPDIR:-/tmp}/feedloom-venv"
. "${TMPDIR:-/tmp}/feedloom-venv/bin/activate"
python3 -m pip install -e .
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
feed_url=http://127.0.0.1:8766/sample-feed.xml
python3 -m feedloom add "$feed_url"
python3 -m feedloom update
python3 -m feedloom health list
python3 -m feedloom health retry "$feed_url"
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

在网页中，可通过文章列表的关键词搜索、来源和已读状态筛选文章，再从列表或文章详情加入稍后阅读。打开「稍后阅读」即可调整顺序、按主题查看，并从队列连续打开文章。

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

## 批量标记订阅源已读并撤销

CLI 可按订阅源查看未读和可撤销数量、批量标记未读文章，并撤销最近一次批量操作。使用与网页相同的数据库（`FEEDLOOM_DB` 或 `--db`），将占位符替换为订阅源 ID 或网址：

```sh
python3 -m feedloom feed status <订阅源ID或网址>
python3 -m feedloom feed mark-read <订阅源ID或网址>
python3 -m feedloom feed undo-read <订阅源ID或网址>
```

`mark-read` 会保存该订阅源最近一批变更的撤销凭据；`undo-read` 仅恢复仍符合该批次条件的文章，不覆盖之后独立发生的阅读状态变化。命令会显示变更数量和剩余未读数；订阅源不存在时会向标准错误输出「找不到该订阅源」并以状态码 `2` 退出。

## 生成每日阅读简报

使用 `digest --all` 将指定日期的本地文章整理为「每日阅读简报」，包含已读和未读文章。通过 `--group-by source` 按订阅来源分组；也可选择 `topic`（默认，按主题分组）或 `tag`（按标签分组）：

```sh
python3 -m feedloom digest --date 2026-12-17 --all --group-by source
```

省略 `--output` 时，Markdown 简报打印到终端；添加 `--output` 可保存为文件。`--feed` 按订阅源 ID 筛选，`--tag` 按文章标签筛选，并可与日期和分组方式组合：

```sh
python3 -m feedloom digest --date 2026-12-17 --all --group-by source --output 每日阅读简报.md
python3 -m feedloom digest --date 2026-12-17 --all --group-by tag --feed <订阅源ID> --tag "本地软件" --output 本地软件简报.md
```

`--date` 使用 `YYYY-MM-DD` 格式，按文章发布日期筛选；没有可用发布日期时回退到抓取日期，两种日期都不可用的文章不匹配指定日期。这是文章的日期，与「阅读日历」中安排的计划阅读日期不同。所选日期没有符合筛选条件的文章时，简报会显示明确提示，例如「2026-12-17 没有符合条件的文章。」。

简报直接读取本地已有文章，不会自动刷新订阅或抓取原文，也不会改变文章的已读状态。摘要默认从本地已有摘要或正文提取；若配置了 `FEEDLOOM_SUMMARY_MODEL`，会尝试调用模型接口生成摘要，未成功生成的部分回退到本地摘录。

不带 `--all` 时，`digest` 仍保留原有的未读摘要行为，只整理所选日期的未读文章，而不是包含已读文章的每日阅读简报。它与下方 `unread-digest` 的全部未读文章清单、`topic-digest` 的关键词近期简报用途不同。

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

网页导入使用首页顶部的「导入 OPML」按钮：选择 `.opml` 或 `.xml` 文件，核对预览中的有效订阅并勾选，再点击「确认导入所选订阅」。有新增订阅时，网页会自动尝试刷新并抓取文章；没有新增订阅时不会自动刷新，可点击「更新订阅源」。

将源实例导出的 `subscriptions.opml` 复制到目标实例后，先预览，再确认导入，最后抓取文章：

```sh
python3 -m feedloom opml preview subscriptions.opml
python3 -m feedloom opml import subscriptions.opml
python3 -m feedloom update
```

`preview` 只预览，不写入数据库；`import` 会再次显示预览，并在 `[y/N]` 提示中等待确认。预览会区分可新增订阅、文件内重复、当前已存在和无效项；导入只添加有效的新订阅，跳过重复与无效项，不覆盖已有订阅。无人值守时，将上面的 `import` 命令替换为以下命令即可，无须导入两次：

```sh
python3 -m feedloom opml import subscriptions.opml --confirm
```

OPML 保留订阅标题、RSS/Atom 订阅地址、站点链接、订阅类型和分组层级；嵌套分组在 Feedloom 中以 `新闻 / 国际` 这样的路径保存，导出时重建层级。它不包含文章内容、已读/未读状态、收藏、稍后阅读队列或阅读笔记，因此不是完整数据库备份。

导出、预览和 CLI 导入仅处理订阅清单，不联网；CLI 导入不会抓取文章。目标实例执行 `update` 后才会联网获取订阅源当前提供的文章，不能据此恢复源实例的完整文章历史或阅读状态。

### 导入失败或没有文章时

先确认诊断命令与网页进程使用同一个数据库：沿用启动网页时的 `FEEDLOOM_DB`，或在子命令前指定同一个 `--db <路径>`。无需删除数据库或重复导入来重试抓取。

1. 预览失败时，按错误提示检查 OPML 文件格式及订阅地址，修正后重新预览；预览中查看无效项、重复项和可新增订阅数量，并确认已完成导入。
2. 导入成功仅表示订阅已保存。CLI 导入后执行 `python3 -m feedloom update`；网页自动刷新失败时，可在「订阅源状态」查看错误并单独重试。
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

用 `health list` 查看每个订阅源的状态、最近成功时间、最近尝试时间、连续失败次数、已收录文章总数，以及最近错误摘要；检测到重定向时还会显示候选新地址。订阅概览另外区分「最近成功获取」的篇数和「累计文章」数。状态含义如下：`成功` 表示最近一次尝试未失败且距最近成功抓取不足 7 天；`待抓取` 表示还没有成功抓取记录且最近尝试未失败；`失败` 表示最近一次尝试未成功；`长期未更新` 表示距最近一次成功抓取已有 7 天或更久。失败会显示「待重试」；若上次成功也已久远，仍会同时提示长期未更新。`--abnormal` 会筛出待抓取、失败、长期未更新的来源，以及等待确认新地址的来源：

```sh
python3 -m feedloom health list
python3 -m feedloom health list --abnormal
```

可按订阅源网址或 ID 立即抓取单个来源，无须刷新其他来源。成功后会更新最近成功时间并清除失败计数和错误；失败会保留已有文章、已读状态、收藏及稍后阅读队列，只记录最近尝试、错误原因和连续失败次数。网页的「订阅源状态」页支持筛选异常来源并逐个重试；若来源跳转到新地址，CLI 会提示确认，输入 `y` 后才更新订阅地址；网页则可点「确认并更新地址」。

```sh
python3 -m feedloom health retry <订阅源网址或ID>
```

前文的本地样例可用于手动验证。保持终端一中的本地 RSS 服务运行，在终端二中沿用 `$feed_url` 和 `$FEEDLOOM_DB`：初次抓取后，`health list` 应显示成功；停止终端一的服务，再执行以下命令，预期会报告连接失败并以状态码 1 退出，同时异常列表显示该来源待重试：

```sh
python3 -m feedloom health retry "$feed_url"
python3 -m feedloom health list --abnormal
```

在终端一重新启动本地 RSS 服务后，在终端二再次重试并检查状态：

```sh
python3 -m feedloom health retry "$feed_url"
python3 -m feedloom health list
```

自动回放可运行 `python3 scripts/smoke_feed_health_retry.py`，无需 Playwright 或浏览器，覆盖范围见「数据与验证」。CLI/网页路由测试可运行 `python3 -m unittest discover -s tests -p 'test_source_health_smoke.py'`。

查看完整命令选项：

```sh
python3 -m feedloom --help
python3 -m feedloom queue --help
```

## 数据与验证

订阅、文章和阅读队列保存在本机 JSON 文件中。默认路径为 `${XDG_DATA_HOME:-~/.local/share}/feedloom/feedloom.json`；设置 `FEEDLOOM_DB`，或在子命令前添加全局 `--db <路径>`，可改用其他数据库文件。刷新订阅时，Feedloom 会访问对应的 RSS/Atom 地址。

运行内置冒烟检查验证本地样例；稍后阅读队列还有独立的端到端检查，会使用临时 RSS 服务、网页应用和数据库：

```sh
python3 -m feedloom smoke
python3 scripts/smoke_opml_export.py
python3 scripts/smoke_reading_queue.py
python3 scripts/smoke_next_unread.py
python3 scripts/smoke_reading_list_markdown.py
python3 scripts/smoke_clear_old_unread.py
python3 scripts/smoke_saved_reading_list.py
python3 scripts/smoke_daily_reading_digest.py
python3 -m unittest discover -s tests -p 'test_source_health_smoke.py'
```

订阅源批量已读及撤销的真实 CLI 回放使用临时数据库和本地 RSS 服务，依次验证读取订阅、未读状态、批量标记、撤销恢复、再次抓取后状态保持，以及缺失订阅源的错误提示；不会访问公网订阅源或修改用户数据库：

```sh
python3 scripts/smoke_feedloom_source_undo_recovery.py
```

要独立验证网页 OPML 导入与抓取链路，可运行：

```sh
python3 scripts/smoke_feed_import_ci_recovery.py
```

该脚本仅使用 Python 标准库，在 `127.0.0.1` 启动临时 RSS 服务与网页应用，使用独立临时数据库；检查首页导入控件，再通过真实 HTTP API 依次回放预览、确认导入、刷新和读取文章列表，并核对文章标题、链接及本地 RSS 请求。它不自动操作浏览器，不需要 Playwright，也不依赖公网；结束后清理临时服务与数据，不修改用户数据库。

要回放订阅抓取与文章阅读入口，可运行专用脚本。它会依次执行真实 CLI 添加和抓取本地 RSS、网页已读/未读筛选与状态持久化、旧未读预览和确认，以及阅读页跳过已读文章并继续阅读；临时数据库、RSS 服务和浏览器产物均放在 `$TMPDIR` 下：

```sh
python3 scripts/smoke_ci_recovery.py
```

该回放复用下面的独立冒烟脚本，不替代或跳过功能测试。网页阅读部分需要已安装的 Playwright Python 包和可用的 Chromium；可通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指向已有浏览器。

### CI 恢复记录

提交 `6142388` 的公开 CI 运行在“运行功能测试”步骤失败；在该提交上重放 `python3 -m unittest discover -s tests -p 'test_old_unread_web.py' -v`，网页旧未读预览和确认请求返回 HTTP 404。原因是网页已调用 `POST /api/old-unread/preview` 与 `POST /api/old-unread/confirm`，但服务端尚未注册对应路由。主线提交 `0278def` 补齐处理器后，同一组 3 项测试通过；当前 `scripts/smoke_ci_recovery.py` 还会通过真实 CLI、RSS 和网页回放订阅、旧未读处理与下一篇未读阅读流程。

### 订阅源批量已读撤销 CI 记录

官方 CI 首次失败为 [运行 #168](https://github.com/zhyzx35607/feedloom/actions/runs/50399913629)，故障提交 `64b64c14607c48055ba6b3b210e0120d64bcae30`（分支 `ai/auto-20261219-feedloom-source-read-undo`）的 job `155499400646` 在“运行功能测试”步骤失败。原始日志 `/data/factory-tmp/auto-20280211-feedloom-source-undo-recovery/failed-sha-unittest.log` 显示 `python3 -m unittest discover -s tests -v` 共运行 138 项、2 项报错：`test_undo_feed_mark_read_only_reverts_unchanged_batch_members` 和 `test_undo_feed_mark_read_skips_articles_that_became_shared` 均因 `Store.undo_feed_mark_read()` 只接受 `self, feed_id`，而测试按批次契约额外传入 `read_at` 与文章 ID 列表，触发 `TypeError: ... takes 2 positional arguments but 4 were given`。这属于撤销 API 与批次数据契约不一致，不是应跳过这些功能测试。

修复将批次撤销凭据持久化在订阅源状态中，并在撤销时仅恢复未被后续操作改变的文章；原有功能测试保留。此轮实际涉及 `feedloom/store.py`、`tests/test_article_read_status_store.py`、`feedloom/cli.py`、`scripts/smoke_feedloom_source_undo_recovery.py`、`.github/workflows/ci.yml` 和本 README。新增的 CLI 入口及 CI 冒烟脚本使用临时真实 RSS 数据验证读取、状态变化、撤销恢复、再次读取与错误提示；功能测试、语法检查和 JavaScript 测试均仍列在原工作流中。

最终功能代码 `head_sha` 与该 SHA 的官方 CI 结果将在推送后据实补录；本地验证会逐条执行 `.github/workflows/ci.yml` 的全部 `run` 命令，不以本地通过替代官方 CI 状态。

### 订阅导入 CI 复核记录

本次修复的是 CI 覆盖，不是订阅导入产品逻辑：网页 OPML 导入和文章列表接口已由 `b6de1a5` 引入；提交 `9f65e87` 已增加端到端脚本，但漏将它列入工作流。修复前在 `9f65e87` 手动运行 `python3 scripts/smoke_feed_import_ci_recovery.py` 退出 `0`，其日志为 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/feed-import-smoke.log`；同一版本的 `.github/workflows/ci.yml` 没有该命令，所以 CI 不会执行此检查。更早基线 `cdd34b2` 上运行相同命令退出 `2`，因为该基线还没有脚本（`can't open file ... No such file or directory`）；这只说明当时缺少检查脚本，**不是原始故障复现，也不代表产品导入失败**。原始输出和退出码分别在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/feed-import-smoke-before.log` 与 `feed-import-smoke-before.exit`。当前分支的实际覆盖修复为提交 `679864accf0a7977f6be4bc1a2935139bc487300`（当前 `HEAD`）：将 `python3 scripts/smoke_feed_import_ci_recovery.py` 纳入 CI，并使脚本输出脱敏 JSON；修复后手动执行该命令退出 `0`，完整输出和退出码分别在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/feed-import-smoke-after.log` 与 `feed-import-smoke-after.exit`。输出不含临时目录或动态端口：

```json
{"article_list": {"count": 1, "endpoint": "/api/articles", "links": ["https://example.test/articles/ci-recovery"], "titles": ["CI 恢复本地验证文章"]}, "feed_fixture": "loopback_http_rss", "formal_import_endpoint": "/api/opml/import", "imported_subscriptions": 1, "isolated_temporary_database": true, "refresh": {"new_articles": 1, "updated_subscriptions": 1}, "result": "passed", "rss_fixture_requests": 1, "web_import_controls": "present"}
```

回放使用独立临时数据库和 `127.0.0.1` 本地 HTTP RSS；它核验首页导入控件、`/api/opml/preview`、正式确认入口 `/api/opml/import`、刷新请求，以及真实 `/api/articles` 响应中的数量、标题和链接，不接触用户数据库或公网订阅源。此工作区将 `TMPDIR`、`TEMP` 设为 `/tmp` 后，对 `.github/workflows/ci.yml` 的 16 条原样 `run` 命令依序逐条执行，均退出 `0`；功能测试为 135 项通过。初次不覆写临时目录环境时，`smoke_saved_reading_list.py` 的 Chromium 因本机较长的 `TEMP` 路径报 `Socket path too long`，不是测试断言或产品失败；将临时目录设为 `/tmp` 后该命令及全工作流均通过。逐命令退出码和完整日志索引在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/ci-exact-tmp-short/results.tsv`，每条命令的完整输出为同目录 `01.log` 至 `16.log`。

与订阅导入覆盖缺口不同，原始 CI 红灯是[运行 50247032485](https://github.com/zhyzx35607/feedloom/actions/runs/50247032485)，对应故障提交 `1a54f7aeb0935dd119770037cd582c7a725c85b8`，失败 job 为[154973030991](https://github.com/zhyzx35607/feedloom/actions/runs/50247032485/job/154973030991)，失败步骤为“运行功能测试”。该步骤在 `.github/workflows/ci.yml` 中的原始失败命令是 `python3 -m unittest discover -s tests -v`；本机在故障提交上原样重放同一命令，137 项测试中有 5 个失败子断言，退出码为 `1`。完整重放日志及退出码记录在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/review-repro/ci-fault.log` 和 `ci-fault.exit`。具体失败用例为 `test_credentialed_links_are_not_exported`（4 个子断言：Markdown 原文链接意外包含凭证片段）和 `test_escapes_exported_metadata_and_omits_private_article_fields`（发布日期未输出，导致转义断言失败）；脱敏后的关键日志为 `AssertionError: '<凭证片段>' unexpectedly found in Markdown URL` 与 `AssertionError: '\#\# 注入日期' not found`。故障代码未过滤 URL userinfo，且未输出发布日期。随后在修复提交 `180a410e0c049038299edfc191a68ebfc495a3eb` 上执行完全相同的完整测试命令，140 项通过，退出码为 `0`；完整日志及退出码记录在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/review-repro/ci-fix.log` 和 `ci-fix.exit`。GitHub Actions 的原始运行/步骤日志可从上述 run/job 页面查看；本环境的日志下载 API 返回 `403 Must have admin rights to Repository`，因此本机重放日志与 API 错误响应分开保存。

Markdown 选读导出及安全测试来自独立提交线：失败运行的 `1a54f7a` 引入这部分逻辑/测试；实际修复提交是 `origin/pr-77` 上的 `180a410e0c049038299edfc191a68ebfc495a3eb`，它拒绝带 userinfo 的链接、输出经 Markdown 转义的发布日期，并同步修正真实入口冒烟校验及安全测试预期。此修复提交不在本分支祖先链中，本分支 `HEAD` `679864accf0a7977f6be4bc1a2935139bc487300` 不包含它，且本分支没有改动选读导出实现或安全测试；本分支提交仅补订阅导入与文章列表 CI 覆盖。此前对 `origin/pr-77` 的定向安全测试也通过 2 项、退出 `0`，记录在 `/data/factory-tmp/auto-20261218-feedloom-functional-ci-recovery/pr77-security-tests.log` 与 `pr77-security-tests.exit`。该 PR 将“纯文本摘要不得导出”的旧预期改为确认纯文本摘要按产品行为导出，并增加转义后的正向断言；仍断言正文、全文、HTML、生成摘要对象、笔记和阅读状态不泄漏，并保留脚本注入与 `javascript:` 链接拦截检查。此项是明确的导出策略/测试数据调整，不是删除上述私有字段及危险链接安全断言。

`python3 scripts/smoke_clear_old_unread.py` 会启动本地 RSS 服务和网页应用，并使用 Chromium 端到端验证清理流程：取消不改变状态，确认只将旧未读标记为已读，较新文章和收藏保持不变。运行该脚本需要 Playwright Python 包和可用的 Chromium。

下一篇未读阅读页的冒烟脚本验证从筛选后的文章列表进入阅读、按列表排序继续阅读、末篇提示，以及返回原文章列表。

Markdown 清单脚本通过真实 CLI 和网页入口验证本地 RSS、队列重排、默认及发布日期范围导出、文件回读、导出前后状态和数据库内容不变，以及日期无匹配和空清单。

要验证订阅源状态和单源重试，可运行以下冒烟脚本。它使用临时数据库和本地 HTTP RSS 服务，通过真实 CLI 与运行中的网页 HTTP API 回放成功 → HTTP 503 失败 → 恢复；检查状态、错误原因、异常筛选、单源重试不影响其他来源、恢复后新增文章和列表更新，以及失败、恢复和再次刷新后已有文章的 ID、已读时间与收藏保持不变。无需 Playwright 或浏览器：

```sh
python3 scripts/smoke_feed_health_retry.py
```

若要额外验证浏览器中的单源重试交互及稍后阅读队列保留，可运行下面的脚本；此脚本需要 Playwright Python 包和可用的 Chromium：

```sh
python3 scripts/smoke_source_retry.py
```
