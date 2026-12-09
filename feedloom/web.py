"""本地简报阅读器的轻量网页界面。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .briefing import briefing_articles, generate_briefing
from .feeds import refresh
from .subscription_opml import parse_opml, to_opml, url_identity, valid_feed_url
from .store import Store
from .subscription_opml import export_opml, parse_opml


def _with_queue_state(store: Store, articles: list[dict]) -> list[dict]:
    queued = {item["id"]: item for item in store.list_queue()}
    return [
        {
            **article,
            "in_queue": article.get("id") in queued,
            "topic": queued.get(article.get("id"), {}).get("topic", "未分类"),
        }
        for article in articles
    ]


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
.content{min-width:0}.navigation,.tools{display:flex;gap:10px;margin-bottom:14px;align-items:center;flex-wrap:wrap}.navigation button.active{background:var(--green);color:#fff}.tools input,.tools select,.queue-topic{min-width:0;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff}.tools input{flex:1}.tools select{max-width:240px}.notice{color:var(--muted);font-size:13px;min-height:22px;margin:0 0 7px}
.articles{display:grid;gap:12px}.article{padding:17px 19px}.article h2{font-size:18px;line-height:1.4;margin:0 0 6px}.article h2 a{color:inherit;text-decoration:none}.article h2 a:hover{color:var(--green)}.meta{font-size:12px;color:var(--muted);margin-bottom:10px}.summary{margin:0;color:#39494f;white-space:pre-wrap;overflow-wrap:anywhere}.empty{padding:28px;text-align:center;color:var(--muted)}
.brief{display:none;margin-top:20px;padding:18px}.brief h2{font-size:17px;margin:0 0 12px}.brief .article h3{font-size:16px;margin:0 0 7px}.brief pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace;margin:10px 0 0;color:#29383e}.brief details{margin-top:12px}.brief .download{margin-top:14px}
.queue-action,.queue-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}.queue-topic{width:min(230px,100%);flex:1}.queue-action button,.queue-actions button,.detail-link{padding:7px 10px;font-size:13px}.article-detail{margin-top:11px;border-top:1px solid var(--line);padding-top:10px}.article-detail summary{color:var(--green);cursor:pointer;font-size:14px}.article-detail .summary{margin-top:9px}.article-detail .full-content{margin-top:9px;color:#39494f;white-space:pre-wrap;overflow-wrap:anywhere}.topic-label{display:inline-block;margin:0 8px 7px 0;padding:2px 8px;border-radius:999px;background:var(--pale);color:var(--green);font-size:12px}.queue-status{color:var(--muted);font-size:13px}.queue-filter{display:flex;align-items:center;gap:7px;color:#405158;font-size:14px}.queue-filter input{width:auto;flex:none}
.opml-panel{padding:16px;margin:0 0 14px}.opml-panel h2{font-size:17px;margin:0 0 8px}.opml-list{display:grid;gap:7px;max-height:300px;overflow:auto;margin:12px 0}.opml-item{display:flex;gap:9px;align-items:flex-start;padding:8px;border:1px solid var(--line);border-radius:8px;font-size:13px;overflow-wrap:anywhere}.opml-item input{margin-top:4px}.opml-item small{display:block;color:var(--muted)}.opml-actions{display:flex;gap:8px;flex-wrap:wrap}
main.queue-mode{grid-template-columns:minmax(0,1fr)}
@media(max-width:700px){header{align-items:flex-start;flex-direction:column}main{grid-template-columns:1fr;margin-top:15px;padding:0 12px}.sidebar{padding:12px}.feed-list{display:flex;overflow-x:auto}.feed{flex:0 0 auto;max-width:190px}.tools{flex-wrap:wrap}.tools input{flex-basis:100%}}
</style>
</head>
<body>
<header><div><h1>Feedloom 阅读简报</h1><p>把订阅源里的新文章整理到一处</p></div><div class="actions"><input id="opmlFile" type="file" accept=".opml,.xml,text/xml,application/xml" hidden><button class="secondary" id="opmlImportBtn" type="button">导入 OPML</button><a class="download" href="/subscriptions.opml" download="feedloom-subscriptions.opml">导出 OPML</a><button class="secondary" id="briefBtn">生成每日简报</button><button id="refreshBtn">更新订阅源</button></div></header>
<main>
<aside class="sidebar"><h2>订阅源</h2><div class="feed-list" id="feeds"><div class="feed">正在加载…</div></div></aside>
<section class="content"><section class="panel opml-panel" id="opmlPanel" hidden><h2>导入 OPML 订阅</h2><p class="notice" id="opmlSummary"></p><div class="opml-list" id="opmlList"></div><div class="opml-actions"><button id="opmlConfirm" type="button">确认导入所选订阅</button><button class="secondary" id="opmlCancel" type="button">取消</button></div></section><nav class="navigation" aria-label="阅读导航"><button class="active" id="articlesTab" type="button">订阅文章</button><button class="secondary" id="queueTab" type="button">稍后阅读</button></nav><p class="notice" id="notice" aria-live="polite"></p><section id="articleView"><div class="tools"><input id="search" type="search" placeholder="搜索文章标题和正文…" aria-label="搜索文章标题和正文"><button class="secondary" id="clearBtn">清除筛选</button></div><div class="articles" id="articles"></div><section class="brief panel" id="brief"><h2>每日简报</h2><div class="articles" id="briefArticles"></div><details><summary>查看 Markdown 文本</summary><pre id="briefText"></pre></details><a class="download" href="/brief.md" download="feedloom-brief.md">下载 Markdown</a></section></section><section id="queueView" hidden><div class="tools"><select id="queueTopic" aria-label="按主题筛选"><option value="">全部主题</option></select><label class="queue-filter"><input id="unreadOnly" type="checkbox">只看未读</label><a class="download" id="queueExport" href="/queue.md" download="feedloom-reading-queue.md">导出 Markdown</a></div><div class="articles" id="queueArticles"></div></section></section>
</main>
<script>
const feedsNode=document.querySelector('#feeds'), articlesNode=document.querySelector('#articles'), briefArticlesNode=document.querySelector('#briefArticles'), searchNode=document.querySelector('#search'), noticeNode=document.querySelector('#notice'), queueArticlesNode=document.querySelector('#queueArticles');
let selectedFeed='';
let opmlPreview=[];
async function api(url,options){const response=await fetch(url,options);const data=response.status===204?{}:await response.json();if(!response.ok)throw new Error(data.error||'请求失败');return data}
function say(text){noticeNode.textContent=text}
function makeQueueForm(article){const form=document.createElement('form');form.className='queue-action';form.dataset.articleId=article.id;form.dataset.inQueue=article.in_queue?'true':'false';const topic=document.createElement('input');topic.className='queue-topic';topic.name='topic';topic.value=article.in_queue?(article.topic||'未分类'):'未分类';topic.placeholder='主题';topic.setAttribute('aria-label','稍后阅读主题');const button=document.createElement('button');button.type='submit';button.textContent=article.in_queue?'更新主题':'加入稍后阅读';form.append(topic,button);return form}
function addOriginalLink(parent,article){if(!article.link)return;let safeLink=false;try{safeLink=['http:','https:'].includes(new URL(article.link).protocol)}catch{}if(!safeLink)return;const link=document.createElement('a');link.href=article.link;link.target='_blank';link.rel='noopener noreferrer';link.textContent='查看原文';link.className='detail-link';parent.append(link)}
function renderBriefArticles(articles){briefArticlesNode.replaceChildren();if(!articles.length){const empty=document.createElement('div');empty.className='empty';empty.textContent='今天还没有文章。请先添加订阅源并运行更新。';briefArticlesNode.append(empty);return}for(const article of articles){const card=document.createElement('article');card.className='panel article';const title=document.createElement('h3');title.textContent=article.title||'（无标题）';const summary=document.createElement('p');summary.className='summary';summary.textContent=article.summary||article.content||'';card.append(title,summary,makeQueueForm(article));addOriginalLink(card,article);briefArticlesNode.append(card)}}
async function loadFeeds(){const data=await api('/api/feeds');feedsNode.replaceChildren();const all=document.createElement('div');all.className='feed'+(!selectedFeed?' active':'');all.textContent='全部文章';all.onclick=()=>{selectedFeed='';loadFeeds();loadArticles()};feedsNode.append(all);for(const feed of data.feeds){const item=document.createElement('div');item.className='feed'+(selectedFeed===feed.id?' active':'');item.textContent=feed.title||feed.url;const count=document.createElement('small');count.textContent=(feed.category?feed.category+' · ':'')+feed.url;item.append(count);item.onclick=()=>{selectedFeed=feed.id;loadFeeds();loadArticles()};feedsNode.append(item)}}
function selectedOpmlUrls(){return [...opmlItems.querySelectorAll('input[type=checkbox]:checked')].map(item=>item.value)}
function renderOpmlPreview(feeds){opmlItems.replaceChildren();for(const feed of feeds){const row=document.createElement('label');row.className='opml-item';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.value=feed.url;checkbox.checked=!feed.existing&&!feed.duplicate;checkbox.disabled=feed.existing||feed.duplicate;const details=document.createElement('span'),title=document.createElement('strong'),url=document.createElement('small');title.textContent=feed.title||feed.url;url.textContent=[feed.category,feed.url,feed.existing?'已存在':feed.duplicate?'文件内重复':''].filter(Boolean).join(' · ');details.append(title,url);row.append(checkbox,details);opmlItems.append(row)}opmlStatus.textContent=`共 ${feeds.length} 项，可添加 ${feeds.filter(feed=>!feed.existing&&!feed.duplicate).length} 项。`;document.querySelector('#opmlConfirm').disabled=!selectedOpmlUrls().length;opmlPanel.hidden=false}
opmlItems.addEventListener('change',()=>{document.querySelector('#opmlConfirm').disabled=!selectedOpmlUrls().length});
document.querySelector('#opmlImportBtn').onclick=()=>document.querySelector('#opmlFile').click();
document.querySelector('#opmlFile').onchange=async event=>{const file=event.target.files[0];if(!file)return;try{opmlContent=await file.text();const result=await api('/api/opml/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:opmlContent})});renderOpmlPreview(result.feeds);say(`已读取 ${file.name}，请预览并确认。`)}catch(error){opmlPanel.hidden=true;say('无法预览 OPML：'+error.message)}finally{event.target.value=''}};
document.querySelector('#opmlConfirm').onclick=async event=>{const button=event.currentTarget,urls=selectedOpmlUrls();button.disabled=true;try{const result=await api('/api/opml/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:opmlContent,urls})});opmlPanel.hidden=true;say(`OPML 导入完成：新增 ${result.added} 个订阅，跳过 ${result.skipped} 个。`);await loadFeeds()}catch(error){say('导入失败：'+error.message)}finally{button.disabled=!selectedOpmlUrls().length}};
document.querySelector('#opmlCancel').onclick=()=>{opmlPanel.hidden=true;opmlContent=''};
async function loadArticles(){try{const params=new URLSearchParams();if(selectedFeed)params.set('feed',selectedFeed);if(searchNode.value.trim())params.set('q',searchNode.value.trim());const data=await api('/api/articles?'+params);articlesNode.replaceChildren();if(!data.articles.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent='没有找到文章。可以更新订阅源，或调整搜索词。';articlesNode.append(empty);return}for(const article of data.articles){const card=document.createElement('article');card.className='panel article';const title=document.createElement('h2');let safeLink=false;try{safeLink=['http:','https:'].includes(new URL(article.link).protocol)}catch{}if(safeLink){const link=document.createElement('a');link.href=article.link;link.target='_blank';link.rel='noopener noreferrer';link.textContent=article.title||'（无标题）';title.append(link)}else title.textContent=article.title||'（无标题）';const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');const body=document.createElement('p');body.className='summary';body.textContent=article.summary||article.content||'';const detail=document.createElement('details');detail.className='article-detail';const summary=document.createElement('summary');summary.textContent='文章详情';const fullContent=document.createElement('p');fullContent.className='full-content';fullContent.textContent=article.content||article.summary||'';detail.append(summary,fullContent,makeQueueForm(article));addOriginalLink(detail,article);card.append(title,meta,body,makeQueueForm(article),detail);articlesNode.append(card)}}catch(error){say(error.message)}}
function queueParams(){const params=new URLSearchParams();if(document.querySelector('#queueTopic').value)params.set('topic',document.querySelector('#queueTopic').value);if(document.querySelector('#unreadOnly').checked)params.set('unread','1');return params}
function updateExportLink(){const query=queueParams().toString();document.querySelector('#queueExport').href='/queue.md'+(query?'?'+query:'')}
async function loadQueueTopics(){const data=await api('/api/queue');const select=document.querySelector('#queueTopic'),current=select.value;select.replaceChildren(new Option('全部主题',''));for(const item of data.articles){if(![...select.options].some(option=>option.value===item.topic))select.add(new Option(item.topic,item.topic))}select.value=[...select.options].some(option=>option.value===current)?current:''}
async function loadQueue(){try{await loadQueueTopics();updateExportLink();const data=await api('/api/queue?'+queueParams());queueArticlesNode.replaceChildren();if(!data.articles.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent='这个阅读清单目前没有文章。';queueArticlesNode.append(empty);return}for(const article of data.articles){const card=document.createElement('article');card.className='panel article';const topic=document.createElement('span');topic.className='topic-label';topic.textContent=article.topic||'未分类';const title=document.createElement('h2');title.textContent=article.title||'（无标题）';const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');const body=document.createElement('p');body.className='summary';body.textContent=article.summary||article.content||'';const status=document.createElement('p');status.className='queue-status';status.textContent=article.read_at?'已读':'未读';const actions=document.createElement('div');actions.className='queue-actions';addOriginalLink(actions,article);if(!article.read_at){const read=document.createElement('button');read.type='button';read.className='secondary';read.dataset.action='read';read.dataset.articleId=article.id;read.textContent='标记已读';actions.append(read)}const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.dataset.action='remove';remove.dataset.articleId=article.id;remove.textContent='移出清单';actions.append(remove);card.append(topic,title,meta,body,status,actions);queueArticlesNode.append(card)}}catch(error){say(error.message)}}
function showView(view){const queue=view==='queue';document.querySelector('#articleView').hidden=queue;document.querySelector('#queueView').hidden=!queue;document.querySelector('#articlesTab').classList.toggle('active',!queue);document.querySelector('#articlesTab').classList.toggle('secondary',queue);document.querySelector('#queueTab').classList.toggle('active',queue);document.querySelector('#queueTab').classList.toggle('secondary',!queue);document.querySelector('main').classList.toggle('queue-mode',queue);document.querySelector('.sidebar').hidden=queue;if(queue)loadQueue()}
document.querySelector('#refreshBtn').onclick=async event=>{const button=event.currentTarget;button.disabled=true;say('正在抓取订阅源…');try{const result=await api('/api/refresh',{method:'POST'});say(`更新完成：处理 ${result.updated} 个订阅源，新增 ${result.new_articles} 篇文章。${result.errors?.length?' 有 '+result.errors.length+' 个订阅源失败。':''}`);await loadFeeds();await loadArticles()}catch(error){say('更新失败：'+error.message)}finally{button.disabled=false}};
const opmlPanel=document.querySelector('#opmlPanel'),opmlFile=document.querySelector('#opmlFile'),opmlList=document.querySelector('#opmlList'),opmlSummary=document.querySelector('#opmlSummary');
function closeOpml(){opmlPanel.hidden=true;opmlFile.value='';opmlPreview=[];opmlList.replaceChildren()}
document.querySelector('#opmlImportBtn').onclick=()=>opmlFile.click();
opmlFile.onchange=async()=>{const file=opmlFile.files?.[0];if(!file)return;try{say('正在读取 OPML 文件…');const data=await api('/api/opml/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({xml:await file.text()})});opmlPreview=data.feeds||[];opmlList.replaceChildren();for(let index=0;index<opmlPreview.length;index++){const feed=opmlPreview[index],label=document.createElement('label');label.className='opml-item';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.dataset.index=String(index);checkbox.checked=!feed.exists;const detail=document.createElement('span');detail.textContent=feed.title||feed.url;const meta=document.createElement('small');meta.textContent=[feed.url,feed.category,feed.exists?'已存在':''].filter(Boolean).join(' · ');detail.append(meta);label.append(checkbox,detail);opmlList.append(label)}const newCount=opmlPreview.filter(feed=>!feed.exists).length;opmlSummary.textContent=`发现 ${opmlPreview.length} 个订阅，其中 ${newCount} 个尚未添加。请确认要导入的项目。`;opmlPanel.hidden=false;say('OPML 预览已就绪。')}catch(error){say('无法预览 OPML：'+error.message)}};
document.querySelector('#opmlCancel').onclick=()=>{closeOpml();say('已取消 OPML 导入。')};
document.querySelector('#opmlConfirm').onclick=async event=>{const button=event.currentTarget,selected=[...opmlList.querySelectorAll('input:checked')].map(input=>opmlPreview[Number(input.dataset.index)]);if(!selected.length){say('请先选择要导入的订阅。');return}button.disabled=true;try{const result=await api('/api/opml/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({feeds:selected})});closeOpml();await loadFeeds();say(`OPML 导入完成：新增 ${result.added} 个订阅，跳过 ${result.skipped} 个已存在订阅。`)}catch(error){say('导入失败：'+error.message)}finally{button.disabled=false}};
document.querySelector('#briefBtn').onclick=async event=>{const button=event.currentTarget;button.disabled=true;say('正在生成简报…');try{const result=await api('/api/brief',{method:'POST'});document.querySelector('#briefText').textContent=result.markdown;renderBriefArticles(result.articles);document.querySelector('#brief').style.display='block';say('简报已生成，可逐篇加入稍后阅读或下载 Markdown。')}catch(error){say('生成失败：'+error.message)}finally{button.disabled=false}};
document.addEventListener('submit',async event=>{if(!event.target.matches('.queue-action'))return;event.preventDefault();const form=event.target;const button=form.querySelector('button');const articleId=form.dataset.articleId;const topic=form.elements.topic.value.trim()||'未分类';button.disabled=true;try{await api('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:articleId,topic})});for(const sibling of document.querySelectorAll('.queue-action')){if(sibling.dataset.articleId!==articleId)continue;sibling.dataset.inQueue='true';sibling.elements.topic.value=topic;sibling.querySelector('button').textContent='更新主题'}say(form.dataset.inQueue==='true'?'阅读清单主题已更新。':'文章已加入稍后阅读。');if(!document.querySelector('#queueView').hidden)await loadQueue()}catch(error){say('加入失败：'+error.message)}finally{button.disabled=false}});
queueArticlesNode.addEventListener('click',async event=>{const button=event.target.closest('button[data-action]');if(!button)return;button.disabled=true;try{const action=button.dataset.action;const url=action==='read'?'/api/queue/read':'/api/queue?article_id='+encodeURIComponent(button.dataset.articleId);await api(url,{method:action==='read'?'POST':'DELETE',...(action==='read'?{headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:button.dataset.articleId})}:{})});say(action==='read'?'文章已标记为已读。':'文章已移出稍后阅读。');await loadQueue()}catch(error){say(error.message)}finally{button.disabled=false}});
searchNode.addEventListener('input',()=>{clearTimeout(window.searchTimer);window.searchTimer=setTimeout(loadArticles,180)});document.querySelector('#clearBtn').onclick=()=>{selectedFeed='';searchNode.value='';loadFeeds();loadArticles()};
document.querySelector('#articlesTab').onclick=()=>showView('articles');document.querySelector('#queueTab').onclick=()=>showView('queue');document.querySelector('#queueTopic').addEventListener('change',()=>{updateExportLink();loadQueue()});document.querySelector('#unreadOnly').addEventListener('change',()=>{updateExportLink();loadQueue()});
loadFeeds().then(loadArticles).catch(error=>say(error.message));
</script>
</body></html>"""


