"""按日期生成可包含已读订阅文章的阅读简报。"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import date


_TOPIC_KEYWORDS = (
    ("科技与产品", ("人工智能", "大模型", "软件", "编程", "芯片", "科技", "数据", "产品", "本地", "技术", "openai", "llm", "ai")),
    ("商业与财经", ("市场", "经济", "公司", "投资", "商业", "金融", "财报", "创业", "收入", "行业", "股票")),
    ("科学与健康", ("科学", "研究", "实验", "医学", "健康", "生物", "气候", "能源", "论文")),
    ("设计与文化", ("设计", "文化", "艺术", "电影", "阅读", "书籍", "语言", "历史")),
    ("工作与效率", ("简报", "效率", "工作", "管理", "组织", "信息", "学习", "教育")),
)


def _article_date(article: dict) -> str:
    for value in (article.get("published", ""), article.get("fetched_at", "")):
        candidate = str(value or "")[:10]
        try:
            return date.fromisoformat(candidate).isoformat()
        except ValueError:
            continue
    return ""


def _topic(article: dict) -> str:
    tags = article.get("tags", [])
    if isinstance(tags, list):
        for tag in tags:
            if str(tag).strip():
                return str(tag).strip()
    category = str(article.get("feed_category", "") or "").strip()
    if category:
        return category
    text = " ".join(str(article.get(field, "")) for field in ("title", "summary", "content")).casefold()
    for topic, keywords in _TOPIC_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return topic
    return "其他"


def _local_summary(article: dict) -> str:
    source = str(article.get("summary") or article.get("content") or article.get("title") or "").strip()
    source = re.sub(r"\s+", " ", source)
    sentences = [part.strip() for part in re.split(r"(?<=[。！？!?；;])\s*", source) if part.strip()]
    summary = "".join(sentences[:2])
    if len(summary) > 180:
        summary = summary[:179].rstrip() + "…"
    return summary or "暂无摘要内容"


def _request_model_summaries(articles: list[dict], model: str) -> dict[str, str]:
    api_base = os.environ.get("FEEDLOOM_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")
    endpoint = api_base if api_base.endswith("/chat/completions") else f"{api_base}/chat/completions"
    api_key = os.environ.get("FEEDLOOM_API_KEY", "").strip()
    input_items = [
        {
            "id": article["id"],
            "title": article.get("title", ""),
            "source": article.get("feed_title", ""),
            "text": str(article.get("summary") or article.get("content") or "")[:2000],
        }
        for article in articles
    ]
    request_data = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": "你负责生成中文阅读摘要。只根据给出的标题和正文提炼重点，不补充事实；每篇摘要不超过 100 个汉字。只输出 JSON 对象，键为文章 id，值为摘要字符串。",
            },
            {"role": "user", "content": json.dumps(input_items, ensure_ascii=False)},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(request_data, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        result = json.loads(response.read(2_000_000).decode("utf-8"))
    content = result["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(content).strip(), flags=re.IGNORECASE)
    summaries = json.loads(content)
    if isinstance(summaries, list):
        summaries = {
            str(item.get("id")): item.get("summary", "")
            for item in summaries
            if isinstance(item, dict) and item.get("id")
        }
    if not isinstance(summaries, dict):
        raise ValueError("模型返回格式无效")
    article_ids = {article["id"] for article in articles}
    return {
        str(article_id): str(summary).strip()
        for article_id, summary in summaries.items()
        if str(article_id) in article_ids and str(summary).strip()
    }


def _model_summaries(articles: list[dict], model: str) -> tuple[dict[str, str], list[str]]:
    summaries: dict[str, str] = {}
    warnings: list[str] = []
    for start in range(0, len(articles), 8):
        batch = articles[start : start + 8]
        try:
            summaries.update(_request_model_summaries(batch, model))
        except (OSError, ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError):
            warnings.append("模型摘要未生成完整内容，缺失部分已回退到本地摘要")
    return summaries, list(dict.fromkeys(warnings))


def _parse_target_date(target_date: str | date | None) -> str | None:
    if target_date is None:
        return None
    value = str(target_date)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("日期必须使用 YYYY-MM-DD 格式")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError("日期必须使用 YYYY-MM-DD 格式") from exc


def generate_digest(
    store,
    *,
    target_date: str | date | None = None,
    feed_id: str | None = None,
    tag: str | None = None,
    group_by: str = "topic",
    include_read: bool = False,
) -> dict:
    """生成按日期、订阅源和标签筛选，并可选择包含已读文章的摘要数据。"""
    if group_by not in {"topic", "source", "tag"}:
        raise ValueError("分组方式必须是 topic、source 或 tag")
    selected_date = _parse_target_date(target_date)
    articles = store.articles(feed_id=feed_id, limit=None, tag=tag)
    dated_articles = [(article, _article_date(article)) for article in articles]
    dated_articles = [(article, day) for article, day in dated_articles if day]
    available_dates = sorted({day for _, day in dated_articles}, reverse=True)
    included_articles = [
        (article, day)
        for article, day in dated_articles
        if include_read or not article.get("read_at")
    ]
    if selected_date is None:
        selected_date = date.today().isoformat()
    selected = [
        dict(article, digest_date=day, topic=_topic(article), digest_summary=_local_summary(article))
        for article, day in included_articles
        if day == selected_date
    ]

    model = os.environ.get("FEEDLOOM_SUMMARY_MODEL", "").strip()
    warnings: list[str] = []
    used_model = 0
    method = "local"
    if model and selected:
        model_summaries, warnings = _model_summaries(selected, model)
        for article in selected:
            if model_summaries.get(article["id"]):
                article["digest_summary"] = model_summaries[article["id"]]
                used_model += 1
        if used_model == len(selected):
            method = "model"
        elif used_model:
            method = "mixed"

    grouped: dict[str, list[dict]] = {}
    for article in selected:
        if group_by == "source":
            keys = [str(article.get("feed_title") or article.get("feed_id") or "未知订阅源")]
        elif group_by == "tag":
            tags = article.get("tags", [])
            keys = list(dict.fromkeys(str(value).strip() for value in tags if str(value).strip()))
            if not keys:
                keys = ["未分类"]
        else:
            keys = [article["topic"]]
        for key in keys:
            grouped.setdefault(key, []).append(article)
    groups = [{"topic": topic, "articles": entries} for topic, entries in grouped.items()]
    return {
        "date": selected_date,
        "feed_id": feed_id or "",
        "tag": tag or "",
        "group_by": group_by,
        "include_read": include_read,
        "available_dates": available_dates,
        "articles": selected,
        "groups": groups,
        "count": len(selected),
        "method": method,
        "warnings": warnings,
    }


def export_digest_markdown(digest: dict) -> str:
    """将每日摘要导出为 Markdown。"""
    methods = {"local": "本地摘录", "model": "模型生成", "mixed": "模型生成与本地摘录"}
    heading = "每日阅读简报" if digest.get("include_read") else "每日阅读摘要"
    lines = [f"# {heading} · {digest.get('date', '')}", "", f"> 共 {digest.get('count', 0)} 篇 · {methods.get(digest.get('method'), '本地摘录')}", ""]
    if not digest.get("articles"):
        message = (
            f"{digest.get('date', '')} 没有符合条件的文章。"
            if digest.get("include_read")
            else "今天没有符合条件的未读文章。"
        )
        lines.extend([message, ""])
        return "\n".join(lines)
    for group in digest.get("groups", []):
        topic = str(group.get("topic") or "其他").replace("\n", " ")
        lines.extend([f"## {topic}", ""])
        for article in group.get("articles", []):
            title = str(article.get("title") or "（无标题）").replace("\n", " ")
            lines.extend([f"### {title}", "", str(article.get("digest_summary") or "暂无摘要内容")])
            source = str(article.get("feed_title") or "未知订阅源").replace("\n", " ")
            lines.append(f"- 来源：{source}")
            link = str(article.get("link") or "").replace(">", "%3E")
            if link:
                lines.append(f"- 原文：<{link}>")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
