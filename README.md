# Feedloom

Feedloom 是一个本地运行的 RSS/Atom 阅读器，可抓取订阅文章、按来源浏览和搜索，把未读文章整理为按主题归类的每日摘要，并生成可分享的简报。用户可以在已保存的正文中选中文字添加笔记，再到「阅读笔记」页集中筛选和回看，或直接返回文章对应位置。感兴趣的文章可以从列表或详情页加入「稍后阅读」，在队列页调整顺序，再从第一篇连续读到最后一篇。文章、订阅、队列和笔记均保存在本机；安装了本机语音合成工具时，还可以生成音频文件。

## 功能

- 添加、移除和更新 RSS/Atom 订阅源，订阅与文章保存在本机。
- 查看订阅源健康状态、最近成功抓取时间、最近错误和连续失败次数；可筛选异常来源、单独重试，并在确认后更新 HTTP 重定向到的新地址。
- 从 OPML 文件预览并确认批量导入 RSS/Atom 订阅，也可将现有订阅导出为 OPML，便于在阅读器之间迁移。
- 在简洁的网页界面中按来源阅读文章，并搜索标题和正文。
- 在网页文章列表按已读或未读状态筛选，并直接将文章标记为已读或未读；命令行也可按状态筛选文章并更新阅读状态。
- 在文章列表或详情页收藏、取消收藏文章；命令行可添加、移除和列出收藏，网页文章列表可筛选为仅显示已收藏文章。
- 为已获取正文的单篇文章生成并保存简体中文摘要卡片，列出 3～5 条关键要点、适合人群和预计阅读时间；列表可快速查看摘要状态与内容，详情页可重新生成或删除，并保留原文入口。
- 从顶部「已保存筛选」创建、查看和管理命名筛选，按关键词、订阅源、标签和阅读状态查找文章；可打开结果文章并标记已读或未读。
- 从顶部「主题阅读」创建主题，填写以逗号分隔的关键词，选择匹配任一或全部关键词及多个订阅源；打开主题可查看跨源匹配文章、标题、摘要和正文中的命中证据，并标记已读、未读或收藏。更新订阅后，符合条件的新文章会自动加入主题结果。
- 设置标题关键词屏蔽规则，可作用于全部订阅或指定来源；保存前可预览已有命中，隐藏文章可在专门列表中查看并逐篇恢复。
- 设置关键词关注规则；新抓取文章的标题、订阅正文摘要、已有正文或作者命中后，会自动进入关注列表，并显示命中的规则。
- 根据文章链接或相同标题识别来自不同订阅源的重复文章，在阅读列表中标记来源数量；合并前可核对来源标题和原文链接，归并后保留所有来源及已有阅读状态。
- 按订阅来源及标题或正文关键词自动添加标签，支持保存前预览、应用已有文章和按标签筛选。
- 在文章详情中手动获取可公开访问的网页正文，在 Feedloom 内切换查看订阅原文和提取全文；成功获取的正文保存在本地，可离线阅读并手动重新获取。
- 在文章详情的全文阅读中将外文正文按段落翻译为中文，原文与译文对应显示；生成稿保存在本机，可在之后的阅读中再次打开。
- 在已保存正文中选中文字并添加短笔记；可编辑或删除笔记，在集中笔记页按关键词和文章筛选，点击摘录返回原文位置。若正文变化导致无法准确定位，原文摘录与笔记仍会保留并显示提示。
- 从筛选后的文章列表跨来源挑选文章，预览正文保存情况、设置书名并调整顺序，下载包含中文目录、作者、日期、文章来源与原文链接的单页 HTML 或 EPUB 阅读包。网页文件可在停止 Feedloom 后直接本地打开；缺少正文时可选择跳过文章或保留摘要，导出不会改变已读或收藏状态。
- 从文章列表或详情页将文章加入稍后阅读队列，调整阅读顺序，并在全文阅读中连续打开上一篇、下一篇或读完当前文章后继续。
- 从文章列表为文章安排指定阅读日期；可通过「阅读日历」导航按日期查看计划并直接打开文章，日历与文章列表共用已读状态。
- 在文章阅读页面用键盘切换队列文章、标记已读、收藏文章或加入稍后阅读；快捷键提示可随时打开，输入控件聚焦或正文有选中文字时不会执行阅读操作。
- 将阅读清单导出为 Markdown，包含文章标题、摘要和原文链接。
- 在文章列表中勾选多篇文章并导出 Markdown 阅读摘要，包含标题、来源、日期和原文链接；邮件简报页还可导出包含已保存摘要的选读 Markdown；也可通过命令行写入指定路径。
- 将当天未读文章整理为每日摘要，可按订阅源或标签分组、按日期筛选，并直接标记已读、加入稍后阅读或打开全文。
- 查看每周已读数量、当前未读积压、订阅来源分布和较上周的阅读变化；点击统计项可跳转到符合条件的文章列表。
- 从已保存的文章生成简体中文每日简报，导出为 Markdown。
- 从文章列表挑选多篇文章，创建、编辑和预览专题简报；导出的简体中文 Markdown 包含文章标题、摘要、文章来源和原文链接。
- 可从顶部「邮件简报」导航或文章列表进入简报流程，按日期、订阅源、标签和阅读状态筛选文章；文章列表和简报内容可分别排序。勾选文章并编辑标题后，可预览、复制或下载包含标题、摘要、来源和原文链接的 HTML 与纯文本。
- 可选调用本机语音合成引擎生成简报音频；Feedloom 不会把文章发送到在线语音服务。
- 提供本地样例端到端冒烟命令，验证订阅刷新、文章正文阅读、阅读日历、OPML 导入导出和阅读清单操作。
- 通过本地 HTTP 文章源验证全文提取、排除导航与广告、保留失败摘要，以及重启后的离线阅读。

## 安装与快速开始

冷机器需要 Python 3.11 或更高版本、可访问本机网页的浏览器，以及 Feedloom 源码。请从项目托管页面复制实际仓库地址（或下载并解压源码压缩包）；这里不预设仓库地址。项目没有第三方 Python 运行依赖，快速开始可直接从仓库运行 Feedloom，无需安装项目、`uv`、模型密钥或额外服务。开发检查直接使用 Python 和 Node.js，无需安装项目依赖；本节命令使用 POSIX shell。

使用 Git 获取源码时，将占位内容替换为项目托管页面提供的克隆地址，然后进入仓库根目录；若使用下载的压缩包，则解压后进入其中的仓库根目录。

```sh
git clone '<从项目托管页面复制的仓库地址>' feedloom
cd feedloom
```

