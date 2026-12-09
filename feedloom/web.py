"""本地简报阅读器的轻量网页界面。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .briefing import generate_briefing
from .feeds import refresh
from .store import Store


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Feedloom · 阅读简报</title>
<style>
:root{color-scheme:light;--ink:#19252b;--muted:#66767c;--line:#dce5e5;--paper:#f4f7f5;--green:#146b55;--pale:#e2f1eb}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#fff;border-bottom:1px solid var(--line);padding:20px max(22px,calc((100vw - 1120px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}
h1{font-size:21px;margin:0;letter-spacing:.01em}header p{margin:3px 0 0;color:var(--muted);font-size:13px}.actions{display:flex;gap:9px;flex-wrap:wrap}
button,.download{border:0;border-radius:8px;background:var(--green);color:#fff;padding:10px 14px;font:inherit;font-size:14px;cursor:pointer;text-decoration:none;display:inline-block}
button.secondary,.download{background:var(--pale);color:var(--green)}button:disabled{opacity:.6;cursor:wait}
main{max-width:1120px;margin:24px auto;padding:0 20px;display:grid;grid-template-columns:230px minmax(0,1fr);gap:22px}
aside,.panel{background:#fff;border:1px solid var(--line);border-radius:12px}.sidebar{padding:16px}.sidebar h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 12px}
.feed-list{display:grid;gap:5px}.feed{padding:9px 10px;border-radius:7px;cursor:pointer;color:#405158;font-size:14px;overflow-wrap:anywhere}.feed:hover,.feed.active{background:var(--pale);color:var(--green)}.feed small{display:block;color:var(--muted);font-size:12px}
.content{min-width:0}.tools{display:flex;gap:10px;margin-bottom:14px}.tools input{min-width:0;flex:1;border:1px solid var(--line);border-radius:8px;padding:11px 13px;font:inherit;background:#fff}.notice{color:var(--muted);font-size:13px;min-height:22px;margin:0 0 7px}
.articles{display:grid;gap:12px}.article{padding:17px 19px}.article h2{font-size:18px;line-height:1.4;margin:0 0 6px}.article h2 a{color:inherit;text-decoration:none}.article h2 a:hover{color:var(--green)}.meta{font-size:12px;color:var(--muted);margin-bottom:10px}.summary{margin:0;color:#39494f;white-space:pre-wrap;overflow-wrap:anywhere}.empty{padding:28px;text-align:center;color:var(--muted)}
.brief{display:none;margin-top:20px;padding:18px}.brief h2{font-size:17px;margin:0 0 12px}.brief pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace;margin:0;color:#29383e}.brief .download{margin-top:14px}
@media(max-width:700px){header{align-items:flex-start;flex-direction:column}main{grid-template-columns:1fr;margin-top:15px;padding:0 12px}.sidebar{padding:12px}.feed-list{display:flex;overflow-x:auto}.feed{flex:0 0 auto;max-width:190px}.tools{flex-wrap:wrap}.tools input{flex-basis:100%}}
</style>
</head>
<body>
<header><div><h1>Feedloom 阅读简报</h1><p>把订阅源里的新文章整理到一处</p></div><div class="actions"><button class="secondary" id="briefBtn">生成每日简报</button><button id="refreshBtn">更新订阅源</button></div></header>
<main>
<aside class="sidebar"><h2>订阅源</h2><div class="feed-list" id="feeds"><div class="feed">正在加载…</div></div></aside>
<section class="content"><div class="tools"><input id="search" type="search" placeholder="搜索文章标题和正文…" aria-label="搜索文章标题和正文"><button class="secondary" id="clearBtn">清除筛选</button></div><p class="notice" id="notice" aria-live="polite"></p><div class="articles" id="articles"></div><section class="brief panel" id="brief"><h2>每日简报</h2><pre id="briefText"></pre><a class="download" href="/brief.md" download="feedloom-brief.md">下载 Markdown</a></section></section>
</main>
<script>
const feedsNode=document.querySelector('#feeds'), articlesNode=document.querySelector('#articles'), searchNode=document.querySelector('#search'), noticeNode=document.querySelector('#notice');
let selectedFeed='';
async function api(url,options){const response=await fetch(url,options);const data=await response.json();if(!response.ok)throw new Error(data.error||'请求失败');return data}
function say(text){noticeNode.textContent=text}
async function loadFeeds(){const data=await api('/api/feeds');feedsNode.replaceChildren();const all=document.createElement('div');all.className='feed'+(!selectedFeed?' active':'');all.textContent='全部文章';all.onclick=()=>{selectedFeed='';loadFeeds();loadArticles()};feedsNode.append(all);for(const feed of data.feeds){const item=document.createElement('div');item.className='feed'+(selectedFeed===feed.id?' active':'');item.textContent=feed.title||feed.url;const count=document.createElement('small');count.textContent=feed.url;item.append(count);item.onclick=()=>{selectedFeed=feed.id;loadFeeds();loadArticles()};feedsNode.append(item)}}
async function loadArticles(){try{const params=new URLSearchParams();if(selectedFeed)params.set('feed',selectedFeed);if(searchNode.value.trim())params.set('q',searchNode.value.trim());const data=await api('/api/articles?'+params);articlesNode.replaceChildren();if(!data.articles.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent='没有找到文章。可以更新订阅源，或调整搜索词。';articlesNode.append(empty);return}for(const article of data.articles){const card=document.createElement('article');card.className='panel article';const title=document.createElement('h2');let safeLink=false;try{safeLink=['http:','https:'].includes(new URL(article.link).protocol)}catch{}if(safeLink){const link=document.createElement('a');link.href=article.link;link.target='_blank';link.rel='noopener noreferrer';link.textContent=article.title||'（无标题）';title.append(link)}else title.textContent=article.title||'（无标题）';const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');const body=document.createElement('p');body.className='summary';body.textContent=article.summary||article.content||'';card.append(title,meta,body);articlesNode.append(card)}}catch(error){say(error.message)}}
document.querySelector('#refreshBtn').onclick=async event=>{const button=event.currentTarget;button.disabled=true;say('正在抓取订阅源…');try{const result=await api('/api/refresh',{method:'POST'});say(`更新完成：处理 ${result.updated} 个订阅源，新增 ${result.new_articles} 篇文章。${result.errors?.length?' 有 '+result.errors.length+' 个订阅源失败。':''}`);await loadFeeds();await loadArticles()}catch(error){say('更新失败：'+error.message)}finally{button.disabled=false}};
document.querySelector('#briefBtn').onclick=async event=>{const button=event.currentTarget;button.disabled=true;say('正在生成简报…');try{const result=await api('/api/brief',{method:'POST'});document.querySelector('#briefText').textContent=result.markdown;document.querySelector('#brief').style.display='block';say('简报已生成，可下载 Markdown 文件。')}catch(error){say('生成失败：'+error.message)}finally{button.disabled=false}};
searchNode.addEventListener('input',()=>{clearTimeout(window.searchTimer);window.searchTimer=setTimeout(loadArticles,180)});document.querySelector('#clearBtn').onclick=()=>{selectedFeed='';searchNode.value='';loadFeeds();loadArticles()};
loadFeeds().then(loadArticles).catch(error=>say(error.message));
</script>
</body></html>"""


