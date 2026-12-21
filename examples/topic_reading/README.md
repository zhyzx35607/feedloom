# 主题阅读本地订阅示例

此目录包含两份简体中文 RSS 和一份 OPML 订阅清单。文章是专为 Feedloom 演示编写的公开示例内容，不含个人资料；原文链接使用保留的 `example.com` 占位域名，不指向实际文章。RSS 订阅地址仅绑定本机回环地址，适合离线演示和测试。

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
```

成功抓取后可停止终端一的静态服务；订阅文章已经保存在 Feedloom 的本地数据库中。要在网页中查看，再运行 `python3 -m feedloom web` 并打开 <http://127.0.0.1:8000>。演示结束后运行 `unset FEEDLOOM_DB` 可恢复默认数据位置。
