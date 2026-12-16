"""AI 语义排版与配图规划。

对应任务书 4.3 / 4.4。

**核心原则（不可妥协）**：

* **只做建议，不改正文**——本模块输出的是"排版方案"，不是改写后的稿子。
  文字或标题的调整一律作为**独立修改建议**交用户确认，绝不自动落到正文。
* **渲染与决策分离**——语义识别与视觉决策由本模块产出；
  最终 HTML 由 doocs/md 官方引擎确定性渲染。
  同一个 Markdown + 同一套参数 → 同样的 HTML。
* **不编造**——配图建议只描述"该配什么图"，不虚构图片来源；
  没有用户提供的图片就标记为待补，不假装已经有了。

三条能力线：

1. :class:`SemanticLayoutAgent` —— 识别段落语义角色，产出逐块排版指令；
2. :func:`plan_illustrations` —— 产出结构化配图建议；
3. :class:`LayoutSuggestionAgent` —— 有模型时补充视觉设计建议；
   无模型时只跑确定性部分，所有结论标注三类状态之一。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import (
    SEMANTIC_LAYOUT_SYSTEM,
    SEMANTIC_LAYOUT_USER,
    ILLUSTRATION_SYSTEM,
    ILLUSTRATION_USER,
)
from ..rendering.markdown_parser import (
    BlockQuote,
    CodeBlock,
    Heading,
    ListBlock,
    ListItem,
    Paragraph,
    Table,
    parse_markdown,
)
from .types import STATUS_NOT_RUN, STATUS_VERIFIED

# --------------------------------------------------------------------------- #
# 语义角色
# --------------------------------------------------------------------------- #

ROLE_MAIN_TITLE = "main_title"
ROLE_LEAD = "lead"
ROLE_H2 = "section_heading"
ROLE_H3 = "subsection_heading"
ROLE_EXPLANATION = "science_explanation"
ROLE_KEY_CONCLUSION = "key_conclusion"
ROLE_RISK_WARNING = "risk_warning"
ROLE_DATA_RESULT = "data_result"
ROLE_QUOTE = "quotation"
ROLE_FIGURE = "figure"
ROLE_REFERENCE = "reference"
ROLE_CLOSING = "closing"
ROLE_BODY = "body"
ROLE_POINT_LIST = "point_list"

#: 语义角色 → 中文名（UI 用）
ROLE_LABELS: Dict[str, str] = {
    ROLE_MAIN_TITLE: "主标题",
    ROLE_LEAD: "导语",
    ROLE_H2: "一级小标题",
    ROLE_H3: "二级小标题",
    ROLE_EXPLANATION: "科学解释段落",
    ROLE_KEY_CONCLUSION: "重点科学结论",
    ROLE_RISK_WARNING: "风险提示",
    ROLE_DATA_RESULT: "数据及研究结果",
    ROLE_QUOTE: "引用内容",
    ROLE_FIGURE: "图表",
    ROLE_REFERENCE: "参考文献",
    ROLE_CLOSING: "文章结尾",
    ROLE_BODY: "正文",
    ROLE_POINT_LIST: "要点清单",
}

#: 强调级别
EMPHASIS_NONE = "none"
EMPHASIS_NORMAL = "normal"
EMPHASIS_STRONG = "strong"
EMPHASIS_QUIET = "quiet"

#: 间距密度
SPACING_TIGHT = "tight"
SPACING_NORMAL = "normal"
SPACING_LOOSE = "loose"

#: 视觉处理方式
VISUAL_PLAIN = "plain"
VISUAL_ACCENT = "accent"
VISUAL_CALLOUT = "callout"
VISUAL_DATA_FOCUS = "data_focus"
VISUAL_QUIET = "quiet"

#: 每种语义角色的默认视觉处理（确定性基线，无模型也能用）
ROLE_VISUAL_DEFAULTS: Dict[str, str] = {
    ROLE_MAIN_TITLE: VISUAL_PLAIN,
    ROLE_LEAD: VISUAL_PLAIN,
    ROLE_H2: VISUAL_ACCENT,
    ROLE_H3: VISUAL_PLAIN,
    ROLE_EXPLANATION: VISUAL_PLAIN,
    ROLE_KEY_CONCLUSION: VISUAL_ACCENT,
    ROLE_RISK_WARNING: VISUAL_CALLOUT,
    ROLE_DATA_RESULT: VISUAL_DATA_FOCUS,
    ROLE_QUOTE: VISUAL_QUIET,
    ROLE_FIGURE: VISUAL_PLAIN,
    ROLE_REFERENCE: VISUAL_QUIET,
    ROLE_CLOSING: VISUAL_PLAIN,
    ROLE_BODY: VISUAL_PLAIN,
    ROLE_POINT_LIST: VISUAL_PLAIN,
}

#: 每种语义角色的默认间距
ROLE_SPACING_DEFAULTS: Dict[str, str] = {
    ROLE_MAIN_TITLE: SPACING_LOOSE,
    ROLE_LEAD: SPACING_NORMAL,
    ROLE_H2: SPACING_LOOSE,
    ROLE_H3: SPACING_NORMAL,
    ROLE_EXPLANATION: SPACING_NORMAL,
    ROLE_KEY_CONCLUSION: SPACING_LOOSE,
    ROLE_RISK_WARNING: SPACING_LOOSE,
    ROLE_DATA_RESULT: SPACING_NORMAL,
    ROLE_QUOTE: SPACING_NORMAL,
    ROLE_FIGURE: SPACING_LOOSE,
    ROLE_REFERENCE: SPACING_TIGHT,
    ROLE_CLOSING: SPACING_LOOSE,
    ROLE_BODY: SPACING_NORMAL,
    ROLE_POINT_LIST: SPACING_NORMAL,
}

#: 每种语义角色的默认强调级别
ROLE_EMPHASIS_DEFAULTS: Dict[str, str] = {
    ROLE_MAIN_TITLE: EMPHASIS_STRONG,
    ROLE_LEAD: EMPHASIS_NORMAL,
    ROLE_H2: EMPHASIS_STRONG,
    ROLE_H3: EMPHASIS_NORMAL,
    ROLE_EXPLANATION: EMPHASIS_NORMAL,
    ROLE_KEY_CONCLUSION: EMPHASIS_STRONG,
    ROLE_RISK_WARNING: EMPHASIS_STRONG,
    ROLE_DATA_RESULT: EMPHASIS_NORMAL,
    ROLE_QUOTE: EMPHASIS_QUIET,
    ROLE_FIGURE: EMPHASIS_NONE,
    ROLE_REFERENCE: EMPHASIS_QUIET,
    ROLE_CLOSING: EMPHASIS_NORMAL,
    ROLE_BODY: EMPHASIS_NORMAL,
    ROLE_POINT_LIST: EMPHASIS_NORMAL,
}


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #


@dataclass
class BlockLayout:
    """单个块���排版指令。"""

    index: int
    role: str
    text: str = ""
    emphasis: str = EMPHASIS_NORMAL
    spacing: str = SPACING_NORMAL
    visual: str = VISUAL_PLAIN
    #: 是否建议插入留白（段落前后额外空隙）
    whitespace: bool = False
    #: 是否建议此处配图
    needs_figure: bool = False
    #: 判定该角色的依据（人可读）
    reason: str = ""
    #: 置信度 0~1——确定性规则给出的是启发式判断
    confidence: float = 0.5
    list_info: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "role": self.role,
            "role_label": ROLE_LABELS.get(self.role, self.role),
            "text": self.text,
            "emphasis": self.emphasis,
            "spacing": self.spacing,
            "visual": self.visual,
            "whitespace": self.whitespace,
            "needs_figure": self.needs_figure,
            "reason": self.reason,
            "confidence": round(self.confidence, 2),
            "list_info": self.list_info,
        }


@dataclass
class SemanticLayoutPlan:
    """整篇的结构化排版方案。"""

    blocks: List[BlockLayout] = field(default_factory=list)
    #: 整体节奏建议——段落之间的疏密安排
    rhythm: str = ""
    #: 阅读动线建议
    reading_path: str = ""
    #: 待用户确认的文字修改建议（**绝不自动应用**）
    text_edits: List[Dict[str, Any]] = field(default_factory=list)
    #: 已运行 / 理论推断 / 未运行
    status: str = STATUS_VERIFIED
    #: 用了模型吗
    model_used: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "blocks": [b.to_dict() for b in self.blocks],
            "rhythm": self.rhythm,
            "reading_path": self.reading_path,
            "text_edits": self.text_edits,
            "status": self.status,
            "model_used": self.model_used,
        }


# --------------------------------------------------------------------------- #
# 语义识别规则
# --------------------------------------------------------------------------- #

_REFERENCE_HEADING = re.compile(r"参考文献|references|文献列表|资料来源|延伸阅读", re.I)

#: 风险提示段落的信号词
_RISK_PATTERNS = [
    re.compile(r"风险|危害|危险|致癌|致病变异|有害|致畸|致癌性|刺激|中毒"),
    re.compile(r"请勿|避免|不要|禁止|远离|防护|佩戴|通风|减少接触|停止接触"),
    re.compile(r"症状|就诊|就医|急诊|咨询医生|专业意见"),
]

#: 重点科学结论段落
_CONCLUSION_PATTERNS = [
    re.compile(r"结论|因此|所以|综上|证实|证明|表明|证据(表明|显示|提示)|研究(显示|发现|证实)"),
    re.compile(r"一级致癌|1\s*类|Group\s*1|指南|共识|标准"),
    re.compile(r"关键|核心|重要|必须|需要强调|特别提醒|注意"),
]

#: 数据 / 研究结果段落
_DATA_PATTERNS = [
    re.compile(r"\d+(\.\d+)?\s*(%|％|倍|mg|μg|ug|ng|ppm|pg|IU|kJ|kcal|mmol|μmol)"),
    re.compile(r"(OR|RR|HR|CI|P\s*[=<>]|p\s*[=<>]|95%CI|置信区间|效应量|风险比|优势比)"),
    re.compile(r"(队列|病例对照|横断面|荟萃分析|meta|RCT|随机对照|样本量|n\s*=\s*\d+)"),
    re.compile(r"(显著|统计学意义|P\s*[=<]\s*0?\.\d+|\d{2,}\s*例)"),
]

#: 文章结尾信号
_CLOSING_PATTERNS = [
    re.compile(r"结语|写在最后|最后想说|小结|总结|结束语|后记|愿你|希望这篇"),
]

#: 图片 / 图表占位
_FIGURE_PATTERN = re.compile(r"^\s*!\[.*\]\(.*\)\s*$|^\s*!\[\[.*\]\]\s*$")


def _text_of(block: Any) -> str:
    """取块内纯文本。"""
    if isinstance(block, ListBlock):
        rows = []
        for number, item in enumerate(block.items, block.start):
            marker = f"{number}. " if block.ordered else "- "
            rows.append(marker + _text_of(item).replace("\n", "\n   "))
        return "\n".join(rows)
    if hasattr(block, "text"):
        return block.text
    separator = "\n" if isinstance(block, (ListItem, BlockQuote)) else ""
    return separator.join(_text_of(child) for child in getattr(block, "children", []))


def _list_depth(block):
    return 1 + max((_list_depth(child) for item in block.items for child in item.children
                    if isinstance(child, ListBlock)), default=0)


def _matches_any(text: str, patterns: List[re.Pattern]) -> int:
    """返回命中的模式数量（用于加权判定）。"""
    return sum(1 for p in patterns if p.search(text))


def _classify_paragraph(
    text: str,
    *,
    index: int,
    is_lead: bool,
    in_references: bool,
) -> Tuple[str, str, float]:
    """判定段落的语义角色。返回 ``(角色, 依据, 置信度)``。"""
    if not text:
        return ROLE_BODY, "空段落", 0.9
    if in_references:
        return ROLE_REFERENCE, "位于参考文献章节内", 0.95
    if is_lead:
        return ROLE_LEAD, "正文首段，承担导语职能", 0.8

    risk = _matches_any(text, _RISK_PATTERNS)
    conclusion = _matches_any(text, _CONCLUSION_PATTERNS)
    data = _matches_any(text, _DATA_PATTERNS)

    # 风险与结论冲突时，风险优先——风险提示需要更强的视觉警示
    if risk >= 2:
        return ROLE_RISK_WARNING, "同时命中风险与防护类表述", 0.75
    if risk == 1 and conclusion == 0:
        return ROLE_RISK_WARNING, "命中风险/防护类表述", 0.62
    if conclusion >= 2:
        return ROLE_KEY_CONCLUSION, "同时命中结论类与权威性表述", 0.78
    if conclusion == 1 and data >= 1:
        return ROLE_KEY_CONCLUSION, "含权威性结论并带数据支撑", 0.68
    if conclusion == 1:
        return ROLE_KEY_CONCLUSION, "命中结论类表述", 0.6
    if data >= 2:
        return ROLE_DATA_RESULT, "命中多项数据/研究设计特征", 0.75
    if data == 1:
        return ROLE_DATA_RESULT, "命中数据/统计指标特征", 0.6
    if _matches_any(text, _CLOSING_PATTERNS):
        return ROLE_CLOSING, "命中结语类表述", 0.7
    return ROLE_EXPLANATION, "一般说明性段落", 0.55


# --------------------------------------------------------------------------- #
# 智能体
# --------------------------------------------------------------------------- #


class SemanticLayoutAgent:
    """语义排版规划器。

    确定性路径**永远可用**——不依赖模型也能给出逐块排版指令。
    有模型时额外补充"阅读动线"与"节奏"判断，并在**不改写正文**的前提下
    产出文字修改建议。
    """

    def __init__(self, client: LLMClient | None = None) -> None:
        self.client = client

    # ------------------------------------------------------------------ #

    @property
    def model_ready(self) -> bool:
        """模型是否真的可用（演示客户端不算）。"""
        return self.client is not None and not getattr(self.client, "demo", False)

    # ------------------------------------------------------------------ #

    def plan(self, markdown: str, *, reference: str = "") -> SemanticLayoutPlan:
        """生成语义排版方案。"""
        blocks = parse_markdown(markdown or "")
        plan = SemanticLayoutPlan(status=STATUS_VERIFIED)

        in_references = False
        seen_lead = False
        paragraph_seen = 0

        for index, block in enumerate(blocks):
            if isinstance(block, Heading):
                text = _text_of(block)
                if _REFERENCE_HEADING.search(text):
                    in_references = True
                    role = ROLE_REFERENCE
                    reason = "参考文献章节标题"
                    confidence = 0.95
                elif index == 0 and block.level == 1:
                    role = ROLE_MAIN_TITLE
                    reason = "全文首个一级标题"
                    confidence = 0.95
                elif block.level <= 2:
                    role = ROLE_H2
                    reason = f"{block.level} 级标题"
                    confidence = 0.85
                else:
                    role = ROLE_H3
                    reason = f"{block.level} 级标题"
                    confidence = 0.8
            elif isinstance(block, Paragraph):
                text = _text_of(block)
                is_lead = paragraph_seen == 0 and not seen_lead
                seen_lead = True
                paragraph_seen += 1
                role, reason, confidence = _classify_paragraph(
                    text, index=index, is_lead=is_lead, in_references=in_references
                )
            elif isinstance(block, ListBlock):
                if in_references:
                    role, reason, confidence = ROLE_REFERENCE, "位于参考文献章节内", 0.9
                else:
                    role, confidence = ROLE_POINT_LIST, 0.95
                    kind = f"编号列表（从 {block.start} 开始）" if block.ordered else "项目符号"
                    reason = f"{kind}，{len(block.items)} 个同级要点，{_list_depth(block)} 层，解释紧随引题"
            elif isinstance(block, Table):
                role, reason, confidence = (
                    (ROLE_REFERENCE, "位于参考文献章节内", 0.9)
                    if in_references
                    else (ROLE_DATA_RESULT, "表格承载结构化数据", 0.85)
                )
            elif isinstance(block, BlockQuote):
                if _text_of(block).lstrip().startswith("提醒"):
                    role, reason, confidence = ROLE_RISK_WARNING, "独立提醒框", 0.9
                else:
                    role, reason, confidence = ROLE_QUOTE, "引用块", 0.9
            elif isinstance(block, CodeBlock):
                role, reason, confidence = ROLE_DATA_RESULT, "代码/数据块", 0.7
            else:
                role, reason, confidence = ROLE_BODY, "其他块", 0.5

            # 图片占位单独识别
            text = _text_of(block) if not isinstance(block, (Table, CodeBlock)) else ""
            if isinstance(block, Paragraph) and _FIGURE_PATTERN.match(text):
                role, reason, confidence = ROLE_FIGURE, "图片占位", 0.9

            visual = ROLE_VISUAL_DEFAULTS.get(role, VISUAL_PLAIN)
            spacing = ROLE_SPACING_DEFAULTS.get(role, SPACING_NORMAL)
            emphasis = ROLE_EMPHASIS_DEFAULTS.get(role, EMPHASIS_NORMAL)

            # 视觉处理微调：风险提示要留白，结论要强调
            whitespace = role in (ROLE_RISK_WARNING, ROLE_KEY_CONCLUSION, ROLE_CLOSING)
            needs_figure = role in (ROLE_DATA_RESULT, ROLE_EXPLANATION)

            plan.blocks.append(
                BlockLayout(
                    index=index,
                    role=role,
                    text=text[:200],
                    emphasis=emphasis,
                    spacing=spacing,
                    visual=visual,
                    whitespace=whitespace,
                    needs_figure=needs_figure,
                    reason=reason,
                    confidence=confidence,
                    list_info={"ordered": block.ordered, "start": block.start if block.ordered else None,
                               "count": len(block.items), "depth": _list_depth(block)}
                              if isinstance(block, ListBlock) else {},
                )
            )

        plan.rhythm = self._describe_rhythm(plan)
        plan.reading_path = self._describe_path(plan)
        if reference:
            plan.rhythm += "\n" + reference

        # ---- 模型补充（可选） ---------------------------------------- #
        if self.model_ready:
            self._enrich_with_model(plan, markdown)
        else:
            plan.status = STATUS_NOT_RUN if self.client is not None else STATUS_VERIFIED

        return plan

    # ------------------------------------------------------------------ #

    def _describe_rhythm(self, plan: SemanticLayoutPlan) -> str:
        """整体节奏描述（确定性）。"""
        roles = [b.role for b in plan.blocks]
        n_conc = roles.count(ROLE_KEY_CONCLUSION)
        n_risk = roles.count(ROLE_RISK_WARNING)
        n_data = roles.count(ROLE_DATA_RESULT)
        n_quote = roles.count(ROLE_QUOTE)
        notes = []
        if ROLE_POINT_LIST in roles:
            notes.append("清单保留原编号或项目符号，同级对齐，子项缩进，前后留白")
        if n_conc:
            notes.append(f"重点结论 {n_conc} 处，建议前后留白")
        if n_risk:
            notes.append(f"风险提示 {n_risk} 处，建议单独成块")
        if n_data:
            notes.append(f"数据段落 {n_data} 处，建议配图表")
        if n_quote:
            notes.append(f"引用 {n_quote} 处，建议弱化处理")
        if not notes:
            return "全文以连续叙述为主，靠段落间距与标题层级维持节奏，无需额外视觉分段。"
        return "；".join(notes) + "。"

    def _describe_path(self, plan: SemanticLayoutPlan) -> str:
        """阅读动线描述（确定性）。"""
        order = [
            ROLE_MAIN_TITLE,
            ROLE_LEAD,
            ROLE_H2,
            ROLE_EXPLANATION,
            ROLE_POINT_LIST,
            ROLE_KEY_CONCLUSION,
            ROLE_DATA_RESULT,
            ROLE_RISK_WARNING,
            ROLE_QUOTE,
            ROLE_REFERENCE,
            ROLE_CLOSING,
        ]
        seen = [r for r in order if any(b.role == r for b in plan.blocks)]
        label_map = [ROLE_LABELS.get(r, r) for r in seen]
        if not label_map:
            return "空稿"
        return " → ".join(label_map)

    # ------------------------------------------------------------------ #

    def _enrich_with_model(self, plan: SemanticLayoutPlan, markdown: str) -> None:
        """模型补充：阅读动线、节奏建议、文字修改建议。

        **模型不改正文**——它返回的 ``text_edits`` 一律是待用户确认的建议。
        """
        blocks_payload = [
            {
                "index": b.index,
                "role": b.role,
                "role_label": ROLE_LABELS.get(b.role, b.role),
                "text": b.text[:120],
                "detected_by": b.reason,
                "list_info": b.list_info,
            }
            for b in plan.blocks
        ]
        try:
            payload = self.client.think_json(
                [
                    {"role": "system", "content": SEMANTIC_LAYOUT_SYSTEM},
                    {
                        "role": "user",
                        "content": SEMANTIC_LAYOUT_USER.format(
                            blocks=blocks_payload
                        ) + "\n设计参考（仅限视觉）：" + plan.rhythm,
                    },
                ],
                temperature=0.2,
            )
        except LLMError:
            plan.status = STATUS_NOT_RUN
            return

        if not isinstance(payload, dict):
            plan.status = STATUS_NOT_RUN
            return

        rhythm = str(payload.get("rhythm") or "").strip()
        if rhythm:
            plan.rhythm = rhythm
        path = str(payload.get("reading_path") or "").strip()
        if path:
            plan.reading_path = path

        # 文字修改建议——只接收"建议"，不落正文
        edits = payload.get("text_edits")
        if isinstance(edits, list):
            cleaned: List[Dict[str, Any]] = []
            for item in edits[:20]:
                if not isinstance(item, dict):
                    continue
                index = item.get("block_index")
                if not isinstance(index, int):
                    continue
                cleaned.append(
                    {
                        "block_index": index,
                        "current": str(item.get("current") or "")[:200],
                        "suggestion": str(item.get("suggestion") or "")[:200],
                        "reason": str(item.get("reason") or "")[:200],
                    }
                )
            plan.text_edits = cleaned

        plan.model_used = True
        plan.status = STATUS_VERIFIED


# --------------------------------------------------------------------------- #
# 配图规划
# --------------------------------------------------------------------------- #

#: 配图类型
ILLU_COVER = "cover"
ILLU_MECHANISM = "mechanism_diagram"
ILLU_DATA_CHART = "data_chart"
ILLU_SCENE = "life_scene"
ILLU_COMPARISON = "comparison"

ILLU_KIND_LABELS: Dict[str, str] = {
    ILLU_COVER: "封面图",
    ILLU_MECHANISM: "科学机制示意图",
    ILLU_DATA_CHART: "数据图表",
    ILLU_SCENE: "生活场景图片",
    ILLU_COMPARISON: "对比示意图",
}

#: 配图尺寸建议
ILLU_SIZE_COVER = "900x383（公众号封面 2.35:1）"
ILLU_SIZE_INLINE = "1080x720（正文配图 3:2）"
ILLU_SIZE_WIDE = "1080x540（正文配图 2:1）"


@dataclass
class IllustrationPlan:
    """一条配图建议。"""

    anchor: str
    kind: str
    caption: str
    description: str
    size_hint: str = ILLU_SIZE_INLINE
    style_hint: str = ""
    #: 必须人工科学审核——AI 生成的示意图可能画错机制
    needs_science_review: bool = False
    #: 来源说明——不虚构图片来源
    source_note: str = "待用户提供授权图片或公开素材"
    status: str = "planned"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "anchor": self.anchor,
            "kind": self.kind,
            "kind_label": ILLU_KIND_LABELS.get(self.kind, self.kind),
            "caption": self.caption,
            "description": self.description,
            "size_hint": self.size_hint,
            "style_hint": self.style_hint,
            "needs_science_review": self.needs_science_review,
            "source_note": self.source_note,
            "status": self.status,
        }


def plan_illustrations(
    plan: SemanticLayoutPlan,
    *,
    article_type: str = "",
    topic: str = "",
    max_inline: int = 3,
) -> List[IllustrationPlan]:
    """由语义排版方案派生配图建议（确定性，不依赖模型）。

    **不滥配图**——每段都配图会让版面变成画廊，反而干扰阅读。
    策略：封面 1 张 + 正文至多 ``max_inline`` 张，且优先选
    数据段落与结论段落（这两处配图真正承载信息）。
    """
    suggestions: List[IllustrationPlan] = []
    blocks = plan.blocks

    # -- 封面 --------------------------------------------------------- #
    title = next((b.text for b in blocks if b.role == ROLE_MAIN_TITLE), "")
    if title or topic:
        suggestions.append(
            IllustrationPlan(
                anchor="文章开头",
                kind=ILLU_COVER,
                caption=title[:60],
                description=(
                    f"围绕「{topic or title}」的核心意象，"
                    "用克制、留白充足的构图承载标题，避免使用惊悚化画面。"
                ),
                size_hint=ILLU_SIZE_COVER,
                style_hint="低饱和、无文字堆叠、主体单一",
            )
        )

    # -- 正文配图候选：先按信息价值排序，再截断 --------------------- #
    candidates: List[Tuple[int, BlockLayout]] = []
    for block in blocks:
        if not block.needs_figure:
            continue
        if block.role == ROLE_DATA_RESULT:
            priority = 0
        elif block.role == ROLE_KEY_CONCLUSION:
            priority = 1
        elif block.role == ROLE_POINT_LIST:
            priority = 2
        else:
            priority = 3
        candidates.append((priority, block))
    candidates.sort(key=lambda item: (item[0], item[1].index))

    for _priority, block in candidates[:max_inline]:
        if block.role == ROLE_DATA_RESULT:
            kind = ILLU_DATA_CHART
            description = (
                "把本段的关键数据做成图表，纵轴标明单位，"
                "注明数据来源；数值本身必须来自稿件原文，不得四舍五入或杜撰。"
            )
            size_hint = ILLU_SIZE_WIDE
        elif block.role == ROLE_KEY_CONCLUSION:
            kind = ILLU_MECHANISM
            description = (
                "用一张示意图表达该结论所依赖的机制链条，"
                "箭头方向必须与正文描述一致。AI 生成后须人工核对机制是否画错。"
            )
            size_hint = ILLU_SIZE_INLINE
        elif block.role == ROLE_POINT_LIST:
            kind = ILLU_COMPARISON
            description = (
                "若清单条目之间存在维度差异，可做一张对比图；"
                "维度与取值必须与原文逐条一致。"
            )
            size_hint = ILLU_SIZE_INLINE
        else:
            kind = ILLU_SCENE
            description = (
                "配一张与本段场景对应的实景或实物照片，"
                "帮助读者把抽象概念落到可感知的对象上。"
            )
            size_hint = ILLU_SIZE_INLINE

        suggestions.append(
            IllustrationPlan(
                anchor=f"第 {block.index} 段（{ROLE_LABELS.get(block.role, block.role)}）",
                kind=kind,
                caption="",
                description=description,
                size_hint=size_hint,
                style_hint="与正文排版同一色系，避免高饱和撞色",
                needs_science_review=(kind == ILLU_MECHANISM),
            )
        )

    return suggestions


class IllustrationAgent:
    """配图规划智能体（模型可用时补充更具体的构图描述）。"""

    def __init__(self, client: LLMClient | None = None) -> None:
        self.client = client

    @property
    def model_ready(self) -> bool:
        return self.client is not None and not getattr(self.client, "demo", False)

    def plan(
        self,
        plan: SemanticLayoutPlan,
        *,
        article_type: str = "",
        topic: str = "",
        max_inline: int = 3,
    ) -> Tuple[List[IllustrationPlan], str]:
        """返回 ``(配图建议, 状态)``。"""
        suggestions = plan_illustrations(
            plan, article_type=article_type, topic=topic, max_inline=max_inline
        )
        if not self.model_ready:
            return suggestions, STATUS_NOT_RUN if self.client is not None else STATUS_VERIFIED

        payload_in = [s.to_dict() for s in suggestions]
        try:
            payload = self.client.think_json(
                [
                    {"role": "system", "content": ILLUSTRATION_SYSTEM},
                    {
                        "role": "user",
                        "content": ILLUSTRATION_USER.format(
                            suggestions=payload_in, topic=topic or "（未指定）"
                        ),
                    },
                ],
                temperature=0.3,
            )
        except LLMError:
            return suggestions, STATUS_NOT_RUN

        if not isinstance(payload, dict):
            return suggestions, STATUS_NOT_RUN

        items = payload.get("suggestions")
        if isinstance(items, list):
            for index, item in enumerate(items):
                if not isinstance(item, dict) or index >= len(suggestions):
                    continue
                desc = str(item.get("description") or "").strip()
                if desc:
                    suggestions[index].description = desc[:400]
                caption = str(item.get("caption") or "").strip()
                if caption:
                    suggestions[index].caption = caption[:120]
                style = str(item.get("style_hint") or "").strip()
                if style:
                    suggestions[index].style_hint = style[:200]
        return suggestions, STATUS_VERIFIED