在仓库根目录打开两个终端。终端一启动样例 RSS 服务，并保持运行：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples 8766
```

终端二创建独立的临时数据目录、添加样例订阅并启动网页阅读器：

```sh
feedloom_demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$feedloom_demo_dir/feedloom.json"
python3 -m feedloom add http://127.0.0.1:8766/sample-feed.xml
python3 -m feedloom web
```

1. 在浏览器打开 <http://127.0.0.1:8000>，点击顶部的「更新订阅源」。首次刷新会显示「更新完成：处理 1 个订阅源，新增 2 篇文章。」
2. 切换到「订阅文章」，找到《今天的阅读：让本地软件更简单》并展开「文章详情」。点击「阅读订阅内容」，即可在页面中看到「本文介绍如何用本地优先的方式整理每日信息。」
3. 点击顶部「邮件简报」，在文章列表勾选要整理的文章，再点「下载阅读摘要 Markdown」。浏览器会下载包含标题、来源、日期和原文链接的清单；如要导出已有订阅摘要，先填写选读摘要标题、点击「预览选中文章摘要 Markdown」，确认内容后再点预览下方的「下载 Markdown」。
4. 选读 Markdown 文件名为 `feedloom-selected-reading-digest.md`，会保存到浏览器设置的下载目录（若浏览器询问位置，可选演示目录）。内容按勾选顺序列出标题、来源、原文链接及本机已有的订阅摘要，不含日期字段；自定义标题会作为 Markdown 一级标题。该导出不会调用摘要生成服务，也不会改变阅读状态。
5. 如需将另一种阅读摘要写入指定文件路径，在第二个终端按 Ctrl+C 停止网页服务，再从本地文章列表提取两篇样例文章的标识并导出：

   ```sh
   article_ids=$(python3 -m feedloom articles | sed -n 's/^\[\([^]]*\)\].*/\1/p' | head -n 2)
   python3 -m feedloom reading-summary $article_ids --output "$feedloom_demo_dir/阅读摘要.md"
   cat "$feedloom_demo_dir/阅读摘要.md"
   ```

   命令会按输入顺序写入 Markdown；没有文章标识或目标路径不可写时，会显示中文错误提示。网页服务已停止，演示结束后在第一个终端按 Ctrl+C 停止样例 RSS 服务。在第二个终端运行 `unset FEEDLOOM_DB` 可恢复默认的数据文件位置，也可运行 `rm -r "$feedloom_demo_dir"` 删除本次演示数据。

添加自己的订阅时，用 `python3 -m feedloom add '订阅源网址'` 将地址保存到本地，再启动网页阅读器并点击「更新订阅源」。网页可浏览订阅源和文章、搜索内容、更新订阅并生成每日摘要和简报，也可预览并确认导入 OPML、导出订阅清单。文章列表和展开的详情页均可将文章加入或移出稍后阅读队列；队列页支持调整文章顺序、按主题和未读状态筛选、标记已读、移除文章及导出 Markdown。打开队列中的全文后，可按队列顺序阅读上一篇或下一篇，也可选择「读完并继续」标记当前文章已读并打开下一篇。

### 稍后阅读快速入口

在文章列表或详情页点击「加入稍后阅读」即可建立待读队列。打开顶部「稍后阅读」可按主题或未读状态筛选、调整顺序、标记已读、移除文章并导出 Markdown；打开全文后可以按队列顺序阅读上一篇、下一篇，或用「读完并继续」自动前进。命令行也支持同一份本地队列：

```sh
uv run python -m feedloom queue add <文章标识> --topic "科技"
uv run python -m feedloom queue list --topic "科技" --unread-only
uv run python -m feedloom queue move <文章标识> 1
uv run python -m feedloom queue read <文章标识>
uv run python -m feedloom queue remove <文章标识>
uv run python -m feedloom queue export --topic "科技" --unread-only --output 科技待读.md
```

网页和命令行共用本地数据文件，重启后队列顺序和阅读状态仍会保留。

### 查看订阅源状态并重试

打开网页顶部的「订阅源状态」页面，可查看每个来源的最近成功抓取时间、最近成功获取的文章数、最近尝试时间、连续失败次数和最近错误摘要。网页侧栏和命令行订阅列表也会显示最近成功时间、最近成功获取数及最近失败状态，便于快速检查所有订阅。列表中的累计文章数是该来源当前已保存文章的总数，不是最近一次抓取量。页面标明「成功」「失败」「待抓取」和「长期未更新」状态；从未成功抓取的来源显示为「待抓取」，最近一次成功抓取距今满 7 天的来源会标记为「长期未更新」。可切换异常来源筛选，集中查看抓取失败或长期未更新的订阅。最近一次抓取失败时，页面记录错误摘要和连续失败次数，但保留上次成功时间和已保存文章，便于定位地址不可用或返回内容无效等问题。

点击来源旁的「立即重试」即可单独抓取该来源。结果区会显示本次抓取是否成功和本次新增文章数量及文章链接；本次抓取量与来源状态列表中的已保存文章总数是不同口径。点击新增文章可打开对应原文，也可选择跳转到该来源的订阅文章列表。若 HTTP 重定向把订阅请求带到其他地址，页面会显示成功响应的候选新地址。Feedloom 保留当前订阅地址，只有点击确认更新后才会将候选地址保存为新地址，之后的抓取才会使用它。

也可在命令行查看全部来源或重试某个来源：

```sh
uv run python -m feedloom list
uv run python -m feedloom source-health list
uv run python -m feedloom source-health list --abnormal
uv run python -m feedloom source-health retry <订阅源网址或标识>
```

下面的本地示例使用仓库自带 RSS 文件和一个暂不存在的文件地址，演示抓取失败、查看错误，以及修复地址对应文件后重试并入库。先在仓库根目录准备本地样例目录：

```sh
mkdir -p .feedloom-health-demo
cp examples/sample-feed.xml .feedloom-health-demo/healthy.xml
```

在第一个终端启动本地静态文件服务：

```sh
python3 -m http.server --bind 127.0.0.1 --directory .feedloom-health-demo 8765
```

在第二个终端添加一个正常来源和一个会返回 404 的来源，然后运行抓取并查看健康状态：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv sync
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json add http://127.0.0.1:8765/healthy.xml --title "本地正常示例"
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json add http://127.0.0.1:8765/retry.xml --title "本地待修复示例"
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json update
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json source-health list
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json web
```

浏览器打开 <http://127.0.0.1:8000>，确认「本地待修复示例」显示失败及 404 错误。保持本地文件服务运行，在第三个终端把示例 RSS 放到失败地址，并替换文章链接，避免与正常来源中的样例文章重复：

```sh
sed 's#example.com#retry.example#g' examples/sample-feed.xml > .feedloom-health-demo/retry.xml
```

回到网页点击该来源的「立即重试」，或在第三个终端运行以下命令：

```sh
uv run python -m feedloom --db .feedloom-health-demo/feedloom.json source-health retry http://127.0.0.1:8765/retry.xml
```

