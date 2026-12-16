"""AST → 微信公众号兼容 HTML（确定性渲染引擎）。

关键约束：

1. **纯函数**：同样的输入永远得到同样的输出，不含时间戳 / 随机数。
2. **全内联样式**：微信公众号编辑器会剥离 ``<style>`` 与 class 选择器，
   因此每个元素都带自己的 ``style`` 属性。
3. **不改正文**：渲染只剥离 Markdown 语法标记，不改写任何文字。
   :func:`verify_fidelity` 会逐字校验这一点。
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Iterable, List, Optional, Sequence

from .markdown_parser import (
    BlockNode,
    BlockQuote,
    CodeBlock,
    Emphasis,
    FootnoteDefinition,
    FootnoteRef,
    HardBreak,
    Heading,
    HtmlBlock,
    Image,
    InlineCode,
    InlineNode,
    Link,
    ListBlock,
    ListItem,
    Paragraph,
    Strikethrough,
    Strong,
    Table,
    Text,
    ThematicBreak,
    parse_markdown,
)
from .themes import Theme, get_theme


class RenderError(RuntimeError):
    """渲染过程中发现内容不一致或结构异常。"""


# --------------------------------------------------------------------------- #
# 样式工具
# --------------------------------------------------------------------------- #

_LIST_STYLE_MAP = {
    "disc": "disc",
    "circle": "circle",
    "square": "square",
}


def _style(**kwargs: object) -> str:
    """把关键字参数拼成 ``style="a:1;b:2"``。值为 ``None`` 的键会被跳过。"""
    parts: List[str] = []
    for key, value in kwargs.items():
        if value is None:
            continue
        name = key.rstrip("_").replace("_", "-")
        parts.append(f"{name}:{value}")
    return ";".join(parts)


def _esc(text: str) -> str:
    return html_lib.escape(text, quote=True)


#: 允许出现在链接/图片中的协议。其余（javascript:、data:、vbscript: 等）一律丢弃。
_SAFE_URL_SCHEMES = ("http://", "https://", "mailto:", "ftp://", "#", "/")


def _safe_url(url: str) -> str:
    """过滤危险 URL 协议。

    稿件内容可能来自上传文件或模型输出，直接放进 ``href`` / ``src`` 会形成
    脚本注入面（例如 ``javascript:alert(1)``）。这里只放行已知安全协议。
    """
    candidate = (url or "").strip()
    if not candidate:
        return ""
    lowered = candidate.lower()
    if lowered.startswith(_SAFE_URL_SCHEMES):
        return candidate
    # 无协议的相对路径或锚点
    if re.match(r"^[a-z0-9_\-./#?=&%:+]*$", candidate, re.I) and ":" not in candidate.split("/")[0]:
        return candidate
    return ""


# --------------------------------------------------------------------------- #
# 行内渲染
# --------------------------------------------------------------------------- #


def _render_inline_nodes(
    nodes: Sequence[InlineNode], theme: Theme, *, in_heading: bool = False
) -> str:
    out: List[str] = []
    for node in nodes:
        if isinstance(node, Text):
            out.append(_esc(node.text))
        elif isinstance(node, Strong):
            out.append(
                f"<strong style=\"{_style(font_weight='700', color=theme.text)}\">"
                f"{_render_inline_nodes(node.children, theme, in_heading=in_heading)}</strong>"
            )
        elif isinstance(node, Emphasis):
            out.append(
                f"<em style=\"{_style(font_style='italic')}\">"
                f"{_render_inline_nodes(node.children, theme, in_heading=in_heading)}</em>"
            )
        elif isinstance(node, Strikethrough):
            out.append(
                f"<span style=\"{_style(text_decoration='line-through', color=theme.muted)}\">"
                f"{_render_inline_nodes(node.children, theme, in_heading=in_heading)}</span>"
            )
        elif isinstance(node, InlineCode):
            out.append(
                f"<code style=\"{_style(
                    font_family=theme.font_mono,
                    font_size='0.9em',
                    color=theme.code_text,
                    background=theme.code_bg,
                    padding='1px 4px',
                    border_radius='2px',
                )}\">{_esc(node.text)}</code>"
            )
        elif isinstance(node, Link):
            url = _safe_url(node.url)
            inner = _render_inline_nodes(node.children, theme, in_heading=in_heading)
            if not url:
                out.append(inner)
            else:
                out.append(
                    f"<a href=\"{_esc(url)}\" style=\"{_style(
                        color=theme.link,
                        text_decoration='none',
                        border_bottom=f'1px solid {theme.border_strong}',
                    )}\">{inner}</a>"
                )
        elif isinstance(node, Image):
            src = _safe_url(node.url)
            if not src:
                out.append(_esc(node.alt))
            else:
                out.append(
                    f"<img src=\"{_esc(src)}\" alt=\"{_esc(node.alt)}\" "
                    f"style=\"{_style(max_width='100%', display='block', margin='1em auto')}\" />"
                )
        elif isinstance(node, HardBreak):
            out.append("<br />")
        elif isinstance(node, FootnoteRef):
            # 脚注引用：上标数字，不带链接（公众号内部锚点不可靠）
            out.append(
                f"<sup style=\"{_style(
                    font_size='0.75em',
                    color=theme.primary,
                    line_height='0',
                    vertical_align='super',
                )}\">{_esc(node.label)}</sup>"
            )
    return "".join(out)


# --------------------------------------------------------------------------- #
# HTML 块
# --------------------------------------------------------------------------- #

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_IMG_RE = re.compile(
    r"<img[^>]*?src=[\"'](?P<src>[^\"']+)[\"'][^>]*>", re.I
)
_HTML_BREAK_RE = re.compile(r"<\s*(br|/p|/div|/li|/tr)\s*/?\s*>", re.I)


def _render_html_block(block: HtmlBlock, theme: Theme) -> str:
    """渲染 HTML 块：**剥离标签，只保留可见文字**。

    公众号编辑器支持的是受限 HTML，把原始标签整段带过去多半会被吞掉或排版塌陷。
    纯图片块则转成图片节点，保证图不丢。
    """
    raw = block.raw or ""

    # 纯图片（或多张图片）→ 转成图片
    images = _HTML_IMG_RE.findall(raw)
    leftover = _HTML_IMG_RE.sub("", raw)
    if images and not _HTML_TAG_RE.sub("", leftover).strip():
        parts = []
        for src in images:
            safe = _safe_url(src)
            if not safe:
                continue
            parts.append(
                f"<img src=\"{_esc(safe)}\" alt=\"\" "
                f"style=\"{_style(max_width='100%', display='block', margin='1em auto')}\" />"
            )
        if parts:
            return "".join(parts)
        return ""

    # 其余情况：去标签、保留文字
    text = _HTML_BREAK_RE.sub("\n", raw)
    text = _HTML_TAG_RE.sub("", text)
    text = html_lib.unescape(text)
    lines = [line.strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    paragraphs = "".join(
        f"<p style=\"{_style(
            margin='0.5em 0',
            font_size=theme.font_size,
            line_height=theme.line_height,
            color=theme.text,
        )}\">{_esc(line)}</p>"
        for line in lines
    )
    return paragraphs


# --------------------------------------------------------------------------- #
# 块级渲染
# --------------------------------------------------------------------------- #


def _heading_style(theme: Theme, level: int) -> str:
    """按主题策略生成标题样式。"""
    style = theme.heading_style
    if style == "plain":
        sizes = {1: theme.h1_size, 2: theme.h2_size, 3: theme.h3_size, 4: theme.h4_size}
        margins = {
            1: "1.4em 0 1.2em",
            2: "2.4em 0 1.1em",
            3: "1.8em 0 0.8em",
            4: "1.4em 0 0.6em",
        }
        color = theme.text if level <= 3 else theme.muted
        return _style(
            font_family=theme.font_heading,
            font_size=sizes.get(level, theme.h4_size),
            font_weight="700" if level <= 2 else "600",
            line_height="1.45",
            color=color,
            margin=margins.get(level, "1.4em 0 0.6em"),
            letter_spacing="-0.005em",
        )

    if style == "rule":
        if level == 1:
            return _style(
                font_family=theme.font_heading,
                font_size=theme.h1_size,
                font_weight="700",
                line_height="1.4",
                color=theme.text,
                margin="1.5em 0 1.2em",
                padding_bottom="8px",
                border_bottom=f"2px solid {theme.primary}",
            )
        if level == 2:
            return _style(
                font_family=theme.font_heading,
                font_size=theme.h2_size,
                font_weight="700",
                line_height="1.45",
                color=theme.primary,
                margin="2em 0 1em",
                padding_bottom="6px",
                border_bottom=f"1px solid {theme.border}",
            )
        return _style(
            font_family=theme.font_heading,
            font_size=theme.h3_size if level == 3 else theme.h4_size,
            font_weight="600",
            line_height="1.5",
            color=theme.text if level == 3 else theme.muted,
            margin="1.6em 0 0.7em",
        )

    # 默认 academic：左侧竖条
    if level == 1:
        return _style(
            font_family=theme.font_heading,
            font_size=theme.h1_size,
            font_weight="700",
            line_height="1.45",
            color=theme.text,
            margin="1.6em 0 1.1em",
            padding_bottom="10px",
            border_bottom=f"1px solid {theme.border_strong}",
        )
    if level == 2:
        return _style(
            font_family=theme.font_heading,
            font_size=theme.h2_size,
            font_weight="700",
            line_height="1.5",
            color=theme.primary,
            margin="2em 0 1em",
            padding_left="10px",
            border_left=f"3px solid {theme.primary}",
        )
    if level == 3:
        return _style(
            font_family=theme.font_heading,
            font_size=theme.h3_size,
            font_weight="600",
            line_height="1.55",
            color=theme.text,
            margin="1.6em 0 0.7em",
        )
    return _style(
        font_family=theme.font_heading,
        font_size=theme.h4_size,
        font_weight="600",
        line_height="1.6",
        color=theme.muted,
        margin="1.4em 0 0.6em",
    )


def _quote_style(theme: Theme) -> str:
    if theme.quote_style == "hairline":
        return _style(
            color=theme.muted,
            margin="1.6em 0",
            padding="10px 0",
            border_top=f"1px solid {theme.border}",
            border_bottom=f"1px solid {theme.border}",
            font_size="0.97em",
        )
    if theme.quote_style == "panel":
        return _style(
            color=theme.muted,
            margin="1.5em 0",
            padding="12px 14px",
            background=theme.surface,
            border_left=f"2px solid {theme.primary}",
            font_size="0.97em",
        )
    return _style(
        color=theme.muted,
        margin="1.5em 0",
        padding="2px 0 2px 14px",
        border_left=f"3px solid {theme.primary}",
        font_size="0.97em",
    )


def _paragraph_style(theme: Theme, *, lead: bool = False) -> str:
    return _style(
        font_size=theme.font_size,
        line_height=theme.line_height,
        letter_spacing=theme.letter_spacing,
        color=theme.text,
        margin=f"0 0 {theme.para_margin}",
        text_align="justify",
        font_weight="600" if (lead and theme.lead_paragraph) else None,
    )


def _render_table(table: Table, theme: Theme) -> str:
    aligns = table.aligns or ["left"] * len(table.header)
    head_cells: List[str] = []
    for idx, cell in enumerate(table.header):
        align = aligns[idx] if idx < len(aligns) else "left"
        head_cells.append(
            f"<th style=\"{_style(
                font_family=theme.font_body,
                font_size='0.94em',
                font_weight='600',
                color=theme.text,
                text_align=align,
                padding='8px 10px',
                border_bottom=f'1px solid {theme.border_strong}',
                background='transparent',
            )}\">{_render_inline_nodes(cell, theme)}</th>"
        )

    body_rows: List[str] = []
    last = len(table.rows) - 1
    for r_idx, row in enumerate(table.rows):
        cells: List[str] = []
        for c_idx, cell in enumerate(row):
            align = aligns[c_idx] if c_idx < len(aligns) else "left"
            bottom = ""
            if theme.table_style == "three_line" and r_idx == last:
                bottom = f"border-bottom:2px solid {theme.border_strong};"
            cells.append(
                f"<td style=\"{_style(
                    font_family=theme.font_body,
                    font_size='0.94em',
                    color=theme.text,
                    text_align=align,
                    padding='8px 10px',
                    border_bottom=bottom or None,
                )}\">{_render_inline_nodes(cell, theme)}</td>"
            )
        body_rows.append(f"<tr style=\"{_style(border_bottom='none')}\">" + "".join(cells) + "</tr>")

    return (
        f"<table style=\"{_style(
            width='100%',
            border_collapse='collapse',
            margin='1.4em 0',
            font_family=theme.font_body,
            table_layout='auto',
        )}\">"
        f"<thead style=\"{_style(border_top=f'1px solid {theme.border_strong}', display='table-header-group')}\">"
        f"<tr>{''.join(head_cells)}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        f"</table>"
    )


def _render_list(list_block: ListBlock, theme: Theme, depth: int = 0) -> str:
    marker = _LIST_STYLE_MAP.get(theme.list_marker, "disc")
    has_tasks = any(item.checked is not None for item in list_block.items)
    items: List[str] = []
    for item in list_block.items:
        inner = _render_blocks(item.children, theme, _in_list=True)
        prefix = ""
        if item.checked is not None:
            # 用 CSS 画复选框：避免引入 ☐/☑ 这类符号字符（会被当成 Emoji 判罚）
            prefix = (
                f"<span style=\"{_style(
                    display='inline-block',
                    width='11px',
                    height='11px',
                    border=f'1px solid {theme.border_strong}',
                    border_radius='2px',
                    margin_right='7px',
                    vertical_align='-1px',
                    background=theme.primary if item.checked else 'transparent',
                )}\"></span>"
            )
        items.append(
            f"<li style=\"{_style(
                margin='0.45em 0',
                font_size=theme.font_size,
                line_height=theme.line_height,
                color=theme.text if item.checked is not False else theme.text,
                list_style_type='none' if (has_tasks and item.checked is not None) else marker,
            )}\">{prefix}{inner}</li>"
        )
    pad = f"{1.15 + depth * 0.6}em"
    return (
        f"<{ 'ol' if list_block.ordered else 'ul' } style=\"{_style(
            margin='0 0 1.2em',
            padding_left=pad,
            list_style_type='decimal' if list_block.ordered else ('none' if has_tasks else marker),
        )}\">"
        f"{''.join(items)}"
        f"</{ 'ol' if list_block.ordered else 'ul' }>"
    )


def _render_blocks(
    blocks: Sequence[BlockNode], theme: Theme, *, _in_list: bool = False
) -> str:
    out: List[str] = []
    lead_used = False

    for block in blocks:
        if isinstance(block, Heading):
            inner = _render_inline_nodes(block.children, theme, in_heading=True)
            out.append(
                f"<h{min(block.level, 6)} style=\"{_heading_style(theme, block.level)}\">{inner}"
                f"</h{min(block.level, 6)}>"
            )
        elif isinstance(block, Paragraph):
            lead = not lead_used and not _in_list
            lead_used = True
            out.append(f"<p style=\"{_paragraph_style(theme, lead=lead)}\">"
                       f"{_render_inline_nodes(block.children, theme)}</p>")
        elif isinstance(block, BlockQuote):
            inner = _render_blocks(block.children, theme)
            out.append(f"<blockquote style=\"{_quote_style(theme)}\">{inner}</blockquote>")
        elif isinstance(block, ListBlock):
            out.append(_render_list(block, theme))
        elif isinstance(block, CodeBlock):
            out.append(
                f"<pre style=\"{_style(
                    margin='1.4em 0',
                    padding='12px 14px',
                    background=theme.code_bg,
                    border=f'1px solid {theme.border}',
                    border_radius='2px',
                    overflow_x='auto',
                    font_family=theme.font_mono,
                    font_size='13px',
                    line_height='1.75',
                    color=theme.code_text,
                )}\"><code style=\"{_style(
                    font_family=theme.font_mono,
                    font_size='13px',
                    color=theme.code_text,
                    background='transparent',
                    padding='0',
                )}\">{_esc(block.code)}</code></pre>"
            )
        elif isinstance(block, Table):
            out.append(_render_table(block, theme))
        elif isinstance(block, FootnoteDefinition):
            out.append(
                f"<p style=\"{_style(
                    margin='0.28em 0',
                    padding='0',
                    font_size='0.82em',
                    line_height='1.7',
                    color=theme.muted,
                    border_left=f'2px solid {theme.border}',
                    padding_left='8px',
                )}\">"
                f"<span style=\"{_style(color=theme.primary, margin_right='4px')}\">"
                f"[{_esc(block.label)}]</span>"
                f"{_render_inline_nodes(block.children, theme)}</p>"
            )
        elif isinstance(block, HtmlBlock):
            out.append(_render_html_block(block, theme))
        elif isinstance(block, ThematicBreak):
            out.append(
                f"<hr style=\"{_style(
                    border='none',
                    border_top=f'1px solid {theme.border}',
                    margin='2.2em 0',
                    height='0',
                )}\" />"
            )

    return "".join(out)


# --------------------------------------------------------------------------- #
# 对外 API
# --------------------------------------------------------------------------- #


def render_fragment(blocks: Sequence[BlockNode], theme: Theme) -> str:
    """渲染为片段 HTML（可直接嵌入预览，也可被复制到公众号）。"""
    return _render_blocks(blocks, theme)


def render_markdown_fragment(markdown: str, theme: Theme) -> str:
    return render_fragment(parse_markdown(markdown), theme)


def render_html_document(
    markdown: str,
    theme: Optional[Theme] = None,
    *,
    title: str = "",
) -> str:
    """渲染为独立 HTML 文档（用于导出与浏览器预览）。"""
    theme = theme or get_theme("academic")
    fragment = render_markdown_fragment(markdown, theme)
    safe_title = _esc(title or "SciWeaver 排版稿")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{safe_title}</title>
<style>
  html, body {{ margin:0; padding:0; background:{theme.bg}; }}
  body {{ font-family:{theme.font_body}; -webkit-font-smoothing:antialiased; }}
  .sciweaver-sheet {{ max-width:677px; margin:0 auto; padding:20px 16px 48px; background:{theme.bg}; }}
</style>
</head>
<body>
<div class="sciweaver-sheet">
{fragment}
</div>
</body>
</html>
"""


