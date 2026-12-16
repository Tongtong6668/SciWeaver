"""稿件导入：粘贴文本 / Markdown / TXT / Word(.docx)。

统一转换成 Markdown 文本，交给排版引擎处理。
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt", ".text", ".docx"}


@dataclass
class IngestResult:
    """导入结果。"""

    ok: bool
    markdown: str = ""
    source_name: str = ""
    source_type: str = ""
    note: str = ""
    stats: Dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.stats is None:
            self.stats = {}


def ingest_text(text: str, *, source_name: str = "粘贴内容") -> IngestResult:
    text = (text or "").strip()
    if not text:
        return IngestResult(ok=False, source_name=source_name, note="内容为空")
    normalized = _normalize_newlines(text)
    return IngestResult(
        ok=True,
        markdown=normalized,
        source_name=source_name,
        source_type="text",
        stats={"char_count": len(normalized), "line_count": normalized.count("\n") + 1},
    )


def ingest_file(filename: str, payload: bytes) -> IngestResult:
    """按扩展名导入文件。"""
    name = filename or ""
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if suffix not in SUPPORTED_SUFFIXES:
        return IngestResult(
            ok=False,
            source_name=name,
            note=f"不支持的文件类型 {suffix or '(无扩展名)'}，仅支持 {', '.join(sorted(SUPPORTED_SUFFIXES))}",
        )

    try:
        if suffix == ".docx":
            markdown, note = _docx_to_markdown(payload)
            source_type = "docx"
        else:
            for encoding in ("utf-8", "utf-8-sig", "gbk", "cp1252"):
                try:
                    markdown = payload.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                return IngestResult(
                    ok=False, source_name=name, note="无法解码文件（既不是 UTF-8 也不是 GBK）"
                )
            markdown = _normalize_newlines(markdown)
            note = ""
            source_type = "markdown" if suffix in {".md", ".markdown"} else "text"
    except Exception as exc:  # noqa: BLE001
        return IngestResult(ok=False, source_name=name, note=f"导入失败：{exc}")

    if not markdown.strip():
        return IngestResult(ok=False, source_name=name, note="文件内容为空")

    return IngestResult(
        ok=True,
        markdown=markdown,
        source_name=name,
        source_type=source_type,
        note=note,
        stats={"char_count": len(markdown), "line_count": markdown.count("\n") + 1},
    )


# --------------------------------------------------------------------------- #
# Word 转换
# --------------------------------------------------------------------------- #

_HEADING_STYLE = re.compile(r"^heading\s*(\d)$", re.I)


def _docx_to_markdown(payload: bytes) -> tuple[str, str]:
    """把 docx 转成 Markdown（尽力而为，保留标题层级与加粗）。

    **必须按文档中的原始顺序输出**：段落与表格是交错的，
    把表格统一堆到文末会让正文与表格的对应关系彻底错乱——
    这是排版环节最不能接受的错误（内容顺序变了 = 稿件被改写）。
    """
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 python-docx，无法导入 Word 文件") from exc

    document = Document(io.BytesIO(payload))
    lines: list[str] = []
    table_count = 0

    # 按 body 中的真实顺序遍历段落与表格
    body = document.element.body
    para_index = 0
    table_index = 0
    paragraphs = list(document.paragraphs)
    tables = list(document.tables)

    # 自适应标题层级：文档里若存在 Title 样式，它是文章大标题，
    # 此时 Heading 1/2/3 依次降为二级/三级/四级；否则 Heading N 就是第 N 级。
    has_title_style = any(
        ((p.style.name if p.style else "") or "").lower() in {"title", "标题"}
        for p in paragraphs
    )
    offset = 1 if has_title_style else 0

    for child in body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            if para_index >= len(paragraphs):
                break
            paragraph = paragraphs[para_index]
            para_index += 1
            lines.extend(_paragraph_to_markdown(paragraph, offset=offset))
        elif tag == "tbl":
            if table_index >= len(tables):
                break
            table = tables[table_index]
            table_index += 1
            table_count += 1
            rows = [
                [" ".join(cell.text.split()) for cell in row.cells] for row in table.rows
            ]
            if not rows:
                continue
            header = rows[0]
            lines.append("")
            lines.append("| " + " | ".join(header) + " |")
            lines.append("| " + " | ".join("---" for _ in header) + " |")
            for row in rows[1:]:
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")

    markdown = "\n".join(lines).strip()
    note = ""
    if table_count:
        note = f"文档中的 {table_count} 个表格已按原位置转为 Markdown 表格。"
    return markdown, note


def _paragraph_to_markdown(paragraph, *, offset: int = 0) -> list[str]:
    """把一个 Word 段落转成 Markdown 行。"""
    text = paragraph.text.strip()
    if not text:
        return [""]

    style_name = (paragraph.style.name if paragraph.style else "") or ""
    heading_match = _HEADING_STYLE.match(style_name)
    lowered = style_name.lower()

    if lowered in {"title", "标题"}:
        return [f"# {text}"]
    if heading_match:
        level = min(6, int(heading_match.group(1)) + offset)
        return [f"{'#' * level} {text}"]
    if lowered.startswith("list") or lowered in {"列表段落"}:
        return [f"- {text}"]
    if lowered.startswith("quote") or lowered in {"引用"}:
        return [f"> {text}"]
    if lowered.startswith("caption") or lowered in {"题注"}:
        return [f"*{text}*"]
    return [_runs_to_markdown(paragraph)]


def _runs_to_markdown(paragraph) -> str:
    """把段落里的加粗/斜体 run 转成行内标记。"""
    pieces = []
    for run in paragraph.runs:
        text = run.text
        if not text:
            continue
        if run.bold and text.strip():
            pieces.append(f"**{text.strip()}**")
        elif run.italic and text.strip():
            pieces.append(f"*{text.strip()}*")
        else:
            pieces.append(text)
    result = "".join(pieces).strip()
    return result or paragraph.text.strip()


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()
