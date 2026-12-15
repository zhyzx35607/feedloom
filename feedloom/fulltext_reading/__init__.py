"""按需获取公开网页正文，并保存为可离线阅读的本地文字。"""

from __future__ import annotations

import codecs
import html
import http.client
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
_DROP_TAGS = {"head", "title", "script", "style", "noscript", "template", "svg", "canvas", "iframe", "form", "nav", "header", "footer", "aside", "button", "select", "textarea"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "hr"}
_ALLOWED_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "code", "strong", "b", "em", "i", "del", "s", "mark", "sub", "sup", "br", "hr"}
_JUNK_HINTS = re.compile(r"(?:^|[-_\s])(ad|ads|advert|advertisement|sponsor(?:ed)?|promo|cookie|social|share|related|comments?|sidebar|navigation|menu|subscribe)(?:$|[-_\s])", re.I)
_WALL_HINTS = re.compile(
    r"(?:请登录(?:后|以)?(?:继续)?(?:阅读|查看)|登录后(?:继续)?阅读|订阅后(?:继续)?阅读|付费后(?:继续)?阅读|购买后继续阅读|"
    r"subscribe to continue reading|sign in to (?:continue reading|read)|log in to (?:read|continue)|subscriber[- ]only|"
    r"this article is for subscribers|premium content|members only)",
    re.I,
)
_HTML_CHARSET = re.compile(rb"<meta\b[^>]*\bcharset\s*=\s*[\"']?\s*([\w.-]+)", re.I)
_XML_ENCODING = re.compile(rb"^\s*<\?xml\b[^>]*\bencoding\s*=\s*[\"']\s*([\w.-]+)", re.I)


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["_Node | str"] = field(default_factory=list)


class _Document(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]
        self.title = ""
        self.og_title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        values = {key.casefold(): value or "" for key, value in attrs}
        if tag == "meta":
            if values.get("property", "").casefold() == "og:title":
                self.og_title = values.get("content", "").strip()
            return
        if tag == "title":
            self._in_title = True
        node = _Node(tag, values)
        self.stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.casefold() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag == "title":
            self._in_title = False
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        self.stack[-1].children.append(data)