成功后结果会显示新增文章，文章会保存到本地阅读列表，可从结果中的文章链接打开。演示结束后停止本地文件服务并删除 `.feedloom-health-demo` 目录。
已经安装 uv 时，也可以直接用一条命令安装项目依赖并启动：

```sh
UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv" uv run python -m feedloom web
```

### 导出离线阅读包（网页或 EPUB）

1. 打开「订阅文章」，使用关键词、订阅源、标签或阅读状态筛选文章。勾选文章旁的「加入离线阅读包」，或在「制作离线阅读包」面板点击「选择当前筛选结果」，加入当前显示的筛选结果。已选文章会跨筛选、跨订阅源保留，可以把不同来源的文章合并为一份阅读包。
2. 在面板预览预计纳入的文章、正文保存情况和跳过原因，编辑阅读包书名，并选择「保留摘要」或「跳过摘要」。默认保留摘要。
3. 使用「上移」「下移」调整文章顺序，或移除文章，再点击「下载网页」。浏览器会下载一个 `.html` 文件，标题、目录和正文顺序与面板设置一致，不需要同时保存其他文件。
4. 停止 Feedloom 和 RSS 服务后，双击下载的文件，或用浏览器的「打开文件」从本地打开。点击中文目录跳转到正文，再用「返回目录」继续选择文章。关闭网络、关闭浏览器后重新打开，仍可阅读已导出的内容。
5. 如需电子书格式，保留相同选文、书名、顺序和摘要设置，点击原有的「下载 EPUB」，再用 Calibre、Thorium Reader 或其他支持 EPUB 的阅读器打开。

两种导出都只读取本机已有数据，优先使用已保存全文，其次使用订阅正文。选择「保留摘要」时，仅有订阅摘要的文章会明确标注「摘要」，网页中还会说明这不是全文。选择「跳过摘要」时，这些文章会被跳过。没有已保存正文或摘要的文章始终跳过，预览会列出原因；若没有可导出的内容，页面会提示，而不会生成空阅读包。导出不会为了补齐内容重新抓取网页，也不会修改文章的已读、未读或收藏状态。

每篇包含标题、作者、发布时间、文章来源和原文链接。缺少作者或日期时会显示相应说明。正文中可用的本地图片会内嵌到网页或随 EPUB 打包；未保存在本地的图片会显示提示，其余文字照常导出。网页的样式已内嵌，不依赖远程 JavaScript、CSS、字体或图片服务，也不需要 Feedloom 继续运行。原文链接保留作回看入口，访问原网站仍需联网；离线阅读和目录跳转不依赖这些链接。

#### 使用本地 RSS 样例验证网页离线阅读

以下样例包含两个订阅来源、三篇文章，分别演示订阅正文、只有摘要和没有可用内容；不会请求外部 RSS 服务。在仓库根目录的第一个终端复制以下命令，记下输出的演示目录，并保持本地 RSS 服务运行：

```sh
feedloom_offline_dir=$(mktemp -d "${TMPDIR:-/tmp}/feedloom-offline-demo.XXXXXX")
printf '演示目录：%s\n' "$feedloom_offline_dir"
cat > "$feedloom_offline_dir/body.xml" <<'RSS'
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>本地正文来源</title>
    <link>https://example.com/</link>
    <description>验证已保存的订阅正文</description>
    <item>
      <title>本地正文样例</title>
      <link>https://example.com/offline-body</link>
      <description>这只是正文的简短介绍。</description>
      <content:encoded><![CDATA[<p>这是已保存的中文订阅正文。停止 Feedloom 和 RSS 服务后，下载的网页仍应显示这段内容。</p>]]></content:encoded>
      <author>样例作者甲</author>
      <pubDate>Mon, 14 Dec 2026 09:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
RSS
cat > "$feedloom_offline_dir/summary.xml" <<'RSS'
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>本地摘要来源</title>
    <link>https://example.com/</link>
    <description>验证保留摘要与跳过空文章</description>
    <item>
      <title>仅有摘要样例</title>
      <link>https://example.com/offline-summary</link>
      <description>这篇文章只有订阅摘要，不能当作全文。</description>
      <author>样例作者乙</author>
      <pubDate>Mon, 14 Dec 2026 08:00:00 GMT</pubDate>
    </item>
    <item>
      <title>无正文样例</title>
      <link>https://example.com/offline-empty</link>
    </item>
  </channel>
</rss>
RSS
python3 -m http.server --bind 127.0.0.1 --directory "$feedloom_offline_dir" 8767
```

在第二个终端将第一行替换为实际演示目录，再导入两个本地 RSS 地址、抓取文章并启动独立的演示阅读器：

```sh
feedloom_offline_dir='/替换为第一个终端输出的演示目录'
export FEEDLOOM_DB="$feedloom_offline_dir/feedloom.json"
python3 -m feedloom add http://127.0.0.1:8767/body.xml
python3 -m feedloom add http://127.0.0.1:8767/summary.xml
python3 -m feedloom update
python3 -m feedloom web --port 8001
```

1. 在浏览器打开 <http://127.0.0.1:8001>，进入「订阅文章」。两次添加订阅后，更新应从两个来源新增三篇文章。
2. 分别按「本地正文来源」和「本地摘要来源」筛选，将三篇样例加入离线阅读包；切换来源时已选文章应保留。记录文章的已读和收藏状态。
3. 修改书名，用「上移」「下移」将摘要样例放到正文样例之前，选择「保留摘要」并下载网页。预览应纳入两篇、跳过「无正文样例」；再选择「跳过摘要」下载另一份网页，此时只纳入正文样例。
4. 在两个终端分别按 Ctrl+C，停止 Feedloom 和本地 RSS 服务。断开网络后从本地打开两份 `.html` 文件，核对目录顺序、中文正文、来源、作者、日期和原文链接。保留摘要的文件应明确说明摘要并非全文，另一份不应包含摘要文章。样例中的原文链接是演示地址，本地阅读不需要访问它们。
5. 用相同的 `FEEDLOOM_DB` 重新启动 Feedloom，确认已读和收藏状态没有因选文、调整顺序或下载而变化。演示结束后停止服务，运行 `unset FEEDLOOM_DB`；确认不再需要演示数据后，可删除临时演示目录。

### 识别与归并重复文章

运行 `uv run python -m feedloom update` 或在网页中点击「更新订阅」后，Feedloom 会识别不同订阅源发布的重复文章：文章链接相同（忽略常见跟踪参数），或标题相同且来自不同订阅源时，会归入同一组。阅读列表中的「重复 · N 个来源」标记显示关联的订阅源数量；标题匹配要求一致，不会仅凭相似措辞自动合并。

