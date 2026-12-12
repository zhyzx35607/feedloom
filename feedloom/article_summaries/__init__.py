"""为单篇订阅文章生成并保存中文摘要。"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone


class SummaryGenerationError(RuntimeError):
    """摘要模型不可用或返回了无法使用的内容。"""


def _article_body(article: dict) -> str:
    return str(article.get("fulltext_text") or article.get("content") or "").strip()


def _reading_minutes(text: str) -> int:
    characters = len(re.sub(r"\s+", "", text))
    return max(1, math.ceil(characters / 300))


def _model_result(content: str) -> dict:
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip(), flags=re.IGNORECASE)
    try:
        result = json.loads(content)
    except json.JSONDecodeError as exc:
        raise SummaryGenerationError("摘要模型返回的内容无法解析") from exc
    if not isinstance(result, dict):
        raise SummaryGenerationError("摘要模型返回格式无效")
    points = result.get("key_points")
    audience = result.get("suitable_for")
    if (
        not isinstance(points, list)
        or any(not isinstance(point, str) or not point.strip() for point in points)
        or len(points) < 3
        or not isinstance(audience, str)
        or not audience.strip()
    ):
        raise SummaryGenerationError("摘要模型未返回 3 至 5 条要点和适合人群")
    return {
        "key_points": [point.strip() for point in points[:5]],
        "suitable_for": audience.strip(),
    }


def generate_article_summary(store, article_id: str) -> dict | None:
    """生成一篇文章的摘要卡片并保存，失败时不更改文章阅读状态。"""
    article = store.get_article(article_id)
    if article is None:
        raise ValueError("找不到文章")
    model = os.environ.get("FEEDLOOM_SUMMARY_MODEL", "").strip()
    if not model:
        raise ValueError("尚未配置摘要模型，请设置 FEEDLOOM_SUMMARY_MODEL")
    body = _article_body(article)
    if not body:
        raise ValueError("文章尚无可用正文，请先获取原文正文")
    generation = store.begin_article_summary_generation(article_id)

    api_base = os.environ.get("FEEDLOOM_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")
    endpoint = api_base if api_base.endswith("/chat/completions") else f"{api_base}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": (
                    "请用简体中文总结给出的文章正文，不得添加正文未提及的事实。"
                    "返回 JSON 对象，包含 key_points（3 至 5 条简短要点字符串）和 suitable_for（适合阅读的人群，一句话）。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"title": article.get("fulltext_title") or article.get("title", ""), "text": body[:30000]},
                    ensure_ascii=False,
                ),
            },
        ],
    }
    headers = {"Content-Type": "application/json", "User-Agent": "Feedloom/1.0"}
    api_key = os.environ.get("FEEDLOOM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                result = json.loads(response.read(2_000_000).decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
        except (
            OSError,
            urllib.error.URLError,
            TimeoutError,
            UnicodeError,
            json.JSONDecodeError,
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            raise SummaryGenerationError("摘要生成失败，请检查模型配置或稍后重试") from exc
        if not isinstance(content, str):
            raise SummaryGenerationError("摘要模型返回格式无效")

        summary = _model_result(content)
        summary["article_id"] = article_id
        summary["reading_minutes"] = _reading_minutes(body)
        summary["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return store.save_article_summary(article_id, summary, generation=generation)
    finally:
        store.finish_article_summary_generation(article_id, generation)