def serve(host: str = "127.0.0.1", port: int = 8000, db_path: str | None = None) -> None:
    """启动本地网页阅读器，直到进程收到中断信号。"""
    store = Store(db_path)

    class Handler(BaseHTTPRequestHandler):
        def _send(
            self, status: int, body: bytes, content_type: str, filename: str | None = None
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: object) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _json_body(self) -> dict | None:
            try:
                size = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(size).decode("utf-8"))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                return None
            return payload if isinstance(payload, dict) else None

        def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/feeds":
                self._json(200, {"feeds": store.feeds()})
                return
            if parsed.path == "/subscriptions.opml":
                body = to_opml(store.feeds(), title="Feedloom 订阅清单").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="feedloom-subscriptions.opml"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/articles":
                params = parse_qs(parsed.query)
                feed_id = (params.get("feed") or [None])[0]
                query = (params.get("q") or [None])[0]
                articles = _with_queue_state(
                    store, store.articles(feed_id=feed_id, query=query, limit=200)
                )
                self._json(200, {"articles": articles})
                return
            if parsed.path == "/api/queue":
                params = parse_qs(parsed.query)
                topic = (params.get("topic") or [None])[0]
                unread_only = (params.get("unread") or [""])[0].casefold() in {"1", "true", "yes"}
                self._json(200, {"articles": store.list_queue(topic=topic, unread_only=unread_only)})
                return
            if parsed.path == "/queue.md":
                params = parse_qs(parsed.query)
                topic = (params.get("topic") or [None])[0]
                unread_only = (params.get("unread") or [""])[0].casefold() in {"1", "true", "yes"}
                self._send(200, store.export_markdown(topic=topic, unread_only=unread_only).encode("utf-8"), "text/markdown; charset=utf-8")
                return
            if parsed.path == "/brief.md":
                body = generate_briefing(store).encode("utf-8")
                self._send(200, body, "text/markdown; charset=utf-8")
                return
            self._json(404, {"error": "未找到页面"})

        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            path = urlparse(self.path).path
            if path == "/api/opml/preview":
                payload = self._json_body()
                xml_text = payload.get("xml") if payload else None
                if not isinstance(xml_text, str) or not xml_text.strip():
                    self._json(400, {"error": "请提供 OPML 文件内容"})
                    return
                try:
                    feeds = parse_opml(xml_text)
                    existing = {url_identity(feed["url"]) for feed in store.feeds()}
                    self._json(200, {"feeds": [{**feed, "exists": url_identity(feed["url"]) in existing} for feed in feeds]})
                except (ValueError, UnicodeError) as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/opml/import":
                payload = self._json_body()
                feeds = payload.get("feeds") if payload else None
                if not isinstance(feeds, list) or not feeds:
                    self._json(400, {"error": "请求内容中缺少待导入订阅"})
                    return
                candidates = []
                try:
                    for feed in feeds:
                        if not isinstance(feed, dict):
                            raise ValueError("待导入订阅格式无效")
                        url = str(feed.get("url") or "").strip()
                        if not valid_feed_url(url):
                            raise ValueError(f"无效订阅地址：{url}")
                        candidates.append((
                            url,
                            str(feed.get("title") or "").strip(),
                            str(feed.get("category") or "").strip(),
                            str(feed.get("site_url") or "").strip(),
                            str(feed.get("type") or "").strip(),
                        ))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                added = 0
                skipped = 0
                existing = {url_identity(feed["url"]) for feed in store.feeds()}
                try:
                    for url, title, category, site_url, feed_type in candidates:
                        identity = url_identity(url)
                        if identity in existing:
                            skipped += 1
                            continue
                        store.add_feed(
                            url,
                            title=title or None,
                            category=category or None,
                            site_url=site_url or None,
                            feed_type=feed_type or None,
                        )
                        existing.add(identity)
                        added += 1
                    self._json(200, {"added": added, "skipped": skipped})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/queue":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = str(payload.get("article_id") or "").strip()
                topic = str(payload.get("topic") or "未分类").strip() or "未分类"
                try:
                    article = store.add_to_queue(article_id, topic=topic)
                    self._json(201, {"article": article})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/queue/read":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = str(payload.get("article_id") or "").strip()
                if store.mark_read(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "阅读清单中没有这篇文章"})
                return
            if path == "/api/refresh":
                try:
                    result = refresh(store)
                    self._json(200, result)
                except Exception as exc:
                    self._json(502, {"error": str(exc)})
                return
            if path == "/api/brief":
                try:
                    articles = _with_queue_state(store, briefing_articles(store))
                    self._json(
                        200,
                        {"markdown": generate_briefing(store), "articles": articles},
                    )
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            self._json(404, {"error": "未找到接口"})

        def do_DELETE(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            parsed = urlparse(self.path)
            if parsed.path == "/api/queue":
                article_id = (parse_qs(parsed.query).get("article_id") or [""])[0]
                if store.remove_from_queue(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "阅读清单中没有这篇文章"})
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