def serve(host: str = "127.0.0.1", port: int = 8000, db_path: str | None = None) -> None:
    """启动本地网页阅读器，直到进程收到中断信号。"""
    store = Store(db_path)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: object) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/feeds":
                self._json(200, {"feeds": store.feeds()})
                return
            if parsed.path == "/api/articles":
                params = parse_qs(parsed.query)
                feed_id = (params.get("feed") or [None])[0]
                query = (params.get("q") or [None])[0]
                articles = store.articles(feed_id=feed_id, query=query, limit=200)
                self._json(200, {"articles": articles})
                return
            if parsed.path == "/brief.md":
                body = generate_briefing(store).encode("utf-8")
                self._send(200, body, "text/markdown; charset=utf-8")
                return
            self._json(404, {"error": "未找到页面"})

        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            if urlparse(self.path).path == "/api/refresh":
                try:
                    result = refresh(store)
                    self._json(200, result)
                except Exception as exc:
                    self._json(502, {"error": str(exc)})
                return
            if urlparse(self.path).path == "/api/brief":
                try:
                    self._json(200, {"markdown": generate_briefing(store)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            self._json(404, {"error": "未找到接口"})

        def log_message(self, fmt: str, *args: object) -> None:
            # 保留标准访问日志，便于本地排查。
            super().log_message(fmt, *args)

    server = ThreadingHTTPServer((host, port), Handler)
    try:
        print(f"Feedloom 网页已启动：http://{host}:{server.server_port}")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