在列表中展开文章详情，再打开「重复文章 · N 个订阅来源」，即可先预览将归并的来源、各自标题和原文链接；选择「打开原文」可逐一核对文章来源。确认后点击「归并到一条阅读记录」，阅读列表会只保留一篇文章，详情中仍可查看并打开全部来源。归并会保留已有阅读状态：只要其中一篇尚未读，归并后的文章就保持未读；全部已读时则保持已读。归并后的文章和来源链接保存在本机数据中，重启 Feedloom 后仍可从详情查看；来源统计也会继续计入各自订阅源。归并后新加入的订阅源若出现匹配文章，列表会再次标记该组，可继续将新来源归并到现有阅读记录。

可以用仓库中的端到端冒烟验证实跑本地 RSS 源导入、刷新、列表标记、归并、未读状态和原文回看：

```sh
uv run python -m unittest tests.test_duplicate_articles_smoke -v
```

也可从仓库根目录直接运行独立冒烟脚本：

```sh
python scripts/smoke_cross_feed_dedup.py
```

脚本会在本机启动临时 RSS 服务和真实 Feedloom 网页服务，并使用临时数据文件；无需公网订阅源、模型密钥或手动打开浏览器，也不会修改现有 Feedloom 数据。它通过网页服务导入并刷新两个本地 RSS 来源，检查重复标记、展开数据中的来源名称与原文链接，确认链接可访问且非重复文章仍单独显示；同时核对阅读列表提供来源展开和原文入口。完成后会清理临时服务和数据。实际归并、重启持久性及后续新增来源的验证由重复文章功能测试覆盖。

### 每日阅读摘要

订阅源更新后，打开网页顶部的「每日摘要」即可查看当天未读文章。默认日期为今天；文章没有发布日期时使用抓取日期。可切换日期查看历史未读文章，按订阅源或标签筛选，并将文章切换为按订阅源或标签分组，快速浏览不同来源或主题的更新。

每篇摘要都显示标题、精简摘要和来源，并提供阅读操作：标记已读、加入稍后阅读队列，或打开全文阅读。全文尚未保存时可从文章详情获取；原文链接也可直接打开。标记已读后，文章会立即从当前未读摘要中移除，剩余未读数量随之更新；阅读状态和稍后阅读队列会保存到本机数据文件，重启后仍然有效。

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

### 每周阅读统计

启动网页阅读器后，点击顶部的「阅读统计」即可查看订阅阅读进度。使用周选择器切换统计周，页面会显示该周已读文章数量、较前一周的已读数量变化、当前未读积压，以及按订阅来源汇总的已读和未读数量。

点击本周或上周已读数量，可在「订阅文章」中按对应周查看文章；点击未读积压可查看当前所有未读文章。来源分布中的已读数量按当前统计周和订阅来源筛选，未读数量则按来源筛选当前未读文章。统计周使用 UTC 时间，从所选周周一 00:00（含）计算至下周一 00:00（不含），已读文章按阅读时间归周。合并的重复文章在总数中只计一篇，在来源分布中则分别计入其关联的各个订阅来源。未读积压反映当前仍未读的文章，不按所选周回溯。

### 保存文章筛选

打开顶部导航的「已保存筛选」，在页面中创建筛选并填写名称，再设置关键词、订阅源、标签和阅读状态后保存。选择已保存的筛选即可查看符合条件的文章，也可编辑名称和筛选条件或删除筛选。结果中可打开文章并标记已读或未读。筛选条件与文章阅读状态保存在本机，重启 Feedloom 后仍可使用。

### 关键词主题阅读

在顶部导航打开「主题阅读」，点击「新建主题」，填写主题名称和以逗号分隔的一个或多个关键词，选择匹配「任一关键词」或「全部关键词」，再选择一个或多个订阅源并保存。点击主题名称即可查看来自所选订阅源的匹配文章。结果会显示关键词在文章标题、摘要或正文中的命中证据，方便核对。

主题保存的是筛选条件，不是固定文章清单。更新订阅源后，符合关键词和订阅源条件的新文章会自动出现在主题结果中。可打开文章阅读、标记已读或未读，也可收藏；这些阅读与收藏状态和「订阅文章」共用，并保存在本机数据中。

### 自动分类规则

启动网页阅读器后打开「自动分类」。新建规则时，可选择订阅来源，填写关键词并选择匹配标题或正文，再指定要添加的标签。先预览当前条件查看已有文章的命中结果，再保存规则。选择具体来源时，关键词可留空以匹配该来源的全部文章；选择全部来源时需填写关键词。

已保存的规则可以预览命中、应用于已有文章、编辑、启用、停用或删除。将规则应用于已有文章只使用本地已保存的内容，不会重新抓取网页。启用规则后，后续订阅刷新会为匹配的新文章添加标签；停用后不再自动添加，已存在的标签会保留。文章列表可按标签筛选，规则添加标签时也会保留文章已有标签。

### 关键词关注规则

如果只想集中查看某些主题、公司或作者的新文章，可在网页顶部打开「关键词关注」，再进入「关键词规则」新建规则并填写名称和关键词。Feedloom 在订阅更新、文章入库时检查标题、RSS/Atom 中已有的正文摘要、已有正文和作者；命中任一启用规则的文章会自动进入「关注列表」，列表会显示命中的规则，并可直接打开文章阅读。该流程只使用抓取到的文章内容，不会为匹配规则额外访问原文网页。

规则可随时编辑或停用。停用规则后，后续抓取不会再因它添加关注命中；已经进入关注列表的文章仍会保留，方便回看。命令行也可以创建、查看、编辑和停用规则，并查看关注列表：

```sh
uv run python -m feedloom keyword create "Python 发布" "Python"
uv run python -m feedloom keyword list
uv run python -m feedloom keyword edit <规则标识> --name "Python 更新" --keyword "Python"
uv run python -m feedloom keyword disable <规则标识>
uv run python -m feedloom watch
```

### 按标题关键词屏蔽文章

启动网页阅读器后打开「关键词屏蔽」，新建规则并填写标题关键词，再选择作用于全部订阅或某个订阅来源。保存前先预览命中的已有文章，列表会显示每篇文章的标题、来源和将其隐藏的规则；确认后保存即可。规则启用时，已有文章和之后抓取到的文章都会使用相同的标题匹配条件，命中内容会从常规文章列表中隐藏。来源筛选仍可用于查看未被规则隐藏的该来源文章。

可以编辑规则关键词或来源范围，也可以停用规则。打开「已隐藏文章」可查看被隐藏的原文及其命中规则，并对单篇文章选择「恢复显示」。隐藏只影响常规列表的展示，不会删除文章或其已保存内容；恢复后的文章仍保留在本地。若停用规则，受该规则影响且未单独恢复的文章也会重新出现在常规文章列表中。

