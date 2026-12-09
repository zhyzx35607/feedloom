# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器，可抓取订阅文章、按来源浏览和搜索，并整理每日简报或可分享的专题简报。用户可以从网页文章列表将文章加入按主题组织的稍后阅读清单，筛选未读内容、标记已读或移除文章，并将清单导出为 Markdown。简报也可以导出为 Markdown；安装了本机语音合成工具时，还可以生成音频文件。

## 功能

- 添加、移除和更新 RSS/Atom 订阅源，订阅与文章保存在本机。
- 从 OPML 文件预览并确认批量导入 RSS/Atom 订阅，也可将现有订阅导出为 OPML，便于在阅读器之间迁移。
- 在简洁的网页界面中按来源阅读文章，并搜索标题和正文。
- 从文章列表或详情页将文章加入稍后阅读清单，按主题和未读状态筛选、标记已读或移除文章。
- 将阅读清单导出为 Markdown，包含文章标题、摘要和原文链接。
- 从已保存的文章生成简体中文每日简报，导出为 Markdown。
- 从文章列表挑选多篇文章，创建、编辑和预览专题简报；导出的简体中文 Markdown 包含文章标题、摘要、文章来源和原文链接。
- 可选调用本机语音合成引擎生成简报音频；Feedloom 不会把文章发送到在线语音服务。
- 提供本地样例端到端冒烟命令，验证 OPML 导入、重启读取与导出，以及网页清单操作和 Markdown 导出。

## 安装与快速开始

需要 Python 3.11 或更高版本，以及 [uv](https://docs.astral.sh/uv/)。

在仓库根目录执行：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv sync
uv run python -m feedloom add https://feeds.bbci.co.uk/news/world/rss.xml
uv run python -m feedloom update
uv run python -m feedloom list
uv run python -m feedloom brief --output 每日简报.md
```

启动网页阅读器：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom web
```

然后在浏览器打开 <http://127.0.0.1:8000>。网页可浏览订阅源和文章、搜索内容、更新订阅并生成简报，也可预览并确认导入 OPML、导出订阅清单，以及将文章加入稍后阅读清单，按主题整理并导出。

### 创建专题简报

在「订阅文章」列表中搜索并勾选要分享的文章，创建专题简报并填写标题。保存后可打开简报继续调整标题和所选文章，查看网页预览，并下载 Markdown 文件。导出内容包含各篇文章的标题、摘要、文章来源和可访问的原文链接，适合团队分享或留档。订阅源和文章需要先更新到本地，列表中才会显示可选内容。

移除订阅时，可传入添加时使用的订阅地址或列表中显示的标识：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom remove https://feeds.bbci.co.uk/news/world/rss.xml
```

## 导入与导出 OPML

导入前先预览文件中的订阅标题、地址和分类。预览不会修改本地订阅；确认后再加上 `--confirm`，Feedloom 会添加尚未订阅的地址并跳过重复项：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom opml import subscriptions.opml
uv run python -m feedloom opml import subscriptions.opml --confirm
```

导出当前全部订阅。指定 `-o` 可写入文件，省略时将 OPML 内容输出到终端：

```sh
uv run python -m feedloom opml export --output 我的订阅.opml
```

也可以在网页顶部选择「导入 OPML」，选取 `.opml` 或 `.xml` 文件后检查预览并勾选要添加的订阅，再选择「确认添加所选订阅」。重复地址会跳过并显示结果。选择「导出 OPML」可下载当前订阅清单。OPML 中的嵌套文件夹会作为订阅分类保留。

## 命令

所有命令均可通过 `uv run python -m feedloom` 运行；也可以在安装后使用项目提供的 `feedloom` 命令。

| 命令 | 用途 |
| --- | --- |
| `add <订阅地址>` | 添加 RSS/Atom 订阅源 |
| `remove <地址或标识>` | 移除订阅源 |
| `import-opml <文件> [--yes]` | 预览 OPML 中的订阅；确认后批量添加，`--yes`（或 `-y`）可跳过交互确认 |
| `export-opml [-o 文件]` | 导出订阅为 OPML；省略文件时输出到终端 |
| `update [地址或标识]` | 更新指定订阅源；省略参数时更新全部订阅 |
| `list` | 列出已保存的订阅源 |
| `opml import <文件>` | 预览 OPML 中的订阅；添加 `--confirm` 后确认导入新订阅 |
| `opml export [-o 文件]` | 导出订阅为 OPML；省略文件时输出到终端 |
| `articles [--feed 标识] [--search 关键词]` | 浏览文章，并按订阅源或关键词筛选 |
| `queue add <文章标识> [--topic 主题]` | 将文章加入稍后阅读清单 |
| `queue list [--topic 主题] [--unread-only]` | 按主题查看清单，可仅查看未读文章 |
| `queue read <文章标识>` | 将清单中的文章标记为已读 |
| `queue remove <文章标识>` | 从清单中移除文章 |
| `queue export [--topic 主题] [--unread-only] [-o 文件]` | 导出阅读清单 Markdown；省略文件时打印到终端 |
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

## OPML 订阅清单

从其他阅读器导出的 OPML 文件可先预览，再确认导入。命令会显示待添加的订阅；直接按提示确认，或用 `--yes` 在脚本中直接确认：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom import-opml 订阅.opml
uv run python -m feedloom import-opml 订阅.opml --yes
```

导出当前订阅清单，省略 `-o` 时会将 OPML 写到终端：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom export-opml -o Feedloom-订阅.opml
```

OPML 中的分组目录会保存为分类路径，导出时还原为目录层级。网页阅读器页首提供“导入 OPML”和“导出 OPML”入口：选择文件后可查看订阅名称、地址、分类及已存在项，再勾选并确认导入。运行 `uv run python -m feedloom web` 后即可使用。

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

订阅源和抓取的文章存放在本地数据文件中，默认位于用户数据目录下的 `feedloom/feedloom.json`（Linux 通常是 `~/.local/share/feedloom/feedloom.json`）。可通过 `FEEDLOOM_DB` 指定其他数据文件路径。更新订阅时，Feedloom 会直接请求对应的 RSS/Atom 地址；阅读和简报生成在本机完成。

网页服务默认只监听本机回环地址，不会自动向公网开放。若主动修改监听地址，应自行确保网络访问范围符合预期。

## 开发与验证

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv sync
uv run python -m feedloom smoke
uv run python -m unittest discover -s tests -v
```

`smoke` 使用本地样例订阅和临时数据文件，不依赖外部 RSS 服务。GitHub Actions 会运行精简的项目检查与功能验证。

## 常见问题

- **订阅更新失败：** 确认地址可访问且返回有效 RSS 或 Atom XML；网络故障或站点不可用时可稍后重试。
- **网页无法打开：** 确认启动命令仍在运行，并访问终端提示的主机和端口；默认地址为 `http://127.0.0.1:8000`。
- **没有生成音频：** 安装系统支持的语音合成程序，并确认该程序具有所需语言的语音。音频生成是可选功能。
