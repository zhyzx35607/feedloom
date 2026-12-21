# 主题阅读本地订阅示例

此目录包含两份简体中文 RSS、六篇演示文章和一份 OPML 订阅清单。文章是专为 Feedloom 演示编写的示例内容，不含个人资料；原文链接使用保留的 `example.com` 占位域名，不指向实际文章。RSS 订阅地址仅绑定本机回环地址，适合本地演示和测试。

在仓库根目录打开两个终端。终端一启动只监听本机的静态 RSS 服务，并保持运行：

```sh
python3 -m http.server --bind 127.0.0.1 --directory examples/topic_reading 8767
```

终端二使用独立数据库预览并导入 OPML，再抓取本地文章：

```sh
demo_dir=$(mktemp -d)
export FEEDLOOM_DB="$demo_dir/feedloom.json"
python3 -m feedloom opml preview examples/topic_reading/subscriptions.opml
python3 -m feedloom opml import examples/topic_reading/subscriptions.opml --confirm
python3 -m feedloom update
python3 -m feedloom list
python3 -m feedloom web
```

打开 <http://127.0.0.1:8000>，进入「订阅文章」，选择「阅读方法示例」来源并搜索「主题」，再点「保存为主题视图」并填写名称，即可保存当前来源和关键词筛选。选择已保存的名称可应用这组条件；刷新订阅后，新增文章也会按来源和关键词筛选。点击「退出主题视图」可返回完整文章列表。

要验证视图在应用重启后仍然保留，在终端二按 `Ctrl+C` 停止网页应用，再用同一个终端重新运行 `python3 -m feedloom web`；回到浏览器的「订阅文章」页，从「已保存主题视图」选择刚保存的名称。保持同一个 `FEEDLOOM_DB`，保存的视图和示例文章都使用该独立数据库。

演示结束后，终端二按 `Ctrl+C` 停止网页应用，终端一按 `Ctrl+C` 停止静态 RSS 服务；然后在终端二运行 `unset FEEDLOOM_DB` 可切回默认数据位置，但不会删除临时数据库。确认演示结束后，可运行 `rm -rf "$demo_dir"` 清理临时数据库目录。