操作示例：打开「关键词屏蔽」，输入标题关键词「限时优惠」，选择「科技周刊」来源；查看预览中列出的文章和命中规则后保存。新文章抓取后会按相同条件自动隐藏。之后可在「已隐藏文章」中打开原文、检查命中原因，并恢复需要继续阅读的文章。

### 获取文章全文

打开订阅文章的「文章详情」，点击「获取全文」即可请求文章原文页面，并在 Feedloom 中阅读提取出的标题、段落和基础排版。文章详情保留原文链接，也可以在订阅原有内容与提取全文之间切换。获取成功的正文会保存到本地数据文件，应用重启或原站暂时不可用时仍可阅读；需要刷新时，可在详情中手动重新获取。

首版支持无需登录即可访问、且能够识别正文的公开网页。遇到登录要求、付费墙或无法识别的页面时，Feedloom 会说明无法获取并保留原订阅摘要，不会绕过访问限制。首版不下载或镜像文章中的远程图片及其他页面资源。

### 生成单篇文章摘要

在「订阅文章」中打开文章详情。文章没有可用的已保存正文时，可先点击「获取全文」；确认文章已有正文后，点击「生成摘要」。摘要卡片会显示 3～5 条关键要点、适合人群和预计阅读时间，并与文章一同保存在本机。之后在文章列表可快速展开摘要预览，刷新页面或重启应用后仍可查看；文章详情中可点击「重新生成」更新内容，或点击「删除摘要」移除卡片。卡片中的「阅读原文」可直接打开文章来源页面。

文章摘要使用每日摘要所用的模型配置：设置 `FEEDLOOM_SUMMARY_MODEL`，并按需设置 `FEEDLOOM_API_BASE` 和 `FEEDLOOM_API_KEY`，再启动网页阅读器即可。配置方法见「每日阅读摘要」。若模型服务不可用或生成失败，页面会显示错误；文章正文、原文入口和已读状态仍可照常使用。

### 生成双语阅读稿

在「订阅文章」中展开文章详情，打开「在 Feedloom 中阅读」，然后点击「生成并保存双语稿」。Feedloom 优先使用已保存的网页全文；尚未获取全文时，则使用订阅中保存的正文。生成后，阅读页会逐段并排显示原文和简体中文译文，结果随文章保存在本机。之后重新打开文章，在全文阅读中点击「打开已保存双语稿」即可继续阅读；应用重启后也会保留。

翻译通过兼容 OpenAI Chat Completions 的接口完成。启动网页前设置服务提供的模型标识；使用 OpenAI 时还需设置 API 密钥。接口地址默认为 `https://api.openai.com/v1`：

```sh
export FEEDLOOM_TRANSLATION_MODEL="服务提供的模型标识"
export FEEDLOOM_API_KEY="你的 API 密钥"
uv run python -m feedloom web
```

使用本地兼容服务时，将 `FEEDLOOM_API_BASE` 改为服务地址，例如 `http://127.0.0.1:11434/v1`；模型标识应与服务提供的模型一致，本地服务通常不需要 API 密钥。未设置 `FEEDLOOM_TRANSLATION_MODEL` 时，页面会明确提示尚未配置翻译服务，不会生成空译文；已经保存的双语稿仍可重新打开。

### 划线并回看阅读笔记

在「订阅文章」中展开文章详情，并打开已保存的正文。拖选要保留的文字后，点击选区旁的「添加阅读笔记」，输入内容并点击「保存笔记」。笔记与所选原文、上下文和文章关联并保存在本机，刷新或重启后仍可查看。可在阅读页或「阅读笔记」页点击「编辑」修改笔记，点击「删除」移除笔记。

「阅读笔记」页可按关键词搜索引文与笔记，并按文章筛选。点击笔记可打开关联文章、回到摘录对应位置并继续阅读上下文。若文章正文变更后无法准确匹配，页面会提示定位失败，但仍保留原文摘录和笔记，便于手动查找。笔记保存在本地，不会改变文章的阅读状态或稍后阅读队列。也可勾选多条笔记并导出为 Markdown，内容按文章分组，包含标题、原文链接、引文和个人笔记。

### 创建专题简报

在「订阅文章」列表中搜索并勾选要分享的文章，创建专题简报并填写标题。保存后可打开简报继续调整标题和所选文章，查看网页预览，并下载 Markdown 文件。导出内容包含各篇文章的标题、摘要、文章来源和可访问的原文链接，适合团队分享或留档。订阅源和文章需要先更新到本地，列表中才会显示可选内容。

### 制作邮件简报

先运行 `uv run python -m feedloom update` 把最新文章保存到本机。点击页面顶部的「邮件简报」导航，或从「订阅文章」列表选择文章并进入简报；按日期、订阅源、标签和阅读状态缩小列表，再勾选要发送的文章。列表可以按最新、最早或标题排序，简报内容也能单独排序，包括按选择顺序排列。输入简报标题并点击「生成邮件简报」，即可预览 HTML 和纯文本；每篇文章都包含标题、摘要、文章来源和原文链接。

检查预览后，可复制 HTML 或纯文本，或分别下载文件，再粘贴到邮件客户端或发送服务中。Feedloom 在本机生成简报，不要求绑定邮件服务。没有选中文章时不会生成简报；文章摘要使用本地已保存的订阅摘要或正文片段。

命令行也支持按单日或包含边界日期的日期范围、订阅源和阅读状态筛选，并按最新、最早或标题排序。默认生成 HTML 和纯文本；使用 `--output` 时会写成同名的 `.html` 和 `.txt` 文件，省略 `--output` 则打印到终端：

```sh
uv run python -m feedloom newsletter --from-date 2026-12-01 --to-date 2026-12-07 --status unread --sort newest --title "本周未读简报" --output 本周简报
```

`--feed` 可限定订阅源标识（可通过 `list` 查看），`--date YYYY-MM-DD` 可只选某一天；`--status` 可选 `all`、`unread` 或 `read`，`--sort` 可选 `newest`、`oldest` 或 `title`。使用 `--format html` 或 `--format text` 可只生成一种格式。

### 导出 Markdown 阅读摘要

在顶部「邮件简报」入口按日期、订阅源或阅读状态筛选文章，并勾选要整理的文章。点击「下载阅读摘要 Markdown」可下载标题、来源、发布日期和原文链接的清单；选读摘要则可填写自定义标题，点击「预览选中文章摘要 Markdown」检查生成的内容，再点击预览下方的「下载 Markdown」保存。选读内容包含标题、来源、原文链接和本机已保存的订阅摘要（不含日期），并按选取顺序排列。两种导出都不会改变文章的阅读状态；没有选中文章时，相应操作按钮会保持禁用。

