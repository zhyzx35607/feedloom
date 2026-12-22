"""本地简报阅读器的轻量网页界面。"""

from __future__ import annotations

import json
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, quote, unquote, urlparse

from .briefing import briefing_articles, generate_briefing
from .feeds import refresh
from .opml_portability import export_opml_report, parse_opml, preview_opml_report, valid_feed_url
from .opml_transfer import import_selected, preview_opml
from .daily_digest import generate_digest
from .unread_digest import export_unread_digest_markdown, generate_unread_digest
from .epub_reading_pack import article_reading_status, export_from_store
from .offline_reading import export_from_store as export_reading_html_from_store
from .reading_highlights.markdown import export_highlights_markdown
from .reading_stats import build_weekly_stats
from .reading_summary import generate_reading_summary
from .selected_reading_digest import render_markdown as render_selected_reading_digest
from .newsletter_export import generate_newsletter
from .reading_calendar import validate_scheduled_date
from .topic_digest import generate_topic_digest
from .store import Store


def _article_date(article: dict) -> str:
    """返回文章日期，优先使用订阅发布时间。"""
    for value in (article.get("published", ""), article.get("fetched_at", "")):
        candidate = str(value or "")[:10]
        try:
            return date.fromisoformat(candidate).isoformat()
        except ValueError:
            continue
    return ""


def _sort_articles(articles: list[dict], order: str) -> list[dict]:
    if order == "selected":
        return articles
    if order == "title":
        return sorted(articles, key=lambda article: str(article.get("title") or "").casefold())

    def published_at(article: dict) -> float:
        for field in ("published", "fetched_at"):
            try:
                value = datetime.fromisoformat(str(article.get(field) or "").replace("Z", "+00:00"))
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
                return value.timestamp()
            except ValueError:
                continue
        return 0

    return sorted(articles, key=published_at, reverse=order == "newest")


def _with_queue_state(store: Store, articles: list[dict]) -> list[dict]:
    queue = store.list_queue()
    queued = {item["id"]: item for item in queue}
    scheduled = {
        item["id"]: item["scheduled_date"]
        for item in store.list_reading_calendar()
    }
    return [
        {
            **article,
            "in_queue": article.get("id") in queued,
            "topic": queued.get(article.get("id"), {}).get("topic", "未分类"),
            "queue_position": queued.get(article.get("id"), {}).get("position", 0),
            "queue_size": len(queue),
            "scheduled_date": scheduled.get(article.get("id"), ""),
        }
        for article in articles
    ]


def _with_digest_queue_state(store: Store, digest: dict) -> dict:
    queued_ids = {item["id"] for item in store.list_queue()}
    scheduled = {
        item["id"]: item["scheduled_date"]
        for item in store.list_reading_calendar()
    }
    for article in digest["articles"]:
        article["in_queue"] = article.get("id") in queued_ids
        article["scheduled_date"] = scheduled.get(article.get("id"), "")
    return digest


