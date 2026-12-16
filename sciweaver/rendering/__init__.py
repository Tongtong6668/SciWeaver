"""排版渲染层：确定性、可独立测试。

该包不依赖 LLM、不依赖数据库、不依赖 Web 框架。
"""

from __future__ import annotations

from .themes import THEMES, Theme, get_theme, theme_options
from .markdown_parser import (
    BlockQuote,
    CodeBlock,
    Heading,
    Image,
    ListBlock,
    ListItem,
    Paragraph,
    Table,
    ThematicBreak,
    parse_markdown,
)
from .engine import (
    RenderError,
    extract_plain_text,
    render_fragment,
    render_html_document,
    render_markdown_fragment,
    render_preview_document,
    verify_fidelity,
)

__all__ = [
    "THEMES",
    "Theme",
    "get_theme",
    "theme_options",
    "parse_markdown",
    "render_fragment",
    "render_markdown_fragment",
    "render_html_document",
    "render_preview_document",
    "extract_plain_text",
    "verify_fidelity",
    "RenderError",
    "Heading",
    "Paragraph",
    "BlockQuote",
    "ListBlock",
    "ListItem",
    "CodeBlock",
    "Table",
    "ThematicBreak",
    "Image",
]