冷启动时可直接按前文「安装与快速开始」的本地 RSS 样例操作：命令行启动样例订阅服务和 Feedloom 网页应用，然后在真实浏览器访问 `http://127.0.0.1:8000`，打开「邮件简报」、勾选文章、填写标题并预览，再点击「下载 Markdown」。浏览器下载的成品名为 `feedloom-selected-reading-digest.md`，位置由浏览器的下载目录设置决定；这是网页导出功能，没有对应的 `reading-summary` 命令行选项。若要单独验证 Markdown 字段与网页接口，可运行：

```sh
python3 -m unittest tests.test_selected_reading_digest tests.test_newsletter_export_smoke -v
```

该检查覆盖 Markdown 渲染和网页 HTTP 接口，不会启动自动化浏览器；以上本地样例步骤用于在实际浏览器中确认按钮、下载和成品文件。

命令行 `reading-summary` 是另一种元数据清单导出：它写入标题、来源、日期和原文链接，不包含网页选读导出的已保存订阅摘要，也不会生成名为 `feedloom-selected-reading-digest.md` 的文件。

命令行可先运行 `python3 -m feedloom articles` 查看文章标识，再按期望顺序传入标识并指定输出路径：

```sh
python3 -m feedloom reading-summary <文章标识1> <文章标识2> --output 本周阅读摘要.md
```

`--output`（也可写作 `-o`）为必填项，父目录不存在时会自动创建。没有提供文章标识、文章已不存在或输出路径不可写时，命令会输出中文提示并以非零状态退出。

