"""兼容旧导入路径；OPML 实现统一位于 :mod:`feedloom.opml_portability`。"""

from ..opml_portability import parse_opml, to_opml, url_identity, valid_feed_url

export_opml = to_opml

__all__ = ["export_opml", "parse_opml", "to_opml", "url_identity", "valid_feed_url"]
