"""兼容旧导入路径；OPML 迁移实现统一位于 ``feedloom.opml_portability``。"""

from ..opml_portability import export_opml, export_opml_report, import_selected, preview_opml

__all__ = ["export_opml", "export_opml_report", "import_selected", "preview_opml"]