def _topic_preview_html(briefing: dict, markdown: str) -> str:
    """生成可独立打开的专题简报预览。"""
    title = escape(str(briefing.get("title") or "专题简报"))
    brief_id = escape(str(briefing["id"]), quote=True)
    cards = []
    for article in briefing.get("articles", []):
        article_title = escape(str(article.get("title") or "（无标题）"))
        summary = escape(str(article.get("summary") or article.get("content") or ""))
        source = escape(str(article.get("feed_title") or "未知来源"))
        link = str(article.get("link") or "")
        parsed_link = urlparse(link)
        original = ""
        if parsed_link.scheme.lower() in {"http", "https"} and parsed_link.netloc:
            href = escape(link, quote=True)
            original = f'<a href="{href}" target="_blank" rel="noopener noreferrer">阅读原文</a>'
        cards.append(
            f'<article><h2>{article_title}</h2><p class="source">来源：{source}</p>'
            f'<p class="summary">{summary}</p>{original}</article>'
        )
    article_html = "".join(cards) or '<p class="empty">这份专题暂时没有文章。</p>'
    rendered_markdown = escape(markdown)
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Feedloom 专题简报</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f7f5;color:#19252b;font:16px/1.65 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:780px;margin:40px auto;padding:0 20px}}header,article,details{{background:#fff;border:1px solid #dce5e5;border-radius:12px;padding:22px;margin-bottom:14px}}
h1{{font-size:28px;margin:0}}h2{{font-size:19px;margin:0 0 7px}}.source{{font-size:13px;color:#66767c;margin:0 0 12px}}.summary{{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 0 12px}}
a{{color:#146b55}}details summary{{cursor:pointer;color:#146b55}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace}}
.empty{{color:#66767c}}@media(max-width:600px){{main{{margin:18px auto;padding:0 12px}}header,article,details{{padding:17px}}}}
</style></head><body><main><header><h1>{title}</h1><a href="/topic-briefings/{brief_id}.md" download>下载 Markdown 简报</a></header>{article_html}
<details><summary>查看 Markdown 内容</summary><pre>{rendered_markdown}</pre></details></main></body></html>'''


def _reading_calendar_page(selected_date: str) -> str:
    return _CALENDAR_PAGE.replace("__SELECTED_DATE__", selected_date)


def _reading_queue_page(
    items: list[dict], topic: str | None = None, unread_only: bool = False
) -> str:
    """生成可独立打开的稍后阅读清单页面。"""
    selected_topic = topic or ""
    cards = []
    for item in items:
        article_id = escape(str(item.get("id") or ""), quote=True)
        title = escape(str(item.get("title") or "（无标题）"))
        source = escape(str(item.get("feed_title") or "未知来源"))
        item_topic = escape(str(item.get("topic") or "未分类"))
        note = escape(str(item.get("note") or ""))
        status = "已读" if item.get("read_at") else "未读"
        link = str(item.get("link") or "")
        parsed_link = urlparse(link)
        original = ""
        if parsed_link.scheme.lower() in {"http", "https"} and parsed_link.netloc:
            href = escape(link, quote=True)
            original = (
                f'<a class="original" href="{href}" target="_blank" '
                'rel="noopener noreferrer">阅读原文</a>'
            )
        cards.append(
            f'<article class="queue-item"><div><h2>{title}</h2>'
            f'<p class="meta">来源：{source} · 主题：{item_topic} · {status}</p>'
            f'{f"<p class=\"note\">阅读笔记：{note}</p>" if note else ""}'
            f'<p class="links">{original or "原文链接不可用"}</p></div>'
            f'<form class="note-form" data-article-id="{article_id}">'
            f'<label for="note-{article_id}">阅读笔记</label>'
            f'<textarea id="note-{article_id}" name="note">{note}</textarea>'
            '<button type="submit" class="save-note">保存笔记</button></form>'
            f'<button type="button" class="remove" data-article-id="{article_id}">'
            "移出稍后阅读</button></article>"
        )
    article_html = "".join(cards) or '<p class="empty">当前没有符合条件的文章。</p>'
    topic_value = escape(selected_topic, quote=True)
    unread_checked = " checked" if unread_only else ""
    export_unread = '<input type="hidden" name="unread" value="1">' if unread_only else ""
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>稍后阅读清单 · Feedloom</title><style>
:root{{--ink:#19252b;--muted:#66767c;--line:#dce5e5;--paper:#f4f7f5;--green:#146b55;--pale:#e2f1eb}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}}
header{{background:#fff;border-bottom:1px solid var(--line);padding:18px max(20px,calc((100vw - 900px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}}h1{{font-size:22px;margin:0}}header a,a{{color:var(--green)}}main{{max-width:900px;margin:26px auto;padding:0 20px}}.panel{{background:#fff;border:1px solid var(--line);border-radius:12px;padding:20px;margin-bottom:16px}}.filters{{display:flex;align-items:end;gap:10px;flex-wrap:wrap}}.filters label{{display:grid;gap:4px;color:var(--muted);font-size:13px}}.filters input{{min-width:190px;border:1px solid var(--line);border-radius:8px;background:#fff;padding:10px;color:var(--ink);font:inherit}}.filters button,.remove,.save-note{{border:0;border-radius:8px;background:var(--green);color:#fff;padding:10px 14px;font:inherit;cursor:pointer}}.filters label.checkbox{{display:flex;align-items:center;gap:6px;padding:10px 0}}.filters input[type=checkbox]{{min-width:0}}button:disabled{{opacity:.6;cursor:wait}}.queue-list{{display:grid;gap:10px}}.queue-item{{border:1px solid var(--line);border-radius:9px;padding:14px;display:grid;grid-template-columns:minmax(0,1fr) minmax(220px,300px) auto;align-items:center;gap:14px}}.queue-item h2{{font-size:17px;margin:0 0 4px;overflow-wrap:anywhere}}.meta,.links,.note{{font-size:13px;color:var(--muted);margin:0 0 6px;overflow-wrap:anywhere}}.links,.note{{margin:0 0 6px}}.note-form{{display:grid;gap:5px;color:var(--muted);font-size:13px}}.note-form textarea{{width:100%;min-height:70px;border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;resize:vertical}}.remove{{background:var(--pale);color:var(--green);white-space:nowrap}}.empty{{color:var(--muted);padding:18px;text-align:center}}@media(max-width:700px){{header{{align-items:flex-start;flex-direction:column}}main{{margin:16px auto;padding:0 12px}}.panel{{padding:15px}}.queue-item{{grid-template-columns:1fr;align-items:flex-start}}.filters input{{min-width:0;width:100%}}.filters label:first-child{{flex:1 1 100%}}}}
</style></head><body><header><h1>稍后阅读清单</h1><a href="/">返回 Feedloom 阅读简报</a></header>
<main><section class="panel"><h2>筛选清单</h2><form class="filters" method="get" action="/queue"><label for="topic">主题<input id="topic" name="topic" value="{topic_value}" placeholder="全部主题"></label><label class="checkbox"><input type="checkbox" name="unread" value="1"{unread_checked}>仅看未读</label><button type="submit">应用筛选</button></form></section>
<section class="panel"><h2>导出 Markdown</h2><p class="meta">按文章发布日期筛选，包含首尾日期；日期留空时导出当前主题和阅读状态筛选下的全部文章，不改变阅读状态。</p><form class="filters" method="get" action="/queue.md"><input type="hidden" name="topic" value="{topic_value}">{export_unread}<label for="date_from">开始日期<input id="date_from" name="date_from" type="date"></label><label for="date_to">结束日期<input id="date_to" name="date_to" type="date"></label><button type="submit">导出 Markdown</button></form></section>
<section class="panel"><h2>共 {len(items)} 篇</h2><div class="queue-list">{article_html}</div></section></main>
<script>for(const form of document.querySelectorAll('.note-form'))form.addEventListener('submit',async event=>{{event.preventDefault();const button=form.querySelector('button');button.disabled=true;try{{const response=await fetch('/api/queue',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{article_id:form.dataset.articleId,note:form.elements.note.value}})}});if(!response.ok)throw new Error('保存笔记失败');location.reload()}}catch(error){{button.disabled=false;alert(error.message)}}}});for(const button of document.querySelectorAll('.remove'))button.addEventListener('click',async()=>{{button.disabled=true;try{{const response=await fetch('/api/queue?article_id='+encodeURIComponent(button.dataset.articleId),{{method:'DELETE'}});if(!response.ok)throw new Error('移出失败');location.reload()}}catch(error){{button.disabled=false;alert(error.message)}}}});</script>
</body></html>'''


_CALENDAR_PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>阅读日历 · Feedloom</title><style>
:root{color-scheme:light;--ink:#19252b;--muted:#66767c;--line:#dce5e5;--paper:#f4f7f5;--green:#146b55;--pale:#e2f1eb}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#fff;border-bottom:1px solid var(--line);padding:18px max(20px,calc((100vw - 900px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}h1{font-size:22px;margin:0}header a{color:var(--green)}main{max-width:900px;margin:26px auto;padding:0 20px}.panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:20px;margin-bottom:16px}.controls{display:flex;align-items:end;gap:10px;flex-wrap:wrap}.controls label{display:grid;gap:4px;color:var(--muted);font-size:13px}.controls input,.controls select{min-width:190px;border:1px solid var(--line);border-radius:8px;background:#fff;padding:10px;color:var(--ink);font:inherit}.controls button,article button{border:0;border-radius:8px;background:var(--green);color:#fff;padding:10px 14px;font:inherit;cursor:pointer}.controls button.secondary,article button{background:var(--pale);color:var(--green)}button:disabled{opacity:.6;cursor:wait}#calendarStatus{min-height:1.5em;color:var(--muted);font-size:14px}.calendar-list{display:grid;gap:10px}article{border:1px solid var(--line);border-radius:9px;padding:14px;display:flex;justify-content:space-between;align-items:center;gap:14px}article h2{font-size:17px;margin:0 0 4px}article p{font-size:13px;color:var(--muted);margin:0}.empty{color:var(--muted);padding:18px;text-align:center}@media(max-width:600px){header{align-items:flex-start;flex-direction:column}main{margin:16px auto;padding:0 12px}.panel{padding:15px}article{align-items:flex-start;flex-direction:column}.controls input,.controls select{min-width:0;width:100%}.controls label{flex:1 1 100%}}
</style></head><body><header><h1>阅读日历</h1><a href="/">返回 Feedloom 阅读简报</a></header>
<main><section class="panel"><h2>安排阅读计划</h2><p>选择日期和未读文章即可安排；再次安排同一篇文章会更新日期。</p><form class="controls" id="scheduleForm"><label for="calendarDate">计划日期<input id="calendarDate" type="date" value="__SELECTED_DATE__" required></label><label for="articlePicker">订阅文章<select id="articlePicker" required><option value="">正在加载文章…</option></select></label><button id="scheduleButton" type="submit">安排阅读</button><button id="previousDay" class="secondary" type="button">前一天</button><button id="nextDay" class="secondary" type="button">后一天</button></form><p id="calendarStatus" role="status" aria-live="polite"></p></section>
<section class="panel"><h2 id="calendarHeading">当天计划</h2><div class="calendar-list" id="calendarArticles"></div></section></main>
<script>
const dateInput=document.querySelector('#calendarDate'),articlePicker=document.querySelector('#articlePicker'),calendarList=document.querySelector('#calendarArticles'),calendarHeading=document.querySelector('#calendarHeading'),calendarStatus=document.querySelector('#calendarStatus'),scheduleButton=document.querySelector('#scheduleButton');
async function api(url,options){const response=await fetch(url,options);const data=await response.json();if(!response.ok)throw new Error(data.error||'请求失败');return data}
function safeArticleUrl(value){try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.href:''}catch{return ''}}
async function loadCalendar(){const selectedDate=dateInput.value;calendarHeading.textContent=selectedDate+' 阅读计划';calendarList.replaceChildren();try{const result=await api('/api/reading-calendar?date='+encodeURIComponent(selectedDate));if(!result.articles.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='这一天还没有安排阅读。';calendarList.append(empty);return}for(const item of result.articles){const row=document.createElement('article'),details=document.createElement('div'),title=document.createElement('h2'),meta=document.createElement('p'),remove=document.createElement('button');const href=safeArticleUrl(item.link);if(href){const link=document.createElement('a');link.href=href;link.target='_blank';link.rel='noopener noreferrer';link.textContent=item.title||'（无标题）';title.append(link)}else title.textContent=item.title||'（无标题）';meta.textContent=[item.feed_title,item.published,item.read_at?'已读':'未读'].filter(Boolean).join(' · ');details.append(title,meta);remove.type='button';remove.textContent='取消计划';remove.addEventListener('click',async()=>{remove.disabled=true;try{await api('/api/reading-calendar?article_id='+encodeURIComponent(item.id),{method:'DELETE'});calendarStatus.textContent='已取消阅读计划。';await loadCalendar();await loadArticleOptions()}catch(error){calendarStatus.textContent=error.message;remove.disabled=false}});row.append(details,remove);calendarList.append(row)}}catch(error){calendarStatus.textContent=error.message}}
async function loadArticleOptions(){const [articleData,calendarData]=await Promise.all([api('/api/articles'),api('/api/reading-calendar')]);const scheduled=new Map(calendarData.articles.map(item=>[item.id,item]));articlePicker.replaceChildren(new Option('选择一篇文章',''));for(const article of articleData.articles){if(article.duplicate_absorbed)continue;if(article.read_at&&!scheduled.has(article.id))continue;const option=new Option([article.title||'（无标题）',article.feed_title].filter(Boolean).join(' · '),article.id);const current=scheduled.get(article.id);if(current)option.textContent+='（已安排 '+current.scheduled_date+'）';articlePicker.add(option)}}
document.querySelector('#scheduleForm').addEventListener('submit',async event=>{event.preventDefault();if(!dateInput.value||!articlePicker.value)return;scheduleButton.disabled=true;try{await api('/api/reading-calendar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:articlePicker.value,scheduled_date:dateInput.value})});calendarStatus.textContent='阅读计划已保存。';await loadCalendar();await loadArticleOptions()}catch(error){calendarStatus.textContent=error.message}finally{scheduleButton.disabled=false}});
dateInput.addEventListener('change',loadCalendar);document.querySelector('#previousDay').addEventListener('click',()=>changeDay(-1));document.querySelector('#nextDay').addEventListener('click',()=>changeDay(1));function changeDay(offset){const selected=new Date(dateInput.value+'T12:00:00');selected.setDate(selected.getDate()+offset);dateInput.value=[selected.getFullYear(),String(selected.getMonth()+1).padStart(2,'0'),String(selected.getDate()).padStart(2,'0')].join('-');loadCalendar()}
Promise.all([loadCalendar(),loadArticleOptions()]).catch(error=>{calendarStatus.textContent=error.message});
</script></body></html>"""


_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Feedloom · 阅读简报</title>
<style>
:root{color-scheme:light;--ink:#19252b;--muted:#66767c;--line:#dce5e5;--paper:#f4f7f5;--green:#146b55;--pale:#e2f1eb}
*{box-sizing:border-box}[hidden]{display:none!important}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#fff;border-bottom:1px solid var(--line);padding:20px max(22px,calc((100vw - 1120px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}
h1{font-size:21px;margin:0;letter-spacing:.01em}header p{margin:3px 0 0;color:var(--muted);font-size:13px}.actions{display:flex;gap:9px;flex-wrap:wrap}.opml-export-group{display:flex;align-items:center;gap:7px;color:var(--muted);font-size:13px}.opml-export-group select{max-width:210px;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff;color:var(--ink)}
dialog.keyboard-help{width:min(440px,calc(100vw - 32px));border:1px solid var(--line);border-radius:12px;padding:0;color:var(--ink);box-shadow:0 20px 60px #19252b33}dialog.keyboard-help::backdrop{background:#19252b66}.keyboard-help-content{padding:20px}.keyboard-help h2{font-size:19px;margin:0 0 8px}.keyboard-help p{margin:0 0 13px;color:var(--muted);font-size:13px}.keyboard-help-list{display:grid;grid-template-columns:auto 1fr;gap:9px 14px;align-items:center;margin:0 0 18px}.keyboard-help-list dt{justify-self:start;min-width:30px;padding:3px 8px;border:1px solid var(--line);border-radius:6px;background:var(--paper);font:600 13px ui-monospace,SFMono-Regular,Consolas,monospace;text-align:center}.keyboard-help-list dd{margin:0;font-size:14px}.keyboard-help-actions{display:flex;justify-content:flex-end}.keyboard-help-actions button{min-width:72px}
dialog.old-unread-dialog{width:min(680px,calc(100vw - 32px));max-height:85vh;border:1px solid var(--line);border-radius:12px;padding:0;color:var(--ink);box-shadow:0 20px 60px #19252b33}dialog.old-unread-dialog::backdrop{background:#19252b66}.old-unread-content{padding:20px}.old-unread-content h2{font-size:19px;margin:0 0 12px}.old-unread-date{display:flex;gap:8px;align-items:center;color:#405158;font-size:14px}.old-unread-date input{border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit}.old-unread-status,.old-unread-summary{color:var(--muted);font-size:13px}.old-unread-status{min-height:20px;margin:10px 0}.old-unread-summary{margin:10px 0}.old-unread-list{display:grid;gap:6px;max-height:42vh;overflow:auto;margin:10px 0}.old-unread-item{display:flex;gap:9px;align-items:flex-start;padding:9px;border:1px solid var(--line);border-radius:8px;font-size:14px}.old-unread-item input{margin-top:5px}.old-unread-item small{display:block;color:var(--muted);font-size:12px}.old-unread-actions{display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-top:14px}
button,.download{border:0;border-radius:8px;background:var(--green);color:#fff;padding:10px 14px;font:inherit;font-size:14px;cursor:pointer;text-decoration:none;display:inline-block}
button.secondary,.download{background:var(--pale);color:var(--green)}button:disabled{opacity:.6;cursor:wait}
main{max-width:1120px;margin:24px auto;padding:0 20px;display:grid;grid-template-columns:230px minmax(0,1fr);gap:22px}
aside,.panel{background:#fff;border:1px solid var(--line);border-radius:12px}.sidebar{padding:16px}.sidebar h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 12px}
.feed-list{display:grid;gap:5px}.feed{padding:9px 10px;border-radius:7px;cursor:pointer;color:#405158;font-size:14px;overflow-wrap:anywhere}.feed:hover,.feed.active{background:var(--pale);color:var(--green)}.feed small{display:block;color:var(--muted);font-size:12px}.feed small.feed-status.failed,.feed small.feed-error{color:#a3382b;font-weight:600}.feed small.feed-error{font-weight:400;overflow-wrap:anywhere}
.old-unread-button{margin-top:8px;padding:5px 8px;font-size:12px}
.content{min-width:0}.navigation,.tools{display:flex;gap:10px;margin-bottom:14px;align-items:center;flex-wrap:wrap}.navigation button.active{background:var(--green);color:#fff}.tools input,.tools select,.queue-topic{min-width:0;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff}.tools input{flex:1}.tools select{max-width:240px}.notice{color:var(--muted);font-size:13px;min-height:22px;margin:0 0 7px}
.articles{display:grid;gap:12px}.article{padding:17px 19px}.article h2{font-size:18px;line-height:1.4;margin:0 0 6px}.article h2 a{color:inherit;text-decoration:none}.article h2 a:hover{color:var(--green)}.meta{font-size:12px;color:var(--muted);margin-bottom:10px}.summary{margin:0;color:#39494f;white-space:pre-wrap;overflow-wrap:anywhere}.empty{padding:28px;text-align:center;color:var(--muted)}
.duplicate-badge{display:inline-block;margin:0 0 9px;padding:3px 9px;border-radius:999px;background:#fff0d8;color:#805920;font-size:12px}.duplicate-sources{display:grid;gap:7px;margin:10px 0}.duplicate-source{font-size:13px;color:#405158}.duplicate-source a{color:var(--green);margin-left:5px}.duplicate-merge{margin-top:9px}
.brief{display:none;margin-top:20px;padding:18px}.brief h2{font-size:17px;margin:0 0 12px}.brief .article h3{font-size:16px;margin:0 0 7px}.brief pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace;margin:10px 0 0;color:#29383e}.brief details{margin-top:12px}.brief .download{margin-top:14px}
.queue-action,.queue-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}.queue-topic{width:min(230px,100%);flex:1}.queue-action button,.queue-actions button,.detail-link{padding:7px 10px;font-size:13px}.queue-position{font-size:12px;color:var(--muted)}.queue-position-input{width:70px;min-width:70px!important;padding:7px!important}.queue-reader{padding:18px;margin-bottom:14px}.queue-reader h2{font-size:19px;margin:0 0 8px}.queue-reader-status{color:var(--muted);font-size:13px;margin:0 0 8px}.article-detail{margin-top:11px;border-top:1px solid var(--line);padding-top:10px}.article-detail summary{color:var(--green);cursor:pointer;font-size:14px}.article-detail .summary{margin-top:9px}.article-detail .full-content{margin-top:9px;color:#39494f;white-space:pre-wrap;overflow-wrap:anywhere}.fulltext-controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}.fulltext-status{color:var(--muted);font-size:13px;margin:8px 0 0}.fulltext-pane h3{font-size:17px;line-height:1.45;margin:12px 0 8px}.fulltext-body{color:#39494f;overflow-wrap:anywhere}.fulltext-body p{margin:0 0 12px;white-space:pre-wrap}.fulltext-body pre{overflow:auto;padding:12px;background:#f4f7f5;border-radius:8px}.fulltext-body blockquote{margin:12px 0;padding-left:14px;border-left:3px solid var(--line);color:#53636a}.fulltext-body a{color:var(--green)}.topic-label{display:inline-block;margin:0 8px 7px 0;padding:2px 8px;border-radius:999px;background:var(--pale);color:var(--green);font-size:12px}.queue-status{color:var(--muted);font-size:13px}.queue-filter{display:flex;align-items:center;gap:7px;color:#405158;font-size:14px}.queue-filter input{width:auto;flex:none}
.bilingual-controls{align-items:center}.bilingual-entry-title{font-size:14px;margin:0}.bilingual-entry-hint{width:100%;margin:0;color:var(--muted);font-size:13px}.bilingual-reader{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}.bilingual-reader h4{font-size:15px;margin:0 0 10px}.bilingual-paragraph{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:11px 0;border-bottom:1px solid #edf1f1}.bilingual-paragraph p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}.bilingual-paragraph .translation{color:#405158}.bilingual-meta{font-size:12px;color:var(--muted);margin:0 0 8px}@media(max-width:650px){.bilingual-paragraph{grid-template-columns:1fr;gap:5px}}
.article-ai-summary{margin:13px 0;padding:13px 15px;border:1px solid #cfe4da;border-radius:10px;background:#f5faf7}.article-ai-summary h3{font-size:15px;margin:0}.article-ai-summary-head{display:flex;justify-content:space-between;align-items:center;gap:10px}.article-ai-summary-state,.article-ai-summary-status{font-size:12px;color:var(--muted)}.article-ai-summary-state{padding:2px 8px;border-radius:999px;background:#fff}.article-ai-summary-actions{display:flex;gap:7px;flex-wrap:wrap;margin-top:10px}.article-ai-summary-actions button{padding:6px 9px;font-size:12px}.article-ai-summary-points{margin:9px 0 7px;padding-left:20px}.article-ai-summary-points li{margin:3px 0}.article-ai-summary-for{font-size:13px;color:#405158;margin:7px 0}.article-ai-summary-meta{font-size:12px;color:var(--muted);margin:0}.article-ai-summary-original{display:inline-block;margin-top:8px;color:var(--green);font-size:13px}.article-ai-summary-status{margin:8px 0 0;min-height:18px}.article-ai-summary.compact{padding:11px 13px;margin:12px 0 0}.article-ai-summary.compact h3{font-size:14px}
.opml-panel{padding:16px;margin:0 0 14px}.opml-panel h2{font-size:17px;margin:0 0 8px}.opml-list{display:grid;gap:7px;max-height:300px;overflow:auto;margin:12px 0}.opml-item{display:flex;gap:9px;align-items:flex-start;padding:8px;border:1px solid var(--line);border-radius:8px;font-size:13px;overflow-wrap:anywhere}.opml-item input{margin-top:4px}.opml-item small{display:block;color:var(--muted)}.opml-actions{display:flex;gap:8px;flex-wrap:wrap}
body.opml-dragging{outline:3px dashed var(--green);outline-offset:-8px}
.selection-toolbar,.topic-editor,.topic-row-actions{display:flex;gap:9px;align-items:center;flex-wrap:wrap}.selection-toolbar{margin:12px 0;padding:13px;background:#fff;border:1px solid var(--line);border-radius:10px}.selection-toolbar input[type=text]{flex:1;min-width:180px;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit}.brief-select{display:flex;align-items:center;gap:7px;color:var(--green);font-size:13px;margin-bottom:8px}.brief-select input{width:17px;height:17px;accent-color:var(--green)}.topic-view{display:grid;gap:16px}.topic-editor,.topic-list,.topic-preview{padding:17px}.topic-editor h2,.topic-preview h2{font-size:17px;margin:0 0 10px}.topic-editor p{margin:0;color:var(--muted);font-size:13px}.topic-editor input{flex:1;min-width:180px;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit}.topic-list{display:grid;gap:10px}.topic-row{padding:12px 0;border-bottom:1px solid var(--line)}.topic-row:last-child{border-bottom:0;padding-bottom:0}.topic-row h3{margin:0 0 3px;font-size:16px}.topic-row small{color:var(--muted)}.topic-row-actions{margin-top:8px}.topic-preview .article{margin-top:10px}.topic-preview pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace;padding:12px;background:#f7faf8;border-radius:8px}.topic-preview .download{margin-top:10px}
main.digest-mode,main.queue-mode,main.topic-mode,main.rules-mode,main.keywordWatch-mode,main.keywordRules-mode,main.muteRules-mode,main.health-mode,main.highlights-mode{grid-template-columns:minmax(0,1fr)}
main.mutedArticles-mode{grid-template-columns:minmax(0,1fr)}
.mute-view{display:grid;gap:14px}.mute-editor,.mute-list,.mute-preview{padding:17px}.mute-editor h2,.mute-list h2,.mute-preview h2{font-size:17px;margin:0 0 10px}.mute-editor p,.mute-preview p{margin:0 0 12px;color:var(--muted);font-size:13px}.mute-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.mute-form input[type=text],.mute-form select{min-width:0;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff}.mute-form .mute-form-wide{grid-column:1/-1}.mute-form label{display:flex;align-items:center;gap:7px;font-size:14px}.mute-form label input{width:17px;height:17px;accent-color:var(--green)}.mute-actions,.mute-row-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.mute-rules,.muted-article-list{display:grid;gap:10px}.mute-rule-row,.muted-article{padding:12px 0;border-bottom:1px solid var(--line)}.mute-rule-row:last-child,.muted-article:last-child{border-bottom:0;padding-bottom:0}.mute-rule-row h3,.muted-article h3{margin:0 0 4px;font-size:16px}.mute-rule-meta,.mute-article-meta{color:var(--muted);font-size:13px}.mute-rule-reasons{margin:10px 0 0;padding-left:20px;color:#405158;font-size:13px}.mute-preview-list{display:grid;gap:9px;margin-top:12px}.mute-preview-article{padding:11px;border:1px solid var(--line);border-radius:8px}.mute-preview-article h3{font-size:15px;margin:0 0 4px}.mute-preview-article p{margin:0;color:var(--muted);font-size:13px}.muted-article h3 a{color:inherit;text-decoration:none}.muted-article h3 a:hover{color:var(--green)}.mute-article-reasons{display:grid;gap:3px;margin:8px 0;color:#405158;font-size:13px}
.highlight-list{display:grid;gap:12px}.highlight-card{padding:17px 19px}.highlight-card h2{font-size:17px;line-height:1.4;margin:0 0 6px}.highlight-meta{font-size:12px;color:var(--muted);margin-bottom:11px}.highlight-quote{margin:0 0 12px;padding-left:13px;border-left:3px solid var(--green);white-space:pre-wrap;overflow-wrap:anywhere}.highlight-note{margin:0 0 12px;color:#53636a;white-space:pre-wrap;overflow-wrap:anywhere}.highlight-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.highlight-actions button{padding:7px 10px;font-size:13px}.highlight-select{display:flex;align-items:center;gap:6px;color:var(--muted);font-size:13px}.highlight-select input{width:auto;flex:none;accent-color:var(--green)}
.reader-highlights{margin-top:14px;padding:12px;background:#f7faf8;border:1px solid var(--line);border-radius:9px}.reader-highlights h4{font-size:15px;margin:0 0 8px}.reader-highlight-form,.reader-highlight-item{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:start}.reader-highlight-form{margin:8px 0 12px}.reader-highlight-form textarea,.reader-highlight-item textarea{width:100%;min-height:62px;border:1px solid var(--line);border-radius:7px;padding:8px;font:inherit;resize:vertical}.reader-highlight-list{display:grid;gap:8px}.reader-highlight-item{padding:8px 0;border-top:1px solid var(--line)}.reader-highlight-item blockquote{grid-column:1/-1;margin:0;padding-left:10px;border-left:3px solid var(--green);white-space:pre-wrap}.reader-highlight-actions{display:flex;gap:6px;flex-wrap:wrap}.reader-highlight-actions button{padding:6px 9px;font-size:12px}
.rule-editor,.rule-list,.rule-preview{padding:17px}.rule-editor h2,.rule-list h2,.rule-preview h2{font-size:17px;margin:0 0 10px}.rule-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.rule-form input[type=text],.rule-form select{min-width:0;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff}.rule-form .rule-checks{display:flex;gap:14px;align-items:center;flex-wrap:wrap}.rule-form .rule-checks label{display:flex;gap:6px;align-items:center;font-size:14px}.rule-form .rule-buttons{display:flex;gap:8px;flex-wrap:wrap}.rule-row{padding:13px 0;border-bottom:1px solid var(--line)}.rule-row:last-child{border-bottom:0;padding-bottom:0}.rule-row h3{margin:0 0 3px;font-size:16px}.rule-row small{color:var(--muted)}.rule-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:9px}.rule-preview .article{margin-top:10px}.tag-filter{max-width:220px}
.newsletter-panel{padding:17px;margin-top:18px}.newsletter-panel h2{font-size:17px;margin:0 0 10px}.newsletter-panel .newsletter-tools{display:flex;gap:9px;align-items:center;flex-wrap:wrap}.newsletter-panel input[type=text]{flex:1;min-width:190px;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit}.newsletter-previews{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:14px}.newsletter-preview{min-width:0}.newsletter-preview h3{font-size:14px;margin:0 0 7px}.newsletter-preview iframe,.newsletter-preview pre{width:100%;height:420px;border:1px solid var(--line);border-radius:8px;background:#fff}.newsletter-preview pre{padding:12px;white-space:pre-wrap;overflow:auto;font:13px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;margin:0}.newsletter-preview iframe{display:block}@media(max-width:700px){.newsletter-previews{grid-template-columns:1fr}.newsletter-preview iframe,.newsletter-preview pre{height:320px}}
@media(max-width:700px){header{align-items:flex-start;flex-direction:column}main{grid-template-columns:1fr;margin-top:15px;padding:0 12px}.sidebar{padding:12px}.feed-list{display:flex;overflow-x:auto}.feed{flex:0 0 auto;max-width:190px}.tools{flex-wrap:wrap}.tools input{flex-basis:100%}}
.digest-group{display:grid;gap:12px;margin-bottom:22px}.digest-group h2{font-size:19px;margin:0}.digest-group .article h3{font-size:18px;line-height:1.4;margin:0 0 6px}.digest-filter{display:flex;gap:7px;align-items:center;font-size:14px;color:#405158}.digest-status{margin:0 0 16px;color:var(--muted);font-size:14px}.digest-warning{color:#805920}.digest-controls{margin-bottom:12px}
.health-list{display:grid;gap:12px}.health-row{padding:17px 19px}.health-row h2{font-size:17px;margin:0 0 6px;overflow-wrap:anywhere}.health-meta{color:var(--muted);font-size:13px;margin:0 0 9px}.health-badges{display:flex;gap:7px;flex-wrap:wrap;margin:0 0 8px}.health-badge{display:inline-block;border-radius:999px;padding:3px 9px;background:var(--pale);color:var(--green);font-size:12px}.health-badge.failure,.health-badge.stale{background:#fff0d8;color:#805920}.health-error{margin:0;color:#805920;white-space:pre-wrap;overflow-wrap:anywhere}.health-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}.health-result{padding:17px;margin:0 0 14px}.health-result h2{font-size:17px;margin:0 0 8px}.health-result p{margin:5px 0}.health-result .error{color:#805920}.health-result-articles{display:grid;gap:8px;margin-top:10px}.health-result-article{padding:10px;border:1px solid var(--line);border-radius:8px}.health-result-article a{color:var(--green)}
.stats-controls{display:flex;gap:8px;align-items:center;margin-bottom:14px}.stats-controls input{border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit;background:#fff}.stats-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:14px}.stats-card{padding:18px}.stats-card button{display:block;width:100%;text-align:left;background:transparent;color:inherit;padding:0}.stats-card button:hover{color:var(--green)}.stats-card-title{display:block;font-size:14px;color:var(--muted);font-weight:500;margin:0 0 5px}.stats-value{display:block;font-size:30px;font-weight:650;line-height:1.2}.stats-change{display:block;font-size:13px;color:var(--muted);margin-top:5px}.stats-sources{display:grid;gap:8px}.stats-source{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 15px}.stats-source-name{min-width:0;overflow-wrap:anywhere}.stats-source-actions{display:flex;gap:7px;flex-wrap:wrap}.stats-source-actions button{padding:6px 9px;font-size:13px}.stats-empty{padding:20px;color:var(--muted)}
.health-filter{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:14px}.health-filter select{border:1px solid var(--line);border-radius:8px;padding:9px 11px;background:#fff;color:var(--ink);font:inherit}.health-candidate{margin:0;color:#405158;font-size:13px;overflow-wrap:anywhere}.health-candidate button{margin:8px 0 0}
.epub-panel{padding:16px;margin:0 0 14px}.epub-panel h2{font-size:17px;margin:0 0 5px}.epub-panel p{margin:0 0 10px;color:var(--muted);font-size:13px}.epub-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.epub-tools input{flex:1;min-width:190px;border:1px solid var(--line);border-radius:8px;padding:9px 11px;font:inherit}.epub-count{font-size:13px;color:var(--muted)}.epub-preview-list{display:grid;gap:5px;margin:8px 0 0;padding-left:24px;font-size:13px}.epub-preview-note{color:var(--muted);font-size:12px}.epub-selected{display:grid;gap:6px;margin:12px 0 0;padding:0;list-style:none}.epub-selected li{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px}.epub-selected .epub-item-title{flex:1;min-width:0;overflow-wrap:anywhere}.epub-selected small{display:block;color:var(--muted)}.epub-selected button{padding:5px 8px;font-size:12px}.epub-status{display:block;margin:0 0 8px;color:var(--muted);font-size:12px}.epub-select{display:flex;align-items:center;gap:7px;color:var(--green);font-size:13px;margin-bottom:7px}.epub-select input{width:17px;height:17px;accent-color:var(--green)}.epub-select:has(input:disabled){color:var(--muted)}
.newsletter-panel{margin-bottom:14px}.newsletter-mode .epub-panel,.newsletter-mode .selection-toolbar,.newsletter-mode .topic-select,.newsletter-mode .epub-select,.newsletter-mode .epub-status{display:none}
</style>
</head>
<body>
<header><div><h1>Feedloom 阅读简报</h1><p>把订阅源里的新文章整理到一处</p></div><div class="actions"><input id="opmlFile" type="file" accept=".opml,.xml,text/xml,application/xml" hidden><a class="download" href="/calendar">阅读日历</a><button class="secondary" id="keyboardHelpBtn" type="button" aria-haspopup="dialog">键盘快捷键</button><button class="secondary" id="opmlImportBtn" type="button">导入 OPML</button><label class="opml-export-group">导出范围<select id="opmlExportGroup" aria-label="选择 OPML 导出分组"><option value="">全部订阅</option></select></label><a class="download" id="opmlExportLink" href="/subscriptions.opml" download="feedloom-subscriptions.opml">导出 OPML</a><p class="notice" id="opmlExportStatus" role="status" aria-live="polite"></p><button class="secondary" id="digestGenerateBtn">生成每日摘要</button><button id="refreshBtn">更新订阅源</button></div></header>
<dialog class="keyboard-help" id="keyboardHelpDialog" aria-labelledby="keyboardHelpTitle"><div class="keyboard-help-content"><h2 id="keyboardHelpTitle">键盘快捷键</h2><p>打开文章阅读后使用这些按键连续处理文章。输入框或选中文本时不会触发阅读命令。</p><dl class="keyboard-help-list"><dt>J</dt><dd>下一篇文章</dd><dt>K</dt><dd>上一篇文章</dd><dt>M</dt><dd>标记已读并继续</dd><dt>S</dt><dd>收藏或取消收藏当前文章</dd><dt>L</dt><dd>加入或移出稍后阅读队列</dd><dt>?</dt><dd>打开或关闭此提示</dd></dl><div class="keyboard-help-actions"><button class="secondary" id="keyboardHelpClose" type="button">关闭</button></div></div></dialog>
<dialog class="old-unread-dialog" id="oldUnreadDialog" aria-labelledby="oldUnreadTitle"><div class="old-unread-content"><h2 id="oldUnreadTitle">清理旧未读</h2><label class="old-unread-date">截止日期<input id="oldUnreadCutoff" type="date"></label><p class="old-unread-status" id="oldUnreadStatus" aria-live="polite">先选择截止日期并预览符合条件的文章。</p><p class="old-unread-summary" id="oldUnreadSummary" hidden></p><div class="old-unread-list" id="oldUnreadList"></div><div class="old-unread-actions"><button class="secondary" id="oldUnreadClose" type="button">关闭</button><button class="secondary" id="oldUnreadPreview" type="button">预览旧未读</button><button id="oldUnreadConfirm" type="button" disabled>标记所选为已读</button></div></div></dialog>
<main class="digest-mode">
<aside class="sidebar" hidden><h2>订阅源</h2><div class="feed-list" id="feeds"><div class="feed">正在加载…</div></div></aside>
<section class="content"><section class="panel opml-panel" id="opmlPanel" hidden><h2>导入 OPML 订阅</h2><p class="notice" id="opmlSummary"></p><div class="opml-list" id="opmlList"></div><div class="opml-actions"><button id="opmlConfirm" type="button">确认导入所选订阅</button><button class="secondary" id="opmlCancel" type="button">取消</button></div></section>
<section class="panel opml-panel" id="opmlImportResults" hidden aria-labelledby="opmlImportResultsTitle"><h2 id="opmlImportResultsTitle">OPML 导入结果</h2><p class="notice" id="opmlImportResultsSummary" role="status" aria-live="polite"></p><div class="opml-list" id="opmlImportResultsList"></div></section>
<nav class="navigation" aria-label="阅读导航"><button class="active" id="digestTab" type="button">每日摘要</button><button class="secondary" id="articlesTab" type="button">订阅文章</button><button class="secondary" id="savedSearchesTab" type="button">已保存筛选</button><button class="secondary" id="newsletterTab" type="button">邮件简报</button><button class="secondary" id="readingStatsTab" type="button">阅读统计</button><button class="secondary" id="queueTab" type="button">稍后阅读</button><button class="secondary" id="highlightsTab" type="button">摘录</button><button class="secondary" id="topicsTab" type="button">专题简报</button><button class="secondary" id="rulesTab" type="button">自动分类</button><button class="secondary" id="keywordWatchTab" type="button">关键词关注</button><button class="secondary" id="keywordRulesTab" type="button">关键词规则</button><button class="secondary" id="muteRulesTab" type="button">关键词屏蔽</button><button class="secondary" id="mutedArticlesTab" type="button">已隐藏文章</button><button class="secondary" id="healthTab" type="button">订阅源状态</button></nav><p class="notice" id="notice" aria-live="polite"></p><section id="readingStatsView" hidden><div class="stats-controls"><button class="secondary" id="statsPreviousWeek" type="button" aria-label="查看上一周">上一周</button><label for="statsWeek">统计周（选择日期所在周）</label><input id="statsWeek" type="date"><button class="secondary" id="statsNextWeek" type="button" aria-label="查看下一周">下一周</button></div><p class="notice" id="statsPeriod" aria-live="polite"></p><div class="stats-grid" id="statsCards"></div><h2>订阅来源分布</h2><div class="stats-sources" id="statsSources"></div></section><section id="healthView" hidden><div class="tools"><label class="health-filter">筛选<select id="healthFilter"><option value="all">全部订阅源</option><option value="anomalies">仅显示异常订阅</option></select></label><button class="secondary" id="healthReload" type="button">刷新状态</button></div><p class="notice">查看来源状态、最近成功与尝试时间、已收录文章数和失败原因。失败时已有文章会保留，并可单独重试；跳转后的地址需确认后更新。</p><div class="health-list" id="healthFeeds"></div><section class="panel health-result" id="healthResult" hidden><h2>本次抓取结果</h2><p id="healthResultSummary"></p><div id="healthResultError"></div><div class="health-result-articles" id="healthResultArticles"></div><div class="health-result-actions"><button class="secondary" id="healthResultOpen" type="button" hidden>在订阅文章中查看</button><button class="secondary" id="healthResultRetry" type="button" hidden>再次重试该订阅源</button></div></section></section><section id="digestView">
<div class="tools digest-controls">
<label class="digest-filter">日期<select id="digestDate" aria-label="按日期筛选每日摘要"><option value="">今天</option></select></label>
<label class="digest-filter">订阅源<select id="digestFeed" aria-label="按订阅源筛选每日摘要"><option value="">全部订阅源</option></select></label>
<label class="digest-filter">标签<select id="digestTag" aria-label="按标签筛选每日摘要"><option value="">全部标签</option></select></label>
<label class="digest-filter">分组<select id="digestGroupBy" aria-label="选择每日摘要分组方式"><option value="topic">主题</option><option value="source">订阅源</option><option value="tag">标签</option></select></label>
<button class="secondary" id="digestClearBtn" type="button">清除筛选</button>
</div>
<p class="digest-status" id="digestStatus" aria-live="polite">正在整理未读文章…</p>
<div id="digestGroups"></div>
</section><section id="articleView" hidden><div class="tools"><input id="search" type="search" placeholder="搜索文章标题和正文…" aria-label="搜索文章标题和正文"><select id="articleDateFilter" aria-label="按日期筛选文章"><option value="">全部日期</option></select><select id="articleReadFilter" aria-label="按阅读状态筛选"><option value="">全部阅读状态</option><option value="read">已读</option><option value="unread">未读</option></select><label class="health-filter">已读统计周<input id="articleReadWeek" type="date" aria-label="已读统计周，按所选日期所在周筛选"></label><select id="tagFilter" class="tag-filter" aria-label="按标签筛选"><option value="">全部标签</option></select><select id="articleSort" aria-label="文章列表排序"><option value="newest">最新优先</option><option value="oldest">最早优先</option><option value="title">标题排序</option></select><button class="secondary" id="clearBtn">清除筛选</button></div><section class="panel newsletter-panel" id="newsletterPanel"><h2>邮件简报</h2><p class="notice">按日期、订阅源和阅读状态筛选后勾选文章。选择会跨筛选保留，并可单独设置简报排序。</p><div class="newsletter-tools"><strong id="newsletterSelectionCount">已选 0 篇文章</strong><select id="newsletterSort" aria-label="简报文章排序"><option value="newest">最新优先</option><option value="oldest">最早优先</option><option value="title">标题排序</option><option value="selected">按加入选择顺序</option></select><input id="newsletterTitle" type="text" value="订阅文章简报" aria-label="邮件简报标题" placeholder="邮件简报标题"><button id="generateNewsletterBtn" type="button" disabled>生成邮件简报</button><button class="secondary" id="selectNewsletterResults" type="button">选择当前筛选结果</button><button class="secondary" id="clearNewsletterSelection" type="button">清空选择</button></div><section id="newsletterPreview" hidden><p class="notice" id="newsletterStatus" aria-live="polite"></p><div class="newsletter-tools"><button class="secondary" id="copyNewsletterHtml" type="button">复制 HTML</button><button class="secondary" id="copyNewsletterText" type="button">复制纯文本</button><button class="secondary" id="downloadNewsletterHtml" type="button">下载 HTML</button><button class="secondary" id="downloadNewsletterText" type="button">下载纯文本</button></div><div class="newsletter-previews"><section class="newsletter-preview"><h3>HTML 预览</h3><iframe id="newsletterHtmlPreview" title="邮件简报 HTML 预览" sandbox=""></iframe></section><section class="newsletter-preview"><h3>纯文本预览</h3><pre id="newsletterTextPreview"></pre></section></div></section></section><section class="panel epub-panel"><h2>制作离线阅读包</h2><p>勾选文章并调整章节顺序。导出只使用本地已保存内容，不会重新抓取或更改阅读状态。</p><div class="epub-tools"><strong class="epub-count" id="epubSelectionCount">已选 0 篇</strong><select id="epubSummaryPolicy" aria-label="摘要文章处理方式"><option value="keep">保留摘要</option><option value="skip">跳过摘要</option></select><input id="epubTitle" type="text" value="Feedloom 离线阅读包" aria-label="阅读包书名" placeholder="阅读包书名"><button class="secondary" id="selectEpubResults" type="button">选择当前筛选结果</button><button id="downloadEpub" type="button" disabled>下载 EPUB</button><button class="secondary" id="downloadReadingHtml" type="button" disabled>下载网页</button><button class="secondary" id="clearEpubSelection" type="button">清空选择</button></div><ol id="epubSelected" class="epub-selected"></ol><p id="epubPreviewStatus" class="epub-preview-note" aria-live="polite">预计纳入 0 篇。</p><ol id="epubIncludedPreview" class="epub-preview-list"></ol><p id="epubSkippedPreview" class="epub-preview-note"></p></section><div class="selection-toolbar"><strong id="selectionCount">已选 0 篇文章</strong><input id="topicTitle" type="text" placeholder="输入专题标题，例如：本周人工智能动态" aria-label="专题标题"><button id="saveTopicBtn" type="button" disabled>创建专题简报</button><button class="secondary" id="clearTopicSelection" type="button">清空选择</button></div><div class="articles" id="articles"></div></section><section id="highlightsView" hidden><div class="tools"><input id="highlightSearch" type="search" placeholder="搜索摘录、备注或文章标题…" aria-label="搜索摘录、备注或文章标题"><select id="highlightFeed" aria-label="按订阅来源筛选摘录"><option value="">全部订阅来源</option></select><select id="highlightTag" aria-label="按文章标签筛选摘录"><option value="">全部标签</option></select><strong id="highlightSelectionCount">已选 0 条摘录</strong><button class="secondary" id="exportHighlightsBtn" type="button" disabled>导出所选摘录</button></div><div class="highlight-list" id="highlights"></div></section><section id="queueView" hidden><div class="tools"><select id="queueTopic" aria-label="按主题筛选"><option value="">全部主题</option></select><label class="queue-filter"><input id="unreadOnly" type="checkbox">只看未读</label><a class="download" id="queueExport" href="/queue.md" download="feedloom-reading-queue.md">导出 Markdown</a></div><section class="panel queue-reader" id="queueReader" hidden><h2 id="queueReaderTitle"></h2><p class="queue-reader-status" id="queueReaderStatus" aria-live="polite"></p><div id="queueReaderContent"></div></section><div class="articles" id="queueArticles"></div></section><section id="topicView" class="topic-view" hidden><section class="panel topic-editor"><h2>创建与编辑专题简报</h2><p>先在“订阅文章”中勾选多篇文章，再填写标题并保存。已保存的专题可继续编辑、预览或下载 Markdown。</p><div class="topic-editor"><input id="topicTitleInView" type="text" placeholder="专题标题" aria-label="专题标题"><button id="chooseArticlesBtn" class="secondary" type="button">选择文章</button><button id="saveTopicInViewBtn" type="button">创建专题简报</button></div></section><section class="panel topic-list"><h2>已保存的专题</h2><div id="topicBriefings"></div></section><section class="panel topic-preview" id="topicPreview" hidden></section></section><section id="rulesView" class="topic-view" hidden><section class="panel rule-editor"><h2>创建与编辑自动分类规则</h2><form id="ruleForm" class="rule-form"><input id="ruleName" type="text" placeholder="规则名称，例如：招聘文章" aria-label="规则名称"><select id="ruleFeed" aria-label="订阅来源"><option value="">所有订阅来源</option></select><input id="ruleKeyword" type="text" placeholder="关键词，可留空以匹配所选来源的全部文章" aria-label="关键词"><div class="rule-checks"><label><input id="ruleTitle" type="checkbox" checked>匹配标题</label><label><input id="ruleContent" type="checkbox" checked>匹配正文</label></div><input id="ruleTag" type="text" placeholder="要添加的标签" aria-label="要添加的标签"><label class="rule-checks"><input id="ruleEnabled" type="checkbox" checked>启用规则</label><div class="rule-buttons"><button id="rulePreviewDraft" class="secondary" type="button">预览当前条件</button><button id="ruleSave" type="submit" disabled>保存规则</button><button id="ruleReset" class="secondary" type="button">新建规则</button></div></form><div id="ruleDraftPreview" class="rule-preview" hidden></div></section><section class="panel rule-list"><h2>已保存规则</h2><div id="tagRules"></div></section><section id="savedRulePreview" class="panel rule-preview" hidden></section></section><section id="keywordWatchView" class="topic-view" hidden><section class="panel topic-list"><h2>关键词关注列表</h2><p class="notice">新抓取文章命中启用中的规则后会自动出现在这里。停用规则不会移除已有命中。</p><div id="keywordWatchArticles"></div></section></section><section id="keywordRulesView" class="topic-view" hidden><section class="panel rule-editor"><h2>创建与编辑关键词关注规则</h2><form id="keywordRuleForm" class="rule-form"><input id="keywordRuleName" type="text" placeholder="规则名称，例如：Python 发布" aria-label="规则名称"><input id="keywordRuleKeyword" type="text" placeholder="关注关键词，例如：Python 3.14" aria-label="关注关键词"><div class="rule-checks"><label><input id="keywordRuleTitle" type="checkbox" checked>标题</label><label><input id="keywordRuleSummary" type="checkbox" checked>摘要</label><label><input id="keywordRuleContent" type="checkbox">正文</label><label><input id="keywordRuleAuthor" type="checkbox">作者</label></div><label class="rule-checks"><input id="keywordRuleActive" type="checkbox" checked>启用规则</label><div class="rule-buttons"><button id="keywordRuleSave" type="submit" disabled>保存规则</button><button id="keywordRuleReset" class="secondary" type="button">新建规则</button></div></form></section><section class="panel rule-list"><h2>已保存规则</h2><div id="keywordRules"></div></section></section></section><section id="muteRulesView" class="mute-view" hidden>
<section class="panel mute-editor"><h2>关键词屏蔽</h2><p>规则会对标题、摘要、RSS 正文和本地可用的全文进行不区分大小写的包含匹配。命中的文章会从普通文章列表和摘要中隐藏，但不会删除；可在“已隐藏文章”中恢复显示。保存前先预览已有文章。</p>
<form id="muteRuleForm" class="mute-form"><input id="muteRuleName" type="text" placeholder="规则名称（可选）" aria-label="规则名称"><input id="muteRuleKeyword" type="text" placeholder="屏蔽关键词，例如：限时优惠" aria-label="屏蔽关键词" required>
<label class="mute-form-wide">适用来源<select id="muteRuleFeed"><option value="">所有订阅来源</option></select></label>
<label class="mute-form-wide"><input id="muteRuleEnabled" type="checkbox" checked>启用规则</label>
<div class="mute-actions mute-form-wide"><button id="muteRulePreview" class="secondary" type="button" disabled>预览影响</button><button id="muteRuleSave" type="submit" disabled>保存规则</button><button id="muteRuleReset" class="secondary" type="button">新建规则</button><button id="muteRuleOpenHidden" class="secondary" type="button">查看已隐藏文章</button></div></form>
</section><section class="panel mute-list"><h2>已保存规则</h2><div id="muteRules" class="mute-rules"></div></section><section id="muteRuleDraftPreview" class="panel mute-preview" hidden></section>
</section><section id="mutedArticlesView" class="mute-view" hidden><section class="panel mute-list"><div class="mute-actions"><h2 style="margin-right:auto">已隐藏文章</h2><button id="mutedArticlesReload" class="secondary" type="button">刷新列表</button><button id="mutedArticlesBack" class="secondary" type="button">关键词屏蔽设置</button></div><p>文章仍保存在本地。恢复显示只会为当前命中的规则添加例外，不会删除文章。</p><div id="mutedArticles" class="muted-article-list"></div></section></section>
</main>
<script>
const feedsNode=document.querySelector('#feeds'), articlesNode=document.querySelector('#articles'), searchNode=document.querySelector('#search'), noticeNode=document.querySelector('#notice'), queueArticlesNode=document.querySelector('#queueArticles');
const articleFavoriteFilter=document.createElement('select');articleFavoriteFilter.id='articleFavoriteFilter';articleFavoriteFilter.setAttribute('aria-label','按收藏状态筛选文章');articleFavoriteFilter.add(new Option('全部文章',''));articleFavoriteFilter.add(new Option('仅收藏','favorite=1'));document.querySelector('#articleView > .tools').insertBefore(articleFavoriteFilter,document.querySelector('#clearBtn'));
const queueReaderNode=document.querySelector('#queueReader'),queueReaderTitle=document.querySelector('#queueReaderTitle'),queueReaderStatus=document.querySelector('#queueReaderStatus'),queueReaderContent=document.querySelector('#queueReaderContent');
const healthFeedsNode=document.querySelector('#healthFeeds'),healthResultNode=document.querySelector('#healthResult');
const keyboardHelpButton=document.querySelector('#keyboardHelpBtn'),keyboardHelpDialog=document.querySelector('#keyboardHelpDialog'),keyboardHelpClose=document.querySelector('#keyboardHelpClose');
function toggleKeyboardHelp(){if(keyboardHelpDialog.open){keyboardHelpDialog.close()}else{keyboardHelpDialog.showModal()}keyboardHelpButton.setAttribute('aria-expanded',String(keyboardHelpDialog.open))}
keyboardHelpButton.addEventListener('click',toggleKeyboardHelp);
keyboardHelpClose.addEventListener('click',()=>keyboardHelpDialog.close());
keyboardHelpDialog.addEventListener('close',()=>keyboardHelpButton.setAttribute('aria-expanded','false'));
const oldUnreadDialog=document.querySelector('#oldUnreadDialog'),oldUnreadCutoff=document.querySelector('#oldUnreadCutoff'),oldUnreadStatus=document.querySelector('#oldUnreadStatus'),oldUnreadSummary=document.querySelector('#oldUnreadSummary'),oldUnreadList=document.querySelector('#oldUnreadList'),oldUnreadPreviewButton=document.querySelector('#oldUnreadPreview'),oldUnreadConfirmButton=document.querySelector('#oldUnreadConfirm');
let oldUnreadFeed=null,oldUnreadPreviewData=null;
function resetOldUnreadPreview(message='截止日期已更改，请重新预览。'){oldUnreadPreviewData=null;oldUnreadList.replaceChildren();oldUnreadSummary.hidden=true;oldUnreadConfirmButton.disabled=true;oldUnreadStatus.textContent=message}
function openOldUnreadDialog(feed){oldUnreadFeed=feed;document.querySelector('#oldUnreadTitle').textContent='清理旧未读 · '+(feed.title||feed.url);oldUnreadCutoff.value=todayDate();resetOldUnreadPreview('先选择截止日期并预览符合条件的文章。');oldUnreadDialog.showModal()}
async function previewOldUnread(){if(!oldUnreadFeed)return;oldUnreadPreviewButton.disabled=true;oldUnreadStatus.textContent='正在读取符合条件的未读文章…';try{const result=await api('/api/old-unread/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({feed_id:oldUnreadFeed.id,cutoff_date:oldUnreadCutoff.value})});oldUnreadPreviewData=result;oldUnreadSummary.hidden=false;oldUnreadSummary.textContent=`当前未读 ${result.unread_count} 篇 · 截止日期前可处理 ${result.articles.length} 篇 · 因缺少有效日期跳过 ${result.excluded_missing_date_count} 篇`;oldUnreadList.replaceChildren();for(const article of result.articles){const label=document.createElement('label');label.className='old-unread-item';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=true;checkbox.dataset.articleId=article.id;const text=document.createElement('span');text.textContent=article.title||'（无标题）';const dateText=document.createElement('small');dateText.textContent='有效日期：'+article.effective_date;text.append(dateText);label.append(checkbox,text);oldUnreadList.append(label)}oldUnreadStatus.textContent=result.articles.length?'确认前可取消勾选不想标记的文章。':'没有找到符合截止日期的未读文章。';oldUnreadConfirmButton.disabled=!result.articles.length}catch(error){resetOldUnreadPreview('预览失败：'+error.message)}finally{oldUnreadPreviewButton.disabled=false}}
oldUnreadPreviewButton.addEventListener('click',previewOldUnread);
oldUnreadCutoff.addEventListener('change',()=>resetOldUnreadPreview());
oldUnreadList.addEventListener('change',()=>{oldUnreadConfirmButton.disabled=!oldUnreadPreviewData||!oldUnreadList.querySelector('input[type="checkbox"]:checked')});
document.querySelector('#oldUnreadClose').addEventListener('click',()=>oldUnreadDialog.close());
oldUnreadConfirmButton.addEventListener('click',async()=>{if(!oldUnreadFeed||!oldUnreadPreviewData)return;const articleIds=[...oldUnreadList.querySelectorAll('input[type="checkbox"]:checked')].map(input=>input.dataset.articleId);if(!articleIds.length)return;oldUnreadConfirmButton.disabled=true;oldUnreadPreviewButton.disabled=true;oldUnreadStatus.textContent='正在重新核对文章并标记已读…';try{const result=await api('/api/old-unread/confirm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({feed_id:oldUnreadFeed.id,cutoff_date:oldUnreadCutoff.value,article_ids:articleIds})});oldUnreadSummary.textContent=`已标记 ${result.updated_count} 篇 · 当前未读 ${result.unread_count} 篇`;oldUnreadStatus.textContent='处理完成。';oldUnreadPreviewData=null;say(`已将 ${result.updated_count} 篇旧未读文章标记为已读。`);await loadFeeds();await loadArticles()}catch(error){oldUnreadStatus.textContent='处理失败：'+error.message;oldUnreadConfirmButton.disabled=!oldUnreadList.querySelector('input[type="checkbox"]:checked')}finally{oldUnreadPreviewButton.disabled=false}});
function canHandleReadingShortcut(event){
 const target=event.target;
 if(target?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'))return false;
 const selection=window.getSelection?.();
 return !selection||selection.isCollapsed;
}
let selectedFeed='';
let selectedArticleIds=[];
let queueOrder=[];
let activeQueueArticleId='';
let queueFinished=false;
let opmlPreview=[];
let opmlEntries=[];
let opmlPreviewRequest=0;
let tagRules=[];
let editingTagRuleId='';
let keywordRules=[];
let editingKeywordRuleId='';
let muteRules=[];
let editingMuteRuleId='';
let mutePreviewFingerprint='';
const selectedTopicArticles=new Set();
const selectedNewsletterArticles=new Set();
const selectedEpubArticles=new Map();
const selectedHighlightIds=new Set();
let exportingHighlights=false;
let newsletterResult=null;
let exportingReadingSummary=false;
let exportingSelectedReadingDigest=false;
let selectedReadingDigestResult=null;
let selectedReadingDigestRequest=0;
let editingBriefingId='';
async function api(url,options){const response=await fetch(url,options);const data=response.status===204?{}:await response.json();if(!response.ok){const error=new Error(data.error||'请求失败');Object.assign(error,data);throw error}return data}
const topicDigestTab=document.createElement('button');topicDigestTab.id='topicDigestTab';topicDigestTab.type='button';topicDigestTab.className='secondary';topicDigestTab.textContent='近期关键词简报';document.querySelector('#topicsTab').after(topicDigestTab);
const topicDigestView=document.createElement('section');topicDigestView.id='topicDigestView';topicDigestView.hidden=true;topicDigestView.innerHTML='<section class="panel"><h2>近期关键词简报</h2><p>按关键词查找本地已保存文章，回看天数默认 7 天。</p><form class="tools" id="topicDigestForm"><label class="digest-filter" for="topicDigestKeyword">关键词<input id="topicDigestKeyword" name="keyword" type="search" placeholder="例如：人工智能" required></label><label class="digest-filter" for="topicDigestDays">回看天数<input id="topicDigestDays" name="days" type="number" min="1" step="1" value="7" required></label><button id="topicDigestSubmit" type="submit">生成简报</button></form><p class="digest-status" id="topicDigestStatus" aria-live="polite">输入关键词和回看天数，生成近期文章简报。</p><div class="health-result-articles" id="topicDigestArticles"></div></section>';
document.querySelector('#digestView').before(topicDigestView);
const topicDigestForm=document.querySelector('#topicDigestForm'),topicDigestKeyword=document.querySelector('#topicDigestKeyword'),topicDigestDays=document.querySelector('#topicDigestDays'),topicDigestStatus=document.querySelector('#topicDigestStatus'),topicDigestArticles=document.querySelector('#topicDigestArticles'),topicDigestSubmit=document.querySelector('#topicDigestSubmit');
topicDigestForm.addEventListener('submit',async event=>{event.preventDefault();const keyword=topicDigestKeyword.value.trim(),days=Number(topicDigestDays.value);if(!keyword||!Number.isInteger(days)||days<1){topicDigestStatus.textContent='请输入关键词和正整数回看天数。';return}topicDigestSubmit.disabled=true;topicDigestStatus.textContent='正在查找匹配文章…';topicDigestArticles.replaceChildren();try{const params=new URLSearchParams({keyword,days:String(days)}),digest=await api('/api/topic-digest?'+params),articles=Array.isArray(digest.articles)?digest.articles:[];topicDigestStatus.textContent=articles.length?`最近 ${digest.days} 天找到 ${articles.length} 篇包含“${digest.keyword}”的文章。`:`最近 ${digest.days} 天没有找到包含“${digest.keyword}”的文章。`;for(const article of articles){const card=document.createElement('article');card.className='health-result-article';const title=document.createElement('h2'),href=safeArticleUrl(article.link);if(href){const link=document.createElement('a');link.href=href;link.target='_blank';link.rel='noopener noreferrer';link.textContent=article.title||'（无标题）';title.append(link)}else title.textContent=article.title||'（无标题）';const meta=document.createElement('p');meta.className='health-meta';meta.textContent=[article.feed_title,article.published||article.fetched_at].filter(Boolean).join(' · ')||'来源或日期未知';card.append(title,meta);const excerpt=String(article.summary||article.content||article.fulltext_text||'').trim();if(excerpt){const summary=document.createElement('p');summary.textContent=excerpt.length>500?excerpt.slice(0,500).trimEnd()+'…':excerpt;card.append(summary)}topicDigestArticles.append(card)}}catch(error){topicDigestStatus.textContent='生成简报失败：'+error.message}finally{topicDigestSubmit.disabled=false}});
topicDigestTab.addEventListener('click',()=>showView('topicDigest'));
function say(text){noticeNode.textContent=text}
const digestDate=document.querySelector('#digestDate');
const digestFeed=document.querySelector('#digestFeed');
const digestTag=document.querySelector('#digestTag');
const digestGroupBy=document.querySelector('#digestGroupBy');
const digestGroups=document.querySelector('#digestGroups');
const digestStatus=document.querySelector('#digestStatus');
let digestRequest=0;
function digestParams(){
 const params=new URLSearchParams();
 if(digestDate.value)params.set('date',digestDate.value);
 if(digestFeed.value)params.set('feed',digestFeed.value);
 if(digestTag.value)params.set('tag',digestTag.value);
 params.set('group_by',digestGroupBy.value||'topic');
 return params;
}
function renderDigest(data){
 const selectedDate=digestDate.value||data.date;
 const dates=[...new Set([selectedDate,...data.available_dates].filter(Boolean))].sort().reverse();
 digestDate.replaceChildren(new Option('今天',''));
 for(const day of dates)digestDate.add(new Option(day,day));
 digestDate.value=selectedDate||'';
 const methods={local:'本地摘句',model:'模型摘要',mixed:'模型与本地摘句'};
 digestStatus.textContent=`${data.date} · ${data.count} 篇未读 · ${methods[data.method]||'本地摘句'}`;
 digestGroups.replaceChildren();
 for(const warning of data.warnings||[]){
  const text=document.createElement('p');text.className='notice digest-warning';text.textContent=warning;digestGroups.append(text);
 }
 if(!data.count){
  const empty=document.createElement('div');empty.className='panel empty';
  empty.textContent='当前筛选下没有未读文章。可调整日期或订阅源，或导入订阅后更新。';
  digestGroups.append(empty);return;
 }
 const groupingLabels={topic:'主题',source:'订阅源',tag:'标签'};
 digestGroupBy.value=data.group_by||'topic';
 for(const group of data.groups){
  const section=document.createElement('section');section.className='digest-group';
  const heading=document.createElement('h2');heading.textContent=group.topic;heading.setAttribute('aria-label',`${groupingLabels[data.group_by||'topic']||'主题'}：${group.topic}`);section.append(heading);
  for(const article of group.articles){
   const card=document.createElement('article');card.className='panel article';card.dataset.articleId=article.id;
   const title=document.createElement('h3');title.textContent=article.title||'（无标题）';
   const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');
   const summary=document.createElement('p');summary.className='summary';summary.textContent=article.digest_summary;
   const actions=document.createElement('div');actions.className='queue-actions';addOriginalLink(actions,article);actions.append(makeScheduleAction(article));
   const queue=document.createElement('button');queue.type='button';queue.className='secondary';queue.dataset.digestQueue=article.id;queue.textContent=article.in_queue?'已加入稍后阅读':'加入稍后阅读';queue.disabled=Boolean(article.in_queue);actions.append(queue);
   const read=document.createElement('button');read.type='button';read.className='secondary';read.dataset.digestRead=article.id;read.textContent='标记已读';actions.append(read);
   const readerDetails=document.createElement('details');readerDetails.className='article-detail';const readerSummary=document.createElement('summary');readerSummary.textContent='在 Feedloom 中阅读';readerDetails.append(readerSummary,makeFulltextReader(article));
   card.append(title,meta,summary,actions,readerDetails);section.append(card);
  }
  digestGroups.append(section);
 }
}
async function loadDigest(regenerate=false){
 const request=++digestRequest;
 const button=document.querySelector('#digestGenerateBtn');button.disabled=true;
 digestStatus.textContent='正在整理未读文章…';
 try{
  const params=digestParams();
  const data=regenerate
   ?await api('/api/digest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries(params))})
   :await api('/api/digest?'+params);
  if(request!==digestRequest)return;
  renderDigest(data);
 }catch(error){if(request===digestRequest){digestStatus.textContent='摘要生成失败，请重试。';say(error.message)}}
 finally{if(request===digestRequest)button.disabled=false}
}
for(const select of [digestDate,digestFeed,digestTag,digestGroupBy])select.addEventListener('change',()=>loadDigest());
document.querySelector('#digestClearBtn').onclick=()=>{digestDate.value='';digestFeed.value='';digestTag.value='';digestGroupBy.value='topic';loadDigest()};
document.querySelector('#digestGenerateBtn').onclick=()=>{showView('digest',false);loadDigest(true)};
digestGroups.addEventListener('click',async event=>{
 const button=event.target.closest('button[data-digest-read],button[data-digest-queue],button[data-schedule-action]');if(!button)return;
 button.disabled=true;
 try{
  if(button.hasAttribute('data-schedule-action')){
   await updateSchedule(button.dataset.articleId,button.dataset.scheduleAction);
   say(button.dataset.scheduleAction==='remove'?'已取消今日阅读计划。':'已安排今天阅读。');await loadDigest();
  }else if(button.hasAttribute('data-digest-queue')){
   await api('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:button.dataset.digestQueue,topic:'每日摘要'})});
   button.textContent='已加入稍后阅读';say('文章已加入稍后阅读队列。');
  }else{
   await api('/api/digest/read',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:button.dataset.digestRead})});
   say('文章已标记为已读。');await loadDigest();
  }
 }catch(error){say(error.message);button.disabled=false}
});
function updateTopicSelection(){const count=selectedTopicArticles.size;document.querySelector('#selectionCount').textContent=`已选 ${count} 篇文章`;for(const id of ['saveTopicBtn','saveTopicInViewBtn']){const button=document.querySelector('#'+id);button.disabled=!count;button.textContent=editingBriefingId?'保存专题修改':'创建专题简报'}for(const checkbox of document.querySelectorAll('.topic-select input'))checkbox.checked=selectedTopicArticles.has(checkbox.value)}
function makeBriefSelector(article){const label=document.createElement('label');label.className='brief-select topic-select';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.value=article.id;checkbox.checked=selectedTopicArticles.has(article.id);const text=document.createElement('span');text.textContent='加入专题简报';label.append(checkbox,text);return label}
function updateNewsletterSelection(){const count=selectedNewsletterArticles.size;document.querySelector('#newsletterSelectionCount').textContent=`已选 ${count} 篇文章`;document.querySelector('#generateNewsletterBtn').disabled=!count;document.querySelector('#downloadReadingSummaryBtn').disabled=!count||exportingReadingSummary;document.querySelector('#previewSelectedReadingDigestBtn').disabled=!count||exportingSelectedReadingDigest;for(const checkbox of document.querySelectorAll('.newsletter-select input'))checkbox.checked=selectedNewsletterArticles.has(checkbox.value)}
function resetNewsletterPreview(){newsletterResult=null;document.querySelector('#newsletterPreview').hidden=true;document.querySelector('#newsletterStatus').textContent=''}
async function generateNewsletter(){
 const button=document.querySelector('#generateNewsletterBtn');button.disabled=true;
 try{
  const data=await api('/api/newsletter',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:document.querySelector('#newsletterTitle').value,article_ids:[...selectedNewsletterArticles],sort:document.querySelector('#newsletterSort').value})});
  newsletterResult=data;document.querySelector('#newsletterHtmlPreview').srcdoc=data.html;document.querySelector('#newsletterTextPreview').textContent=data.text;document.querySelector('#newsletterPreview').hidden=false;document.querySelector('#newsletterStatus').textContent=`已生成 ${data.article_count} 篇文章的简报，可复制到邮件编辑器或下载。`;
 }catch(error){say('生成邮件简报失败：'+error.message)}finally{updateNewsletterSelection()}
}
async function copyNewsletter(format){
 if(!newsletterResult)return;const value=newsletterResult[format],status=document.querySelector('#newsletterStatus');
 try{
  if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(value);
  else{const input=document.createElement('textarea');input.value=value;document.body.append(input);input.select();const copied=document.execCommand('copy');input.remove();if(!copied)throw new Error('请在预览中手动复制内容')}
  status.textContent=format==='html'?'HTML 已复制。':'纯文本已复制。';
 }catch(error){status.textContent='复制失败：'+error.message}
}
function downloadNewsletter(format){
 if(!newsletterResult)return;const html=format==='html',blob=new Blob([newsletterResult[format]],{type:html?'text/html;charset=utf-8':'text/plain;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=html?'feedloom-newsletter.html':'feedloom-newsletter.txt';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
document.querySelector('#generateNewsletterBtn').onclick=generateNewsletter;
document.querySelector('#newsletterTitle').addEventListener('input',resetNewsletterPreview);document.querySelector('#newsletterSort').addEventListener('change',resetNewsletterPreview);
document.querySelector('#selectNewsletterResults').onclick=()=>{for(const article of window.currentArticles||[])selectedNewsletterArticles.add(article.id);resetNewsletterPreview();resetSelectedReadingDigestPreview();updateNewsletterSelection()};
document.querySelector('#clearNewsletterSelection').onclick=()=>{selectedNewsletterArticles.clear();resetNewsletterPreview();resetSelectedReadingDigestPreview();updateNewsletterSelection()};
for(const [id,format] of [['copyNewsletterHtml','html'],['copyNewsletterText','text']])document.querySelector('#'+id).onclick=()=>copyNewsletter(format);
for(const [id,format] of [['downloadNewsletterHtml','html'],['downloadNewsletterText','text']])document.querySelector('#'+id).onclick=()=>downloadNewsletter(format);
const readingSummaryButton=document.createElement('button');readingSummaryButton.type='button';readingSummaryButton.className='secondary';readingSummaryButton.id='downloadReadingSummaryBtn';readingSummaryButton.textContent='下载阅读摘要 Markdown';readingSummaryButton.disabled=true;document.querySelector('.newsletter-panel .newsletter-tools').append(readingSummaryButton);
const readingSummaryStatus=document.createElement('p');readingSummaryStatus.className='notice';readingSummaryStatus.id='readingSummaryStatus';readingSummaryStatus.setAttribute('aria-live','polite');document.querySelector('#newsletterPanel').insertBefore(readingSummaryStatus,document.querySelector('#newsletterPreview'));
async function downloadReadingSummary(){
 if(!selectedNewsletterArticles.size)return;exportingReadingSummary=true;updateNewsletterSelection();readingSummaryStatus.textContent='正在生成阅读摘要…';
 try{
  const data=await api('/api/reading-summary',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_ids:[...selectedNewsletterArticles]})});
  const blob=new Blob([data.markdown],{type:'text/markdown;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='feedloom-reading-summary.md';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  readingSummaryStatus.textContent=`已下载 ${data.article_count} 篇文章的阅读摘要 Markdown。`;
 }catch(error){readingSummaryStatus.textContent='导出失败：'+error.message}
 finally{exportingReadingSummary=false;updateNewsletterSelection()}
}
readingSummaryButton.onclick=downloadReadingSummary;
const selectedReadingDigestTools=document.createElement('div');selectedReadingDigestTools.className='newsletter-tools';
const selectedReadingDigestTitle=document.createElement('input');selectedReadingDigestTitle.type='text';selectedReadingDigestTitle.id='selectedReadingDigestTitle';selectedReadingDigestTitle.value='选中文章阅读摘要';selectedReadingDigestTitle.setAttribute('aria-label','选读摘要标题');selectedReadingDigestTitle.placeholder='选读摘要标题';selectedReadingDigestTools.append(selectedReadingDigestTitle);
const selectedReadingDigestButton=document.createElement('button');selectedReadingDigestButton.type='button';selectedReadingDigestButton.className='secondary';selectedReadingDigestButton.id='previewSelectedReadingDigestBtn';selectedReadingDigestButton.textContent='预览选中文章摘要 Markdown';selectedReadingDigestButton.disabled=true;selectedReadingDigestTools.append(selectedReadingDigestButton);document.querySelector('#newsletterPanel').insertBefore(selectedReadingDigestTools,document.querySelector('#newsletterPreview'));
const selectedReadingDigestStatus=document.createElement('p');selectedReadingDigestStatus.className='notice';selectedReadingDigestStatus.id='selectedReadingDigestStatus';selectedReadingDigestStatus.setAttribute('aria-live','polite');document.querySelector('#newsletterPanel').insertBefore(selectedReadingDigestStatus,document.querySelector('#newsletterPreview'));
const selectedReadingDigestPreview=document.createElement('section');selectedReadingDigestPreview.className='newsletter-preview';selectedReadingDigestPreview.id='selectedReadingDigestPreview';selectedReadingDigestPreview.hidden=true;
const selectedReadingDigestPreviewHeading=document.createElement('h3');selectedReadingDigestPreviewHeading.textContent='选读摘要 Markdown 预览';
const selectedReadingDigestMarkdown=document.createElement('pre');selectedReadingDigestMarkdown.id='selectedReadingDigestMarkdown';
const selectedReadingDigestDownloadButton=document.createElement('button');selectedReadingDigestDownloadButton.type='button';selectedReadingDigestDownloadButton.className='secondary';selectedReadingDigestDownloadButton.id='downloadSelectedReadingDigestBtn';selectedReadingDigestDownloadButton.textContent='下载 Markdown';selectedReadingDigestDownloadButton.disabled=true;
selectedReadingDigestPreview.append(selectedReadingDigestPreviewHeading,selectedReadingDigestMarkdown,selectedReadingDigestDownloadButton);document.querySelector('#newsletterPanel').insertBefore(selectedReadingDigestPreview,document.querySelector('#newsletterPreview'));
function resetSelectedReadingDigestPreview(){selectedReadingDigestRequest++;selectedReadingDigestResult=null;selectedReadingDigestMarkdown.textContent='';selectedReadingDigestPreview.hidden=true;selectedReadingDigestDownloadButton.disabled=true;selectedReadingDigestStatus.textContent=''}
async function previewSelectedReadingDigest(){
 if(!selectedNewsletterArticles.size)return;const title=selectedReadingDigestTitle.value.trim();if(!title){selectedReadingDigestStatus.textContent='请填写选读摘要标题。';return}const request=++selectedReadingDigestRequest;exportingSelectedReadingDigest=true;updateNewsletterSelection();selectedReadingDigestStatus.textContent='正在生成选中文章摘要预览…';
 try{
  const data=await api('/api/selected-reading-digest',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title,article_ids:[...selectedNewsletterArticles]})});
  if(request!==selectedReadingDigestRequest)return;selectedReadingDigestResult=data;selectedReadingDigestMarkdown.textContent=data.markdown;selectedReadingDigestPreview.hidden=false;selectedReadingDigestDownloadButton.disabled=false;selectedReadingDigestStatus.textContent=`已生成 ${data.article_count} 篇文章的选读摘要，请检查预览后下载。`;
 }catch(error){if(request===selectedReadingDigestRequest)selectedReadingDigestStatus.textContent='生成预览失败：'+error.message}
 finally{exportingSelectedReadingDigest=false;updateNewsletterSelection()}
}
function downloadSelectedReadingDigest(){if(!selectedReadingDigestResult)return;const blob=new Blob([selectedReadingDigestResult.markdown],{type:'text/markdown;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='feedloom-selected-reading-digest.md';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);selectedReadingDigestStatus.textContent=`已下载 ${selectedReadingDigestResult.article_count} 篇文章的选读摘要 Markdown。`}
selectedReadingDigestButton.onclick=previewSelectedReadingDigest;selectedReadingDigestDownloadButton.onclick=downloadSelectedReadingDigest;selectedReadingDigestTitle.addEventListener('input',resetSelectedReadingDigestPreview);
function makeNewsletterSelector(article){const label=document.createElement('label');label.className='brief-select newsletter-select';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.value=article.id;checkbox.checked=selectedNewsletterArticles.has(article.id);const text=document.createElement('span');text.textContent='加入邮件简报';label.append(checkbox,text);return label}
function makeEpubSelector(article){const wrapper=document.createElement('div');const label=document.createElement('label');label.className='epub-select';const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.value=article.id;checkbox.checked=selectedEpubArticles.has(article.id);const text=document.createElement('span');text.textContent='加入离线阅读包';label.append(checkbox,text);const status=document.createElement('small');status.className='epub-status';status.textContent=article.reading_status?.message||'正文状态未知';wrapper.append(label,status);return wrapper}
function renderEpubSelection(){
 const selected=[...selectedEpubArticles.values()],policy=document.querySelector('#epubSummaryPolicy').value;
 const included=selected.filter(article=>article.reading_status?.has_content&&!(article.reading_status.kind==='摘要'&&policy==='skip'));
 const skipped=selected.filter(article=>!article.reading_status?.has_content||(article.reading_status.kind==='摘要'&&policy==='skip'));
 document.querySelector('#epubSelectionCount').textContent=`已选 ${selected.length} 篇`;
 document.querySelector('#downloadEpub').disabled=!included.length;
 document.querySelector('#downloadReadingHtml').disabled=!included.length;
 const list=document.querySelector('#epubSelected');list.replaceChildren();
 for(let index=0;index<selected.length;index++){
  const article=selected[index],item=document.createElement('li'),title=document.createElement('span');title.className='epub-item-title';title.textContent=article.title||'（无标题）';
  const info=document.createElement('small');info.textContent=[article.feed_title||'未知来源',article.reading_status?.message||'正文状态未知'].join(' · ');title.append(info);item.append(title);
  for(const [action,label] of [['up','上移'],['down','下移'],['remove','移除']]){const button=document.createElement('button');button.type='button';button.className='secondary';button.dataset.epubAction=action;button.dataset.articleId=article.id;button.textContent=label;button.setAttribute('aria-label',`${label}：${article.title||'无标题'}`);button.disabled=(action==='up'&&index===0)||(action==='down'&&index===selected.length-1);item.append(button)}
  list.append(item);
 }
 const preview=document.querySelector('#epubIncludedPreview');preview.replaceChildren();
 for(const article of included){const item=document.createElement('li');item.textContent=[article.title||'（无标题）',article.reading_status?.message||'正文状态未知'].join(' · ');preview.append(item)}
 document.querySelector('#epubPreviewStatus').textContent=`预计纳入 ${included.length} 篇，按上方顺序排列。导出不会更改文章阅读状态。`;
 document.querySelector('#epubSkippedPreview').textContent=skipped.length?`不会纳入：${skipped.map(article=>`${article.title||'（无标题）'}（${article.reading_status?.kind==='摘要'?'按设置跳过摘要':'没有已保存正文或摘要'}）`).join('、')}`:'';
 for(const checkbox of document.querySelectorAll('.epub-select input'))checkbox.checked=selectedEpubArticles.has(checkbox.value);
}
function reorderEpubArticle(id,delta){const entries=[...selectedEpubArticles.entries()],index=entries.findIndex(([key])=>key===id),target=index+delta;if(index<0||target<0||target>=entries.length)return;[entries[index],entries[target]]=[entries[target],entries[index]];selectedEpubArticles.clear();for(const [key,article] of entries)selectedEpubArticles.set(key,article);renderEpubSelection()}
function safeArticleUrl(value){try{const url=new URL(value);return ['http:','https:'].includes(url.protocol)?url.href:''}catch{return ''}}
function todayDate(){const now=new Date();return [now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-')}
function makeScheduleAction(article){const wrapper=document.createElement('div');wrapper.className='reading-schedule';const status=document.createElement('span');status.className='reading-schedule-status';const scheduledDate=article.scheduled_date||'';const today=todayDate();status.textContent=scheduledDate?(scheduledDate===today?'今日已安排阅读':`已安排 ${scheduledDate}`):'未安排阅读计划';const button=document.createElement('button');button.type='button';button.className='secondary';button.dataset.scheduleAction=scheduledDate===today?'remove':'schedule';button.dataset.articleId=article.id;button.textContent=scheduledDate===today?'取消今日计划':'安排今天阅读';wrapper.append(status,button);return wrapper}
async function updateSchedule(articleId,action){if(action==='remove'){await api('/api/reading-calendar?article_id='+encodeURIComponent(articleId),{method:'DELETE'});return}await api('/api/reading-calendar',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:articleId,scheduled_date:todayDate()})})}
function makeQueueForm(article){const form=document.createElement('form');form.className='queue-action';form.dataset.articleId=article.id;form.dataset.inQueue=article.in_queue?'true':'false';const topic=document.createElement('input');topic.className='queue-topic';topic.name='topic';topic.value=article.in_queue?(article.topic||'未分类'):'未分类';topic.placeholder='主题';topic.setAttribute('aria-label','稍后阅读主题');const button=document.createElement('button');button.type='submit';button.textContent=article.in_queue?'更新主题':'加入稍后阅读';form.append(topic,button);if(article.in_queue){const position=document.createElement('small');position.className='queue-position';position.textContent=`队列第 ${article.queue_position} 篇`;form.append(position);const positionLabel=document.createElement('label');positionLabel.className='queue-position';positionLabel.textContent='调整到';const positionInput=document.createElement('input');positionInput.type='number';positionInput.min='1';positionInput.max=String(article.queue_size);positionInput.step='1';positionInput.required=true;positionInput.value=String(article.queue_position);positionInput.className='queue-position-input';positionInput.setAttribute('aria-label','调整到队列位置');positionLabel.append(positionInput);form.append(positionLabel);const savePosition=document.createElement('button');savePosition.type='button';savePosition.className='secondary';savePosition.dataset.queueAction='position';savePosition.dataset.articleId=article.id;savePosition.textContent='保存顺序';form.append(savePosition);for(const [action,label,disabled] of [['up','上移',article.queue_position<=1],['down','下移',article.queue_position>=article.queue_size]]){const move=document.createElement('button');move.type='button';move.className='secondary';move.dataset.queueAction=action;move.dataset.articleId=article.id;move.dataset.position=String(article.queue_position);move.disabled=disabled;move.textContent=label;form.append(move)}const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.dataset.queueAction='remove';remove.dataset.articleId=article.id;remove.textContent='移出稍后阅读';form.append(remove)}return form}
function addOriginalLink(parent,article){if(!article.link)return;let safeLink=false;try{safeLink=['http:','https:'].includes(new URL(article.link).protocol)}catch{}if(!safeLink)return;const link=document.createElement('a');link.href=article.link;link.target='_blank';link.rel='noopener noreferrer';link.textContent='查看原文';link.className='detail-link';parent.append(link)}
function updateOpmlExportLink(){const group=document.querySelector('#opmlExportGroup').value;const params=new URLSearchParams();if(group)params.set('group',group);document.querySelector('#opmlExportLink').href='/subscriptions.opml'+(params.toString()?'?'+params:'')}
let opmlExportStatusRequest=0;
async function refreshOpmlExportStatus(){const request=++opmlExportStatusRequest,group=document.querySelector('#opmlExportGroup').value,params=new URLSearchParams();if(group)params.set('group',group);try{const report=await api('/api/opml/export/report'+(params.toString()?'?'+params:''));if(request!==opmlExportStatusRequest||group!==document.querySelector('#opmlExportGroup').value)return;document.querySelector('#opmlExportStatus').textContent=report.message||''}catch(error){if(request===opmlExportStatusRequest)document.querySelector('#opmlExportStatus').textContent='无法读取 OPML 导出状态：'+error.message}}
async function loadFeeds(){const data=await api('/api/feeds');
 const exportGroup=document.querySelector('#opmlExportGroup'),selectedGroup=exportGroup.value;
 const groups=new Set();for(const feed of data.feeds){const path=(feed.category||'').split('/').map(part=>part.trim()).filter(Boolean);for(let depth=1;depth<=path.length;depth++)groups.add(path.slice(0,depth).join(' / '))}
 exportGroup.replaceChildren(new Option('全部订阅',''));
 for(const group of [...groups].sort((left,right)=>left.localeCompare(right,'zh-CN')))exportGroup.add(new Option(group,group));
 exportGroup.value=[...exportGroup.options].some(option=>option.value===selectedGroup)?selectedGroup:'';updateOpmlExportLink();refreshOpmlExportStatus();
 const digestSource=digestFeed.value;
 digestFeed.replaceChildren(new Option('全部订阅源',''));
 for(const feed of data.feeds)digestFeed.add(new Option(feed.title||feed.url,feed.id));
 digestFeed.value=[...digestFeed.options].some(option=>option.value===digestSource)?digestSource:'';
feedsNode.replaceChildren();const all=document.createElement('div');all.className='feed'+(!selectedFeed?' active':'');all.textContent='全部文章';all.onclick=()=>{selectedFeed='';loadFeeds();loadArticles()};feedsNode.append(all);const ruleFeed=document.querySelector('#ruleFeed'),selectedRuleFeed=ruleFeed.value;ruleFeed.replaceChildren(new Option('所有订阅来源',''));const muteRuleFeed=document.querySelector('#muteRuleFeed'),selectedMuteRuleFeed=muteRuleFeed.value;muteRuleFeed.replaceChildren(new Option('所有订阅来源',''));for(const feed of data.feeds){const failed=feed.status==='failure';const item=document.createElement('div');item.className='feed'+(selectedFeed===feed.id?' active':'')+(failed?' failed':'');item.textContent=feed.title||feed.url;const count=document.createElement('small');count.textContent=(feed.category?feed.category+' · ':'')+feed.url;const status=document.createElement('small');status.className='feed-status'+(failed?' failed':'');status.textContent=`${healthStatusBadges(feed).map(([label])=>label).join(' · ')} · 最近成功：${displayTime(feed.last_success_at,'从未成功')} · 最近尝试：${displayTime(feed.last_fetched_at)} · 最近成功获取 ${feed.last_success_article_count||0} 篇 · 已收录 ${feed.article_count||0} 篇`;item.append(count,status);if(failed&&feed.error_summary){const error=document.createElement('small');error.className='feed-error';error.textContent='最近错误：'+feed.error_summary;item.append(error)}const clearOldUnread=document.createElement('button');clearOldUnread.type='button';clearOldUnread.className='secondary old-unread-button';clearOldUnread.textContent='清理旧未读';clearOldUnread.setAttribute('aria-label',`清理旧未读：${feed.title||feed.url}`);clearOldUnread.addEventListener('click',event=>{event.stopPropagation();openOldUnreadDialog(feed)});item.append(clearOldUnread);item.onclick=()=>{selectedFeed=feed.id;loadFeeds();loadArticles()};feedsNode.append(item);ruleFeed.add(new Option(feed.title||feed.url,feed.id));muteRuleFeed.add(new Option(feed.title||feed.url,feed.id))}if(selectedRuleFeed&&!data.feeds.some(feed=>feed.id===selectedRuleFeed))ruleFeed.add(new Option('订阅源已删除',selectedRuleFeed));ruleFeed.value=[...ruleFeed.options].some(option=>option.value===selectedRuleFeed)?selectedRuleFeed:'';if(selectedMuteRuleFeed&&!data.feeds.some(feed=>feed.id===selectedMuteRuleFeed))muteRuleFeed.add(new Option('订阅源已删除',selectedMuteRuleFeed));muteRuleFeed.value=[...muteRuleFeed.options].some(option=>option.value===selectedMuteRuleFeed)?selectedMuteRuleFeed:''}
function displayTime(value,missingLabel='尚未抓取'){if(!value)return missingLabel;const parsed=new Date(value);return Number.isNaN(parsed.getTime())?value:parsed.toLocaleString('zh-CN')}
function healthStatusBadges(feed){
 const badges=[];
 if(feed.status==='failure')badges.push(['抓取失败','failure']);
 else if(feed.status==='pending')badges.push(['待抓取','pending']);
 else if(feed.status==='stale')badges.push(['长期未更新','stale']);
 else badges.push(['成功','success']);
 if(feed.retry_pending)badges.push(['待重试','pending']);
 if(feed.is_stale&&feed.status!=='stale')badges.push(['长期未更新','stale']);
 if(feed.redirect_candidate_url)badges.push(['发现新地址','pending']);
 return badges;
}
async function loadFeedHealth(){
 try{
  const anomaliesOnly=document.querySelector('#healthFilter').value==='anomalies';
  const data=await api('/api/feed-health'+(anomaliesOnly?'?anomalies=1':''));healthFeedsNode.replaceChildren();
  if(!data.feeds.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent=anomaliesOnly?'没有异常订阅源。':'还没有订阅源。导入 OPML 后即可查看抓取状态。';healthFeedsNode.append(empty);return}
  for(const feed of data.feeds){
   const row=document.createElement('article');row.className='panel health-row';
   const title=document.createElement('h2');title.textContent=feed.title||feed.url;
   const url=document.createElement('div');url.className='health-meta';url.textContent=feed.url;
   const badges=document.createElement('div');badges.className='health-badges';
   for(const [label,style] of healthStatusBadges(feed)){const status=document.createElement('span');status.className='health-badge '+style;status.textContent=label;badges.append(status)}
   const meta=document.createElement('div');meta.className='health-meta';meta.textContent=`最近成功：${displayTime(feed.last_success_at,'从未成功')} · 最近成功获取 ${feed.last_success_article_count||0} 篇 · 最近尝试：${displayTime(feed.last_fetched_at)} · 连续失败：${feed.consecutive_failures||0} 次 · 已收录 ${feed.article_count||0} 篇文章`;
   row.append(title,url,badges,meta);
   if(feed.error_summary){const error=document.createElement('p');error.className='health-error';error.textContent='最近错误：'+feed.error_summary;row.append(error)}
   const actions=document.createElement('div');actions.className='health-actions';
   if(feed.redirect_candidate_url){const candidate=document.createElement('div');candidate.className='health-candidate';const candidateUrl=document.createElement('div');candidateUrl.textContent='跳转后的候选地址：'+feed.redirect_candidate_url;candidate.append(candidateUrl);const update=document.createElement('button');update.type='button';update.className='secondary';update.dataset.redirectFeedId=feed.id;update.dataset.candidateUrl=feed.redirect_candidate_url;update.textContent='确认并更新地址';candidate.append(update);actions.append(candidate)}
   const retry=document.createElement('button');retry.type='button';retry.dataset.retryFeedId=feed.id;retry.textContent='立即重试';actions.append(retry);row.append(actions);healthFeedsNode.append(row);
  }
 }catch(error){say('无法读取订阅源状态：'+error.message)}
}
async function confirmFeedUrl(button){
 const feedId=button.dataset.redirectFeedId,candidateUrl=button.dataset.candidateUrl;
 if(!window.confirm(`确认将订阅地址更新为以下地址吗？\n${candidateUrl}`))return;
 button.disabled=true;
 try{
  await api('/api/feeds/'+encodeURIComponent(feedId)+'/url',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:candidateUrl})});
  say('订阅地址已更新。');await loadFeedHealth();await loadFeeds();
 }catch(error){say('更新订阅地址失败：'+error.message)}finally{button.disabled=false}
}
async function retryFeed(button){
 const feedId=button.dataset.retryFeedId;button.disabled=true;say('正在重试该订阅源…');
 try{
  const response=await api('/api/feeds/'+encodeURIComponent(feedId)+'/retry',{method:'POST'});
  const result=response.result,feed=response.feed,errors=result.errors||[],articles=response.articles||[];
  document.querySelector('#healthResultSummary').textContent=errors.length?`抓取失败，订阅源已有 ${feed.article_count||0} 篇文章。`:`抓取成功，共读取 ${result.articles||0} 篇文章，新增 ${result.new_articles||0} 篇。`;
  document.querySelectorAll('.health-retained-note').forEach(note=>note.remove());if(response.articles_are_retained&&articles.length){const retained=document.createElement('p');retained.className='health-meta health-retained-note';retained.textContent='下方显示该来源最近已保存的文章；已有文章不会因重试失败而删除。';document.querySelector('#healthResultSummary').after(retained)}
  const errorNode=document.querySelector('#healthResultError');errorNode.replaceChildren();
  if(errors.length){const error=document.createElement('p');error.className='health-error';error.textContent='错误原因：'+errors[0].error;errorNode.append(error)}
  const articleList=document.querySelector('#healthResultArticles');articleList.replaceChildren();
  if(articles.length){for(const article of articles){const item=document.createElement('article');item.className='health-result-article';const title=document.createElement('strong'),href=safeArticleUrl(article.link);if(href){const link=document.createElement('a');link.href=href;link.target='_blank';link.rel='noopener noreferrer';link.textContent=article.title||'（无标题）';title.append(link)}else title.textContent=article.title||'（无标题）';item.append(title);const summary=document.createElement('p');summary.textContent=article.summary||article.content||'';item.append(summary);articleList.append(item)}}
  else if(!errors.length){const empty=document.createElement('p');empty.className='health-meta';empty.textContent='本次没有新增文章。';articleList.append(empty)}
  const openButton=document.querySelector('#healthResultOpen');openButton.dataset.feedId=feedId;openButton.dataset.articleIds=JSON.stringify(articles.map(article=>article.id));openButton.hidden=!articles.length;
  const retryButton=document.querySelector('#healthResultRetry');retryButton.dataset.retryFeedId=feedId;retryButton.hidden=false;retryButton.textContent=errors.length?'失败后再次重试该订阅源':'再次重试该订阅源';
  healthResultNode.hidden=false;await Promise.all([loadFeeds(),loadFeedHealth()]);say(errors.length?'该订阅源抓取失败，错误原因已显示。':`重试完成，新增 ${result.new_articles||0} 篇文章。`);
 }catch(error){say('重试失败：'+error.message)}finally{button.disabled=false}
}
function makeFulltextReader(article,options=[],onQueueNavigate=null,finished=false){
 const context=Array.isArray(options)?{queueItems:options,onQueueNavigate,finished}:options||{};
 const queueItems=context.queueItems||[];onQueueNavigate=context.onQueueNavigate||onQueueNavigate;finished=Array.isArray(options)?finished:Boolean(context.finished);
 const wrapper=document.createElement('section');
 wrapper.className='fulltext-reader';
 const summaryCard=makeArticleSummaryCard(article);
 const controls=document.createElement('div');controls.className='fulltext-controls';
 const favoriteButton=document.createElement('button');favoriteButton.type='button';favoriteButton.className='secondary favorite-toggle reader-favorite-toggle';favoriteButton.dataset.articleId=article.id;favoriteButton.textContent=article.is_favorite?'取消收藏':'收藏';favoriteButton.setAttribute('aria-pressed',String(Boolean(article.is_favorite)));
 favoriteButton.onclick=async()=>{
  favoriteButton.disabled=true;
  try{
   const result=await api('/api/articles/'+encodeURIComponent(article.id)+'/favorite',{method:'POST'});
   article.is_favorite=Boolean(result.is_favorite);
   const currentArticles=[...(window.currentArticles||[]),...queueOrder,...(Array.isArray(context.articles)?context.articles:[])];
   for(const currentArticle of currentArticles)if(currentArticle.id===article.id)currentArticle.is_favorite=article.is_favorite;
   for(const button of document.querySelectorAll('button.favorite-toggle[data-article-id]')){
    if(button.dataset.articleId!==article.id)continue;
    button.textContent=article.is_favorite?'取消收藏':'收藏';button.setAttribute('aria-pressed',String(article.is_favorite));
   }
   say(article.is_favorite?'文章已收藏。':'已取消收藏。');
   if(!article.is_favorite&&articleFavoriteFilter.value==='favorite=1')await loadArticles();
  }catch(error){say('收藏操作失败：'+error.message)}
  finally{if(favoriteButton.isConnected)favoriteButton.disabled=false}
 };
 const originalButton=document.createElement('button');originalButton.type='button';originalButton.className='secondary';originalButton.textContent='阅读订阅内容';
 const fulltextButton=document.createElement('button');fulltextButton.type='button';fulltextButton.className='secondary';fulltextButton.textContent='阅读提取全文';
 const fetchButton=document.createElement('button');fetchButton.type='button';fetchButton.textContent=article.fulltext_fetched_at?'重新获取全文':'获取全文';
 const status=document.createElement('p');status.className='fulltext-status';status.setAttribute('aria-live','polite');
 const originalPane=document.createElement('div');originalPane.className='fulltext-pane';
 const originalText=document.createElement('p');originalText.className='full-content';originalText.dataset.highlightSource='subscription';originalText.textContent=article.content||article.summary||'';originalPane.append(originalText);
 const fulltextPane=document.createElement('div');fulltextPane.className='fulltext-pane';fulltextPane.hidden=true;
 const fulltextTitle=document.createElement('h3');
 const fulltextBody=document.createElement('div');fulltextBody.className='fulltext-body';fulltextBody.dataset.highlightSource='fulltext';
 fulltextPane.append(fulltextTitle,fulltextBody);
 const highlightPanel=document.createElement('section');highlightPanel.className='reader-highlights';
 const highlightHeading=document.createElement('h4');highlightHeading.textContent='阅读重点';
 const highlightHint=document.createElement('p');highlightHint.className='reader-highlight-hint';highlightHint.textContent='在正文中选中一段文字，可保存引文并添加批注。';
 const highlightForm=document.createElement('div');highlightForm.className='reader-highlight-form';
 const selectedQuote=document.createElement('blockquote');selectedQuote.className='reader-highlight-quote';selectedQuote.textContent='尚未选择文字';
 const highlightNote=document.createElement('textarea');highlightNote.placeholder='写下你的想法（可选）';highlightNote.setAttribute('aria-label','摘录批注');
 const saveHighlightButton=document.createElement('button');saveHighlightButton.type='button';saveHighlightButton.textContent='保存重点';saveHighlightButton.disabled=true;
 highlightForm.append(selectedQuote,highlightNote,saveHighlightButton);
 const highlightList=document.createElement('div');highlightList.className='reader-highlight-list';highlightList.setAttribute('aria-live','polite');
 highlightPanel.append(highlightHeading,highlightHint,highlightForm,highlightList);
 let pendingHighlight=null;
 const highlightRoots={subscription:originalText,fulltext:fulltextBody};
 const normalizeHighlightText=value=>String(value||'').replace(/\s+/g,' ').trim();
 function highlightTextRange(root,start,end){
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);let node,position=0,startPoint=null,endPoint=null;
  while((node=walker.nextNode())){const next=position+node.textContent.length;if(!startPoint&&start<=next)startPoint={node,offset:Math.max(0,start-position)};if(!endPoint&&end<=next){endPoint={node,offset:Math.max(0,end-position)};break}position=next}
  if(!startPoint||!endPoint)return null;
  const range=document.createRange();range.setStart(startPoint.node,Math.min(startPoint.offset,startPoint.node.textContent.length));range.setEnd(endPoint.node,Math.min(endPoint.offset,endPoint.node.textContent.length));return range;
 }
 function findHighlightRange(root,item){
  const text=root.textContent||'',quote=normalizeHighlightText(item.quote);
  if(Number.isInteger(item.start_offset)&&Number.isInteger(item.end_offset)&&item.start_offset>=0&&item.end_offset>item.start_offset&&item.end_offset<=text.length){
   const range=highlightTextRange(root,item.start_offset,item.end_offset);
   if(range&&normalizeHighlightText(range.toString())===quote)return range;
  }
  if(!quote)return null;
  const pattern=quote.split(/\s+/).map(part=>part.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('\\s+');
  let matches=[];try{const expression=new RegExp(pattern,'giu');let match;while((match=expression.exec(text))){matches.push({start:match.index,end:match.index+match[0].length});if(!match[0].length)expression.lastIndex++}}catch{return null}
  if(!matches.length)return null;
  const before=normalizeHighlightText(item.context_before),after=normalizeHighlightText(item.context_after);
  matches.sort((left,right)=>{
   const score=point=>Number(Boolean(before&&normalizeHighlightText(text.slice(Math.max(0,point.start-100),point.start)).endsWith(before)))+Number(Boolean(after&&normalizeHighlightText(text.slice(point.end,point.end+100)).startsWith(after)));
   return score(right)-score(left)
  });
  return highlightTextRange(root,matches[0].start,matches[0].end);
 }
 function goToArticleHighlight(item){
  const preferred=item.source&&highlightRoots[item.source];
  const roots=preferred?[preferred,...Object.values(highlightRoots).filter(root=>root!==preferred)]:Object.values(highlightRoots);
  for(const root of roots){const range=findHighlightRange(root,item);if(!range)continue;
   originalPane.hidden=root!==originalText;fulltextPane.hidden=root!==fulltextBody;bilingualPane.hidden=true;
   root.scrollIntoView({behavior:'smooth',block:'center'});const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);return true
  }
  return false;
 }
 wrapper.openHighlight=item=>{const located=goToArticleHighlight(item);if(!located)status.textContent='正文中已找不到这段引文，已保存的摘录仍可查看。';return located};
 async function loadArticleHighlights(){
  try{const result=await api('/api/highlights?article_id='+encodeURIComponent(article.id));highlightList.replaceChildren();const items=result.highlights||[];
   if(!items.length){const empty=document.createElement('p');empty.className='reader-highlight-empty';empty.textContent='这篇文章还没有保存的重点。';highlightList.append(empty);return}
   for(const item of items){const row=document.createElement('article');row.className='reader-highlight-item';
    const quote=document.createElement('blockquote');quote.textContent=item.quote||'';quote.tabIndex=0;quote.title='点击回到正文位置';quote.onclick=()=>{if(!goToArticleHighlight(item))status.textContent='正文中已找不到这段引文，已保存的摘录仍可查看。'};quote.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();quote.click()}};
    const note=document.createElement('p');note.className='reader-highlight-note';note.textContent=item.note||'尚未添加批注。';
    const actions=document.createElement('div');actions.className='reader-highlight-actions';
    const edit=document.createElement('button');edit.type='button';edit.className='secondary';edit.textContent='编辑批注';
    const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.textContent='删除';
    edit.onclick=()=>{const editor=document.createElement('textarea');editor.value=item.note||'';editor.setAttribute('aria-label','编辑摘录批注');const save=document.createElement('button');save.type='button';save.textContent='保存修改';const cancel=document.createElement('button');cancel.type='button';cancel.className='secondary';cancel.textContent='取消';actions.replaceChildren(save,cancel);row.replaceChild(editor,note);save.onclick=async()=>{save.disabled=true;try{await api('/api/highlights/'+encodeURIComponent(item.id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({note:editor.value})});await loadArticleHighlights();status.textContent='批注已更新。'}catch(error){status.textContent='更新批注失败：'+error.message;save.disabled=false}};cancel.onclick=()=>loadArticleHighlights()};
    remove.onclick=async()=>{remove.disabled=true;try{await api('/api/highlights/'+encodeURIComponent(item.id),{method:'DELETE'});selectedHighlightIds.delete(item.id);updateHighlightSelection();await loadArticleHighlights();status.textContent='摘录已删除。'}catch(error){status.textContent='删除摘录失败：'+error.message;remove.disabled=false}};
    actions.append(edit,remove);row.append(quote,note,actions);highlightList.append(row)
   }
  }catch(error){highlightList.replaceChildren();const failed=document.createElement('p');failed.className='reader-highlight-empty';failed.textContent='无法加载文章重点：'+error.message;highlightList.append(failed)}
 }
 function captureHighlightSelection(){
  const selection=window.getSelection();if(!selection||selection.isCollapsed||!selection.rangeCount)return;
  const range=selection.getRangeAt(0);let root=null,source='';
  for(const [name,candidate] of Object.entries(highlightRoots)){if(candidate.contains(range.startContainer)&&candidate.contains(range.endContainer)&&!(name==='subscription'?originalPane.hidden:fulltextPane.hidden)){root=candidate;source=name;break}}
  if(!root)return;
  const prefix=document.createRange();prefix.selectNodeContents(root);prefix.setEnd(range.startContainer,range.startOffset);const start=prefix.toString().length;
  const through=document.createRange();through.selectNodeContents(root);through.setEnd(range.endContainer,range.endOffset);const end=through.toString().length;
  const quote=range.toString();if(!normalizeHighlightText(quote)||end<=start)return;
  const text=root.textContent||'';pendingHighlight={source,quote,start_offset:start,end_offset:end,context_before:text.slice(Math.max(0,start-80),start),context_after:text.slice(end,end+80)};
  selectedQuote.textContent=quote;saveHighlightButton.disabled=false;highlightHint.textContent='已选中引文；可填写批注后保存。';
 }
 originalPane.addEventListener('mouseup',captureHighlightSelection);originalPane.addEventListener('keyup',captureHighlightSelection);
 fulltextPane.addEventListener('mouseup',captureHighlightSelection);fulltextPane.addEventListener('keyup',captureHighlightSelection);
 saveHighlightButton.onclick=async()=>{
  if(!pendingHighlight)return;saveHighlightButton.disabled=true;status.textContent='正在保存阅读重点…';
  try{await api('/api/articles/'+encodeURIComponent(article.id)+'/highlights',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...pendingHighlight,note:highlightNote.value})});pendingHighlight=null;highlightNote.value='';selectedQuote.textContent='尚未选择文字';highlightHint.textContent='在正文中选中一段文字，可保存引文并添加批注。';window.getSelection().removeAllRanges();await loadArticleHighlights();status.textContent='阅读重点已保存。'}
  catch(error){status.textContent='保存阅读重点失败：'+error.message;saveHighlightButton.disabled=false}
 };
 loadArticleHighlights();
 const bilingualControls=document.createElement('div');bilingualControls.className='fulltext-controls bilingual-controls';
 const bilingualHeading=document.createElement('h4');bilingualHeading.className='bilingual-entry-title';bilingualHeading.textContent='双语阅读';
 const bilingualHint=document.createElement('p');bilingualHint.className='bilingual-entry-hint';bilingualHint.textContent='按段落对照原文与中文，生成后会保存在本机；未配置翻译服务时会显示启用说明。';
 const generateBilingualButton=document.createElement('button');generateBilingualButton.type='button';generateBilingualButton.className='secondary';generateBilingualButton.textContent='生成并保存双语稿';
 const openBilingualButton=document.createElement('button');openBilingualButton.type='button';openBilingualButton.className='secondary';openBilingualButton.textContent='打开已保存双语稿';
 const bilingualPane=document.createElement('section');bilingualPane.className='bilingual-reader';bilingualPane.hidden=true;
 function renderBilingualReading(reading){
  bilingualPane.replaceChildren();
  const heading=document.createElement('h4');heading.textContent='双语阅读稿';bilingualPane.append(heading);
  const metadata=document.createElement('p');metadata.className='bilingual-meta';metadata.textContent=reading.created_at?'已保存 · '+reading.created_at:'已保存';bilingualPane.append(metadata);
  for(const paragraph of reading.paragraphs||[]){
   const row=document.createElement('div');row.className='bilingual-paragraph';
   const original=document.createElement('div'),originalLabel=document.createElement('p'),originalText=document.createElement('p');
   originalLabel.className='bilingual-meta';originalLabel.textContent='原文';originalText.textContent=paragraph.original||'';original.append(originalLabel,originalText);
   const translation=document.createElement('div'),translationLabel=document.createElement('p'),translationText=document.createElement('p');
   translationLabel.className='bilingual-meta';translationLabel.textContent='中文译文';translationText.className='translation';translationText.textContent=paragraph.translation||'';translation.append(translationLabel,translationText);
   row.append(original,translation);bilingualPane.append(row);
  }
  fulltextPane.hidden=true;originalPane.hidden=true;bilingualPane.hidden=false;
 }
 async function openSavedBilingualReading(){
  openBilingualButton.disabled=true;status.textContent='正在读取已保存的双语稿…';
  try{const result=await api('/api/articles/'+encodeURIComponent(article.id)+'/bilingual-reading');if(result.reading){renderBilingualReading(result.reading);status.textContent='已打开本地保存的双语稿。'}else{status.textContent=result.message||'这篇文章还没有保存的双语稿，请先生成。'}}
  catch(error){status.textContent=error.message}
  finally{openBilingualButton.disabled=false}
 }
 openBilingualButton.onclick=openSavedBilingualReading;
 generateBilingualButton.onclick=async()=>{
  generateBilingualButton.disabled=true;generateBilingualButton.textContent='正在生成…';status.textContent='正在生成并保存双语稿…';
  try{const result=await api('/api/articles/'+encodeURIComponent(article.id)+'/bilingual-reading',{method:'POST'});if(result.reading){renderBilingualReading(result.reading)}status.textContent=result.message||'双语稿已生成并保存。'}
  catch(error){status.textContent=error.message}
  finally{generateBilingualButton.disabled=false;generateBilingualButton.textContent='生成并保存双语稿'}
 };
 function displayFulltext(value){fulltextTitle.textContent=value.fulltext_title||value.title||'（无标题）';fulltextBody.innerHTML=value.fulltext_html||'';originalPane.hidden=true;fulltextPane.hidden=false;bilingualPane.hidden=true;status.textContent='全文已保存在本地，可离线阅读。'}
 if(article.fulltext_fetched_at)displayFulltext(article);
 originalButton.onclick=()=>{originalPane.hidden=false;fulltextPane.hidden=true;bilingualPane.hidden=true;status.textContent=''};
 fulltextButton.onclick=()=>{if(article.fulltext_fetched_at)displayFulltext(article);else status.textContent='请先获取全文。'};
 fetchButton.onclick=async()=>{
  fetchButton.disabled=true;fetchButton.textContent='正在获取…';status.textContent='正在读取公开网页正文…';
  try{
   const result=await api('/api/articles/'+encodeURIComponent(article.id)+'/fulltext',{method:'POST'});
   if(result.ok){
    Object.assign(article,result.article);
    const currentArticle=(window.currentArticles||[]).find(item=>item.id===article.id);
    if(currentArticle)Object.assign(currentArticle,article);
    if(selectedEpubArticles.has(article.id))Object.assign(selectedEpubArticles.get(article.id),article);
    for(const card of document.querySelectorAll('#articles .article')){
     if(card.dataset.articleId===article.id){const savedStatus=card.querySelector('.epub-status');if(savedStatus)savedStatus.textContent=article.reading_status.message}
    }
    renderEpubSelection();
    fetchButton.textContent='重新获取全文';fulltextButton.disabled=false;displayFulltext(article);
   }else{status.textContent=result.message||'无法提取全文，仍可阅读订阅内容。';fetchButton.textContent=article.fulltext_fetched_at?'重新获取全文':'重新尝试获取全文'}
  }
  catch(error){status.textContent=error.message+'，仍可阅读订阅内容。';fetchButton.textContent=article.fulltext_fetched_at?'重新获取全文':'重新尝试获取全文'}
  finally{fetchButton.disabled=false}
 };
 if(!article.fulltext_fetched_at)fulltextButton.disabled=true;
 controls.append(favoriteButton,originalButton,fulltextButton,fetchButton);
 bilingualControls.append(bilingualHeading,bilingualHint,generateBilingualButton,openBilingualButton);
 const contextArticles=Array.isArray(context.articles)?context.articles:[];
 if(contextArticles.length&&typeof context.onNavigate==='function'){
  const returnToList=document.createElement('button');returnToList.type='button';returnToList.className='secondary';returnToList.textContent='返回文章列表';
  returnToList.onclick=()=>{const detail=wrapper.closest('details.article-detail');if(detail)detail.open=false};
  const markAndNext=document.createElement('button');markAndNext.type='button';markAndNext.textContent='标为已读并读下一篇';
  markAndNext.onclick=async()=>{
   markAndNext.disabled=true;status.textContent='正在保存阅读状态…';
   try{
    await api('/api/digest/read',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:article.id})});
    article.read_at=article.read_at||new Date().toISOString();
    const currentArticle=contextArticles.find(item=>item.id===article.id);if(currentArticle)currentArticle.read_at=article.read_at;
    const card=[...document.querySelectorAll('#articles .article')].find(item=>item.dataset.articleId===article.id);
    if(card){const readStatus=card.querySelector('.article-read-status'),readButton=card.querySelector('button[data-action="read-status"]');if(readStatus)readStatus.textContent='已读';if(readButton){readButton.dataset.readAction='unread';readButton.textContent='标记未读'}}
    const currentIndex=contextArticles.findIndex(item=>item.id===article.id);
    const nextArticle=contextArticles.slice(currentIndex+1).find(item=>!item.read_at);
    if(nextArticle)await context.onNavigate(nextArticle.id);
    else status.textContent='文章已标记为已读；当前筛选结果中没有下一篇未读文章。';
   }catch(error){status.textContent='更新阅读状态失败：'+error.message;markAndNext.disabled=false}
  };
  controls.append(returnToList,markAndNext);
 }
 if(queueItems.length&&onQueueNavigate){const index=queueItems.findIndex(item=>item.id===article.id),previous=document.createElement('button'),next=document.createElement('button'),done=document.createElement('button');previous.type=next.type=done.type='button';previous.className=next.className='secondary';previous.textContent='上一篇';next.textContent='下一篇';done.textContent='读完并继续';previous.disabled=index<=0;next.disabled=index<0||index>=queueItems.length-1;done.disabled=finished;previous.onclick=()=>{if(index>0)onQueueNavigate(queueItems[index-1].id)};next.onclick=()=>{if(index>=0&&index<queueItems.length-1)onQueueNavigate(queueItems[index+1].id)};done.onclick=async()=>{done.disabled=true;status.textContent='正在保存阅读状态…';try{const result=await api('/api/queue/read',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:article.id})});if(result.next_article_id)await onQueueNavigate(result.next_article_id);else{status.textContent='已完成，队列中没有下一篇未读文章。';await onQueueNavigate(article.id,true)}}catch(error){status.textContent=error.message;done.disabled=false}};controls.append(previous,next,done)}
 wrapper.append(summaryCard,controls,originalPane,fulltextPane,highlightPanel,bilingualControls,bilingualPane,status);return wrapper;
}
function safeOriginalUrl(value){try{const parsed=new URL(value);return ['http:','https:'].includes(parsed.protocol)?parsed.href:''}catch{return ''}}
window.articleSummaryArticles=window.articleSummaryArticles||new Map();
function updateArticleSummary(articleId,summary){
 const articles=[...(window.currentArticles||[]),...queueOrder];
 for(const article of articles)if(article.id===String(articleId))article.article_summary=summary;
 const remembered=window.articleSummaryArticles.get(String(articleId));if(remembered)remembered.article_summary=summary;
 document.querySelectorAll('.article-ai-summary[data-article-id]').forEach(card=>{
  if(card.dataset.articleId!==String(articleId))return;
  const article=articles.find(item=>item.id===String(articleId))||remembered;
  if(article)card.replaceWith(makeArticleSummaryCard(article,card.dataset.compact==='true'));
 });
}
function makeArticleSummaryCard(article,compact=false){
 window.articleSummaryArticles.set(String(article.id),article);
 const card=document.createElement('section');card.className='article-ai-summary'+(compact?' compact':'');card.dataset.articleId=String(article.id);card.dataset.compact=String(compact);
 const summary=article.article_summary||null;
 const head=document.createElement('div');head.className='article-ai-summary-head';
 const heading=document.createElement('h3');heading.textContent='文章摘要';
 const state=document.createElement('span');state.className='article-ai-summary-state';state.textContent=summary?'已保存':'尚未生成';head.append(heading,state);card.append(head);
 const points=Array.isArray(summary?.key_points)?summary.key_points.slice(0,5):[];
 if(points.length){const list=document.createElement('ol');list.className='article-ai-summary-points';for(const point of points){const item=document.createElement('li');item.textContent=point;list.append(item)}card.append(list)}
 if(summary?.suitable_for){const audience=document.createElement('p');audience.className='article-ai-summary-for';audience.textContent='适合人群：'+summary.suitable_for;card.append(audience)}
 if(Number(summary?.reading_minutes)>0){const reading=document.createElement('p');reading.className='article-ai-summary-meta';reading.textContent=`原文约 ${summary.reading_minutes} 分钟`;card.append(reading)}
 const actions=document.createElement('div');actions.className='article-ai-summary-actions';
 const generate=document.createElement('button');generate.type='button';generate.className=summary?'secondary':'';generate.textContent=summary?'重新生成摘要':'生成摘要';
 const originalUrl=safeOriginalUrl(article.link);
 if(originalUrl){const original=document.createElement('a');original.className='article-ai-summary-original';original.href=originalUrl;original.target='_blank';original.rel='noopener noreferrer';original.textContent='阅读原文';actions.append(original)}
 const remove=summary?document.createElement('button'):null;
 if(remove){remove.type='button';remove.className='secondary';remove.textContent='删除摘要'}
 const status=document.createElement('p');status.className='article-ai-summary-status';status.setAttribute('aria-live','polite');
 async function saveSummary(){
  generate.disabled=true;if(remove)remove.disabled=true;status.textContent='正在生成并保存摘要…';
  try{const result=await api('/api/articles/'+encodeURIComponent(article.id)+'/summary',{method:'POST'});const saved=result.summary||result;updateArticleSummary(article.id,saved);say('文章摘要已生成并保存。')}
  catch(error){status.textContent='摘要生成失败：'+error.message;generate.disabled=false;if(remove)remove.disabled=false}
 }
 generate.onclick=saveSummary;
 if(remove)remove.onclick=async()=>{generate.disabled=true;remove.disabled=true;status.textContent='正在删除摘要…';try{await api('/api/articles/'+encodeURIComponent(article.id)+'/summary',{method:'DELETE'});updateArticleSummary(article.id,null);say('文章摘要已删除。')}catch(error){status.textContent='删除摘要失败：'+error.message;generate.disabled=false;remove.disabled=false}};
 actions.append(generate);if(remove)actions.append(remove);card.append(actions,status);
 if(article.article_summary===undefined){
  status.textContent='正在读取已保存的摘要…';
  api('/api/articles/'+encodeURIComponent(article.id)+'/summary').then(result=>updateArticleSummary(article.id,result.summary||null)).catch(error=>{status.textContent='无法读取摘要：'+error.message});
 }
 return card;
}
function makeDuplicateDetails(article){
 const sources=Array.isArray(article.duplicate_sources)?article.duplicate_sources:[];
 const count=Number(article.duplicate_count)||sources.length;
 if(count<2)return null;
 const section=document.createElement('details');section.className='article-detail';
 const summary=document.createElement('summary');summary.textContent=`重复文章 · ${count} 个订阅来源`;
 const list=document.createElement('div');list.className='duplicate-sources';
 for(const source of sources){
  const row=document.createElement('div');row.className='duplicate-source';
  row.append(document.createTextNode(`${source.feed_title||'未知来源'}：${source.title||article.title||'（无标题）'}`));
  const href=safeOriginalUrl(source.link);
  if(href){const link=document.createElement('a');link.href=href;link.target='_blank';link.rel='noopener noreferrer';link.textContent='打开原文';row.append(link)}
  list.append(row);
 }
 section.append(summary,list);
 if(!article.duplicate_merged){
  const merge=document.createElement('button');merge.type='button';merge.className='secondary duplicate-merge';merge.dataset.action='merge-duplicates';merge.dataset.articleId=article.id;
  merge.dataset.articleIds=JSON.stringify([...new Set(sources.map(source=>String(source.article_id||'').trim()).filter(Boolean).concat(article.id||''))]);merge.textContent='归并到一条阅读记录';
  section.append(merge);
 }
 return section;
}
async function mergeDuplicateArticle(button){
 button.disabled=true;
 try{
  const articleIds=JSON.parse(button.dataset.articleIds||'[]');
  const result=await api('/api/articles/merge',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_ids:articleIds})});
  say(`重复文章已归并，保留 ${result.article?.duplicate_sources?.length||articleIds.length} 个订阅来源。`);
  await loadArticles();
  await loadQueue();
  if(!document.querySelector('#digestView').hidden)await loadDigest();
 }catch(error){say('归并失败：'+error.message);button.disabled=false}
}
let statsWeekValue=new Date().toISOString().slice(0,10);
function moveToArticles(readStatus,weekStart,feedId=''){
 selectedFeed=feedId;
 document.querySelector('#articleReadFilter').value=readStatus;
 document.querySelector('#articleReadWeek').value=readStatus==='read'?weekStart:'';
 searchNode.value='';document.querySelector('#articleDateFilter').value='';document.querySelector('#tagFilter').value='';
 loadFeeds().then(()=>{showView('articles',false);loadArticles()}).catch(error=>say(error.message));
}
function makeStatsCard(title,value,detail,readStatus,weekStart){
 const card=document.createElement('article');card.className='panel stats-card';
 const button=document.createElement('button');button.type='button';
 const heading=document.createElement('span');heading.className='stats-card-title';heading.textContent=title;
 const number=document.createElement('span');number.className='stats-value';number.textContent=String(value);
 const note=document.createElement('span');note.className='stats-change';note.textContent=detail;
 button.append(heading,number,note);button.onclick=()=>moveToArticles(readStatus,weekStart);
 card.append(button);return card;
}
function renderReadingStats(data){
 statsWeekValue=data.week_start;document.querySelector('#statsWeek').value=data.week_start;
 document.querySelector('#statsPeriod').textContent=`统计周按 UTC 计算：${data.week_start} 至 ${data.week_end}（周一至下周一，不含结束日）。未读数量始终反映当前积压；合并文章会计入来源分布中的各个关联来源。`;
 const cards=document.querySelector('#statsCards');cards.replaceChildren();
 const change=data.change===0?'与上周持平':`${data.change>0?'+':''}${data.change} 篇 · ${data.change>0?'较上周增加':'较上周减少'}`;
 cards.append(makeStatsCard('本周已读',data.read_count,change,'read',data.week_start));
 cards.append(makeStatsCard('未读积压',data.unread_count,'当前所有未读文章','unread',data.week_start));
 cards.append(makeStatsCard('上周已读',data.previous_read_count,'选择本卡查看上周文章','read',previousWeek(data.week_start)));
 const sources=document.querySelector('#statsSources');sources.replaceChildren();
 for(const source of data.sources){
  if(!source.read_count&&!source.unread_count)continue;
  const row=document.createElement('div');row.className='panel stats-source';
  const name=document.createElement('strong');name.className='stats-source-name';name.textContent=source.feed_title;
  const actions=document.createElement('div');actions.className='stats-source-actions';
  for(const [status,count,label] of [['read',source.read_count,'本周已读'],['unread',source.unread_count,'未读']]){
   const button=document.createElement('button');button.type='button';button.className='secondary';button.textContent=`${label} ${count}`;button.disabled=count===0;
   button.onclick=()=>moveToArticles(status,data.week_start,source.feed_id);actions.append(button);
  }
  row.append(name,actions);sources.append(row);
 }
 if(!sources.childElementCount){const empty=document.createElement('div');empty.className='panel stats-empty';empty.textContent='本周暂无阅读记录，也没有未读文章。';sources.append(empty)}
}
function previousWeek(value){const day=new Date(value+'T00:00:00Z');day.setUTCDate(day.getUTCDate()-7);return day.toISOString().slice(0,10)}
function nextWeek(value){const day=new Date(value+'T00:00:00Z');day.setUTCDate(day.getUTCDate()+7);return day.toISOString().slice(0,10)}
async function loadReadingStats(){
 try{const data=await api('/api/reading-stats?week='+encodeURIComponent(statsWeekValue));renderReadingStats(data)}catch(error){say('读取统计失败：'+error.message)}
}
for(const button of [document.querySelector('#statsPreviousWeek'),document.querySelector('#statsNextWeek')])button.addEventListener('click',()=>{statsWeekValue=button.id==='statsPreviousWeek'?previousWeek(statsWeekValue):nextWeek(statsWeekValue);loadReadingStats()});
document.querySelector('#statsWeek').addEventListener('change',event=>{if(event.target.value){statsWeekValue=event.target.value;loadReadingStats()}});
async function loadArticles(){
 try{
  const params=new URLSearchParams();if(selectedFeed)params.set('feed',selectedFeed);if(searchNode.value.trim())params.set('q',searchNode.value.trim());if(articleFavoriteFilter.value)params.set('favorite','1');const readFilter=document.querySelector('#articleReadFilter').value,readWeek=document.querySelector('#articleReadWeek').value;if(readFilter)params.set('read',readFilter);if(readFilter==='read'&&readWeek)params.set('week_start',readWeek);const selectedTag=document.querySelector('#tagFilter').value;if(selectedTag)params.set('tag',selectedTag);const dateFilter=document.querySelector('#articleDateFilter'),selectedDate=dateFilter.value;if(selectedDate)params.set('date',selectedDate);params.set('sort',document.querySelector('#articleSort').value);for(const id of selectedArticleIds)params.append('id',id);
  const [data,queueData]=await Promise.all([api('/api/articles?'+params),api('/api/queue')]);queueOrder=queueData.articles||[];window.currentArticles=data.articles||[];dateFilter.replaceChildren(new Option('全部日期',''));for(const day of data.available_dates||[])dateFilter.add(new Option(day,day));dateFilter.value=[...dateFilter.options].some(option=>option.value===selectedDate)?selectedDate:'';articlesNode.replaceChildren();
  if(!data.articles.length){selectedArticleIds=[];const empty=document.createElement('div');empty.className='panel empty';empty.textContent=readFilter==='unread'?'当前筛选结果中没有未读文章。可以调整日期、订阅源或搜索条件。':'没有找到文章。可以更新订阅源，或调整搜索词。';articlesNode.append(empty);updateTopicSelection();renderEpubSelection();updateNewsletterSelection();return}
  for(const article of data.articles){
   const card=document.createElement('article');card.className='panel article';card.dataset.articleId=article.id;const title=document.createElement('h2');const href=safeOriginalUrl(article.link);
   if(href){const link=document.createElement('a');link.href=href;link.target='_blank';link.rel='noopener noreferrer';link.textContent=article.title||'（无标题）';title.append(link)}else title.textContent=article.title||'（无标题）';
   const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published||article.fetched_at].filter(Boolean).join(' · ');
   const tags=document.createElement('div');for(const tag of Array.isArray(article.tags)?article.tags:[]){const label=document.createElement('span');label.className='topic-label';label.textContent=tag;tags.append(label)}
   if(selectedEpubArticles.has(article.id))selectedEpubArticles.set(article.id,article);const duplicate=makeDuplicateDetails(article);const body=document.createElement('p');body.className='summary';body.textContent=article.summary||article.content||'';
   const detail=document.createElement('details');detail.className='article-detail';const detailSummary=document.createElement('summary');detailSummary.textContent='文章详情';detail.append(detailSummary);if(duplicate)detail.append(duplicate);const navigateArticle=async(id)=>{const target=[...articlesNode.querySelectorAll('.article')].find(item=>item.dataset.articleId===String(id));if(!target)return;for(const openDetail of articlesNode.querySelectorAll('.article > details.article-detail[open]'))openDetail.open=false;const targetDetail=target.querySelector(':scope > details.article-detail');if(!targetDetail)return;targetDetail.open=true;targetDetail.scrollIntoView({behavior:'smooth',block:'start'})};const navigateQueue=async(id,finished=false)=>{activeQueueArticleId=id;queueFinished=finished;showView('queue',false);await loadQueue();queueReaderNode.scrollIntoView({behavior:'smooth',block:'start'})};detail.append(makeFulltextReader(article,{articles:window.currentArticles,onNavigate:navigateArticle,queueItems:article.in_queue?queueOrder:[],onQueueNavigate:navigateQueue}),makeQueueForm(article));addOriginalLink(detail,article);
   const readStatus=document.createElement('span');readStatus.className='article-read-status';readStatus.textContent=article.read_at?'已读':'未读';
   const readStatusButton=document.createElement('button');readStatusButton.type='button';readStatusButton.className='secondary read-status-toggle';readStatusButton.dataset.action='read-status';readStatusButton.dataset.articleId=article.id;readStatusButton.dataset.readAction=article.read_at?'unread':'read';readStatusButton.textContent=article.read_at?'标记未读':'标记已读';
   const favoriteButton=document.createElement('button');favoriteButton.type='button';favoriteButton.className='secondary favorite-toggle';favoriteButton.dataset.action='favorite';favoriteButton.dataset.articleId=article.id;favoriteButton.textContent=article.is_favorite?'取消收藏':'收藏';favoriteButton.setAttribute('aria-pressed',String(Boolean(article.is_favorite)));
   card.append(title,meta,readStatus,readStatusButton,favoriteButton,makeScheduleAction(article),tags);if(duplicate){const badge=document.createElement('span');badge.className='duplicate-badge';badge.textContent=`重复 · ${Number(article.duplicate_count)||(article.duplicate_sources||[]).length} 个来源`;card.append(badge)}card.append(makeNewsletterSelector(article),makeBriefSelector(article),makeEpubSelector(article),body,makeArticleSummaryCard(article,true),makeQueueForm(article),detail);articlesNode.append(card);
  }
  if(selectedArticleIds.length){articlesNode.querySelector('.article')?.scrollIntoView({behavior:'smooth',block:'start'});selectedArticleIds=[]}
  updateTopicSelection();renderEpubSelection();updateNewsletterSelection();
 }catch(error){say(error.message)}
}
async function openHighlight(articleId,item={}){
 const id=String(articleId||'');if(!id){say('摘录没有关联文章。');return}
 selectedFeed='';searchNode.value='';
 for(const selector of ['#articleDateFilter','#articleReadFilter','#articleReadWeek','#tagFilter'])document.querySelector(selector).value='';
 selectedArticleIds=[id];showView('articles',false);await loadArticles();
 const target=[...articlesNode.querySelectorAll(':scope > .article')].find(card=>card.dataset.articleId===id);
 const detail=target?.querySelector(':scope > details.article-detail');
 if(!target||!detail){say('找不到这篇文章，已保存的引文仍可在摘录列表中查看。');return}
 detail.open=true;detail.scrollIntoView({behavior:'smooth',block:'start'});
 const reader=detail.querySelector('.fulltext-reader')||detail.querySelector('.fulltext-controls')?.parentElement;
 if(typeof reader?.openHighlight==='function'){
  try{await reader.openHighlight(item)}catch(error){say('无法定位正文，已保存的引文仍可在摘录列表中查看：'+error.message)}
 }else say('正文已打开，但当前阅读器无法定位该摘录；已保存的引文仍可在摘录列表中查看。');
}
window.openHighlight=openHighlight;
function tagRulePayload(){const fields=[];if(document.querySelector('#ruleTitle').checked)fields.push('title');if(document.querySelector('#ruleContent').checked)fields.push('content');return{name:document.querySelector('#ruleName').value.trim(),feed_id:document.querySelector('#ruleFeed').value,keyword:document.querySelector('#ruleKeyword').value.trim(),fields,tag:document.querySelector('#ruleTag').value.trim(),enabled:document.querySelector('#ruleEnabled').checked}}
function updateTagRuleForm(){const rule=tagRulePayload(),valid=Boolean(rule.tag&&(rule.feed_id||rule.keyword)&&(!rule.keyword||rule.fields.length));document.querySelector('#ruleSave').disabled=!valid;document.querySelector('#rulePreviewDraft').disabled=!valid;document.querySelector('#ruleSave').textContent=editingTagRuleId?'保存修改':'保存规则'}
function resetTagRuleForm(){editingTagRuleId='';document.querySelector('#ruleForm').reset();document.querySelector('#ruleTitle').checked=true;document.querySelector('#ruleContent').checked=true;document.querySelector('#ruleEnabled').checked=true;document.querySelector('#ruleDraftPreview').hidden=true;document.querySelector('#savedRulePreview').hidden=true;loadFeeds();updateTagRuleForm()}
function renderTagRulePreview(node,title,articles,tag){node.replaceChildren();const heading=document.createElement('h2');heading.textContent=title;const count=document.createElement('p');count.className='notice';count.textContent=`命中 ${articles.length} 篇文章`;node.append(heading,count);if(!articles.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='当前没有命中的文章。';node.append(empty)}for(const article of articles){const card=document.createElement('article');card.className='panel article';const articleTitle=document.createElement('h3');articleTitle.textContent=article.title||'（无标题）';const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');const summary=document.createElement('p');summary.className='summary';summary.textContent=article.summary||article.content||'';const labels=document.createElement('div');const articleTags=Array.isArray(article.tags)?article.tags:[];for(const value of articleTags){const label=document.createElement('span');label.className='topic-label';label.textContent=value;labels.append(label)}if(!articleTags.some(value=>String(value).toLocaleLowerCase()===String(tag).toLocaleLowerCase())){const newLabel=document.createElement('span');newLabel.className='topic-label';newLabel.textContent=tag;labels.append(newLabel)}card.append(articleTitle,meta,labels,summary);node.append(card)}node.hidden=false}
async function loadTagRules(){try{const result=await api('/api/tag-rules');tagRules=result.rules||[];const node=document.querySelector('#tagRules');node.replaceChildren();if(!tagRules.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='还没有规则。选择来源或填写关键词即可开始。';node.append(empty);return}for(const rule of tagRules){const row=document.createElement('article');row.className='rule-row';const heading=document.createElement('h3');heading.textContent=rule.name||rule.tag;const meta=document.createElement('small');const source=rule.feed_id?`来源：${rule.feed_title||rule.feed_id}`:'全部来源';const fields=(rule.fields||[]).map(field=>field==='title'?'标题':'正文').join('、');meta.textContent=[source,rule.keyword?`关键词：${rule.keyword}（${fields}）`:'来源内全部文章',`添加标签：${rule.tag}`,rule.enabled?'已启用':'已停用'].join(' · ');const actions=document.createElement('div');actions.className='rule-actions';const actionLabels=[['preview','预览命中'],['apply','应用到已有文章'],['edit','编辑'],['toggle',rule.enabled?'停用':'启用'],['delete','删除']];for(const [action,label] of actionLabels){const button=document.createElement('button');button.type='button';button.className='secondary';button.dataset.ruleAction=action;button.dataset.ruleId=rule.id;button.textContent=label;actions.append(button)}row.append(heading,meta,actions);node.append(row)}}catch(error){say('加载自动分类规则失败：'+error.message)}}
async function loadTags(){
 try{
  const result=await api('/api/tags');
  for(const select of [document.querySelector('#tagFilter'),digestTag]){
   const current=select.value;select.replaceChildren(new Option('全部标签',''));
   for(const tag of result.tags||[])select.add(new Option(tag,tag));
   select.value=[...select.options].some(option=>option.value===current)?current:'';
  }
 }catch(error){say('加载文章标签失败：'+error.message)}
}
async function openSavedTagRulePreview(id){try{const result=await api('/api/tag-rules/'+encodeURIComponent(id)+'/preview'),rule=tagRules.find(item=>item.id===id),node=document.querySelector('#savedRulePreview');renderTagRulePreview(node,`${rule?.name||rule?.tag||'自动分类规则'} · 命中预览`,result.articles||[],rule?.tag||'');const apply=document.createElement('button');apply.type='button';apply.dataset.ruleAction='apply';apply.dataset.ruleId=id;apply.textContent='将此规则应用到已有文章';node.append(apply)}catch(error){say('预览规则失败：'+error.message)}}
async function editTagRule(id){const rule=tagRules.find(item=>item.id===id);if(!rule)return;editingTagRuleId=id;document.querySelector('#ruleName').value=rule.name||'';document.querySelector('#ruleKeyword').value=rule.keyword||'';document.querySelector('#ruleTag').value=rule.tag||'';document.querySelector('#ruleTitle').checked=(rule.fields||[]).includes('title');document.querySelector('#ruleContent').checked=(rule.fields||[]).includes('content');document.querySelector('#ruleEnabled').checked=Boolean(rule.enabled);const feedSelect=document.querySelector('#ruleFeed');if(rule.feed_id&&!Array.from(feedSelect.options).some(option=>option.value===rule.feed_id))feedSelect.add(new Option('订阅源已删除',rule.feed_id));feedSelect.value=rule.feed_id||'';document.querySelector('#ruleDraftPreview').hidden=true;document.querySelector('#savedRulePreview').hidden=true;updateTagRuleForm();document.querySelector('#ruleName').focus()}
async function applyTagRule(id){const result=await api('/api/tag-rules/'+encodeURIComponent(id)+'/apply',{method:'POST'});await loadTags();await loadArticles();say(`已将规则应用到 ${result.applied} 篇已有文章。`)}
async function saveTagRule(){const button=document.querySelector('#ruleSave'),rule=tagRulePayload();button.disabled=true;try{const url=editingTagRuleId?'/api/tag-rules/'+encodeURIComponent(editingTagRuleId):'/api/tag-rules',result=await api(url,{method:editingTagRuleId?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(rule)});editingTagRuleId='';document.querySelector('#ruleDraftPreview').hidden=true;document.querySelector('#savedRulePreview').hidden=true;document.querySelector('#ruleForm').reset();document.querySelector('#ruleTitle').checked=true;document.querySelector('#ruleContent').checked=true;document.querySelector('#ruleEnabled').checked=true;updateTagRuleForm();await loadFeeds();await loadTagRules();await loadTags();await loadArticles();say(result.rule?'自动分类规则已保存。':'自动分类规则已保存。')}catch(error){say('保存规则失败：'+error.message);updateTagRuleForm()}}
async function previewDraftTagRule(){const node=document.querySelector('#ruleDraftPreview');try{const result=await api('/api/tag-rules/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(tagRulePayload())});renderTagRulePreview(node,'当前条件命中预览',result.articles||[],tagRulePayload().tag);say(`预览完成，命中 ${(result.articles||[]).length} 篇文章。`)}catch(error){say('预览规则失败：'+error.message)}}
async function handleTagRuleAction(button){const id=button.dataset.ruleId,action=button.dataset.ruleAction;button.disabled=true;try{if(action==='preview'){await openSavedTagRulePreview(id)}else if(action==='apply'){await applyTagRule(id);await openSavedTagRulePreview(id)}else if(action==='edit'){await editTagRule(id)}else if(action==='toggle'){const rule=tagRules.find(item=>item.id===id);if(!rule)return;await api('/api/tag-rules/'+encodeURIComponent(id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...rule,enabled:!rule.enabled})});await loadTagRules();say(rule.enabled?'自动分类规则已停用。':'自动分类规则已启用。')}else if(action==='delete'){await api('/api/tag-rules/'+encodeURIComponent(id),{method:'DELETE'});await loadTagRules();document.querySelector('#savedRulePreview').hidden=true;say('自动分类规则已删除，已添加到文章的标签会保留。')}}catch(error){say(error.message)}finally{button.disabled=false}}
async function loadTopicBriefings(){try{const result=await api('/api/topic-briefings');const node=document.querySelector('#topicBriefings');node.replaceChildren();if(!result.briefings.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='还没有专题简报。勾选文章并填写标题即可创建。';node.append(empty);return}for(const briefing of result.briefings){const row=document.createElement('article');row.className='topic-row';const title=document.createElement('h3');title.textContent=briefing.title;const meta=document.createElement('small');meta.textContent=`${briefing.article_ids.length} 篇文章 · 更新于 ${briefing.updated_at||''}`;const actions=document.createElement('div');actions.className='topic-row-actions';for(const [action,label] of [['preview','网页预览'],['edit','编辑'],['delete','删除']]){const button=document.createElement('button');button.type='button';button.className='secondary';button.dataset.topicAction=action;button.dataset.briefingId=briefing.id;button.textContent=label;actions.append(button)}const download=document.createElement('a');download.className='download';download.href=`/topic-briefings/${encodeURIComponent(briefing.id)}.md`;download.download='专题简报.md';download.textContent='下载 Markdown';actions.append(download);row.append(title,meta,actions);node.append(row)}}catch(error){say('加载专题失败：'+error.message)}}
async function openTopicPreview(id){try{const result=await api('/api/topic-briefings/'+encodeURIComponent(id));const briefing=result.briefing,preview=document.querySelector('#topicPreview');preview.replaceChildren();const heading=document.createElement('h2');heading.textContent=briefing.title;preview.append(heading);for(const article of briefing.articles){const card=document.createElement('article');card.className='panel article';const title=document.createElement('h3');title.textContent=article.title||'（无标题）';const source=document.createElement('div');source.className='meta';source.textContent='来源：'+(article.feed_title||'未知来源');const summary=document.createElement('p');summary.className='summary';summary.textContent=article.summary||article.content||'';card.append(title,source,summary);const url=safeArticleUrl(article.link);if(url){const link=document.createElement('a');link.href=url;link.target='_blank';link.rel='noopener noreferrer';link.textContent='阅读原文';card.append(link)}preview.append(card)}const details=document.createElement('details');const summary=document.createElement('summary');summary.textContent='查看 Markdown 内容';const markdown=document.createElement('pre');markdown.textContent=briefing.markdown||'';details.append(summary,markdown);const actions=document.createElement('p');const page=document.createElement('a');page.href='/topic-briefings/'+encodeURIComponent(id);page.target='_blank';page.rel='noopener noreferrer';page.textContent='在新页面打开专题预览';const download=document.createElement('a');download.className='download';download.href='/topic-briefings/'+encodeURIComponent(id)+'.md';download.download='专题简报.md';download.textContent='下载 Markdown';actions.append(page,document.createTextNode(' · '),download);preview.append(details,actions);preview.hidden=false}catch(error){say('预览专题失败：'+error.message)}}
async function saveTopic(title){const articleIds=[...selectedTopicArticles];if(!title.trim()){say('请填写专题标题。');return}if(!articleIds.length){say('请至少勾选一篇文章。');return}try{const id=editingBriefingId,url=id?'/api/topic-briefings/'+encodeURIComponent(id):'/api/topic-briefings';const result=await api(url,{method:id?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:title.trim(),article_ids:articleIds})});editingBriefingId='';document.querySelector('#topicTitle').value='';document.querySelector('#topicTitleInView').value='';selectedTopicArticles.clear();updateTopicSelection();await loadTopicBriefings();showView('topics');await openTopicPreview(result.briefing.id);say(id?'专题简报已更新。':'专题简报已创建。')}catch(error){say('保存专题失败：'+error.message)}}
async function editTopic(id){try{const result=await api('/api/topic-briefings/'+encodeURIComponent(id));const briefing=result.briefing;editingBriefingId=id;document.querySelector('#topicTitle').value=briefing.title;document.querySelector('#topicTitleInView').value=briefing.title;selectedTopicArticles.clear();for(const articleId of briefing.article_ids)selectedTopicArticles.add(articleId);updateTopicSelection();selectedFeed='';searchNode.value='';showView('articles');await loadFeeds();await loadArticles();say('已载入专题文章，请调整选择后保存。')}catch(error){say('无法编辑专题：'+error.message)}}
document.querySelector('#articles').addEventListener('change',event=>{const topic=event.target.closest('.topic-select input');if(topic){if(topic.checked)selectedTopicArticles.add(topic.value);else selectedTopicArticles.delete(topic.value);updateTopicSelection();return}const newsletter=event.target.closest('.newsletter-select input');if(newsletter){if(newsletter.checked)selectedNewsletterArticles.add(newsletter.value);else selectedNewsletterArticles.delete(newsletter.value);resetNewsletterPreview();resetSelectedReadingDigestPreview();updateNewsletterSelection();return}const epub=event.target.closest('.epub-select input');if(epub){const article=[...document.querySelectorAll('#articles .article')].find(card=>card.querySelector('.epub-select input')?.value===epub.value);if(epub.checked){if(article){const selected=[...window.currentArticles||[]].find(item=>item.id===epub.value);if(selected)selectedEpubArticles.set(epub.value,selected)}}else selectedEpubArticles.delete(epub.value);renderEpubSelection()}});
articlesNode.addEventListener('click',async event=>{const scheduleButton=event.target.closest('button[data-schedule-action]');if(scheduleButton){scheduleButton.disabled=true;try{await updateSchedule(scheduleButton.dataset.articleId,scheduleButton.dataset.scheduleAction);say(scheduleButton.dataset.scheduleAction==='remove'?'已取消今日阅读计划。':'已安排今天阅读。');await loadArticles()}catch(error){say('更新阅读计划失败：'+error.message);scheduleButton.disabled=false}return}const readStatusButton=event.target.closest('button[data-action="read-status"]');if(readStatusButton){readStatusButton.disabled=true;const action=readStatusButton.dataset.readAction;try{await api('/api/digest/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:readStatusButton.dataset.articleId})});say(action==='read'?'文章已标记为已读。':'文章已标记为未读。');await loadArticles()}catch(error){say('更新阅读状态失败：'+error.message);readStatusButton.disabled=false}return}const favoriteButton=event.target.closest('button[data-action="favorite"]');if(favoriteButton){favoriteButton.disabled=true;try{const result=await api('/api/articles/'+encodeURIComponent(favoriteButton.dataset.articleId)+'/favorite',{method:'POST'});say(result.is_favorite?'文章已收藏。':'已取消收藏。');await loadArticles()}catch(error){say('收藏操作失败：'+error.message);favoriteButton.disabled=false}return}const button=event.target.closest('button[data-action="merge-duplicates"]');if(button)mergeDuplicateArticle(button)});
document.querySelector('#epubSelected').addEventListener('click',event=>{const button=event.target.closest('button[data-epub-action]');if(!button)return;const id=button.dataset.articleId;if(button.dataset.epubAction==='remove')selectedEpubArticles.delete(id);else reorderEpubArticle(id,button.dataset.epubAction==='up'?-1:1);renderEpubSelection()});
document.querySelector('#selectEpubResults').onclick=()=>{for(const article of window.currentArticles||[])selectedEpubArticles.set(article.id,article);renderEpubSelection()};
document.querySelector('#clearEpubSelection').onclick=()=>{selectedEpubArticles.clear();renderEpubSelection();say('已清空阅读包文章选择。')};
document.querySelector('#epubSummaryPolicy').addEventListener('change',renderEpubSelection);
async function downloadReadingPack(event,format){const button=event.currentTarget,title=document.querySelector('#epubTitle').value.trim()||'Feedloom 离线阅读包',summary_policy=document.querySelector('#epubSummaryPolicy').value,label=format==='html'?'网页':'EPUB';button.disabled=true;try{const response=await fetch(format==='html'?'/api/reading-html':'/api/reading-epub',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_ids:[...selectedEpubArticles.keys()],title,summary_policy})});if(!response.ok){let error={};try{error=await response.json()}catch{}throw new Error(error.error||label+' 导出失败')}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a'),filename=title.replace(/[\\/:*?"<>|]/g,'-').slice(0,80)||'Feedloom 离线阅读包';link.href=url;link.download=filename+'.'+format;link.click();URL.revokeObjectURL(url);say(label+' 已生成并开始下载。')}catch(error){say(label+' 导出失败：'+error.message)}finally{renderEpubSelection()}}
document.querySelector('#downloadEpub').onclick=event=>downloadReadingPack(event,'epub');
document.querySelector('#downloadReadingHtml').onclick=event=>downloadReadingPack(event,'html');
document.querySelector('#saveTopicBtn').onclick=()=>saveTopic(document.querySelector('#topicTitle').value||document.querySelector('#topicTitleInView').value);
document.querySelector('#saveTopicInViewBtn').onclick=()=>saveTopic(document.querySelector('#topicTitleInView').value||document.querySelector('#topicTitle').value);
document.querySelector('#clearTopicSelection').onclick=()=>{selectedTopicArticles.clear();editingBriefingId='';updateTopicSelection();say('已清空专题文章选择。')};
document.querySelector('#chooseArticlesBtn').onclick=()=>showView('articles');
const ruleForm=document.querySelector('#ruleForm');
ruleForm.addEventListener('input',updateTagRuleForm);
ruleForm.addEventListener('change',updateTagRuleForm);
ruleForm.addEventListener('submit',event=>{event.preventDefault();saveTagRule()});
document.querySelector('#rulePreviewDraft').onclick=previewDraftTagRule;
document.querySelector('#ruleReset').onclick=()=>resetTagRuleForm();
for(const node of [document.querySelector('#tagRules'),document.querySelector('#savedRulePreview')])node.addEventListener('click',event=>{const button=event.target.closest('button[data-rule-action]');if(button)handleTagRuleAction(button)});
document.querySelector('#rulesTab').onclick=()=>showView('rules');document.querySelector('#keywordWatchTab').onclick=()=>showView('keywordWatch');document.querySelector('#keywordRulesTab').onclick=()=>showView('keywordRules');
document.querySelector('#articleSort').addEventListener('change',()=>{resetNewsletterPreview();loadArticles()});
articleFavoriteFilter.addEventListener('change',loadArticles);document.querySelector('#tagFilter').addEventListener('change',loadArticles);document.querySelector('#articleDateFilter').addEventListener('change',loadArticles);document.querySelector('#articleReadFilter').addEventListener('change',()=>{if(document.querySelector('#articleReadFilter').value!=='read')document.querySelector('#articleReadWeek').value='';loadArticles()});document.querySelector('#articleReadWeek').addEventListener('change',loadArticles);
for(const [from,to] of [['topicTitle','topicTitleInView'],['topicTitleInView','topicTitle']])document.querySelector('#'+from).addEventListener('input',event=>{document.querySelector('#'+to).value=event.target.value});
document.querySelector('#topicBriefings').addEventListener('click',async event=>{const button=event.target.closest('button[data-topic-action]');if(!button)return;const id=button.dataset.briefingId,action=button.dataset.topicAction;button.disabled=true;try{if(action==='preview')await openTopicPreview(id);else if(action==='edit')await editTopic(id);else if(action==='delete'){await api('/api/topic-briefings/'+encodeURIComponent(id),{method:'DELETE'});await loadTopicBriefings();document.querySelector('#topicPreview').hidden=true;say('专题简报已删除。')}}catch(error){say(error.message)}finally{button.disabled=false}});
document.querySelector('#opmlExportGroup').addEventListener('change',()=>{updateOpmlExportLink();refreshOpmlExportStatus()});
refreshOpmlExportStatus();
function addQueueExportDateFilter(id,labelText){const label=document.createElement('label');label.className='queue-export-date';label.textContent=labelText;label.title='按文章发布日期筛选（含当天）；日期留空时导出全部匹配文章，不改变阅读状态';label.style.cssText='display:grid;gap:3px;color:var(--muted);font-size:12px';const input=document.createElement('input');input.id=id;input.type='date';input.setAttribute('aria-label',labelText);input.style.cssText='min-width:135px;flex:0 1 auto';label.append(input);document.querySelector('#queueExport').before(label);input.addEventListener('change',updateExportLink);return input}
const queueDateFrom=addQueueExportDateFilter('queueDateFrom','开始日期');
const queueDateTo=addQueueExportDateFilter('queueDateTo','结束日期');
function queueParams(){const params=new URLSearchParams();if(document.querySelector('#queueTopic').value)params.set('topic',document.querySelector('#queueTopic').value);if(document.querySelector('#unreadOnly').checked)params.set('unread','1');return params}
function updateExportLink(){const params=queueParams();if(queueDateFrom.value)params.set('date_from',queueDateFrom.value);if(queueDateTo.value)params.set('date_to',queueDateTo.value);const query=params.toString();document.querySelector('#queueExport').href='/queue.md'+(query?'?'+query:'')}
async function loadQueueTopics(data=null){data=data||await api('/api/queue');const select=document.querySelector('#queueTopic'),current=select.value;select.replaceChildren(new Option('全部主题',''));for(const item of data.articles){if(![...select.options].some(option=>option.value===item.topic))select.add(new Option(item.topic,item.topic))}select.value=[...select.options].some(option=>option.value===current)?current:''}
function renderQueueReader(){const article=queueOrder.find(item=>item.id===activeQueueArticleId);if(!article){queueReaderNode.hidden=true;queueReaderContent.replaceChildren();return}const index=queueOrder.indexOf(article);queueReaderNode.hidden=false;queueReaderTitle.textContent=article.title||'（无标题）';queueReaderStatus.textContent=`第 ${index+1} / ${queueOrder.length} 篇 · ${article.read_at?'已读':'未读'}${queueFinished?' · 队列已读完':''}`;queueReaderContent.replaceChildren(makeFulltextReader(article,queueOrder,async(id,finished=false)=>{activeQueueArticleId=id;queueFinished=finished;await loadQueue()},queueFinished))}
async function loadQueue(){
 try{
  const all=await api('/api/queue');queueOrder=all.articles||[];await loadQueueTopics(all);updateExportLink();renderQueueReader();const params=queueParams(),data=params.toString()?await api('/api/queue?'+params):all;queueArticlesNode.replaceChildren();
  if(!data.articles.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent='这个阅读清单目前没有文章。';queueArticlesNode.append(empty);return}
  for(const article of data.articles){
   const card=document.createElement('article');card.className='panel article';
   const topic=document.createElement('span');topic.className='topic-label';topic.textContent=article.topic||'未分类';
   const title=document.createElement('h2');title.textContent=article.title||'（无标题）';
   const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published].filter(Boolean).join(' · ');
   const duplicate=makeDuplicateDetails(article);
   const body=document.createElement('p');body.className='summary';body.textContent=article.summary||article.content||'';
   const status=document.createElement('p');status.className='queue-status';status.textContent=article.read_at?'已读':'未读';
   const actions=document.createElement('div');actions.className='queue-actions';addOriginalLink(actions,article);
   const start=document.createElement('button');start.type='button';start.dataset.queueAction='start';start.dataset.articleId=article.id;start.textContent='开始阅读';actions.append(start);
   const position=Number(article.position)||0;
   for(const [action,label,disabled] of [['up','上移',position<=1],['down','下移',position>=queueOrder.length]]){const move=document.createElement('button');move.type='button';move.className='secondary';move.dataset.queueAction=action;move.dataset.articleId=article.id;move.dataset.position=String(position);move.disabled=disabled;move.textContent=label;actions.append(move)}
   if(!article.read_at){const read=document.createElement('button');read.type='button';read.className='secondary';read.dataset.action='read';read.dataset.articleId=article.id;read.textContent='标记已读';actions.append(read)}
   const remove=document.createElement('button');remove.type='button';remove.className='secondary';remove.dataset.action='remove';remove.dataset.articleId=article.id;remove.textContent='移出清单';actions.append(remove);
   card.append(topic,title,meta);
   if(duplicate){const badge=document.createElement('span');badge.className='duplicate-badge';badge.textContent=`重复 · ${Number(article.duplicate_count)||(article.duplicate_sources||[]).length} 个来源`;card.append(badge,duplicate)}
   card.append(body,status,actions);queueArticlesNode.append(card);
  }
 }catch(error){say(error.message)}
}
function highlightParams(){
 const params=new URLSearchParams();
 if(document.querySelector('#highlightSearch').value.trim())params.set('q',document.querySelector('#highlightSearch').value.trim());
 if(document.querySelector('#highlightFeed').value)params.set('feed',document.querySelector('#highlightFeed').value);
 if(document.querySelector('#highlightTag').value)params.set('tag',document.querySelector('#highlightTag').value);
 return params;
}
function updateHighlightSelection(){
 document.querySelector('#highlightSelectionCount').textContent=`已选 ${selectedHighlightIds.size} 条摘录`;
 document.querySelector('#exportHighlightsBtn').disabled=!selectedHighlightIds.size||exportingHighlights;
}
async function loadHighlights(){
 const list=document.querySelector('#highlights');
 try{
  const [data,feedData,tagData]=await Promise.all([
   api('/api/highlights?'+highlightParams()),api('/api/feeds'),api('/api/tags')
  ]);
  const feedFilter=document.querySelector('#highlightFeed'),tagFilter=document.querySelector('#highlightTag');
  const selectedFeed=feedFilter.value,selectedTag=tagFilter.value;
  feedFilter.replaceChildren(new Option('全部订阅来源',''));
  for(const feed of feedData.feeds)feedFilter.add(new Option(feed.title||feed.url,feed.id));
  tagFilter.replaceChildren(new Option('全部标签',''));
  for(const tag of tagData.tags)tagFilter.add(new Option(tag,tag));
  feedFilter.value=[...feedFilter.options].some(option=>option.value===selectedFeed)?selectedFeed:'';
  tagFilter.value=[...tagFilter.options].some(option=>option.value===selectedTag)?selectedTag:'';
  list.replaceChildren();
  updateHighlightSelection();
  if(!data.highlights.length){const empty=document.createElement('div');empty.className='panel empty';empty.textContent='没有符合条件的摘录。';list.append(empty);return}
  for(const item of data.highlights){
   const card=document.createElement('article');card.className='panel highlight-card';
   const title=document.createElement('h2');title.textContent=item.article_title||'（无标题）';
   const meta=document.createElement('div');meta.className='highlight-meta';meta.textContent=[item.feed_title,item.created_at,...(item.tags||[])].filter(Boolean).join(' · ');
   const quote=document.createElement('blockquote');quote.className='highlight-quote';quote.textContent=item.quote||'';
   card.append(title,meta,quote);
   if(item.note){const note=document.createElement('p');note.className='highlight-note';note.textContent=item.note;card.append(note)}
   const actions=document.createElement('div');actions.className='highlight-actions';
   const selectLabel=document.createElement('label');selectLabel.className='highlight-select';
   const selectInput=document.createElement('input');selectInput.type='checkbox';selectInput.dataset.highlightSelect='true';selectInput.value=item.id;selectInput.checked=selectedHighlightIds.has(item.id);
   selectLabel.append(selectInput,document.createTextNode('选择导出'));actions.append(selectLabel);
   const jump=document.createElement('button');jump.type='button';jump.className='secondary';jump.dataset.highlightOpen='true';jump.dataset.articleId=item.article_id;jump.dataset.source=item.source||'subscription';jump.dataset.startOffset=String(item.start_offset);jump.dataset.endOffset=String(item.end_offset);jump.highlightItem={...item,source:item.source||'subscription'};jump.textContent='回到原文位置';actions.append(jump);
   card.append(actions);list.append(card);
  }
 }catch(error){say('加载摘录失败：'+error.message)}
}
for(const control of [document.querySelector('#highlightFeed'),document.querySelector('#highlightTag')])control.addEventListener('change',loadHighlights);
let highlightSearchTimer;
document.querySelector('#highlightSearch').addEventListener('input',()=>{clearTimeout(highlightSearchTimer);highlightSearchTimer=setTimeout(loadHighlights,180)});
document.querySelector('#highlights').addEventListener('change',event=>{
 const checkbox=event.target.closest('input[data-highlight-select]');if(!checkbox)return;
 if(checkbox.checked)selectedHighlightIds.add(checkbox.value);else selectedHighlightIds.delete(checkbox.value);
 updateHighlightSelection();
});
document.querySelector('#exportHighlightsBtn').onclick=async event=>{
 const button=event.currentTarget;if(!selectedHighlightIds.size)return;
 exportingHighlights=true;updateHighlightSelection();
 try{
  const response=await fetch('/api/highlights/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({highlight_ids:[...selectedHighlightIds]})});
  if(!response.ok){let error={};try{error=await response.json()}catch{}throw new Error(error.error||'导出摘录失败')}
  const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='阅读摘录.md';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);say('摘录已导出并开始下载。');
 }catch(error){say('导出摘录失败：'+error.message)}
 finally{exportingHighlights=false;updateHighlightSelection()}
};
document.querySelector('#highlights').addEventListener('click',async event=>{
 const button=event.target.closest('button[data-highlight-open]');if(!button)return;
 if(typeof window.openHighlight==='function')await window.openHighlight(button.dataset.articleId,button.highlightItem||{source:button.dataset.source,start_offset:Number(button.dataset.startOffset),end_offset:Number(button.dataset.endOffset)});
 else say('全文阅读暂不可用，请重试。');
});
function keywordRulePayload(){const fields=[];for(const [field,id] of [['title','keywordRuleTitle'],['summary','keywordRuleSummary'],['content','keywordRuleContent'],['author','keywordRuleAuthor']])if(document.querySelector('#'+id).checked)fields.push(field);return{name:document.querySelector('#keywordRuleName').value.trim(),keyword:document.querySelector('#keywordRuleKeyword').value.trim(),fields,active:document.querySelector('#keywordRuleActive').checked}}
function updateKeywordRuleForm(){const rule=keywordRulePayload(),valid=Boolean(rule.name&&rule.keyword&&rule.fields.length);document.querySelector('#keywordRuleSave').disabled=!valid;document.querySelector('#keywordRuleSave').textContent=editingKeywordRuleId?'保存修改':'保存规则'}
function resetKeywordRuleForm(){editingKeywordRuleId='';document.querySelector('#keywordRuleForm').reset();document.querySelector('#keywordRuleTitle').checked=true;document.querySelector('#keywordRuleSummary').checked=true;document.querySelector('#keywordRuleActive').checked=true;updateKeywordRuleForm()}
async function loadKeywordRules(){try{const result=await api('/api/keyword-rules');keywordRules=result.rules||[];const node=document.querySelector('#keywordRules');node.replaceChildren();if(!keywordRules.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='还没有关键词规则。创建规则后，新抓取的匹配文章会自动进入关注列表。';node.append(empty);return}const labels={title:'标题',summary:'摘要',content:'正文',author:'作者'};for(const rule of keywordRules){const row=document.createElement('article');row.className='rule-row';const heading=document.createElement('h3');heading.textContent=rule.name||rule.keyword;const meta=document.createElement('small');meta.textContent=`关键词：${rule.keyword} · 匹配：${(rule.fields||[]).map(field=>labels[field]||field).join('、')} · ${rule.active?'已启用':'已停用'}`;const actions=document.createElement('div');actions.className='rule-actions';for(const [action,label] of [['edit','编辑'],['toggle',rule.active?'停用':'启用']]){const button=document.createElement('button');button.type='button';button.className='secondary';button.dataset.keywordRuleAction=action;button.dataset.ruleId=rule.id;button.textContent=label;actions.append(button)}row.append(heading,meta,actions);node.append(row)}}catch(error){say('加载关键词规则失败：'+error.message)}}
async function loadKeywordWatch(){try{const result=await api('/api/keyword-watch');const node=document.querySelector('#keywordWatchArticles');node.replaceChildren();const articles=result.articles||[];if(!articles.length){const empty=document.createElement('p');empty.className='empty';empty.textContent='关注列表还没有文章。创建关键词规则并更新订阅源后，命中的新文章会显示在这里。';node.append(empty);return}for(const article of articles){const card=document.createElement('article');card.className='panel article';const title=document.createElement('h2');title.textContent=article.title||'（无标题）';const meta=document.createElement('div');meta.className='meta';meta.textContent=[article.feed_title,article.published||article.fetched_at].filter(Boolean).join(' · ');const matches=document.createElement('div');for(const rule of article.matched_rules||[]){const badge=document.createElement('span');badge.className='topic-label';badge.textContent=`${rule.name}：${rule.keyword}${rule.active?'':'（规则已停用）'}`;matches.append(badge)}const summary=document.createElement('p');summary.className='summary';summary.textContent=article.summary||article.content||'暂无已保存的摘要。';const reader=document.createElement('details');reader.className='article-detail';const readLabel=document.createElement('summary');readLabel.textContent='打开文章阅读';reader.append(readLabel,makeFulltextReader(article));addOriginalLink(reader,article);card.append(title,meta,matches,summary,reader);node.append(card)}}catch(error){say('加载关注列表失败：'+error.message)}}
async function saveKeywordRule(event){event.preventDefault();const button=document.querySelector('#keywordRuleSave'),rule=keywordRulePayload();button.disabled=true;try{const url=editingKeywordRuleId?'/api/keyword-rules/'+encodeURIComponent(editingKeywordRuleId):'/api/keyword-rules';await api(url,{method:editingKeywordRuleId?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(rule)});resetKeywordRuleForm();await loadKeywordRules();say('关键词关注规则已保存。')}catch(error){say('保存关键词规则失败：'+error.message);updateKeywordRuleForm()}}
async function handleKeywordRuleAction(button){const rule=keywordRules.find(item=>item.id===button.dataset.ruleId);if(!rule)return;button.disabled=true;try{if(button.dataset.keywordRuleAction==='edit'){editingKeywordRuleId=rule.id;document.querySelector('#keywordRuleName').value=rule.name||'';document.querySelector('#keywordRuleKeyword').value=rule.keyword||'';for(const [field,id] of [['title','keywordRuleTitle'],['summary','keywordRuleSummary'],['content','keywordRuleContent'],['author','keywordRuleAuthor']])document.querySelector('#'+id).checked=(rule.fields||[]).includes(field);document.querySelector('#keywordRuleActive').checked=Boolean(rule.active);updateKeywordRuleForm();document.querySelector('#keywordRuleName').focus()}else{await api('/api/keyword-rules/'+encodeURIComponent(rule.id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...rule,active:!rule.active})});await loadKeywordRules();await loadKeywordWatch();say(rule.active?'关键词关注规则已停用，已有命中保留。':'关键词关注规则已启用。')}}catch(error){say('更新关键词规则失败：'+error.message)}finally{button.disabled=false}}
document.querySelector('#keywordRuleForm').addEventListener('submit',saveKeywordRule);document.querySelector('#keywordRuleReset').onclick=resetKeywordRuleForm;for(const input of document.querySelectorAll('#keywordRuleForm input'))input.addEventListener('input',updateKeywordRuleForm);document.querySelector('#keywordRules').addEventListener('click',event=>{const button=event.target.closest('button[data-keyword-rule-action]');if(button)handleKeywordRuleAction(button)});
function makeUnreadDigestView(){
 const tab=document.createElement('button');tab.type='button';tab.id='unreadDigestTab';tab.className='secondary';tab.textContent='未读清单';
 document.querySelector('#digestTab').after(tab);
 const view=document.createElement('section');view.id='unreadDigestView';view.hidden=true;
 const heading=document.createElement('h2');heading.textContent='未读文章清单';
 const tools=document.createElement('div');tools.className='tools';
 const download=document.createElement('a');download.className='download';download.href='/unread-digest.md';download.download='feedloom-unread-digest.md';download.textContent='下载 Markdown';
 const reload=document.createElement('button');reload.type='button';reload.className='secondary';reload.textContent='刷新未读清单';reload.addEventListener('click',loadUnreadDigest);
 tools.append(download,reload);
 const status=document.createElement('p');status.id='unreadDigestStatus';status.className='notice';status.setAttribute('aria-live','polite');
 const groups=document.createElement('div');groups.id='unreadDigestGroups';
 view.append(heading,tools,status,groups);
 document.querySelector('#articleView').before(view);
 tab.addEventListener('click',()=>showView('unreadDigest'));
}
makeUnreadDigestView();
async function loadUnreadDigest(){
 const status=document.querySelector('#unreadDigestStatus'),groupsNode=document.querySelector('#unreadDigestGroups');
 status.textContent='正在整理未读文章…';groupsNode.replaceChildren();
 try{
  const digest=await api('/api/unread-digest');
  status.textContent=`共 ${digest.count||0} 篇未读文章 · ${digest.source_count||0} 个来源`;
  if(!digest.groups?.length){const empty=document.createElement('p');empty.className='panel empty';empty.textContent='当前没有未读文章。';groupsNode.append(empty);return}
  for(const group of digest.groups){
   const section=document.createElement('section');section.className='panel article';
   const heading=document.createElement('h2');heading.textContent=group.source||'未知订阅源';section.append(heading);
   const articles=document.createElement('div');articles.className='articles';
   for(const article of group.articles||[]){
    const card=document.createElement('article');card.className='panel article';
    const title=document.createElement('h3');title.textContent=article.title||'（无标题）';
    const meta=document.createElement('div');meta.className='meta';
    if(article.published)meta.textContent=`发布时间：${article.published}`;
    else if(article.fetched_at)meta.textContent=`抓取时间：${article.fetched_at}`;
    const actions=document.createElement('div');actions.className='queue-actions';addOriginalLink(actions,article);
    card.append(title);if(meta.textContent)card.append(meta);if(actions.childNodes.length)card.append(actions);articles.append(card);
   }
   section.append(articles);groupsNode.append(section);
  }
 }catch(error){status.textContent='未读清单加载失败：'+error.message}
}
function showView(view,load=true){
 const views=[['digest','digestView','digestTab'],['unreadDigest','unreadDigestView','unreadDigestTab'],['articles','articleView','articlesTab'],['readingStats','readingStatsView','readingStatsTab'],['queue','queueView','queueTab'],['highlights','highlightsView','highlightsTab'],['topics','topicView','topicsTab'],['topicDigest','topicDigestView','topicDigestTab'],['rules','rulesView','rulesTab'],['keywordWatch','keywordWatchView','keywordWatchTab'],['keywordRules','keywordRulesView','keywordRulesTab'],['health','healthView','healthTab']];
 for(const [name,section,tab] of views){
  const active=view===name;document.querySelector('#'+section).hidden=!(active||(name==='articles'&&view==='newsletter'));
  const button=document.querySelector('#'+tab);button.classList.toggle('active',active);button.classList.toggle('secondary',!active);
 }
 const savedSearchesTab=document.querySelector('#savedSearchesTab');savedSearchesTab.classList.remove('active');savedSearchesTab.classList.add('secondary');
 const newsletterTab=document.querySelector('#newsletterTab');newsletterTab.classList.toggle('active',view==='newsletter');newsletterTab.classList.toggle('secondary',view!=='newsletter');
 const main=document.querySelector('main');main.classList.toggle('newsletter-mode',view==='newsletter');
 for(const name of ['digest','unreadDigest','queue','topic','rules','keywordWatch','keywordRules','health','highlights'])main.classList.toggle(name+'-mode',view===(name==='topic'?'topics':name));
 document.querySelector('.sidebar').hidden=!['articles','newsletter'].includes(view);
 if(!load)return;
 if(view==='digest')loadDigest();
 if(view==='unreadDigest')loadUnreadDigest();
 if(view==='articles'||view==='newsletter')loadArticles();
 if(view==='readingStats')loadReadingStats();
 if(view==='queue')loadQueue();
 if(view==='highlights')loadHighlights();
 if(view==='topics')loadTopicBriefings();
 if(view==='rules'){loadTagRules();loadTags()}
 if(view==='keywordWatch')loadKeywordWatch();
 if(view==='keywordRules')loadKeywordRules();
 if(view==='health')loadFeedHealth();
}
document.querySelector('#refreshBtn').onclick=async event=>{const button=event.currentTarget;button.disabled=true;say('正在抓取订阅源…');try{const result=await api('/api/refresh',{method:'POST'});say(`更新完成：处理 ${result.updated} 个订阅源，新增 ${result.new_articles} 篇文章。${result.new_keyword_watch_articles?`新加入关注 ${result.new_keyword_watch_articles} 篇。`:''}${result.errors?.length?' 有 '+result.errors.length+' 个订阅源失败。':''}`);await loadFeeds();await loadTags();await loadArticles();if(!document.querySelector('#digestView').hidden)await loadDigest();if(!document.querySelector('#keywordWatchView').hidden)await loadKeywordWatch()}catch(error){say('更新失败：'+error.message)}finally{button.disabled=false}};
const opmlPanel=document.querySelector('#opmlPanel');
const opmlFile=document.querySelector('#opmlFile');
const opmlList=document.querySelector('#opmlList');
const opmlSummary=document.querySelector('#opmlSummary');
const opmlImportResults=document.querySelector('#opmlImportResults');
const opmlImportResultsSummary=document.querySelector('#opmlImportResultsSummary');
const opmlImportResultsList=document.querySelector('#opmlImportResultsList');
function closeOpml(){
 opmlPreviewRequest++;
 opmlPanel.hidden=true;
 opmlFile.value='';
 opmlPreview=[];
 opmlEntries=[];
 opmlList.replaceChildren();
 opmlSummary.textContent='';
 document.querySelector('#opmlConfirm').disabled=true;
}
function showOpmlImportResults(result,uncheckedNew){
 const statuses={added:'新增',existing:'已存在，已跳过',duplicate:'重复，已跳过',invalid:'无法导入'};
 opmlImportResultsSummary.textContent=`成功新增 ${result.added} 个，跳过重复或已存在 ${result.skipped} 个，无效 ${result.invalid} 个${uncheckedNew?`，未选择 ${uncheckedNew} 个`:''}。`;
 opmlImportResultsList.replaceChildren();
 for(const entry of result.entries){
  const item=document.createElement('div');
  item.className='opml-item';
  item.dataset.status=entry.status;
  const detail=document.createElement('span');
  detail.textContent=entry.title||entry.url||'（无标题）';
  const meta=document.createElement('small');
  const status=entry.status==='invalid'?`${statuses.invalid}：${entry.message}`:statuses[entry.status];
  meta.textContent=[entry.url,entry.category||'未分类',status].filter(Boolean).join(' · ');
  detail.append(meta);
  item.append(detail);
  opmlImportResultsList.append(item);
 }
 opmlImportResults.hidden=false;
}
document.querySelector('#opmlImportBtn').onclick=()=>opmlFile.click();
async function previewOpmlFile(file){
 closeOpml();
 opmlImportResults.hidden=true;
 const request=opmlPreviewRequest;
 try{
  say('正在读取 OPML 文件…');
  const xml=await file.text();
  if(request!==opmlPreviewRequest)return;
  const data=await api('/api/opml/preview',{
   method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({xml})
  });
  if(request!==opmlPreviewRequest)return;
  opmlEntries=Array.isArray(data.entries)?data.entries:(data.feeds||[]).map(feed=>({...feed,valid:true,duplicate:false,error:''}));
  const duplicates=Number(data.duplicates||opmlEntries.filter(entry=>entry.duplicate).length);
  const invalid=Number(data.invalid||opmlEntries.filter(entry=>!entry.valid).length);
  const existing=opmlEntries.filter(entry=>entry.valid&&!entry.duplicate&&entry.exists).length;
  for(const entry of opmlEntries){
   const label=document.createElement('label');
   label.className='opml-item';
   const detail=document.createElement('span');
   detail.textContent=entry.title||entry.url||'（无标题）';
   const meta=document.createElement('small');
   const details=[entry.url,entry.category];
   if(!entry.valid){
    details.push('无法导入：'+(entry.error||'订阅地址无效'));
   }else if(entry.duplicate){
    details.push('文件内重复，将跳过');
   }else if(entry.exists){
    details.push('已存在');
   }else{
    details.push('将新增');
    const checkbox=document.createElement('input');
    checkbox.type='checkbox';
    checkbox.dataset.index=String(opmlPreview.length);
    checkbox.checked=true;
    opmlPreview.push(entry);
    label.append(checkbox);
   }
   meta.textContent=details.filter(Boolean).join(' · ');
   detail.append(meta);
   label.append(detail);
   opmlList.append(label);
  }
  opmlSummary.textContent=`发现 ${opmlPreview.length} 个可新增订阅、${existing} 个已存在订阅、${duplicates} 个文件内重复项目、${invalid} 个无法导入项目。新订阅默认勾选；已存在、重复和无效项目会在确认后显示逐项结果。`;
  document.querySelector('#opmlConfirm').disabled=opmlEntries.length===0;
  opmlPanel.hidden=false;
  say('OPML 预览已就绪。');
 }catch(error){
  if(request===opmlPreviewRequest)say('无法预览 OPML：'+error.message);
 }
}
opmlFile.onchange=async()=>{const file=opmlFile.files?.[0];if(file)await previewOpmlFile(file)};
document.addEventListener('dragover',event=>{if([...event.dataTransfer.types].includes('Files')){event.preventDefault();document.body.classList.add('opml-dragging')}});
document.addEventListener('dragleave',event=>{if(!event.relatedTarget)document.body.classList.remove('opml-dragging')});
document.addEventListener('drop',async event=>{document.body.classList.remove('opml-dragging');if(![...event.dataTransfer.types].includes('Files'))return;event.preventDefault();const file=[...event.dataTransfer.files].find(candidate=>/\.(opml|xml)$/i.test(candidate.name)||['text/xml','application/xml'].includes(candidate.type));if(!file){say('请拖入 OPML 或 XML 文件。');return}await previewOpmlFile(file)});
document.querySelector('#opmlCancel').onclick=()=>{closeOpml();say('已取消 OPML 导入。')};
document.querySelector('#opmlConfirm').onclick=async event=>{
 const button=event.currentTarget;
 const selected=new Set([...opmlList.querySelectorAll('input:checked')].map(input=>opmlPreview[Number(input.dataset.index)]));
 const entries=opmlEntries.filter(entry=>!entry.valid||entry.duplicate||entry.exists||selected.has(entry));
 if(!entries.length){
  say('请先选择要导入的订阅。');
  return;
 }
 const uncheckedNew=opmlPreview.length-selected.size;
 const request=opmlPreviewRequest;
 let result;
 button.disabled=true;
 try{
  result=await api('/api/opml/import',{
   method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({entries})
  });
  if(request!==opmlPreviewRequest){
   await loadFeeds();
   return;
  }
  closeOpml();
  const completedRequest=opmlPreviewRequest;
  showOpmlImportResults(result,uncheckedNew);
  say(`OPML 导入完成：${opmlImportResultsSummary.textContent}${result.added?'请点击“更新订阅源”抓取文章。':''}`);
  await loadFeeds();
  if(completedRequest!==opmlPreviewRequest)return;
  showView('articles',false);
  await loadArticles();
 }catch(error){
  if(result){
   say('OPML 导入已完成，刷新页面数据失败：'+error.message);
  }else{
   say(error.invalid?`导入失败：${error.invalid} 个订阅项目无效。${error.message}`:'导入失败：'+error.message);
  }
 }finally{
  if(request===opmlPreviewRequest)button.disabled=false;
 }
};

document.addEventListener('submit',async event=>{if(!event.target.matches('.queue-action'))return;event.preventDefault();const form=event.target;const button=form.querySelector('button[type="submit"]');const articleId=form.dataset.articleId;const topic=form.elements.topic.value.trim()||'未分类';const wasQueued=form.dataset.inQueue==='true';button.disabled=true;try{await api('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:articleId,topic})});say(wasQueued?'阅读清单主题已更新。':'文章已加入稍后阅读。');await loadArticles();if(!document.querySelector('#queueView').hidden)await loadQueue()}catch(error){say('加入失败：'+error.message)}finally{button.disabled=false}});
document.addEventListener('click',async event=>{const button=event.target.closest('button[data-queue-action]');if(!button)return;const action=button.dataset.queueAction,articleId=button.dataset.articleId;button.disabled=true;try{if(action==='start'){activeQueueArticleId=articleId;queueFinished=false;await loadQueue();queueReaderNode.scrollIntoView({behavior:'smooth',block:'start'});return}if(action==='remove'){await api('/api/queue?article_id='+encodeURIComponent(articleId),{method:'DELETE'});if(activeQueueArticleId===articleId){activeQueueArticleId='';queueFinished=false}say('文章已移出稍后阅读。')}else{let position;if(action==='position'){const input=button.closest('.queue-action')?.querySelector('.queue-position-input');if(!input||!input.checkValidity()){input?.reportValidity();return}position=Number(input.value)}else position=Number(button.dataset.position)+(action==='up'?-1:1);await api('/api/queue/reorder',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:articleId,position})});say('阅读队列顺序已保存。')}await loadArticles();if(!document.querySelector('#queueView').hidden)await loadQueue()}catch(error){say(error.message)}finally{button.disabled=false}});
queueArticlesNode.addEventListener('click',async event=>{const mergeButton=event.target.closest('button[data-action="merge-duplicates"]');if(mergeButton){await mergeDuplicateArticle(mergeButton);return}const button=event.target.closest('button[data-action]');if(!button)return;button.disabled=true;try{const action=button.dataset.action;const url=action==='read'?'/api/queue/read':'/api/queue?article_id='+encodeURIComponent(button.dataset.articleId);await api(url,{method:action==='read'?'POST':'DELETE',...(action==='read'?{headers:{'Content-Type':'application/json'},body:JSON.stringify({article_id:button.dataset.articleId})}:{})});say(action==='read'?'文章已标记为已读。':'文章已移出稍后阅读。');await loadQueue()}catch(error){say(error.message)}finally{button.disabled=false}});
searchNode.addEventListener('input',()=>{clearTimeout(window.searchTimer);window.searchTimer=setTimeout(loadArticles,180)});document.querySelector('#clearBtn').onclick=()=>{selectedFeed='';searchNode.value='';articleFavoriteFilter.value='';document.querySelector('#tagFilter').value='';document.querySelector('#articleDateFilter').value='';document.querySelector('#articleReadFilter').value='';document.querySelector('#articleReadWeek').value='';document.querySelector('#articleSort').value='newest';resetNewsletterPreview();loadFeeds();loadArticles()};
document.querySelector('#newsletterTab').onclick=()=>showView('newsletter');document.querySelector('#digestTab').onclick=()=>showView('digest');document.querySelector('#articlesTab').onclick=()=>showView('articles');document.querySelector('#savedSearchesTab').onclick=async()=>{showView('articles');const button=document.querySelector('#savedSearchesTab');button.classList.add('active');button.classList.remove('secondary');document.querySelector('#articlesTab').classList.remove('active');document.querySelector('#articlesTab').classList.add('secondary');await loadSavedSearches();document.querySelector('#savedSearchesPanel').scrollIntoView({behavior:'smooth',block:'start'})};document.querySelector('#readingStatsTab').onclick=()=>showView('readingStats');document.querySelector('#queueTab').onclick=()=>showView('queue');document.querySelector('#highlightsTab').onclick=()=>showView('highlights');document.querySelector('#topicsTab').onclick=()=>showView('topics');document.querySelector('#healthTab').onclick=()=>showView('health');document.querySelector('#healthReload').onclick=loadFeedHealth;
document.querySelector('#healthFilter').addEventListener('change',loadFeedHealth);
healthFeedsNode.addEventListener('click',event=>{const button=event.target.closest('button[data-redirect-feed-id],button[data-retry-feed-id]');if(!button)return;if(button.hasAttribute('data-redirect-feed-id'))confirmFeedUrl(button);else retryFeed(button)});
document.querySelector('#healthResultOpen').onclick=async event=>{const button=event.currentTarget;selectedFeed=button.dataset.feedId;selectedArticleIds=JSON.parse(button.dataset.articleIds||'[]');searchNode.value='';document.querySelector('#articleDateFilter').value='';document.querySelector('#tagFilter').value='';await loadFeeds();showView('articles',false);await loadArticles()};document.querySelector('#healthResultRetry').onclick=event=>retryFeed(event.currentTarget);
document.querySelector('#queueTopic').addEventListener('change',()=>{updateExportLink();loadQueue()});document.querySelector('#unreadOnly').addEventListener('change',()=>{updateExportLink();loadQueue()});
updateTopicSelection();
updateNewsletterSelection();
updateTagRuleForm();
updateKeywordRuleForm();
loadTags();
loadFeeds().then(()=>Promise.all([loadArticles(),loadDigest()])).catch(error=>say(error.message));
</script>
</body></html>"""


def _opml_export_report_payload(store: Store, group: str | None = None) -> dict[str, object]:
    """Return the OPML export report with stable web API aliases.

    The portability helper owns filtering and XML generation.  The aliases in
    this payload keep the browser and the smoke script independent of the
    internal report naming while preserving the complete report for callers
    that need the detailed exclusion entries.
    """
    report = dict(export_opml_report(store, group=group))

    def count_from(*values: object) -> int:
        for value in values:
            try:
                count = int(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            if count >= 0:
                return count
        return 0

    exported_feeds = parse_opml(str(report.get("xml", "")))
    included_count = len(exported_feeds)
    excluded_entries = report.get("excluded_credentials", [])
    if not isinstance(excluded_entries, list):
        excluded_entries = list(excluded_entries) if isinstance(excluded_entries, tuple) else []
    excluded_count = count_from(
        report.get("excluded_credentials_count"),
        report.get("excluded_count"),
        len(excluded_entries),
    )
    excluded_invalid = count_from(report.get("excluded_invalid"))
    payload = {
        **report,
        "group": group,
        "included_count": included_count,
        "excluded_credentials_count": excluded_count,
        "excluded_credentials": excluded_entries,
        "feeds": exported_feeds,
        "count": included_count,
        "excluded_count": excluded_count,
        "excluded": excluded_entries,
        "empty": bool(report.get("empty", included_count == 0)),
    }
    total = count_from(report.get("total"))
    if total == 0:
        message = "当前分组没有可导出订阅。"
    else:
        message = f"可导出 {included_count} 个订阅。"
        if excluded_count:
            message += f"排除 {excluded_count} 个订阅，地址包含凭据。"
        other_invalid = max(0, excluded_invalid - excluded_count)
        if other_invalid:
            message += f"另有 {other_invalid} 个无效地址未导出。"
    payload["message"] = message
    return payload


def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | None = None,
    *,
    _allowed_local_origin: tuple[str, int] | None = None,
) -> None:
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
                fallback = filename if filename.isascii() else f"download.{filename.rsplit('.', 1)[-1]}"
                disposition = f'attachment; filename="{fallback}"'
                if not filename.isascii():
                    disposition += f"; filename*=UTF-8''{quote(filename, safe='')}"
                self.send_header("Content-Disposition", disposition)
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
            if parsed.path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if parsed.path == "/":
                self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/calendar":
                params = parse_qs(parsed.query, keep_blank_values=True)
                selected_date = (params.get("date") or [date.today().isoformat()])[0]
                try:
                    selected_date = validate_scheduled_date(selected_date)
                except ValueError as exc:
                    self._send(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
                    return
                self._send(
                    200,
                    _reading_calendar_page(selected_date).encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if parsed.path in {"/queue", "/reading-queue"}:
                params = parse_qs(parsed.query, keep_blank_values=True)
                topic = (params.get("topic") or [None])[0]
                unread_only = (params.get("unread") or [""])[0].casefold() in {
                    "1",
                    "true",
                    "yes",
                }
                self._send(
                    200,
                    _reading_queue_page(
                        store.list_queue(topic=topic or None, unread_only=unread_only),
                        topic=topic or None,
                        unread_only=unread_only,
                    ).encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if parsed.path == "/api/reading-calendar":
                params = parse_qs(parsed.query, keep_blank_values=True)
                selected_date = (params.get("date") or [None])[0]
                try:
                    if selected_date is not None:
                        selected_date = validate_scheduled_date(selected_date)
                    articles = store.list_reading_calendar(selected_date)
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(200, {"date": selected_date, "articles": articles})
                return
            if parsed.path == "/api/unread-digest":
                params = parse_qs(parsed.query, keep_blank_values=True)
                feed_id = (params.get("feed") or [None])[0] or None
                self._json(200, generate_unread_digest(store, feed_id=feed_id))
                return
            if parsed.path == "/api/topic-digest":
                params = parse_qs(parsed.query, keep_blank_values=True)
                keyword = (params.get("keyword") or [""])[0]
                days_value = (params.get("days") or ["7"])[0]
                try:
                    days = int(days_value)
                    digest = generate_topic_digest(store, keyword, days=days)
                except (ValueError, OverflowError) as exc:
                    self._json(400, {"error": str(exc) or "days 必须是正整数"})
                    return
                self._json(200, digest)
                return
            if parsed.path == "/unread-digest.md":
                params = parse_qs(parsed.query, keep_blank_values=True)
                feed_id = (params.get("feed") or [None])[0] or None
                markdown = export_unread_digest_markdown(
                    generate_unread_digest(store, feed_id=feed_id)
                )
                self._send(
                    200,
                    markdown.encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    filename="feedloom-unread-digest.md",
                )
                return
            if parsed.path == "/api/opml/export/report":
                params = parse_qs(parsed.query, keep_blank_values=True)
                group = (params.get("group") or [None])[0] or None
                self._json(200, _opml_export_report_payload(store, group=group))
                return
            if parsed.path == "/api/feeds":
                health_by_id = {feed["id"]: feed for feed in store.feed_health()}
                feeds = [
                    {**feed, **health_by_id.get(feed["id"], {})}
                    for feed in store.feeds()
                ]
                self._json(200, {"feeds": feeds})
                return
            if parsed.path == "/api/saved-searches":
                self._json(200, {"searches": store.list_saved_searches()})
                return
            if parsed.path.startswith("/api/saved-searches/"):
                search_path = parsed.path.removeprefix("/api/saved-searches/")
                if search_path.endswith("/articles"):
                    search_id = unquote(search_path.removesuffix("/articles"))
                    try:
                        articles = _with_queue_state(store, store.run_saved_search(search_id))
                    except ValueError as exc:
                        self._json(404, {"error": str(exc)})
                        return
                    for article in articles:
                        article["reading_status"] = article_reading_status(article)
                    self._json(200, {"articles": articles})
                    return
                if "/" not in search_path:
                    search = store.get_saved_search(unquote(search_path))
                    if search is None:
                        self._json(404, {"error": "找不到已保存筛选"})
                    else:
                        self._json(200, {"search": search})
                    return
            if parsed.path == "/api/feed-health":
                feeds = store.feed_health()
                params = parse_qs(parsed.query)
                anomalies_only = (params.get("anomalies") or [""])[0].casefold() in {
                    "1",
                    "true",
                    "yes",
                }
                if anomalies_only:
                    feeds = [
                        feed
                        for feed in feeds
                        if feed["status"] != "success" or feed["redirect_candidate_url"]
                    ]
                self._json(200, {"feeds": feeds})
                return
            if parsed.path == "/api/tags":
                self._json(200, {"tags": store.tags()})
                return
            if parsed.path == "/api/highlights":
                params = parse_qs(parsed.query)
                highlights = store.list_highlights(
                    query=(params.get("q") or [None])[0],
                    feed_id=(params.get("feed") or [None])[0],
                    tag=(params.get("tag") or [None])[0],
                    article_id=(params.get("article_id") or [None])[0],
                )
                self._json(
                    200,
                    {
                        "highlights": [
                            {
                                **item,
                                "article_title": item.get("title", ""),
                                "article_url": item.get("link", ""),
                            }
                            for item in highlights
                        ]
                    },
                )
                return
            if parsed.path == "/api/digest":
                params = parse_qs(parsed.query)
                try:
                    digest = generate_digest(
                        store,
                        target_date=(params.get("date") or [None])[0],
                        feed_id=(params.get("feed") or [None])[0],
                        tag=(params.get("tag") or [None])[0],
                        group_by=(params.get("group_by") or ["topic"])[0],
                    )
                    self._json(200, _with_digest_queue_state(store, digest))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if parsed.path == "/api/keyword-watch":
                self._json(200, {"articles": store.keyword_watch_articles()})
                return
            if parsed.path == "/api/keyword-rules":
                self._json(200, {"rules": store.keyword_rules()})
                return
            if parsed.path == "/api/mute-rules":
                self._json(200, {"rules": store.mute_rules()})
                return
            if parsed.path == "/api/muted-articles":
                self._json(200, {"articles": store.muted_articles()})
                return
            if parsed.path == "/api/tag-rules":
                self._json(200, {"rules": store.tag_rules()})
                return
            if parsed.path.startswith("/api/tag-rules/") and parsed.path.endswith("/preview"):
                rule_id = unquote(parsed.path.removeprefix("/api/tag-rules/").removesuffix("/preview"))
                try:
                    self._json(200, {"articles": store.preview_tag_rule(rule_id)})
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                return
            if parsed.path == "/api/topic-briefings":
                self._json(200, {"briefings": store.list_topic_briefings()})
                return
            if parsed.path.startswith("/api/topic-briefings/"):
                brief_id = unquote(parsed.path.removeprefix("/api/topic-briefings/"))
                briefing = store.get_topic_briefing(brief_id)
                if briefing is None:
                    self._json(404, {"error": "找不到专题简报"})
                else:
                    briefing["markdown"] = store.export_topic_briefing_markdown(brief_id)
                    self._json(200, {"briefing": briefing})
                return
            if parsed.path.startswith("/topic-briefings/"):
                brief_id = unquote(parsed.path.removeprefix("/topic-briefings/"))
                download = brief_id.endswith(".md")
                if download:
                    brief_id = brief_id.removesuffix(".md")
                briefing = store.get_topic_briefing(brief_id)
                if briefing is None:
                    self._json(404, {"error": "找不到专题简报"})
                    return
                markdown = store.export_topic_briefing_markdown(brief_id)
                if download:
                    self._send(
                        200,
                        markdown.encode("utf-8"),
                        "text/markdown; charset=utf-8",
                        filename=f"feedloom-topic-{briefing['id']}.md",
                    )
                else:
                    self._send(
                        200,
                        _topic_preview_html(briefing, markdown).encode("utf-8"),
                        "text/html; charset=utf-8",
                    )
                return
            if parsed.path == "/subscriptions.opml":
                group = (parse_qs(parsed.query).get("group") or [None])[0]
                body = str(export_opml_report(store, group=group)["xml"]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="feedloom-subscriptions.opml"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/reading-stats":
                params = parse_qs(parsed.query)
                selected_week = (params.get("week") or [None])[0]
                try:
                    week_start = date.fromisoformat(selected_week) if selected_week else None
                except ValueError:
                    self._json(400, {"error": "统计周格式应为 YYYY-MM-DD"})
                    return
                stats = build_weekly_stats(
                    store.articles(limit=None), store.feeds(), week_start
                )
                self._json(200, stats)
                return
            if parsed.path == "/api/articles":
                params = parse_qs(parsed.query)
                feed_id = (params.get("feed") or [None])[0]
                query = (params.get("q") or [None])[0]
                tag = (params.get("tag") or [None])[0]
                date_filter = (params.get("date") or [None])[0]
                favorites_only = (params.get("favorite") or [""])[0] == "1"
                read_filter = (params.get("read") or [""])[0].casefold()
                if read_filter and read_filter not in {"read", "unread"}:
                    self._json(400, {"error": "阅读状态应为 read 或 unread"})
                    return
                matching = store.articles(
                    feed_id=feed_id,
                    query=query,
                    limit=None,
                    tag=tag,
                    favorites_only=favorites_only,
                )
                article_ids = set(params.get("id", []))
                if article_ids:
                    matching = [
                        article
                        for article in matching
                        if article.get("id") in article_ids
                        or any(
                            source.get("article_id") in article_ids
                            for source in article.get("duplicate_sources", [])
                            if isinstance(source, dict)
                        )
                    ]
                if read_filter:
                    matching = [
                        article
                        for article in matching
                        if bool(article.get("read_at")) == (read_filter == "read")
                    ]
                week_start = (params.get("week_start") or [None])[0]
                if read_filter == "read" and week_start:
                    try:
                        selected_week = date.fromisoformat(week_start)
                    except ValueError:
                        self._json(400, {"error": "统计周格式应为 YYYY-MM-DD"})
                        return
                    monday = selected_week - timedelta(days=selected_week.weekday())
                    next_monday = monday + timedelta(days=7)

                    def read_in_week(article: dict) -> bool:
                        try:
                            read_at = datetime.fromisoformat(
                                str(article.get("read_at", "")).replace("Z", "+00:00")
                            )
                        except ValueError:
                            return False
                        if read_at.tzinfo is None:
                            read_at = read_at.replace(tzinfo=timezone.utc)
                        read_day = read_at.astimezone(timezone.utc).date()
                        return monday <= read_day < next_monday

                    matching = [article for article in matching if read_in_week(article)]
                available_dates = sorted(
                    {article_date for article in matching if (article_date := _article_date(article))},
                    reverse=True,
                )
                if date_filter:
                    try:
                        date_filter = date.fromisoformat(date_filter).isoformat()
                    except ValueError:
                        self._json(400, {"error": "日期格式应为 YYYY-MM-DD"})
                        return
                    matching = [article for article in matching if _article_date(article) == date_filter]
                order = (params.get("sort") or ["newest"])[0]
                if order not in {"newest", "oldest", "title", "selected"}:
                    self._json(400, {"error": "不支持的文章排序方式"})
                    return
                articles = _with_queue_state(store, _sort_articles(matching, order)[:200])
                for article in articles:
                    article["reading_status"] = article_reading_status(article)
                self._json(200, {"articles": articles, "available_dates": available_dates})
                return
            if parsed.path.startswith("/api/articles/") and parsed.path.endswith("/summary"):
                article_id = unquote(
                    parsed.path.removeprefix("/api/articles/").removesuffix("/summary")
                )
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                self._json(200, {"summary": store.get_article_summary(article_id)})
                return
            if parsed.path.startswith("/api/articles/") and parsed.path.endswith("/bilingual-reading"):
                article_id = unquote(
                    parsed.path.removeprefix("/api/articles/").removesuffix("/bilingual-reading")
                )
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                from .bilingual_reading import get_bilingual_reading

                self._json(200, {"reading": get_bilingual_reading(store, article_id)})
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
                date_from = (params.get("date_from") or [None])[0]
                date_to = (params.get("date_to") or [None])[0]
                try:
                    body = store.export_markdown(
                        topic=topic,
                        unread_only=unread_only,
                        date_from=date_from,
                        date_to=date_to,
                    ).encode("utf-8")
                except ValueError as exc:
                    self._send(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
                    return
                self._send(
                    200,
                    body,
                    "text/markdown; charset=utf-8",
                    filename="feedloom-reading-queue.md",
                )
                return
            if parsed.path == "/brief.md":
                body = generate_briefing(store).encode("utf-8")
                self._send(200, body, "text/markdown; charset=utf-8")
                return
            self._json(404, {"error": "未找到页面"})

        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            path = urlparse(self.path).path
            if path == "/api/saved-searches":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(201, {"search": store.create_saved_search(payload)})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/highlights/export":
                payload = self._json_body()
                highlight_ids = payload.get("highlight_ids") if payload else None
                if (
                    not isinstance(highlight_ids, list)
                    or not highlight_ids
                    or any(
                        not isinstance(item_id, str) or not item_id.strip()
                        for item_id in highlight_ids
                    )
                    or len(set(highlight_ids)) != len(highlight_ids)
                ):
                    self._json(400, {"error": "请先选择至少一条不重复的摘录"})
                    return
                available = {item["id"]: item for item in store.list_highlights()}
                if any(item_id not in available for item_id in highlight_ids):
                    self._json(404, {"error": "所选摘录已不存在，请刷新摘录列表后重试"})
                    return
                markdown = export_highlights_markdown(
                    available[item_id] for item_id in highlight_ids
                )
                self._send(
                    200,
                    markdown.encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    filename="阅读摘录.md",
                )
                return
            if path == "/api/mute-rules/preview":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(200, {"articles": store.preview_mute_rule(payload)})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/mute-rules":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(201, {"rule": store.create_mute_rule(payload)})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path.startswith("/api/articles/") and path.endswith("/restore"):
                article_id = unquote(path.removeprefix("/api/articles/").removesuffix("/restore"))
                if store.restore_article(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到可恢复的已隐藏文章"})
                return
            if path.startswith("/api/feeds/") and path.endswith("/retry"):
                feed_id = unquote(path.removeprefix("/api/feeds/").removesuffix("/retry"))
                if not feed_id:
                    self._json(400, {"error": "订阅源标识无效"})
                    return
                feed = store.get_feed(feed_id)
                if feed is None:
                    self._json(404, {"error": "找不到订阅源"})
                    return
                result = refresh(store, feed["url"])
                health = next(
                    (item for item in store.feed_health() if item["id"] == feed["id"]),
                    None,
                )
                articles = [
                    article
                    for article_id in result["new_article_ids"]
                    if (article := store.get_article(article_id)) is not None
                ]
                articles_are_retained = bool(result["errors"] and not articles)
                if articles_are_retained:
                    articles = store.articles(
                        feed_id=feed_id,
                        limit=5,
                        include_muted=True,
                    )
                self._json(
                    200,
                    {
                        "result": result,
                        "feed": health,
                        "articles": articles,
                        "articles_are_retained": articles_are_retained,
                    },
                )
                return
            if path == "/api/reading-summary":
                payload = self._json_body()
                article_ids = payload.get("article_ids") if payload else None
                if (
                    not isinstance(article_ids, list)
                    or not article_ids
                    or any(not isinstance(article_id, str) or not article_id.strip() for article_id in article_ids)
                    or len(set(article_ids)) != len(article_ids)
                ):
                    self._json(400, {"error": "请先选择至少一篇不重复的文章"})
                    return
                available = {article["id"]: article for article in store.articles(limit=None)}
                if any(article_id not in available for article_id in article_ids):
                    self._json(404, {"error": "所选文章已不存在，请刷新文章列表后重试"})
                    return
                articles = [available[article_id] for article_id in article_ids]
                self._json(
                    200,
                    {
                        "markdown": generate_reading_summary(articles),
                        "article_count": len(articles),
                        "article_ids": [article["id"] for article in articles],
                    },
                )
                return
            if path == "/api/selected-reading-digest":
                payload = self._json_body()
                article_ids = payload.get("article_ids") if payload else None
                if (
                    not isinstance(article_ids, list)
                    or not article_ids
                    or any(not isinstance(article_id, str) or not article_id.strip() for article_id in article_ids)
                    or len(set(article_ids)) != len(article_ids)
                ):
                    self._json(400, {"error": "请先选择至少一篇不重复的文章"})
                    return
                available = {article["id"]: article for article in store.articles(limit=None)}
                if any(article_id not in available for article_id in article_ids):
                    self._json(404, {"error": "所选文章已不存在，请刷新文章列表后重试"})
                    return
                title = payload.get("title", "选中文章阅读摘要") if payload else "选中文章阅读摘要"
                if not isinstance(title, str) or not title.strip():
                    self._json(400, {"error": "请填写选读摘要标题"})
                    return
                articles = [available[article_id] for article_id in article_ids]
                self._json(
                    200,
                    {
                        "markdown": render_selected_reading_digest(title.strip(), articles),
                        "article_count": len(articles),
                        "article_ids": [article["id"] for article in articles],
                    },
                )
                return
            if path in {"/api/newsletter", "/api/newsletter/download"}:
                payload = self._json_body()
                article_ids = payload.get("article_ids") if payload else None
                if (
                    not isinstance(article_ids, list)
                    or not article_ids
                    or any(not isinstance(article_id, str) or not article_id.strip() for article_id in article_ids)
                    or len(set(article_ids)) != len(article_ids)
                ):
                    self._json(400, {"error": "请先选择至少一篇不重复的文章"})
                    return
                title = payload.get("title", "订阅文章简报")
                order = payload.get("sort", "newest")
                if not isinstance(title, str) or not title.strip():
                    self._json(400, {"error": "请填写邮件简报标题"})
                    return
                if order not in ("newest", "oldest", "title", "selected"):
                    self._json(400, {"error": "不支持的文章排序方式"})
                    return
                available = {article["id"]: article for article in store.articles(limit=None)}
                if any(article_id not in available for article_id in article_ids):
                    self._json(404, {"error": "所选文章已不存在，请刷新文章列表后重试"})
                    return
                articles = _sort_articles([available[article_id] for article_id in article_ids], order)
                result = generate_newsletter(articles, title=title.strip())
                if path.endswith("/download"):
                    format_name = payload.get("format", "html")
                    if format_name not in ("html", "text"):
                        self._json(400, {"error": "导出格式应为 html 或 text"})
                        return
                    is_html = format_name == "html"
                    self._send(
                        200,
                        result[format_name].encode("utf-8"),
                        "text/html; charset=utf-8" if is_html else "text/plain; charset=utf-8",
                        filename="feedloom-newsletter.html" if is_html else "feedloom-newsletter.txt",
                    )
                    return
                self._json(200, {**result, "article_count": len(articles), "article_ids": [article["id"] for article in articles]})
                return
            if path in ("/api/reading-epub", "/api/reading-html"):
                payload = self._json_body()
                article_ids = payload.get("article_ids") if payload else None
                title = payload.get("title") if payload else None
                summary_policy = payload.get("summary_policy", "keep") if payload else "keep"
                if (
                    not isinstance(article_ids, list)
                    or not article_ids
                    or any(not isinstance(article_id, str) or not article_id.strip() for article_id in article_ids)
                    or len(set(article_ids)) != len(article_ids)
                ):
                    self._json(400, {"error": "请先选择至少一篇不重复的文章"})
                    return
                if not isinstance(title, str) or not title.strip():
                    self._json(400, {"error": "请填写阅读包书名"})
                    return
                is_html = path == "/api/reading-html"
                exporter = export_reading_html_from_store if is_html else export_from_store
                try:
                    body = exporter(
                        store,
                        article_ids,
                        title.strip(),
                        summary_policy=summary_policy,
                    )
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._send(
                    200,
                    body,
                    "text/html; charset=utf-8" if is_html else "application/epub+zip",
                    filename="feedloom-reading.html" if is_html else "feedloom-reading.epub",
                )
                return
            if path == "/api/articles/merge":
                payload = self._json_body()
                article_ids = payload.get("article_ids") if payload else None
                if not isinstance(article_ids, list) or len(article_ids) < 2 or any(
                    not isinstance(article_id, str) or not article_id.strip()
                    for article_id in article_ids
                ):
                    self._json(400, {"error": "请提供至少两篇有效文章以供归并"})
                    return
                try:
                    article = store.merge_duplicate_articles(article_ids)
                    self._json(200, {"ok": True, "article": article})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path.startswith("/api/articles/") and path.endswith("/favorite"):
                article_id = unquote(
                    path.removeprefix("/api/articles/").removesuffix("/favorite")
                )
                try:
                    is_favorite = store.toggle_article_favorite(article_id)
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                    return
                self._json(
                    200,
                    {"article_id": article_id, "is_favorite": is_favorite},
                )
                return
            if path == "/api/digest":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    digest = generate_digest(
                        store,
                        target_date=payload.get("date") or None,
                        feed_id=payload.get("feed") or None,
                        tag=payload.get("tag") or None,
                        group_by=payload.get("group_by") or "topic",
                    )
                    self._json(200, _with_digest_queue_state(store, digest))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/old-unread/preview":
                payload = self._json_body()
                feed_id = payload.get("feed_id") if payload else None
                cutoff_date = payload.get("cutoff_date") if payload else None
                if (
                    not isinstance(feed_id, str)
                    or not feed_id.strip()
                    or not isinstance(cutoff_date, str)
                    or not cutoff_date.strip()
                ):
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    preview = store.preview_old_unread_details(
                        feed_id.strip(), cutoff_date.strip()
                    )
                    preview["unread_count"] = len(
                        store.articles(
                            feed_id=feed_id.strip(),
                            limit=None,
                            read_status="unread",
                        )
                    )
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(200, preview)
                return
            if path == "/api/old-unread/confirm":
                payload = self._json_body()
                feed_id = payload.get("feed_id") if payload else None
                cutoff_date = payload.get("cutoff_date") if payload else None
                article_ids = payload.get("article_ids") if payload else None
                if (
                    not isinstance(feed_id, str)
                    or not feed_id.strip()
                    or not isinstance(cutoff_date, str)
                    or not cutoff_date.strip()
                    or not isinstance(article_ids, list)
                    or not article_ids
                    or any(
                        not isinstance(article_id, str) or not article_id.strip()
                        for article_id in article_ids
                    )
                    or len(set(article_ids)) != len(article_ids)
                ):
                    self._json(400, {"error": "请选择至少一篇不重复的有效文章"})
                    return
                try:
                    updated_ids = store.mark_old_unread_read(
                        feed_id.strip(), cutoff_date.strip(), article_ids
                    )
                    if not updated_ids:
                        self._json(404, {"error": "没有找到仍符合条件的旧未读文章"})
                        return
                    unread_count = len(
                        store.articles(
                            feed_id=feed_id.strip(),
                            limit=None,
                            read_status="unread",
                        )
                    )
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(
                    200,
                    {"updated_count": len(updated_ids), "unread_count": unread_count},
                )
                return
            if path == "/api/digest/read":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = str(payload.get("article_id") or "").strip()
                if store.mark_article_read(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到文章"})
                return
            if path == "/api/reading-calendar":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = payload.get("article_id")
                scheduled_date = payload.get("scheduled_date")
                if not isinstance(article_id, str) or not article_id.strip():
                    self._json(400, {"error": "请提供有效的文章 ID"})
                    return
                try:
                    scheduled_date = validate_scheduled_date(scheduled_date)
                    article = store.schedule_article(article_id.strip(), scheduled_date)
                except ValueError as exc:
                    status = 404 if str(exc).startswith("找不到文章:") else 400
                    self._json(status, {"error": str(exc)})
                    return
                self._json(201, {"article": article})
                return
            if path == "/api/digest/unread":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = str(payload.get("article_id") or "").strip()
                if store.mark_article_unread(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到文章"})
                return
            if path.startswith("/api/articles/") and path.endswith("/highlights"):
                article_id = unquote(path.removeprefix("/api/articles/").removesuffix("/highlights"))
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                quote = payload.get("quote")
                note = payload.get("note", "")
                start_offset = payload.get("start_offset")
                end_offset = payload.get("end_offset")
                context_before = payload.get("context_before", "")
                context_after = payload.get("context_after", "")
                source = payload.get("source")
                if (
                    not isinstance(quote, str)
                    or not isinstance(note, str)
                    or (start_offset is not None and not isinstance(start_offset, int))
                    or (end_offset is not None and not isinstance(end_offset, int))
                    or not isinstance(context_before, str)
                    or not isinstance(context_after, str)
                    or (source is not None and not isinstance(source, str))
                ):
                    self._json(400, {"error": "摘录内容或位置格式无效"})
                    return
                try:
                    highlight = store.add_highlight(
                        article_id,
                        quote,
                        note,
                        start_offset,
                        end_offset,
                        context_before,
                        context_after,
                        source,
                    )
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                self._json(201, {"highlight": highlight})
                return
            if path == "/api/keyword-rules":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(201, {"rule": store.create_keyword_rule(payload)})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path in {"/api/tag-rules", "/api/tag-rules/preview"}:
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    if path.endswith("/preview"):
                        self._json(200, {"articles": store.preview_tag_rule(payload)})
                    else:
                        self._json(201, {"rule": store.create_tag_rule(payload)})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path.startswith("/api/tag-rules/") and path.endswith("/apply"):
                rule_id = unquote(path.removeprefix("/api/tag-rules/").removesuffix("/apply"))
                try:
                    self._json(200, {"applied": store.apply_tag_rule(rule_id)})
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                return
            if path.startswith("/api/articles/") and path.endswith("/fulltext"):
                article_id = unquote(path.removeprefix("/api/articles/").removesuffix("/fulltext"))
                article = store.get_article(article_id)
                if article is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                from .fulltext_reading import fetch_and_save

                result = fetch_and_save(
                    store, article_id, _allowed_local_origin=_allowed_local_origin
                )
                if result.get("article"):
                    result["article"]["reading_status"] = article_reading_status(result["article"])
                self._json(200, result)
                return
            if path.startswith("/api/articles/") and path.endswith("/summary"):
                article_id = unquote(
                    path.removeprefix("/api/articles/").removesuffix("/summary")
                )
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                from .article_summaries import SummaryGenerationError, generate_article_summary

                try:
                    summary = generate_article_summary(store, article_id)
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                except SummaryGenerationError as exc:
                    self._json(502, {"error": str(exc)})
                else:
                    self._json(200, {"summary": summary})
                return
            if path.startswith("/api/articles/") and path.endswith("/bilingual-reading"):
                article_id = unquote(
                    path.removeprefix("/api/articles/").removesuffix("/bilingual-reading")
                )
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                from .bilingual_reading import generate_bilingual_reading

                self._json(200, generate_bilingual_reading(store, article_id))
                return
            if path == "/api/topic-briefings":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    briefing = store.save_topic_briefing(
                        payload.get("title"), payload.get("article_ids")
                    )
                    self._json(201, {"briefing": briefing})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/opml/preview":
                payload = self._json_body()
                xml_text = payload.get("xml") if payload else None
                if not isinstance(xml_text, str) or not xml_text.strip():
                    self._json(400, {"error": "请提供 OPML 文件内容"})
                    return
                try:
                    result = preview_opml_report(xml_text, store.feeds())
                    self._json(200, result)
                except (ValueError, UnicodeError) as exc:
                    self._json(400, {"error": str(exc)})
                return
            if path == "/api/opml/import":
                payload = self._json_body()
                report_mode = payload is not None and "entries" in payload
                field = "entries" if report_mode else "feeds"
                feeds = payload.get(field) if payload else None
                if not isinstance(feeds, list) or not feeds:
                    self._json(400, {"error": "请求内容中缺少待导入订阅"})
                    return
                if not report_mode:
                    invalid_count = sum(
                        1
                        for feed in feeds
                        if not isinstance(feed, dict)
                        or not valid_feed_url(str(feed.get("url") or "").strip())
                    )
                    if invalid_count:
                        self._json(
                            400,
                            {
                                "error": "待导入订阅项目包含无效格式或地址",
                                "invalid": invalid_count,
                            },
                        )
                        return
                    feeds = [
                        {
                            key: value
                            for key, value in feed.items()
                            if key not in {"valid", "duplicate", "exists"}
                        }
                        for feed in feeds
                    ]
                try:
                    result = import_selected(store, feeds)
                    if not report_mode:
                        result = {"added": result["added"], "skipped": result["skipped"]}
                    self._json(200, result)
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
            if path == "/api/queue/reorder":
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                article_id = str(payload.get("article_id") or "").strip()
                try:
                    position = payload.get("position")
                    order = store.reorder_queue(article_id, position)
                    self._json(200, {"articles": order})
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
                    queue = store.list_queue()
                    current_index = next(
                        (index for index, article in enumerate(queue) if article.get("id") == article_id),
                        -1,
                    )
                    next_article_id = next(
                        (
                            article["id"]
                            for article in queue[current_index + 1 :]
                            if not article.get("read_at")
                        ),
                        None,
                    )
                    self._json(200, {"ok": True, "next_article_id": next_article_id})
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

        def do_PUT(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            path = urlparse(self.path).path
            if path.startswith("/api/saved-searches/"):
                search_path = path.removeprefix("/api/saved-searches/")
                if "/" in search_path:
                    self._json(404, {"error": "未找到接口"})
                    return
                search_id = unquote(search_path)
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(200, {"search": store.update_saved_search(search_id, payload)})
                except ValueError as exc:
                    status = 404 if str(exc) == "找不到已保存筛选" else 400
                    self._json(status, {"error": str(exc)})
                return
            if path.startswith("/api/mute-rules/"):
                rule_path = path.removeprefix("/api/mute-rules/")
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                if rule_path.endswith("/enabled"):
                    rule_id = unquote(rule_path.removesuffix("/enabled"))
                    if not isinstance(payload.get("enabled"), bool):
                        self._json(400, {"error": "规则启用状态必须是布尔值"})
                        return
                    try:
                        self._json(200, {"rule": store.set_mute_rule_enabled(rule_id, payload["enabled"])})
                    except ValueError as exc:
                        status = 404 if str(exc) == "找不到关键词屏蔽规则" else 400
                        self._json(status, {"error": str(exc)})
                    return
                rule_id = unquote(rule_path)
                try:
                    self._json(200, {"rule": store.update_mute_rule(rule_id, payload)})
                except ValueError as exc:
                    status = 404 if str(exc) == "找不到关键词屏蔽规则" else 400
                    self._json(status, {"error": str(exc)})
                return
            if path.startswith("/api/feeds/") and path.endswith("/url"):
                feed_id = unquote(path.removeprefix("/api/feeds/").removesuffix("/url"))
                payload = self._json_body()
                if not feed_id or payload is None or not isinstance(payload.get("url"), str):
                    self._json(400, {"error": "订阅地址无效"})
                    return
                try:
                    feed = store.update_feed_url(feed_id, payload["url"])
                except ValueError as exc:
                    status = 404 if str(exc) == "找不到该订阅源" else 400
                    self._json(status, {"error": str(exc)})
                else:
                    self._json(200, {"feed": feed})
                return
            if path.startswith("/api/highlights/"):
                highlight_id = unquote(path.removeprefix("/api/highlights/"))
                payload = self._json_body()
                if payload is None or not isinstance(payload.get("note"), str):
                    self._json(400, {"error": "请求内容无效"})
                    return
                highlight = store.update_highlight(highlight_id, payload["note"])
                if highlight is None:
                    self._json(404, {"error": "找不到摘录"})
                else:
                    self._json(200, {"highlight": highlight})
                return
            if path.startswith("/api/keyword-rules/"):
                rule_id = unquote(path.removeprefix("/api/keyword-rules/"))
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(200, {"rule": store.update_keyword_rule(rule_id, payload)})
                except ValueError as exc:
                    status = 404 if str(exc) == "找不到关键词关注规则" else 400
                    self._json(status, {"error": str(exc)})
                return
            if path.startswith("/api/tag-rules/"):
                rule_id = unquote(path.removeprefix("/api/tag-rules/"))
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    self._json(200, {"rule": store.update_tag_rule(rule_id, payload)})
                except ValueError as exc:
                    status = 404 if str(exc) == "找不到自动标签规则" else 400
                    self._json(status, {"error": str(exc)})
                return
            if path.startswith("/api/topic-briefings/"):
                brief_id = unquote(path.removeprefix("/api/topic-briefings/"))
                if store.get_topic_briefing(brief_id) is None:
                    self._json(404, {"error": "找不到专题简报"})
                    return
                payload = self._json_body()
                if payload is None:
                    self._json(400, {"error": "请求内容无效"})
                    return
                try:
                    briefing = store.save_topic_briefing(
                        payload.get("title"), payload.get("article_ids"), brief_id
                    )
                    self._json(200, {"briefing": briefing})
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                return
            self._json(404, {"error": "未找到接口"})

        def do_PATCH(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            """PATCH 与现有界面使用的 PUT 一样更新摘录批注。"""
            self.do_PUT()

        def do_DELETE(self) -> None:  # noqa: N802 - stdlib HTTP handler interface
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/saved-searches/"):
                search_path = parsed.path.removeprefix("/api/saved-searches/")
                if "/" in search_path:
                    self._json(404, {"error": "未找到接口"})
                    return
                if store.delete_saved_search(unquote(search_path)):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到已保存筛选"})
                return
            if parsed.path.startswith("/api/articles/") and parsed.path.endswith("/summary"):
                article_id = unquote(
                    parsed.path.removeprefix("/api/articles/").removesuffix("/summary")
                )
                if store.get_article(article_id) is None:
                    self._json(404, {"error": "找不到文章"})
                    return
                store.delete_article_summary(article_id)
                self._json(200, {"ok": True})
                return
            if parsed.path.startswith("/api/highlights/"):
                highlight_id = unquote(parsed.path.removeprefix("/api/highlights/"))
                if store.delete_highlight(highlight_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到摘录"})
                return
            if parsed.path.startswith("/api/tag-rules/"):
                rule_id = unquote(parsed.path.removeprefix("/api/tag-rules/"))
                if store.delete_tag_rule(rule_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到自动标签规则"})
                return
            if parsed.path.startswith("/api/topic-briefings/"):
                brief_id = unquote(parsed.path.removeprefix("/api/topic-briefings/"))
                if store.delete_topic_briefing(brief_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "找不到专题简报"})
                return
            if parsed.path == "/api/queue":
                article_id = (parse_qs(parsed.query).get("article_id") or [""])[0]
                if store.remove_from_queue(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "阅读清单中没有这篇文章"})
                return
            if parsed.path == "/api/reading-calendar":
                article_id = (parse_qs(parsed.query).get("article_id") or [""])[0]
                if store.unschedule_article(article_id):
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"error": "没有找到这篇文章的阅读计划"})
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
