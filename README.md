# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器，可抓取订阅文章、按来源浏览和搜索，把未读文章整理为按主题归类的每日摘要，并生成可分享的简报。用户可以在全文阅读时选中文字保存为重点并添加备注，再到摘录页集中筛选和回看，或直接返回文章对应位置。用户也可以从网页文章列表将文章加入按主题组织的稍后阅读清单，筛选未读内容、标记已读或移除文章，并将清单导出为 Markdown。简报也可以导出为 Markdown；安装了本机语音合成工具时，还可以生成音频文件。

## 功能

- 添加、移除和更新 RSS/Atom 订阅源，订阅与文章保存在本机。
- 从 OPML 文件预览并确认批量导入 RSS/Atom 订阅，也可将现有订阅导出为 OPML，便于在阅读器之间迁移。
- 在简洁的网页界面中按来源阅读文章，并搜索标题和正文。
- 根据文章链接和可用标题识别重复文章，在阅读列表中显示重复来源数量；可查看各订阅来源及原文链接，并将重复项归并为一条阅读记录。
- 按订阅来源及标题或正文关键词自动添加标签，支持保存前预览、应用已有文章和按标签筛选。
- 在文章详情中手动获取可公开访问的网页正文，在 Feedloom 内切换查看订阅原文和提取全文；成功获取的正文保存在本地，可离线阅读并手动重新获取。
- 在全文阅读中选中文字保存为重点，可添加或修改个人备注、删除摘录；在「阅读摘录」页按关键词、来源、标签和时间范围筛选，点击摘录回到原文章位置。
- 从文章列表或详情页将文章加入稍后阅读清单，按主题和未读状态筛选、标记已读或移除文章。
- 将阅读清单导出为 Markdown，包含文章标题、摘要和原文链接。
- 把未读文章按主题整理为中文每日摘要，可按日期和订阅源筛选，直接打开原文或标记已读。
- 从已保存的文章生成简体中文每日简报，导出为 Markdown。
- 从文章列表挑选多篇文章，创建、编辑和预览专题简报；导出的简体中文 Markdown 包含文章标题、摘要、文章来源和原文链接。
- 从订阅文章中按日期和标签筛选并挑选内容，编辑邮件简报标题，预览、复制或下载 HTML 与纯文本；结果包含文章标题、来源和链接，可自行发送到任意邮件服务。
- 可选调用本机语音合成引擎生成简报音频；Feedloom 不会把文章发送到在线语音服务。
- 提供本地样例端到端冒烟命令，验证 OPML 导入、重启读取与导出，以及网页清单操作和 Markdown 导出。
- 通过本地 HTTP 文章源验证全文提取、排除导航与广告、保留失败摘要，以及重启后的离线阅读。

## 安装与快速开始

