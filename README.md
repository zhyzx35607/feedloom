# Feedloom

Feedloom 是一款本机运行的 RSS/Atom 阅读器。它会抓取并保存订阅文章，提供网页阅读界面、筛选和搜索，并可将文章整理成每日摘要或简报。

## 功能

- 管理 RSS、Atom 和 OPML 订阅，查看来源抓取状态并重试失败的订阅。
- 在网页中搜索、筛选和阅读文章，管理已读状态、稍后阅读队列及阅读日历。
- 保存文章正文、摘录和阅读笔记，重启后仍可查看；支持导出 EPUB 离线阅读包。
- 按关键词关注文章，使用规则自动分类或屏蔽文章，并合并重复来源。
- 生成每日摘要、单篇文章摘要和邮件简报，可导出 Markdown、HTML 或纯文本。
- 可选生成双语阅读稿；可选使用本机语音合成生成音频。

## 安装

需要 Python 3.11 或更高版本和 [uv](https://docs.astral.sh/uv/)。获取项目代码后，在项目根目录运行：

```sh
uv sync --locked
```

## 快速开始

添加一个 RSS 订阅并抓取文章。可以将示例网址替换为任意 RSS/Atom 订阅地址：

```sh
uv run python -m feedloom add https://hnrss.org/frontpage
uv run python -m feedloom update
uv run python -m feedloom list
uv run python -m feedloom articles --limit 20
```

启动网页阅读器：

```sh
uv run python -m feedloom web
```

在浏览器打开 <http://127.0.0.1:8000>。进入「订阅文章」，展开文章的「文章详情」，可以在「在 Feedloom 中阅读」中阅读已保存内容，也可以点击「查看原文」打开文章来源。停止服务时，在运行命令的终端按 Ctrl+C。

网页默认监听 `127.0.0.1:8000`，也可指定监听地址和端口：

```sh
uv run python -m feedloom web --host 127.0.0.1 --port 8000
```

## 验证

运行本地端到端冒烟验证：

```sh
uv run python -m feedloom smoke
```

冒烟验证会在临时目录和本地样例服务中检查 OPML 导入导出、订阅抓取、网页阅读清单操作及 Markdown 导出，不需要手动启动样例服务。

运行与 CI 相同的完整检查需要 Python、uv 和 Node.js：

```sh
uv run python -m unittest discover -s tests -v
uv run python -m compileall -q feedloom tests
node --test tests/test_keyboard_reading.js tests/test_article_highlights_anchors.js
```

## 数据与配置

订阅源、文章和阅读数据默认保存在本机 JSON 文件中。Linux 默认路径为 `~/.local/share/feedloom/feedloom.json`。设置 `FEEDLOOM_DB` 可指定其他文件路径：

```sh
export FEEDLOOM_DB="$PWD/feedloom.json"
```

抓取会访问订阅源网址。每日摘要、文章摘要和双语阅读稿可连接兼容 OpenAI Chat Completions 的模型服务，使用 `FEEDLOOM_SUMMARY_MODEL` 或 `FEEDLOOM_TRANSLATION_MODEL` 指定模型，并可通过 `FEEDLOOM_API_BASE` 和 `FEEDLOOM_API_KEY` 配置接口。配置模型服务时，相关文章内容会发送到所配置的接口。语音合成是可选功能，使用本机安装的语音工具生成音频。

查看全部命令和选项：

```sh
uv run python -m feedloom --help
uv run python -m feedloom <命令> --help
```
