"""为文章生成并保存原文、中文逐段对应的阅读稿。"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from html.parser import HTMLParser


_BLOCK_TAGS = {
    "article", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "h5",
    "h6", "li", "p", "pre", "section",
}
_IGNORED_TAGS = {"script", "style", "noscript", "svg", "template"}
_BATCH_SIZE = 12


class _ParagraphParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self._parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag in _IGNORED_TAGS:
            self._ignored_depth += 1
        elif self._ignored_depth == 0 and tag in _BLOCK_TAGS:
            self._flush()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in _IGNORED_TAGS and self._ignored_depth:
            self._ignored_depth -= 1
        elif self._ignored_depth == 0 and tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0:
            self._parts.append(data)

    def _flush(self) -> None:
        paragraph = " ".join("".join(self._parts).split())
        self._parts.clear()
        if paragraph:
            self.paragraphs.append(paragraph)


def extract_paragraphs(article: dict) -> list[str]:
    """从已保存全文或订阅正文提取阅读段落。"""
    source_field = next(
        (
            field
            for field in ("fulltext_html", "content_html", "fulltext_text", "content", "summary")
            if str(article.get(field) or "").strip()
        ),
        None,
    )
    source = str(article.get(source_field) or "").strip() if source_field else ""
    if not source:
        return []
    if not source_field.endswith("_html"):
        return [
            paragraph
            for raw_paragraph in re.split(r"\n\s*\n+", source)
            if (paragraph := " ".join(raw_paragraph.split()))
        ]
    parser = _ParagraphParser()
    parser.feed(source)
    parser.close()
    parser._flush()
    return parser.paragraphs


def _chat_completions_endpoint() -> str:
    base = os.environ.get("FEEDLOOM_API_BASE", "https://api.openai.com/v1").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _translate_batch(paragraphs: list[str], model: str) -> list[str]:
    instructions = (
        "请把用户给出的外文文章段落翻译成简体中文。保留原段落顺序和含义，不增删事实。"
        "只返回 JSON 对象，格式为 {\"translations\":[\"译文1\",\"译文2\"]}，"
        "数组长度必须与输入段落数相同。"
    )
    request_data = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(paragraphs, ensure_ascii=False)},
        ],
    }
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("FEEDLOOM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        _chat_completions_endpoint(),
        data=json.dumps(request_data, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read(2_000_000).decode("utf-8"))
    content = result["choices"][0]["message"]["content"]
    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(content).strip(), flags=re.I)
    translated = json.loads(content)
    translations = translated.get("translations") if isinstance(translated, dict) else translated
    if not isinstance(translations, list) or len(translations) != len(paragraphs):
        raise ValueError("翻译服务返回的段落数量不匹配")
    values = [str(value).strip() for value in translations]
    if any(not value for value in values):
        raise ValueError("翻译服务返回了空译文")
    return values


def generate_bilingual_reading(store, article_id: str) -> dict:
    """生成双语段落并保存；未配置服务时返回可直接展示的提示。"""
    model = os.environ.get("FEEDLOOM_TRANSLATION_MODEL", "").strip()
    if not model:
        return {
            "ok": False,
            "message": (
                "尚未配置翻译服务。请设置 FEEDLOOM_TRANSLATION_MODEL，并按需配置 "
                "FEEDLOOM_API_BASE 和 FEEDLOOM_API_KEY。"
            ),
            "reading": None,
        }
    article = store.get_article(article_id)
    if article is None:
        return {"ok": False, "message": "找不到这篇文章。", "reading": None}
    originals = extract_paragraphs(article)
    if not originals:
        return {
            "ok": False,
            "message": "文章没有可翻译的正文，请先获取全文或检查订阅内容。",
            "reading": None,
        }
    try:
        translations = []
        for start in range(0, len(originals), _BATCH_SIZE):
            batch = originals[start : start + _BATCH_SIZE]
            translations.extend(_translate_batch(batch, model))
    except (OSError, ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        return {"ok": False, "message": f"双语稿生成失败：{exc}", "reading": None}
    pairs = [
        {"original": original, "translation": translation}
        for original, translation in zip(originals, translations)
    ]
    reading = store.save_bilingual_reading(article_id, pairs, model)
    return {"ok": True, "message": "双语阅读稿已生成并保存。", "reading": reading}


def get_bilingual_reading(store, article_id: str) -> dict | None:
    """读取此前保存的双语稿。"""
    return store.get_bilingual_reading(article_id)
