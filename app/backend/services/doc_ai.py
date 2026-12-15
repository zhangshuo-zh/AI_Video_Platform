"""文档 AI 兼容入口。新逻辑放入 doc_ai_pkg，原有调用方继续使用此路径。"""
from .doc_ai_pkg import *  # noqa: F403
from .doc_ai_pkg import __all__ as __all__