需要 Python 3.11 或更高版本，以及 [uv](https://docs.astral.sh/uv/)。尚未安装 uv 时，可先运行 `python3 -m pip install uv`。

在仓库根目录执行：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv sync
uv run python -m feedloom add https://feeds.bbci.co.uk/news/world/rss.xml
uv run python -m feedloom update
```

启动网页阅读器：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom web
```

浏览器打开 <http://127.0.0.1:8000> 即可查看订阅文章。网页可浏览订阅源和文章、搜索内容、更新订阅并生成每日摘要和简报，也可预览并确认导入 OPML、导出订阅清单。文章列表和展开的详情页均可将文章加入稍后阅读清单；清单支持按主题和未读状态筛选、标记已读、移除文章及导出 Markdown。

### 识别与归并重复文章

刷新订阅后，Feedloom 会根据文章链接和可用标题识别不同订阅源发布的同一篇文章，并在阅读列表中标出重复项及来源数量。打开重复文章详情可查看各订阅来源和对应的原文链接，也可将重复项归并为一条阅读记录。归并后会保留每个订阅来源的原文链接；只要其中一篇尚未读，归并后的记录仍保持未读。

### 每日阅读摘要

订阅源更新后，打开网页顶部的「每日摘要」即可查看尚未读过的文章。默认展示最近有未读文章的发布日期，也可按日期、订阅源和标签筛选。未提供发布日期的文章使用抓取日期。摘要按主题分组，每篇文章都有「查看原文」和「标记已读」操作；标记后会从未读摘要中移除，并同步稍后阅读清单中的已读状态。

未配置模型时，Feedloom 无需额外安装即可从已保存的文章摘要或正文提取句子，并结合已有标签、订阅分类与关键词整理主题。摘录保留原文语言，中文订阅可直接生成中文摘录。

也可以在命令行生成摘要，并按日期、订阅源或标签筛选：

```sh
uv run python -m feedloom digest
uv run python -m feedloom list
uv run python -m feedloom digest --date 2026-12-08 --feed "替换为 list 输出的订阅源标识" --output 每日摘要.md
uv run python -m feedloom digest --tag 科技
```

如需使用兼容 OpenAI Chat Completions 接口的模型，启动 Feedloom 前设置模型名、接口地址和密钥：

```sh
export FEEDLOOM_SUMMARY_MODEL="模型名称"
export FEEDLOOM_API_BASE="https://模型服务地址/v1"
export FEEDLOOM_API_KEY="模型服务密钥"
uv run python -m feedloom web
```

配置模型后，Feedloom 会将待摘要的文章内容发送到所配置的模型服务，生成简体中文摘要；主题分组仍结合已有标签、订阅分类与关键词整理。模型调用失败时会显示提示并使用本机摘录；清除 `FEEDLOOM_SUMMARY_MODEL` 即可恢复本机摘要。

`FEEDLOOM_API_BASE` 默认使用 `https://api.openai.com/v1`。使用无需认证的本地兼容服务时，可省略 `FEEDLOOM_API_KEY`。

### 自动分类规则

启动网页阅读器后打开「自动分类」。新建规则时，可选择订阅来源，填写关键词并选择匹配标题或正文，再指定要添加的标签。先预览当前条件查看已有文章的命中结果，再保存规则。选择具体来源时，关键词可留空以匹配该来源的全部文章；选择全部来源时需填写关键词。

已保存的规则可以预览命中、应用于已有文章、编辑、启用、停用或删除。将规则应用于已有文章只使用本地已保存的内容，不会重新抓取网页。启用规则后，后续订阅刷新会为匹配的新文章添加标签；停用后不再自动添加，已存在的标签会保留。文章列表可按标签筛选，规则添加标签时也会保留文章已有标签。

### 获取文章全文

打开订阅文章的「文章详情」，点击「获取全文」即可请求文章原文页面，并在 Feedloom 中阅读提取出的标题、段落和基础排版。文章详情保留原文链接，也可以在订阅原有内容与提取全文之间切换。获取成功的正文会保存到本地数据文件，应用重启或原站暂时不可用时仍可阅读；需要刷新时，可在详情中手动重新获取。

首版支持无需登录即可访问、且能够识别正文的公开网页。遇到登录要求、付费墙或无法识别的页面时，Feedloom 会说明无法获取并保留原订阅摘要，不会绕过访问限制。首版不下载或镜像文章中的远程图片及其他页面资源。

### 阅读重点与回看摘录

在「订阅文章」中展开文章详情并获取全文，然后切换到「阅读提取全文」。在正文中拖选要保留的文字，点击出现的「保存为重点」即可创建摘录；可在摘录卡片中通过「添加一句备注」或「编辑备注」补充、修改个人备注，也可点击「删除」移除摘录。保存内容会写入 Feedloom 本地数据，应用重启后仍可在网页顶部的「阅读摘录」入口查看。

「阅读摘录」页可按关键词搜索原文摘录与备注，并按订阅来源、文章标签和时间范围筛选。点击任意摘录会打开对应文章详情、切换到全文阅读并定位到已标记的文字，便于继续阅读上下文。全文和摘录共用本地数据文件。

### 创建专题简报

在「订阅文章」列表中搜索并勾选要分享的文章，创建专题简报并填写标题。保存后可打开简报继续调整标题和所选文章，查看网页预览，并下载 Markdown 文件。导出内容包含各篇文章的标题、摘要、文章来源和可访问的原文链接，适合团队分享或留档。订阅源和文章需要先更新到本地，列表中才会显示可选内容。

### 制作邮件简报

打开「订阅文章」，按发布日期和标签筛选文章，再勾选要放入邮件的内容。输入简报标题后即可生成邮件简报；页面提供 HTML 和纯文本预览，以及复制和下载入口。导出结果包含标题、文章来源和原文链接，下载后可按需修改并粘贴到邮件客户端或发送服务中。Feedloom 只负责生成文件，不要求绑定或配置邮件服务。

移除订阅时，可传入添加时使用的订阅地址或列表中显示的标识：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom remove https://feeds.bbci.co.uk/news/world/rss.xml
```

## 导入与导出 OPML

仓库提供了包含中文标题、真实 RSS 地址和多层分组的 [OPML 迁移示例](examples/opml_portability/subscriptions.opml)。在网页中点击「导入 OPML」并选择文件，即可查看订阅标题、地址和将保存的分类路径，勾选要导入的订阅后确认。嵌套分组会按完整路径保存为订阅分类，例如「新闻 / 国际」；Feedloom 按订阅地址识别已有订阅，在预览中标为已存在且不会重复创建。网页导入后会更新新订阅并抓取文章。

命令行可先预览，再确认导入；导入后运行 `update` 抓取文章：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom opml preview examples/opml_portability/subscriptions.opml
uv run python -m feedloom opml import examples/opml_portability/subscriptions.opml --yes
uv run python -m feedloom update
```

不指定分组时导出全部订阅。指定 `-o` 可写入文件，省略时将 OPML 内容输出到终端。使用 `--group` 可只导出该分组及其子分组，例如「新闻」会包含其下的「国际」和「科技」：

```sh
uv run python -m feedloom opml export --output 我的订阅.opml
uv run python -m feedloom opml export --group "新闻 / 科技" --output 科技订阅.opml
```

导出文件会保留订阅标题、RSS/Atom 地址、可用的网站地址和分组结构，可在另一份 Feedloom 数据目录中重新导入。网页顶部也提供 OPML 导入和导出入口；导入预览会显示每个订阅的分类映射及已有状态，确认时只添加勾选的订阅。导出时可选择全部订阅或某个分组，选择上级分组会一并导出其下级分组。

## 命令

所有命令均可通过 `uv run python -m feedloom` 运行；也可以在安装后使用项目提供的 `feedloom` 命令。

| 命令 | 用途 |
| --- | --- |
| `add <订阅地址>` | 添加 RSS/Atom 订阅源 |
| `remove <地址或标识>` | 移除订阅源 |
| `update [地址或标识]` | 更新指定订阅源；省略参数时更新全部订阅 |
| `list` | 列出已保存的订阅源 |
| `opml preview <文件>` | 预览 OPML 订阅、分组映射和已存在状态 |
| `opml import <文件> [--yes]` | 导入 OPML 中的订阅；已有地址会跳过 |
| `opml export [--group 分组] [-o 文件]` | 导出全部订阅或指定分组；省略文件时输出到终端 |
| `articles [--feed 标识] [--search 关键词]` | 浏览文章，并按订阅源或关键词筛选 |
| `queue add <文章标识> [--topic 主题]` | 将文章加入稍后阅读清单 |
| `queue list [--topic 主题] [--unread-only]` | 按主题查看清单，可仅查看未读文章 |
| `queue read <文章标识>` | 将清单中的文章标记为已读 |
| `queue remove <文章标识>` | 从清单中移除文章 |
| `queue export [--topic 主题] [--unread-only] [-o 文件]` | 导出阅读清单 Markdown；省略文件时打印到终端 |
| `digest [--date 日期] [--feed 标识] [--tag 标签] [-o 文件]` | 生成未读文章的中文摘要，可按日期、订阅源和标签筛选 |
| `brief --output <文件>` | 生成简报并导出为 Markdown |
| `brief --audio <文件>` | 在本机语音引擎可用时同时导出音频 |
| `web [--host 主机] [--port 端口]` | 启动网页阅读器，默认仅监听本机 `127.0.0.1:8000` |
| `smoke` | 使用本地样例验证 OPML 导入、重启读取、导出，以及简报和 Markdown 清单 |

例如，同时生成 Markdown 和音频：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom brief --output 每日简报.md --audio 每日简报.wav
```

音频依赖已安装并可用的本机语音合成程序，例如 Linux 上的 `espeak-ng` 或 `espeak`，以及 macOS 上的 `say`。具体可用语言和音频格式由本机引擎决定。未安装语音合成程序时，Markdown 导出仍可正常使用。

## 稍后阅读清单

先添加订阅源并抓取文章。`articles` 输出中的文章标识可用于后续清单操作：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom add https://feeds.bbci.co.uk/news/world/rss.xml
uv run python -m feedloom update
uv run python -m feedloom articles --search technology
```

将文章加入主题清单，查看该主题下的未读文章，并导出 Markdown：

```sh
uv run python -m feedloom queue add <文章标识> --topic "科技"
uv run python -m feedloom queue list --topic "科技" --unread-only
uv run python -m feedloom queue export --topic "科技" --unread-only --output 科技待读.md
```

需要时可运行 `uv run python -m feedloom queue read <文章标识>` 标记已读，或运行 `uv run python -m feedloom queue remove <文章标识>` 将文章移出清单。网页与命令行共用本地数据文件。网页文章列表和展开的文章详情均提供加入清单操作，顶部的「稍后阅读」导航可打开清单页，按主题或未读状态筛选、标记已读、移除及导出。

## 本地数据与隐私

订阅源和抓取的文章存放在本地数据文件中，默认位于用户数据目录下的 `feedloom/feedloom.json`（Linux 通常是 `~/.local/share/feedloom/feedloom.json`）。可通过 `FEEDLOOM_DB` 指定其他数据文件路径。更新订阅时，Feedloom 会直接请求对应的 RSS/Atom 地址。阅读、本机摘录与简报生成在本机完成；启用模型摘要时，文章内容会发送到所配置的模型接口。

网页服务默认只监听本机回环地址，不会自动向公网开放。若主动修改监听地址，应自行确保网络访问范围符合预期。

## 开发与验证

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv sync
uv run python -m feedloom smoke
uv run python -m unittest tests.test_fulltext_reading_smoke -v
uv run python -m unittest discover -s tests -v
uv run python -m compileall -q feedloom tests
```

`smoke` 使用本地样例订阅和临时数据文件，不依赖外部 RSS 服务。GitHub Actions 会运行精简的项目检查与功能验证。

验证摘录保存、应用重启后的读取、备注更新与筛选：

```sh
uv run python -m unittest discover -s tests -p 'test_reading_highlights.py' -v
```

仅验证每日摘要时，运行以下端到端测试。它会启动真实网页应用和本地示例订阅服务，导入订阅、抓取文章、生成摘要，验证日期与来源筛选、打开原文及标记已读。

```sh
uv run python -m unittest tests.test_reading_digest_smoke -v
```

## 常见问题

- **订阅更新失败：** 确认地址可访问且返回有效 RSS 或 Atom XML；网络故障或站点不可用时可稍后重试。
- **网页无法打开：** 确认启动命令仍在运行，并访问终端提示的主机和端口；默认地址为 `http://127.0.0.1:8000`。
- **没有生成音频：** 安装系统支持的语音合成程序，并确认该程序具有所需语言的语音。音频生成是可选功能。