def _text(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif not _is_junk(child):
            value = _text(child)
            if child.tag in _BLOCK_TAGS or child.tag in {"div", "section", "article", "main", "body"}:
                parts.extend((" ", value, " "))
            else:
                parts.append(value)
    return " ".join("".join(parts).split())


def _is_junk(node: _Node) -> bool:
    if node.tag in _DROP_TAGS:
        return True
    role = node.attrs.get("role", "").casefold()
    if role in {"navigation", "banner", "contentinfo", "complementary", "advertisement"}:
        return True
    hints = " ".join((node.attrs.get("id", ""), node.attrs.get("class", "")))
    return bool(_JUNK_HINTS.search(hints))


def _walk(node: _Node):
    yield node
    for child in node.children:
        if isinstance(child, _Node) and not _is_junk(child):
            yield from _walk(child)


def _paragraph_count(node: _Node) -> int:
    return sum(1 for item in _walk(node) if item.tag == "p" and len(_text(item)) > 30)


def _candidate(root: _Node) -> _Node:
    nodes = [node for node in _walk(root) if not _is_junk(node)]
    preferred = [
        node for node in nodes
        if node.tag in {"article", "main"} or node.attrs.get("role", "").casefold() == "main"
    ]
    if not preferred:
        preferred = [node for node in nodes if node.tag in {"div", "section"} and _paragraph_count(node) >= 2]
    if not preferred:
        return root
    return max(preferred, key=lambda node: len(_text(node)) + _paragraph_count(node) * 80)


def _inline(node: _Node) -> str:
    if _is_junk(node):
        return ""
    if node.tag == "br":
        return "<br>"
    contents = _inline_contents(node.children)
    if node.tag not in _ALLOWED_TAGS or node.tag in _BLOCK_TAGS:
        return contents
    return f"<{node.tag}>{contents}</{node.tag}>"


def _inline_contents(children: list[_Node | str]) -> str:
    rendered = []
    for child in children:
        if isinstance(child, str):
            value = re.sub(r"\s+", " ", child)
            if value:
                rendered.append(html.escape(value))
        elif not _is_junk(child):
            rendered.append(_inline(child))
    return "".join(rendered)


def _render_children(children: list[_Node | str]) -> str:
    rendered: list[str] = []
    inline_parts: list[str] = []

    def flush_inline() -> None:
        value = "".join(inline_parts).strip()
        inline_parts.clear()
        if value:
            rendered.append(f"<p>{value}</p>")

    for child in children:
        if isinstance(child, str):
            value = re.sub(r"\s+", " ", child)
            if value:
                inline_parts.append(html.escape(value))
            continue
        if _is_junk(child):
            continue
        if child.tag in _BLOCK_TAGS:
            flush_inline()
            if child.tag == "hr":
                rendered.append("<hr>")
            elif child.tag == "blockquote":
                contents = _render_children(child.children)
                rendered.append(f"<blockquote>{contents}</blockquote>")
            elif child.tag in {"ul", "ol", "li"}:
                contents = _render_children(child.children)
                rendered.append(f"<{child.tag}>{contents}</{child.tag}>")
            else:
                contents = _inline_contents(child.children)
                rendered.append(f"<{child.tag}>{contents}</{child.tag}>")
        elif child.tag in {"div", "section", "article", "main", "body"}:
            flush_inline()
            rendered.append(_render_children(child.children))
        else:
            inline_parts.append(_inline(child))
    flush_inline()
    return "".join(rendered)


def _decode_page(page: bytes, declared_charset: str | None = None) -> str:
    if page.startswith(codecs.BOM_UTF8):
        return page.decode("utf-8-sig", errors="replace")

    charset = declared_charset
    if not charset:
        declaration = _HTML_CHARSET.search(page[:4096]) or _XML_ENCODING.search(page[:256])
        if declaration:
            charset = declaration.group(1).decode("ascii", errors="ignore")
    if charset:
        try:
            return page.decode(codecs.lookup(charset).name, errors="replace")
        except (LookupError, UnicodeError):
            pass
    return page.decode("utf-8", errors="replace")


def extract_article(
    page: bytes, fallback_title: str = "", *, charset: str | None = None
) -> dict[str, str]:
    """从 HTML 中提取标题、段落和基础排版，返回安全的 HTML 与纯文本。"""
    source = _decode_page(page, charset)
    document = _Document()
    document.feed(source)
    document.close()
    try:
        content = _candidate(document.root)
        if _WALL_HINTS.search(_text(content)):
            raise ValueError("页面提示登录或订阅后才能阅读，Feedloom 不会绕过访问限制。")
        title_node = next(
            (node for node in _walk(content) if node.tag == "h1" and not _is_junk(node) and _text(node)),
            None,
        )
        title = (
            _text(title_node) if title_node else ""
        ) or document.og_title.strip() or " ".join(document.title.split()) or fallback_title.strip()
        safe_html = _render_children(content.children)
        text = " ".join(_text(content).split())
    except RecursionError as exc:
        raise ValueError("网页结构过于复杂，无法提取正文，原摘要仍可阅读。") from exc
    if len(text) < 80 or not re.search(r"<p\b|<h[1-6]\b", safe_html):
        raise ValueError("未能从页面中识别出足够的文章正文，原摘要仍可阅读。")
    return {"title": title, "html": safe_html, "text": text}


def _blocked_status(status: int) -> str | None:
    if status in {401, 403}:
        return "原站要求登录或限制了访问，Feedloom 不会绕过访问限制。"
    if status == 402:
        return "原站要求付费后才能访问，Feedloom 不会绕过付费墙。"
    return None


def _validate_public_url(
    url: str, allowed_local_origin: tuple[str, int] | None = None
) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("原文链接不是可访问的网页地址，原摘要仍可阅读。")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("原文链接包含无效的登录信息，原摘要仍可阅读。")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("原文链接的端口无效，原摘要仍可阅读。") from exc

    try:
        addresses = {
            ipaddress.ip_address(result[4][0].split("%", 1)[0])
            for result in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise ValueError("无法解析原文网页地址，原摘要仍可阅读。") from exc
    if not addresses:
        raise ValueError("无法解析原文网页地址，原摘要仍可阅读。")

    exact_local_origin = (
        allowed_local_origin is not None
        and parsed.hostname.casefold() == allowed_local_origin[0].casefold()
        and port == allowed_local_origin[1]
        and all(address.is_loopback for address in addresses)
    )
    if exact_local_origin:
        return str(next(iter(addresses)))
    if any(not address.is_global for address in addresses):
        raise ValueError("为保护本机安全，仅能获取公网网页，原摘要仍可阅读。")
    return str(next(iter(addresses)))


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, address: str, **kwargs) -> None:
        super().__init__(host, **kwargs)
        self._address = address

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._address, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str, **kwargs) -> None:
        super().__init__(host, **kwargs)
        self._address = address

    def connect(self) -> None:
        if self._tunnel_host:
            raise OSError("不支持通过代理访问原文网页。")
        sock = socket.create_connection(
            (self._address, self.port), self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, allowed_local_origin: tuple[str, int] | None = None) -> None:
        super().__init__()
        self.allowed_local_origin = allowed_local_origin

    def http_open(self, request):
        address = _validate_public_url(request.full_url, self.allowed_local_origin)

        def connection(host, **kwargs):
            return _PinnedHTTPConnection(host, address, **kwargs)

        return self.do_open(connection, request)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, allowed_local_origin: tuple[str, int] | None = None) -> None:
        super().__init__()
        self.allowed_local_origin = allowed_local_origin

    def https_open(self, request):
        address = _validate_public_url(request.full_url, self.allowed_local_origin)

        def connection(host, **kwargs):
            return _PinnedHTTPSConnection(host, address, **kwargs)

        return self.do_open(
            connection,
            request,
            context=self._context,
        )