移除订阅时，可传入添加时使用的订阅地址或列表中显示的标识：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom remove https://feeds.bbci.co.uk/news/world/rss.xml
```

## 导入与导出 OPML

网页启动后，点击顶部「导入 OPML」并选择 `.opml` 或 `.xml` 文件，也可以将文件拖入页面。预览会显示订阅标题、地址、分类路径和状态，并统计可新增、重复（包括文件内重复和已存在订阅）及无效项目；文件内重复地址只保留首次出现项，已存在的订阅默认不勾选且不会覆盖已有信息，新订阅默认勾选。若文件中有无效地址，预览会显示无效项目数；无效项目会跳过，其余有效项目仍可选择并导入。确认导入后，完成提示会显示成功新增、跳过重复和无效项目的数量，Feedloom 会自动更新新导入的订阅。OPML 的嵌套目录会保存为完整分类路径，例如「新闻 / 国际」。

导出时，在顶部「导出范围」中选择「全部订阅」或一个分类，再点击「导出 OPML」。选择上级分类会同时导出其下级分类，分类层级会保留在文件中。

仓库附有包含中文标题和多层分类的 [OPML 示例](examples/opml_portability/subscriptions.opml)。以下命令在仓库根目录运行，并用临时数据库演示预览、导入、重复提示和按分类导出，不会改动默认订阅数据：

```sh
opml_demo_dir=$(mktemp -d)
opml_db="$opml_demo_dir/feedloom.json"
python3 -m feedloom --db "$opml_db" opml preview examples/opml_portability/subscriptions.opml
python3 -m feedloom --db "$opml_db" opml import examples/opml_portability/subscriptions.opml --yes
python3 -m feedloom --db "$opml_db" opml preview examples/opml_portability/subscriptions.opml
python3 -m feedloom --db "$opml_db" opml export --group "新闻 / 科技" --output "$opml_demo_dir/科技.opml"
python3 -m feedloom --db "$opml_db" opml export --output "$opml_demo_dir/全部.opml"
```

第二次预览会将刚导入的订阅标为「已存在，导入时跳过」。命令行省略 `--yes` 时会先显示预览并询问是否导入；`opml export` 省略 `--group` 时导出全部订阅，省略 `--output` 时输出到终端。导出的文件保留订阅标题、地址、网站地址（如有）及分类层级。

运行以下端到端冒烟脚本，可进一步验证网页导入、重启后的订阅持久化、网页与命令行导出，以及将命令行导出的 OPML 导入到新的临时数据库：

```sh
python scripts/smoke_opml_transfer.py
```

脚本使用本地 RSS 服务和临时数据库，不依赖外部订阅源，也不会更改默认数据文件。

## 命令

所有命令均可通过 `uv run python -m feedloom` 运行；也可以在安装后使用项目提供的 `feedloom` 命令。

| 命令 | 用途 |
| --- | --- |
| `add <订阅地址>` | 添加 RSS/Atom 订阅源 |
| `remove <地址或标识>` | 移除订阅源 |
| `update [地址或标识]` | 更新指定订阅源；省略参数时更新全部订阅 |
| `list` | 列出已保存的订阅源 |
| `source-health list` | 查看订阅源健康状态、最近成功时间、连续失败次数、文章数和错误摘要 |
| `source-health retry <地址或标识>` | 立即重试单个来源并显示本次新增文章 |
| `opml preview <文件>` | 预览 OPML 订阅、分组映射和已存在状态 |
| `opml import <文件> [--yes]` | 导入 OPML 中的订阅；已有地址会跳过 |
| `opml export [--group 分组] [-o 文件]` | 导出全部订阅或指定分组；省略文件时输出到终端 |
| `articles [--feed 标识] [--search 关键词] [--status all\|unread\|read]` | 浏览文章，并按订阅源、关键词或阅读状态筛选；状态默认 `all` |
| `article read <文章标识>` | 将文章标记为已读 |
| `article unread <文章标识>` | 将文章标记为未读 |
| `favorite add <文章标识>` | 收藏文章 |
| `favorite remove <文章标识>` | 取消收藏文章 |
| `favorite list` | 列出已收藏文章 |
| `keyword create <名称> <关键词>` | 创建文章关注规则（`add` 也可使用） |
| `keyword list` | 查看关注规则及启用状态 |
| `keyword edit <规则标识> [--name 名称] [--keyword 关键词]` | 编辑关注规则（`--match` 也可使用） |
| `keyword disable <规则标识>` | 停用关注规则 |
| `watch [--limit 篇数]` | 查看已命中关注规则的文章 |
| `epub <文章标识...> --title 标题 -o 文件 [--summary-policy keep\|skip]` | 按给定顺序导出 EPUB 阅读包，可选择保留或跳过摘要文章 |
| `queue add <文章标识> [--topic 主题]` | 将文章加入稍后阅读清单 |
| `queue list [--topic 主题] [--unread-only]` | 按主题查看清单，可仅查看未读文章 |
| `queue move <文章标识> <位置>` | 将队列中的文章移到指定位置（从 1 开始） |
| `queue read <文章标识>` | 将清单中的文章标记为已读 |
| `queue remove <文章标识>` | 从清单中移除文章 |
| `queue export [--topic 主题] [--unread-only] [-o 文件]` | 导出阅读清单 Markdown；省略文件时打印到终端 |
| `digest [--date 日期] [--feed 标识] [--tag 标签] [-o 文件]` | 生成未读文章的中文摘要，可按日期、订阅源和标签筛选 |
| `newsletter [筛选与排序选项] [--format html\|text\|both] [-o 文件]` | 按日期、订阅源和阅读状态生成邮件简报 HTML 与纯文本 |
| `reading-summary <文章标识...> --output 文件` | 按输入顺序导出包含标题、来源、日期和原文链接的 Markdown 阅读摘要 |
| `brief --output <文件>` | 生成简报并导出为 Markdown |
| `brief --audio <文件>` | 在本机语音引擎可用时同时导出音频 |
| `web [--host 主机] [--port 端口]` | 启动网页阅读器，默认仅监听本机 `127.0.0.1:8000` |
| `smoke` | 使用本地样例验证网页刷新订阅、打开文章正文、阅读日历、OPML 和阅读清单 |

例如，同时生成 Markdown 和音频：

```sh
export UV_PROJECT_ENVIRONMENT="${TMPDIR:-/tmp}/venv"
uv run python -m feedloom brief --output 每日简报.md --audio 每日简报.wav
```

音频依赖已安装并可用的本机语音合成程序，例如 Linux 上的 `espeak-ng` 或 `espeak`，以及 macOS 上的 `say`。具体可用语言和音频格式由本机引擎决定。未安装语音合成程序时，Markdown 导出仍可正常使用。

### 筛选未读文章并保存阅读进度

网页顶部打开「订阅文章」，使用阅读状态筛选框查看全部、未读或已读文章；列表中的「标记已读」和「标记未读」按钮可随时更新单篇文章。命令行可按状态筛选，并用文章标识切换阅读状态：

```sh
uv run python -m feedloom articles --status unread
uv run python -m feedloom article read <文章标识>
uv run python -m feedloom articles --status read
uv run python -m feedloom article unread <文章标识>
```

网页和命令行共用本机数据文件，阅读状态会在应用重启后保留。

命令行导出时，先从 `articles` 输出中复制文章标识，并按期望的阅读顺序传入：

```sh
uv run python -m feedloom articles --limit 20
uv run python -m feedloom epub 文章标识3 文章标识1 文章标识2 --title "周末慢读 · 第一期" --summary-policy keep --output 周末慢读.epub
```

该命令按输入顺序读取本地文章和正文，不会重新抓取网页或更改阅读状态。`--output`（或 `-o`）指定要写入的 EPUB 文件。`--summary-policy` 默认为 `keep`，会保留并标注订阅摘要。设为 `skip` 时会跳过仅有摘要的文章。没有已保存正文或摘要的文章始终跳过。网页面板提供相同的摘要处理选项和导出预览。

## 收藏文章

先用 `articles` 搜索或浏览文章，并复制输出中的文章标识。以下示例收藏一篇文章、查看收藏清单，再在不需要时取消收藏：

```sh
uv run python -m feedloom articles --search technology --limit 20
uv run python -m feedloom favorite add <文章标识>
uv run python -m feedloom favorite list
uv run python -m feedloom favorite remove <文章标识>
```

网页中打开顶部「订阅文章」，在列表或文章详情中点击「收藏」或「取消收藏」即可更新状态；打开全文阅读时也可按 `S` 切换当前文章的收藏状态。在文章列表勾选「仅看已收藏」，可暂时隐藏未收藏文章；取消勾选即可恢复其他文章。收藏状态保存在本机数据中，网页与命令行共用同一份数据，重启后仍会保留。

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

清单按加入时的顺序排列；可在网页清单中调整文章位置，也可在命令行指定目标位置（从 1 开始）。例如，将某篇文章移到队首：

```sh
uv run python -m feedloom queue move <文章标识> 1
uv run python -m feedloom queue list --topic "科技"
```

网页文章列表和展开的详情页均可加入或移出队列。顶部的「稍后阅读」导航可打开队列页，按主题或未读状态筛选、标记已读、调整顺序、移除及导出。打开队列文章的全文阅读后，可按队列顺序打开上一篇或下一篇；「读完并继续」会标记当前文章已读并接着打开下一篇，读到队尾时会停留在当前文章。也可运行 `uv run python -m feedloom queue read <文章标识>` 标记已读，或运行 `uv run python -m feedloom queue remove <文章标识>` 将文章移出队列。网页与命令行共用本地数据文件，重启应用后队列顺序和阅读状态仍会保留。

### 键盘连续阅读

在「稍后阅读」页点击一篇文章的「开始阅读」，或从文章详情打开全文阅读，即可在阅读时使用快捷键。点击页面顶部的「键盘快捷键」按钮，或按 `?`，可随时查看操作提示。

| 按键 | 操作 |
| --- | --- |
| `J` | 打开队列中的下一篇文章 |
| `K` | 打开队列中的上一篇文章 |
| `M` | 将当前文章标记为已读并继续打开下一篇 |
| `S` | 收藏或取消收藏当前文章 |
| `L` | 将当前文章加入稍后阅读队列，或从队列移出 |
| `?` | 打开或关闭快捷键提示 |

快捷键不会在文字输入、选择框或其他可编辑控件获得焦点时触发。正文中选中一段文字时也会忽略阅读命令，避免影响复制、搜索和保存阅读笔记。`J` 和 `K` 按稍后阅读队列当前顺序切换；`M` 会在标记已读后继续打开下一篇。

## 阅读日历

1. 在「订阅文章」列表中找到要安排的文章，使用文章卡片上的日期安排操作，选择阅读日期并保存。
2. 打开顶部「阅读日历」导航，选择日期查看当天的阅读计划；点击计划中的文章标题即可进入文章阅读。
3. 阅读后可将文章标记为已读。「订阅文章」列表和「阅读日历」共用已读状态，在一处更新后，另一处也会同步显示。

## 本地数据与隐私

订阅源和抓取的文章存放在本地数据文件中，默认位于用户数据目录下的 `feedloom/feedloom.json`（Linux 通常是 `~/.local/share/feedloom/feedloom.json`）。可通过 `FEEDLOOM_DB` 指定其他数据文件路径。更新订阅时，Feedloom 会直接请求对应的 RSS/Atom 地址。阅读、笔记与简报生成在本机完成；启用模型生成每日摘要或单篇文章摘要时，相应文章内容会发送到所配置的模型接口。

网页服务默认只监听本机回环地址，不会自动向公网开放。若主动修改监听地址，应自行确保网络访问范围符合预期。

## 开发与验证

在仓库根目录执行以下命令，可运行与 GitHub Actions 相同的端到端冒烟、稍后阅读、收藏、OPML 往返、已读状态、功能、语法和 JavaScript 检查：

```sh
python3 -m feedloom smoke
python3 scripts/smoke_reading_queue.py
python3 scripts/smoke_saved_articles.py
python3 scripts/smoke_opml_transfer.py
python3 scripts/smoke_unread_articles.py
python3 -m unittest discover -s tests -v
python3 -m compileall -q feedloom tests
node --test tests/test_keyboard_reading.js tests/test_article_highlights_anchors.js
```

`smoke` 会启动本地样例 RSS 服务和真实网页应用，验证网页刷新 1 个订阅源并新增 2 篇文章、打开文章并读取订阅正文，以及阅读日历、OPML、阅读清单和 Markdown 导出。已读状态冒烟脚本通过本地 RSS、真实 CLI 和网页接口验证筛选、标记及重启恢复；这些验证均使用临时数据文件，不依赖外部 RSS 服务。GitHub Actions 会逐项运行上面的命令，任何一步失败都会使检查失败。

保存筛选冒烟测试使用本地 RSS 文章验证标签筛选、打开结果和标记已读，并编辑筛选后重启应用确认保存条件仍可使用：

```sh
uv run python -m unittest tests.test_saved_searches_smoke -v
```

双语阅读冒烟测试会启动真实 Feedloom 网页服务和本地兼容翻译接口，以样例文章生成并保存双语稿，再读取保存结果、重启应用并确认内容仍可打开。整个流程不依赖在线翻译服务：

```sh
uv run python -m unittest tests.test_bilingual_reading_smoke -v
```

稍后阅读队列的实跑检查会启动真实 CLI 和网页服务，从本机 RSS 样例抓取三篇文章，加入队列、调整顺序并逐篇执行“读完并继续”对应的阅读操作；随后重启网页服务，确认阅读状态和顺序仍保存在本地数据文件中。

要单独验证稍后阅读队列，可在仓库根目录直接复制运行：

```sh
uv run python scripts/smoke_reading_queue.py
```

脚本使用临时本地 RSS 服务、网页服务和数据库，验证加入队列、调整顺序、连续阅读及重启后的持久化，不依赖公网订阅源，也不会修改默认数据文件。

验证摘录保存、应用重启后的读取、备注更新与筛选：

```sh
uv run python -m unittest discover -s tests -p 'test_reading_highlights.py' -v
node --test tests/test_article_highlights_anchors.js
```

单独检查 EPUB 导出结构与内容：

```sh
uv run python -m unittest discover -s tests -p 'test_reading_epub_smoke.py' -v
```

该检查会启动本地 RSS 服务和真实网页应用，导入三篇文章，保存带本地图片的正文，再通过网页服务下载阅读包。它会核对 EPUB 结构、目录、章节顺序、中文正文、作者、发布时间、文章来源、原文链接和本地图片，分别验证保留摘要与跳过摘要，并确认导出前后的阅读状态一致。真实阅读器的离线显示可按以下步骤检查。

1. 启动真实网页应用，从本地 RSS/Atom 订阅源导入三篇文章并保存到列表，至少包含一篇有已保存正文的文章和一篇只有摘要的文章。记录文章的已读或未读状态。
2. 从筛选结果中选取文章，在阅读包预览中调整顺序、修改书名，并分别检查跳过摘要文章与保留摘要文章的效果，下载 EPUB。
3. 将文件导入 Calibre 的电子书阅读器或 Thorium Reader，随后关闭设备网络连接，再重新打开本地 EPUB。
4. 从阅读器目录逐篇跳转，核对中文标题、正文、作者、日期和文章来源，确认目录和翻页顺序与面板一致，保留的摘要文章有明确标记。
5. 核对已保存图片能离线显示、缺失图片有简短说明，关闭阅读器后再次打开仍能阅读。检查原文链接的目标是否正确。
6. 回到 Feedloom 列表，确认导出前后的已读或未读状态一致。

自动结构检查通过说明文件结构与内容符合检查项；阅读器兼容性和实际断网显示以以上手动检查结果为准。

单独检查网页离线阅读包的生成、下载与数据安全：

```sh
uv run python -m unittest discover -s tests -p 'test_offline_reading.py' -v
```

该测试核对跨来源文章顺序、中文内容和元数据、摘要保留与跳过、本地图片内嵌、空内容处理及不可信 HTML 清理；还会通过真实网页接口下载文件，并确认导出前后阅读与收藏数据不变。

真实浏览器检查由独立脚本提供。它需要当前 `python3` 环境可导入 Playwright；可在开发用 Python 虚拟环境中通过 `python3 -m pip install playwright` 安装。Playwright 只用于开发验证，不是 Feedloom 的运行依赖。已有 Playwright 缓存中的 Chromium 时，直接运行：

```sh
bash scripts/smoke_offline_reading.sh
```

也可通过环境变量复用本机已有的 Chromium，无须再次下载浏览器：

```sh
PLAYWRIGHT_CHROMIUM_EXECUTABLE='/替换为本机 Chromium 可执行文件路径' bash scripts/smoke_offline_reading.sh
```

脚本从两个本地 RSS 服务导入文章，在真实网页中选择文章并下载 HTML，确认未选文章不会导出、已读与收藏状态不变；随后停止 Feedloom 和两个 RSS 服务，在全新离线浏览器上下文中以 `file://` 打开下载文件，核对目录跳转、返回目录、全文优先、摘要提示、来源元数据和缺失图片说明，并检查没有网络请求、浏览器脚本错误、控制台错误或 HTTP 5xx。整个验证不依赖外部 RSS 服务。