def render_preview_document(markdown: str, theme: Optional[Theme] = None) -> str:
    """手机端预览用的完整文档（375px 视口，模拟公众号阅读宽度）。"""
    theme = theme or get_theme("academic")
    fragment = render_markdown_fragment(markdown, theme)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style>
  html, body {{ margin:0; padding:0; background:#EFEFEF; }}
  .phone {{ max-width:375px; margin:0 auto; background:{theme.bg}; padding:18px 16px 40px; }}
</style>
</head>
<body>
<div class="phone">
{fragment}
</div>
</body>
</html>
"""


# --------------------------------------------------------------------------- #
# 正文保真校验
# --------------------------------------------------------------------------- #


def extract_plain_text(blocks: Sequence[BlockNode]) -> str:
    """从 AST 抽取全部正文文字（用于与原稿比对）。"""

    def walk_inline(nodes: Iterable[InlineNode]) -> List[str]:
        pieces: List[str] = []
        for node in nodes:
            if isinstance(node, Text):
                pieces.append(node.text)
            elif isinstance(node, InlineCode):
                pieces.append(node.text)
            elif isinstance(node, (Strong, Emphasis, Strikethrough)):
                pieces.extend(walk_inline(node.children))
            elif isinstance(node, Link):
                pieces.extend(walk_inline(node.children))
            elif isinstance(node, FootnoteRef):
                # 脚注编号是标记，不是正文
                pass
            elif isinstance(node, Image):
                if node.alt:
                    pieces.append(node.alt)
        return pieces

    def walk_blocks(nodes: Iterable[BlockNode]) -> List[str]:
        pieces: List[str] = []
        for block in nodes:
            if isinstance(block, (Heading, Paragraph)):
                pieces.extend(walk_inline(block.children))
            elif isinstance(block, BlockQuote):
                pieces.extend(walk_blocks(block.children))
            elif isinstance(block, ListBlock):
                for item in block.items:
                    pieces.extend(walk_blocks(item.children))
            elif isinstance(block, CodeBlock):
                pieces.append(block.code)
            elif isinstance(block, Table):
                for cell in block.header:
                    pieces.extend(walk_inline(cell))
                for row in block.rows:
                    for cell in row:
                        pieces.extend(walk_inline(cell))
            elif isinstance(block, FootnoteDefinition):
                pieces.extend(walk_inline(block.children))
            elif isinstance(block, HtmlBlock):
                pieces.extend(_html_block_text(block.raw))
        return pieces

    return "".join(walk_blocks(blocks))


def _html_block_text(raw: str) -> List[str]:
    """HTML 块的可见文字（与 :func:`_render_html_block` 的取值逻辑一致）。"""
    if not raw:
        return []
    images = _HTML_IMG_RE.findall(raw)
    leftover = _HTML_IMG_RE.sub("", raw)
    if images and not _HTML_TAG_RE.sub("", leftover).strip():
        return []  # 纯图片块没有文字
    text = _HTML_BREAK_RE.sub("\n", raw)
    text = _HTML_TAG_RE.sub("", text)
    text = html_lib.unescape(text)
    return [line.strip() for line in text.split("\n") if line.strip()]


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")

#: 与解析器一致的强调标记规则（必须保持同步，否则保真校验会误报）
_EM_STAR = re.compile(r"(?<![A-Za-z0-9_*])\*([^*\n]+)\*(?![A-Za-z0-9_*])")
_EM_UNDERSCORE = re.compile(r"(?<![A-Za-z0-9_])_([^_\n]+)_(?![A-Za-z0-9_])")

#: 整行级语法
_RE_FENCE_LINE = re.compile(r"^\s{0,3}(?:`{3,}|~{3,}).*$", re.M)
_RE_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]*-{2,}[\s:|-]*\|?\s*$", re.M)
_RE_HR_LINE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$", re.M)
_RE_HEADING_MARK = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_RE_QUOTE_MARK = re.compile(r"^\s{0,3}>\s?", re.M)
_RE_UL_MARK = re.compile(r"^\s*[-*+]\s+", re.M)
_RE_OL_MARK = re.compile(r"^\s*\d{1,9}[.)]\s+", re.M)
#: 脚注定义行：``[^label]: 正文`` —— 只保留正文
_RE_FOOTNOTE_DEF_LINE = re.compile(r"^\s{0,3}\[\^[^\]\n]+\]:\s*", re.M)
#: 脚注引用标记 ``[^label]``
_RE_FOOTNOTE_REF = re.compile(r"\[\^[^\]\n]+\]")
#: 任务列表标记 ``[ ]`` / ``[x]``
_RE_TASK_MARK = re.compile(r"^\[[ xX]\]\s+", re.M)
#: HTML 块：整行标签
_RE_HTML_LINE = re.compile(r"^\s{0,3}</?[A-Za-z][^\n]*$", re.M)


def _markdown_source_text(markdown: str) -> str:
    """从原始 Markdown 中提取「纯正文」，用于与渲染结果比对。

    剥离规则与 :mod:`sciweaver.rendering.markdown_parser` 保持一一对应：
    凡是解析器会当作语法标记丢弃的东西，这里也丢弃；正文文字一律保留。
    """
    if not markdown:
        return ""
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")

    # 1. 整行级语法（围栏行、表格分隔行、分隔线）
    text = _RE_FENCE_LINE.sub("", text)
    text = _RE_TABLE_RULE.sub("", text)
    text = _RE_HR_LINE.sub("", text)

    # 2. 行首标记（标题、引用、列表、脚注定义、HTML 块）
    text = _RE_HEADING_MARK.sub("", text)
    text = _RE_QUOTE_MARK.sub("", text)
    text = _RE_UL_MARK.sub("", text)
    text = _RE_OL_MARK.sub("", text)
    text = _RE_FOOTNOTE_DEF_LINE.sub("", text)

    # 3. HTML 块：剥离标签，只保留可见文字（与渲染逻辑一致）
    def _strip_html(match: "re.Match[str]") -> str:
        raw = match.group(0)
        pieces = _html_block_text(raw)
        return "\n".join(pieces)

    text = _RE_HTML_LINE.sub(_strip_html, text)

    # 4. 图片与链接（保留可见文字）
    text = _MD_IMAGE.sub(r"\1", text)
    text = _MD_LINK.sub(r"\1", text)

    # 5. 表格竖线
    text = text.replace("|", "")

    # 6. 行内标记（顺序与解析器一致：先双标记，再单标记）
    text = text.replace("**", "").replace("~~", "")
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = _EM_STAR.sub(r"\1", text)
    text = _EM_UNDERSCORE.sub(r"\1", text)

    # 7. 任务列表标记与脚注引用（都是标记，不是正文）
    text = _RE_TASK_MARK.sub("", text)
    text = _RE_FOOTNOTE_REF.sub("", text)

    return text


def _normalize(text: str) -> str:
    """去掉所有空白后比较，规避排版空白差异。"""
    return re.sub(r"\s+", "", text or "")


def verify_fidelity(markdown: str, blocks: Sequence[BlockNode]) -> bool:
    """校验渲染未增删改正文。"""
    source = _normalize(_markdown_source_text(markdown))
    rendered = _normalize(extract_plain_text(blocks))
    return source == rendered


def render_with_check(markdown: str, theme: Optional[Theme] = None) -> str:
    """渲染并做保真校验，不一致直接抛 :class:`RenderError`。"""
    theme = theme or get_theme("academic")
    blocks = parse_markdown(markdown)
    if not verify_fidelity(markdown, blocks):
        raise RenderError("正文保真校验失败：解析结果与原稿文字不一致，已阻止导出。")
    return render_fragment(blocks, theme)
