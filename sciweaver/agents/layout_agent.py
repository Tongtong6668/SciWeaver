"""排版方案生成。

**确定性结构分析**（永远执行）：从 Markdown AST 统计标题层级、段落、列表、
表格、引用、参考文献，给出体裁判断与主题推荐。

**模型建议**（可用时执行）：让模型给出版面建议，模型只决定"怎么排"，
不参与正文改写。

无论哪条路径，**渲染引擎都不会修改正文**。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import LAYOUT_SYSTEM, LAYOUT_USER
from ..rendering.markdown_parser import (
    BlockQuote,
    CodeBlock,
    Heading,
    ListBlock,
    Paragraph,
    Table,
    parse_markdown,
)
from .types import STATUS_NOT_RUN, STATUS_VERIFIED, LayoutPlan

_REFERENCE_HEADING = re.compile(r"参考文献|references|文献列表|资料来源", re.I)
_CITATION_RE = re.compile(r"\[\d{1,3}(?:[,，-]\s*\d{1,3})*\]")


class LayoutPlanner:
    """排版方案生成器。"""

    def __init__(self, client: LLMClient | None = None) -> None:
        self.client = client

    # ------------------------------------------------------------------ #
    def analyze(self, markdown: str) -> Dict[str, Any]:
        """结构分析（确定性）。"""
        blocks = parse_markdown(markdown or "")
        headings = [b for b in blocks if isinstance(b, Heading)]
        paragraphs = [b for b in blocks if isinstance(b, Paragraph)]
        lists = [b for b in blocks if isinstance(b, ListBlock)]
        tables = [b for b in blocks if isinstance(b, Table)]
        quotes = [b for b in blocks if isinstance(b, BlockQuote)]
        codes = [b for b in blocks if isinstance(b, CodeBlock)]

        plain = _plain_text(blocks)
        chars = len(plain)
        citation_hits = len(_CITATION_RE.findall(markdown or ""))
        has_references = any(
            _REFERENCE_HEADING.search(_text_of(h)) for h in headings
        )

        level_counts: Dict[str, int] = {}
        for heading in headings:
            level_counts[f"h{heading.level}"] = level_counts.get(f"h{heading.level}", 0) + 1

        return {
            "char_count": chars,
            "paragraph_count": len(paragraphs),
            "heading_count": len(headings),
            "level_counts": level_counts,
            "list_count": len(lists),
            "table_count": len(tables),
            "quote_count": len(quotes),
            "code_count": len(codes),
            "citation_count": citation_hits,
            "has_reference_section": has_references,
            "avg_paragraph_chars": int(chars / len(paragraphs)) if paragraphs else 0,
        }

    # ------------------------------------------------------------------ #
    def recommend_theme(self, markdown: str) -> tuple[str, str]:
        """推荐主题（确定性规则）。返回 ``(theme_key, 理由)``。"""
        info = self.analyze(markdown)

        if info["table_count"] >= 1 and (info["citation_count"] >= 3 or info["has_reference_section"]):
            return (
                "modern",
                f"正文含 {info['table_count']} 个表格、{info['citation_count']} 处引用标注"
                f"{'及参考文献章节' if info['has_reference_section'] else ''}，"
                "信息密度高，三线表与细发丝线分隔更适合承载结构化数据。",
            )

        heading_count = info["heading_count"]
        if heading_count <= 2 and info["char_count"] >= 1200:
            return (
                "minimal",
                f"全文仅 {heading_count} 个标题、约 {info['char_count']} 字，"
                "属于长段落连续叙述型，弱化色块与线条、只靠字号与留白分层更耐读。",
            )

        if info["heading_count"] >= 4 and info["citation_count"] >= 2:
            return (
                "academic",
                f"含 {info['heading_count']} 个标题与 {info['citation_count']} 处引用，"
                "证据导向明显，深绿竖条式标题能把论证层次标出来。",
            )

        return (
            "academic",
            "以科普讲解为主、证据量中等，采用学术科普版式作为稳妥默认。",
        )

    # ------------------------------------------------------------------ #
    def plan(self, markdown: str) -> LayoutPlan:
        """生成完整排版方案。"""
        info = self.analyze(markdown)
        theme_key, rationale = self.recommend_theme(markdown)
        blocks = self._block_plan(markdown)

        status = STATUS_VERIFIED
        if self.client is not None and not getattr(self.client, "demo", False):
            try:
                messages = [
                    {"role": "system", "content": LAYOUT_SYSTEM},
                    {
                        "role": "user",
                        "content": LAYOUT_USER.format(
                            structure=_format_structure(info)
                        ),
                    },
                ]
                payload = self.client.think_json(messages, temperature=0.1)
            except LLMError:
                payload = None
            if isinstance(payload, dict):
                suggested = str(payload.get("suggested_theme") or "").strip()
                if suggested in {"academic", "minimal", "modern"}:
                    theme_key = suggested
                    rationale = str(payload.get("rationale") or rationale)
                status = STATUS_VERIFIED
            else:
                status = STATUS_NOT_RUN
        else:
            status = STATUS_NOT_RUN

        return LayoutPlan(
            suggested_theme=theme_key,
            lead_paragraph=bool(info["paragraph_count"] > 0),
            rationale=rationale,
            blocks=blocks,
            status=status,
        )

    # ------------------------------------------------------------------ #
    def _block_plan(self, markdown: str) -> List[Dict[str, Any]]:
        """逐块给出排版角色与强调级别（确定性）。"""
        blocks = parse_markdown(markdown or "")
        plan: List[Dict[str, Any]] = []
        in_references = False

        for index, block in enumerate(blocks):
            if isinstance(block, Heading):
                text = _text_of(block)
                in_references = bool(_REFERENCE_HEADING.search(text))
                if index == 0 and block.level == 1:
                    role, emphasis, spacing = "标题", "strong", "loose"
                elif in_references:
                    role, emphasis, spacing = "参考文献", "quiet", "tight"
                elif block.level <= 2:
                    role, emphasis, spacing = "小标题", "strong", "loose"
                else:
                    role, emphasis, spacing = "小标题", "normal", "normal"
            elif isinstance(block, Paragraph):
                if in_references:
                    role, emphasis, spacing = "参考文献", "quiet", "tight"
                elif index == 1:
                    role, emphasis, spacing = "导语", "normal", "normal"
                else:
                    role, emphasis, spacing = "正文", "normal", "normal"
            elif isinstance(block, ListBlock):
                role, emphasis, spacing = "要点列表", "normal", "normal"
            elif isinstance(block, Table):
                role, emphasis, spacing = "数据表格", "strong", "normal"
            elif isinstance(block, BlockQuote):
                role, emphasis, spacing = "引用", "quiet", "normal"
            elif isinstance(block, CodeBlock):
                role, emphasis, spacing = "数据表格", "quiet", "normal"
            else:
                role, emphasis, spacing = "正文", "normal", "normal"

            plan.append(
                {
                    "index": index,
                    "role": role,
                    "emphasis": emphasis,
                    "spacing": spacing,
                }
            )
        return plan


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #


def _text_of(block: Any) -> str:
    pieces: List[str] = []
    for node in getattr(block, "children", []) or []:
        text = getattr(node, "text", None)
        if isinstance(text, str):
            pieces.append(text)
            continue
        for child in getattr(node, "children", []) or []:
            child_text = getattr(child, "text", None)
            if isinstance(child_text, str):
                pieces.append(child_text)
    return "".join(pieces)


def _plain_text(blocks: List[Any]) -> str:
    from ..rendering.engine import extract_plain_text

    return extract_plain_text(blocks)


def _format_structure(info: Dict[str, Any]) -> str:
    return "\n".join(
        [
            f"总字数：{info['char_count']}",
            f"标题数：{info['heading_count']}（层级分布 {info['level_counts']}）",
            f"段落数：{info['paragraph_count']}，平均段长 {info['avg_paragraph_chars']} 字",
            f"列表 {info['list_count']} 个 / 表格 {info['table_count']} 个 / "
            f"引用 {info['quote_count']} 个 / 代码块 {info['code_count']} 个",
            f"引用标注 {info['citation_count']} 处，"
            f"{'含' if info['has_reference_section'] else '不含'}参考文献章节",
        ]
    )
