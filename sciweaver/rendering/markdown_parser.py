"""Markdown → 结构化 AST（确定性解析，无模型参与）。

只实现公众号写作真正会用到的语法子集，保证行为可预测：

* ATX 标题 ``#`` ~ ``######``
* 段落（支持 CJK 换行合并：中文之间换行不插入空格）
* 引用块 ``>``
* 有序 / 无序列表（含多级嵌套）
* 任务列表 ``- [ ]`` / ``- [x]``
* 围栏代码块 ``` / ~~~
* GFM 管道表格
* 分隔线 ``---``
* 脚注：``[^1]`` 引用 + ``[^1]: 定义``
* HTML 块（标签会被剥离，只保留可见文字）
* 行内：粗体 ``**``、斜体 ``*`` / ``_``、删除线 ``~~``、行内代码、链接、图片、硬换行

解析结果与渲染彻底解耦，便于单测与后续扩展（例如从 AST 直接产出排版方案）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Union

# --------------------------------------------------------------------------- #
# 节点定义
# --------------------------------------------------------------------------- #


@dataclass
class Text:
    """纯文本。"""

    text: str


@dataclass
class Strong:
    children: List["InlineNode"] = field(default_factory=list)


@dataclass
class Emphasis:
    children: List["InlineNode"] = field(default_factory=list)


@dataclass
class Strikethrough:
    children: List["InlineNode"] = field(default_factory=list)


@dataclass
class InlineCode:
    text: str


@dataclass
class Link:
    children: List["InlineNode"] = field(default_factory=list)
    url: str = ""
    title: str = ""


@dataclass
class Image:
    url: str = ""
    alt: str = ""
    title: str = ""


@dataclass
class HardBreak:
    pass


@dataclass
class FootnoteRef:
    """脚注引用（``[^1]``）。"""

    label: str = ""


InlineNode = Union[
    Text, Strong, Emphasis, Strikethrough, InlineCode, Link, Image, HardBreak, FootnoteRef
]


@dataclass
class Heading:
    level: int = 1
    children: List[InlineNode] = field(default_factory=list)


@dataclass
class Paragraph:
    children: List[InlineNode] = field(default_factory=list)


@dataclass
class BlockQuote:
    children: List["BlockNode"] = field(default_factory=list)


@dataclass
class ListItem:
    children: List["BlockNode"] = field(default_factory=list)
    #: 任务列表状态：``True`` 已完成 / ``False`` 未完成 / ``None`` 普通列表
    checked: Optional[bool] = None


@dataclass
class ListBlock:
    ordered: bool = False
    items: List[ListItem] = field(default_factory=list)
    start: int = 1


@dataclass
class CodeBlock:
    code: str = ""
    lang: str = ""


@dataclass
class Table:
    header: List[List[InlineNode]] = field(default_factory=list)
    rows: List[List[List[InlineNode]]] = field(default_factory=list)
    aligns: List[str] = field(default_factory=list)


@dataclass
class ThematicBreak:
    pass


@dataclass
class FootnoteDefinition:
    """脚注定义（``[^1]: 说明``）。"""

    label: str = ""
    children: List[InlineNode] = field(default_factory=list)


@dataclass
class HtmlBlock:
    """原始 HTML 块。

    公众号编辑器不支持大部分 HTML，因此渲染时**剥离标签只保留可见文字**，
    纯 ``<img>`` 块则转成图片。这样既不丢内容，也不会把任意 HTML 带进产物。
    """

    raw: str = ""


BlockNode = Union[
    Heading, Paragraph, BlockQuote, ListBlock, CodeBlock, Table, ThematicBreak,
    FootnoteDefinition, HtmlBlock,
]


# --------------------------------------------------------------------------- #
# 行内解析
# --------------------------------------------------------------------------- #

_INLINE_RE = re.compile(
    r"(?P<code>`[^`\n]+`)"
    r"|(?P<image>!\[(?P<alt>[^\]\n]*)\]\((?P<isrc>[^)\s]+)(?:\s+\"(?P<ititle>[^\"]*)\")?\))"
    r"|(?P<link>\[(?P<ltext>[^\]\n]*)\]\((?P<lurl>[^)\s]+)(?:\s+\"(?P<ltitle>[^\"]*)\")?\))"
    r"|(?P<footnote>\[\^(?P<flabel>[^\]\n]+)\])"
    r"|(?P<strong>\*\*(?P<sbody>[^\n]+?)\*\*)"
    r"|(?P<strike>~~(?P<kbody>[^\n]+?)~~)"
    r"|(?P<em>(?<![A-Za-z0-9_*])\*(?P<ebody>[^*\n]+)\*(?![A-Za-z0-9_*]))"
    r"|(?P<uem>(?<![A-Za-z0-9_])_(?P<ubody>[^_\n]+)_(?![A-Za-z0-9_]))"
    r"|(?P<br><br\s*/?>)",
    re.S,
)


def parse_inline(text: str) -> List[InlineNode]:
    """把一段行内 Markdown 解析成节点列表。"""
    if not text:
        return []

    nodes: List[InlineNode] = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > pos:
            nodes.append(Text(text[pos : match.start()]))
        pos = match.end()

        if match.group("code") is not None:
            nodes.append(InlineCode(match.group("code")[1:-1]))
        elif match.group("image") is not None:
            nodes.append(
                Image(
                    url=match.group("isrc") or "",
                    alt=match.group("alt") or "",
                    title=match.group("ititle") or "",
                )
            )
        elif match.group("link") is not None:
            nodes.append(
                Link(
                    children=parse_inline(match.group("ltext") or ""),
                    url=match.group("lurl") or "",
                    title=match.group("ltitle") or "",
                )
            )
        elif match.group("footnote") is not None:
            nodes.append(FootnoteRef(label=(match.group("flabel") or "").strip()))
        elif match.group("strong") is not None:
            nodes.append(Strong(children=parse_inline(match.group("sbody") or "")))
        elif match.group("strike") is not None:
            nodes.append(Strikethrough(children=parse_inline(match.group("kbody") or "")))
        elif match.group("em") is not None:
            nodes.append(Emphasis(children=parse_inline(match.group("ebody") or "")))
        elif match.group("uem") is not None:
            nodes.append(Emphasis(children=parse_inline(match.group("ubody") or "")))
        elif match.group("br") is not None:
            nodes.append(HardBreak())

    if pos < len(text):
        nodes.append(Text(text[pos:]))
    return nodes


# --------------------------------------------------------------------------- #
# 块级解析
# --------------------------------------------------------------------------- #

_FENCE_RE = re.compile(r"^(?P<indent>\s{0,3})(?P<fence>`{3,}|~{3,})\s*(?P<lang>[^\s`]*)\s*$")
_HEADING_RE = re.compile(r"^\s{0,3}(?P<hashes>#{1,6})\s+(?P<text>.+?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
_UL_RE = re.compile(r"^(?P<indent>\s*)(?P<marker>[-*+])\s+(?P<content>.*)$")
_OL_RE = re.compile(r"^(?P<indent>\s*)(?P<marker>\d{1,9}[.)])\s+(?P<content>.*)$")
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?(?P<content>.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
#: 脚注定义：``[^label]: 正文``
_FOOTNOTE_DEF_RE = re.compile(r"^\s{0,3}\[\^(?P<label>[^\]\n]+)\]:\s*(?P<content>.*)$")
#: HTML 块起始：以标签开头的行
_HTML_BLOCK_START_RE = re.compile(r"^\s{0,3}</?[A-Za-z][A-Za-z0-9-]*(\s|/|>|$)")
#: 任务列表标记
_TASK_MARK_RE = re.compile(r"^\[(?P<state>[ xX])\]\s+(?P<rest>.*)$")


def _is_cjk(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
    )


def _join_lines(lines: Sequence[str]) -> str:
    """合并段落内的多行。

    中文之间换行不补空格（符合中文排版习惯），中西文之间补一个空格。
    """
    out = ""
    for raw in lines:
        piece = raw.strip()
        if not piece:
            continue
        if not out:
            out = piece
            continue
        if _is_cjk(out[-1]) and _is_cjk(piece[0]):
            out += piece
        else:
            out += " " + piece
    return out


def _split_table_row(line: str) -> List[str]:
    """拆分管道表格的一行。"""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    cells: List[str] = []
    buf = ""
    escaped = False
    for ch in stripped:
        if escaped:
            buf += ch
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "|":
            cells.append(buf.strip())
            buf = ""
            continue
        buf += ch
    cells.append(buf.strip())
    return cells


def _parse_blocks(lines: Sequence[str]) -> List[BlockNode]:
    """递归解析块级结构。"""
    blocks: List[BlockNode] = []
    i = 0
    total = len(lines)

    while i < total:
        line = lines[i]

        if not line.strip():
            i += 1
            continue

        # ---- 围栏代码块 ------------------------------------------------ #
        fence = _FENCE_RE.match(line)
        if fence:
            marker = fence.group("fence")[0]
            lang = fence.group("lang") or ""
            body: List[str] = []
            i += 1
            while i < total:
                closing = _FENCE_RE.match(lines[i])
                if closing and closing.group("fence")[0] == marker:
                    i += 1
                    break
                body.append(lines[i])
                i += 1
            blocks.append(CodeBlock(code="\n".join(body), lang=lang))
            continue

        # ---- 分隔线 ---------------------------------------------------- #
        if _HR_RE.match(line):
            blocks.append(ThematicBreak())
            i += 1
            continue

        # ---- 标题 ------------------------------------------------------ #
        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group("hashes"))
            blocks.append(Heading(level=level, children=parse_inline(heading.group("text"))))
            i += 1
            continue

        # ---- 引用块 ---------------------------------------------------- #
        if _QUOTE_RE.match(line):
            inner: List[str] = []
            while i < total:
                m = _QUOTE_RE.match(lines[i])
                if m is None:
                    # 空行后若仍是引用则继续，否则收尾
                    if not lines[i].strip() and i + 1 < total and _QUOTE_RE.match(lines[i + 1]):
                        inner.append("")
                        i += 1
                        continue
                    break
                inner.append(m.group("content"))
                i += 1
            blocks.append(BlockQuote(children=_parse_blocks(inner)))
            continue

        # ---- 脚注定义 -------------------------------------------------- #
        footnote_def = _FOOTNOTE_DEF_RE.match(line)
        if footnote_def:
            label = (footnote_def.group("label") or "").strip()
            content = footnote_def.group("content") or ""
            # 脚注正文可能跨行（续行缩进），一并收集
            i += 1
            while i < total:
                nxt = lines[i]
                if not nxt.strip():
                    break
                if _FOOTNOTE_DEF_RE.match(nxt) or _HEADING_RE.match(nxt):
                    break
                if len(nxt) - len(nxt.lstrip()) >= 2:
                    content = (content + " " + nxt.strip()).strip()
                    i += 1
                    continue
                break
            blocks.append(
                FootnoteDefinition(
                    label=label, children=parse_inline(content)
                )
            )
            continue

        # ---- HTML 块 ---------------------------------------------------- #
        if _HTML_BLOCK_START_RE.match(line):
            raw_lines: List[str] = []
            while i < total and lines[i].strip():
                raw_lines.append(lines[i])
                i += 1
            blocks.append(HtmlBlock(raw="\n".join(raw_lines)))
            continue

        # ---- 表格 ------------------------------------------------------ #
        if "|" in line and i + 1 < total and _TABLE_SEP_RE.match(lines[i + 1]) and "|" in lines[i + 1]:
            header_cells = _split_table_row(line)
            align_cells = _split_table_row(lines[i + 1])
            aligns: List[str] = []
            for cell in align_cells:
                cell = cell.strip()
                if cell.startswith(":") and cell.endswith(":"):
                    aligns.append("center")
                elif cell.endswith(":"):
                    aligns.append("right")
                else:
                    aligns.append("left")
            while len(aligns) < len(header_cells):
                aligns.append("left")
            aligns = aligns[: len(header_cells)]

            i += 2
            rows: List[List[List[InlineNode]]] = []
            while i < total and "|" in lines[i] and lines[i].strip():
                cells = _split_table_row(lines[i])
                while len(cells) < len(header_cells):
                    cells.append("")
                rows.append([parse_inline(c) for c in cells[: len(header_cells)]])
                i += 1
            blocks.append(
                Table(
                    header=[parse_inline(c) for c in header_cells],
                    rows=rows,
                    aligns=aligns,
                )
            )
            continue

        # ---- 列表 ------------------------------------------------------ #
        if _UL_RE.match(line) or _OL_RE.match(line):
            list_block, i = _parse_list(lines, i)
            if list_block is not None:
                blocks.append(list_block)
                continue

        # ---- 段落 ------------------------------------------------------ #
        buf: List[str] = []
        while i < total:
            cur = lines[i]
            if not cur.strip():
                break
            if (
                _HEADING_RE.match(cur)
                or _FENCE_RE.match(cur)
                or _HR_RE.match(cur)
                or _QUOTE_RE.match(cur)
                or _UL_RE.match(cur)
                or _OL_RE.match(cur)
                or _FOOTNOTE_DEF_RE.match(cur)
                or _HTML_BLOCK_START_RE.match(cur)
            ):
                break
            if (
                "|" in cur
                and i + 1 < total
                and _TABLE_SEP_RE.match(lines[i + 1])
                and "|" in lines[i + 1]
            ):
                break
            buf.append(cur)
            i += 1
        if buf:
            blocks.append(Paragraph(children=parse_inline(_join_lines(buf))))

    return blocks


def _parse_list(lines: Sequence[str], start: int) -> tuple[Optional[ListBlock], int]:
    """解析列表（支持多级嵌套）。"""
    first = _UL_RE.match(lines[start]) or _OL_RE.match(lines[start])
    if first is None:
        return None, start

    ordered = _OL_RE.match(lines[start]) is not None
    base_indent = len(first.group("indent"))
    items: List[ListItem] = []
    i = start
    total = len(lines)

    while i < total:
        line = lines[i]
        ul = _UL_RE.match(line)
        ol = _OL_RE.match(line)
        m = ul or ol
        if m is None:
            break

        indent = len(m.group("indent"))
        if indent < base_indent:
            break
        if indent > base_indent:
            # 理论上不会走到这里（嵌套已在 item 内部消费）
            break

        this_ordered = ol is not None
        if this_ordered != ordered:
            break

        marker_width = len(m.group("marker")) + 1
        content = m.group("content")
        #: 任务列表：``- [ ]`` / ``- [x]``
        checked: Optional[bool] = None
        task_match = _TASK_MARK_RE.match(content) if not this_ordered else None
        if task_match:
            checked = task_match.group("state").lower() == "x"
            content = task_match.group("rest")
        item_lines: List[str] = [content]
        i += 1

        # 收集属于该 item 的后续行（更深的缩进 / 空行 + 更深缩进）
        while i < total:
            nxt = lines[i]
            if not nxt.strip():
                # 空行：若下一行仍是更深缩进则保留，否则结束该 item
                j = i
                while j < total and not lines[j].strip():
                    j += 1
                if j < total:
                    nxt_indent = len(lines[j]) - len(lines[j].lstrip())
                    if nxt_indent >= base_indent + marker_width:
                        item_lines.append("")
                        i += 1
                        continue
                break

            nxt_indent = len(nxt) - len(nxt.lstrip())
            if nxt_indent >= base_indent + marker_width:
                item_lines.append(nxt[base_indent + marker_width :])
                i += 1
                continue
            if nxt_indent >= base_indent and (_UL_RE.match(nxt) or _OL_RE.match(nxt)):
                # 同级新条目
                break
            # 懒续行（段落延续）
            item_lines.append(nxt.strip())
            i += 1

        children = _parse_blocks(item_lines)
        if not children:
            children = [Paragraph(children=parse_inline(content))]
        items.append(ListItem(children=children, checked=checked))

    if not items:
        return None, start

    start_num = 1
    m_ol = _OL_RE.match(lines[start])
    if m_ol:
        try:
            start_num = int(re.sub(r"[.)]$", "", m_ol.group("marker")))
        except ValueError:
            start_num = 1

    return ListBlock(ordered=ordered, items=items, start=start_num), i


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #


def parse_markdown(markdown: str) -> List[BlockNode]:
    """把 Markdown 文本解析为块级 AST。"""
    if not markdown:
        return []
    normalized = markdown.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return _parse_blocks(normalized.split("\n"))