class _PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_local_origin: tuple[str, int] | None = None) -> None:
        super().__init__()
        self.allowed_local_origin = allowed_local_origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        _validate_public_url(target, self.allowed_local_origin)
        return super().redirect_request(req, fp, code, msg, headers, target)


def fetch_and_save(
    store,
    article_id: str,
    *,
    timeout: float = 20,
    _allowed_local_origin: tuple[str, int] | None = None,
) -> dict:
    """获取文章链接的公开网页正文并保存；失败时保留原订阅内容。"""
    article = store.get_article(article_id)
    if article is None:
        return {"ok": False, "article": None, "message": "找不到这篇文章。"}
    link = article.get("link", "").strip()
    parsed = urlparse(link)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"ok": False, "article": article, "message": "这篇文章没有可访问的网页链接。"}
    request = urllib.request.Request(
        link,
        headers={"User-Agent": "Feedloom/1.0", "Accept": "text/html,application/xhtml+xml"},
    )
    try:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _PublicRedirectHandler(_allowed_local_origin),
            _PinnedHTTPHandler(_allowed_local_origin),
            _PinnedHTTPSHandler(_allowed_local_origin),
        )
        with opener.open(request, timeout=timeout) as response:
            blocked = _blocked_status(response.status)
            if blocked:
                return {"ok": False, "article": article, "message": blocked}
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                return {"ok": False, "article": article, "message": "原文链接没有返回网页正文，原摘要仍可阅读。"}
            charset = response.headers.get_content_charset()
            page = response.read(5_000_001)
        if len(page) > 5_000_000:
            return {"ok": False, "article": article, "message": "原文网页超过 5 MB，暂不提取，原摘要仍可阅读。"}
        extracted = extract_article(
            page,
            article.get("title", ""),
            charset=charset,
        )
        saved = store.save_fulltext(article_id, extracted["title"], extracted["html"], extracted["text"])
        return {"ok": True, "article": saved, "message": "全文已获取并保存，可离线阅读。"}
    except urllib.error.HTTPError as exc:
        message = _blocked_status(exc.code) or f"原站返回 HTTP {exc.code}，原摘要仍可阅读。"
        return {"ok": False, "article": article, "message": message}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, str):
            reason = exc.reason
        else:
            reason = "网络连接失败"
        return {"ok": False, "article": article, "message": f"无法获取原文网页（{reason}），原摘要仍可阅读。"}
    except ValueError as exc:
        return {"ok": False, "article": article, "message": str(exc)}


__all__ = ["extract_article", "fetch_and_save"]