脚本会打印本次产物目录，并将其保留在 `${TMPDIR:-/tmp}/feedloom-offline-reading-*`，不会自动删除。成功运行后可检查 `offline-reading.html`、离线整页截图 `offline-reading.png`、应用日志 `web.log`、导出前后的 `states-before.json` / `states-after.json`，以及 `browser-errors.json`、`feed-requests.json` 和 `offline-network-requests.json`；失败时会尽可能保存 `failure.png`。浏览器人工断网检查仍可按前文「使用本地 RSS 样例验证网页离线阅读」操作。

仅验证每日摘要时，运行以下精简端到端测试。它会启动真实网页应用和本地 RSS/Atom 示例源，导入多个订阅并抓取当天文章，验证摘要分组与筛选、队列操作、打开全文及标记已读后的状态保存。

```sh
uv run python -m unittest tests.test_daily_digest_smoke -v
```

## 常见问题

- **订阅更新失败：** 确认地址可访问且返回有效 RSS 或 Atom XML；网络故障或站点不可用时可稍后重试。
- **网页无法打开：** 确认启动命令仍在运行，并访问终端提示的主机和端口；默认地址为 `http://127.0.0.1:8000`。
- **没有生成音频：** 安装系统支持的语音合成程序，并确认该程序具有所需语言的语音。音频生成是可选功能。
