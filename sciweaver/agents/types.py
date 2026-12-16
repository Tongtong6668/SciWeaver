"""智能体之间流转的数据结构与状态标注。

全系统的执行状态只允许三种取值，见 :data:`STATUS_VERIFIED` /
:data:`STATUS_INFERRED` / :data:`STATUS_NOT_RUN`。不允许出现"应该没问题"这类
无法归类的说法。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: 已运行 —— 本次流程中真实调用了工具或模型并得到结果
STATUS_VERIFIED = "已运行"
#: 理论推断 —— 基于已运行结果做出的合理推断，必须写明推断依据
STATUS_INFERRED = "理论推断"
#: 未运行 —— 未真实获取 / 缺失 / 仅占位，禁止进入正文结论
STATUS_NOT_RUN = "未运行"

ALL_STATUSES = (STATUS_VERIFIED, STATUS_INFERRED, STATUS_NOT_RUN)

#: 证据类别
CATEGORY_HAZARD = "hazard"
CATEGORY_EXPOSURE_RISK = "exposure_risk"
CATEGORY_MECHANISM = "mechanism"
CATEGORY_BACKGROUND = "background"

CATEGORY_LABELS = {
    CATEGORY_HAZARD: "危害识别",
    CATEGORY_EXPOSURE_RISK: "暴露与风险",
    CATEGORY_MECHANISM: "作用机制",
    CATEGORY_BACKGROUND: "背景信息",
}


@dataclass
class ResearchStep:
    """检索计划中的一步。"""

    step: str
    source: str = ""
    evidence_type: str = ""
    purpose: str = ""
    query: str = ""


@dataclass
class ResearchPlan:
    """研究计划。"""

    topic: str
    steps: List[ResearchStep] = field(default_factory=list)
    status: str = STATUS_VERIFIED
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "status": self.status,
            "note": self.note,
            "steps": [vars(s) for s in self.steps],
        }


@dataclass
class Evidence:
    """一条结构化证据。"""

    eid: str
    claim: str
    category: str = CATEGORY_BACKGROUND
    sources: List[str] = field(default_factory=list)
    confidence: str = "medium"
    status: str = STATUS_VERIFIED
    url: str = ""
    year: str = ""
    note: str = ""
    reference_index: int = 0
    excerpt: str = ""
    access_level: str = ""
    study_type: str = ""
    applicability: str = ""
    limitations: str = ""
    locator: str = ""
    verification: str = "摘录匹配，语义待审，撤稿与更正未知"

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category)

    def to_dict(self) -> Dict[str, Any]:
        data = vars(self).copy()
        data["category_label"] = self.category_label
        return data


@dataclass
class EvidenceBundle:
    """一轮检索得到的证据集合。"""

    topic: str
    records: List[Dict[str, Any]] = field(default_factory=list)
    tool_summaries: List[str] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    status: str = STATUS_VERIFIED
    demo: bool = False

    @property
    def count(self) -> int:
        return len(self.records)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "status": self.status,
            "demo": self.demo,
            "record_count": self.count,
            "tool_summaries": self.tool_summaries,
            "failures": self.failures,
        }


PRESENTATIONS = ("编号列表", "项目符号", "对照", "提示框", "连续叙述")


def section_presentation(section):
    """旧大纲缺少展示方式时只对明确的并列主题给出建议。"""
    choice = section.get("presentation")
    if choice in PRESENTATIONS:
        return choice
    heading = str(section.get("heading") or "")
    if len(section.get("points") or []) >= 2 and not any(
            word in heading for word in ("机制", "因果", "科学发现")):
        if any(word in heading for word in ("来源", "途径", "从哪里", "场景")):
            return "编号列表"
        if any(word in heading for word in ("预防", "防护", "注意事项", "能做什么")):
            return "项目符号"
        if "误区" in heading:
            return "对照"
    return "连续叙述"


@dataclass
class Outline:
    """文章大纲。"""

    title: str = ""
    subtitle: str = ""
    sections: List[Dict[str, Any]] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    status: str = STATUS_VERIFIED
    raw: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "sections": self.sections,
            "missing": self.missing,
            "status": self.status,
        }

    def to_markdown(self) -> str:
        lines: List[str] = []
        if self.title:
            lines.append(f"# {self.title}")
        if self.subtitle:
            lines.append(f"> {self.subtitle}")
        lines.append("")
        for section in self.sections:
            lines.append(f"## {section.get('heading', '')}")
            purpose = section.get("purpose")
            if purpose:
                lines.append(f"（本节回答：{purpose}）")
            mode = section_presentation(section)
            lines.append(f"（展示方式：{mode}）")
            lines.append("")
            for i, point in enumerate(section.get("points") or [], 1):
                prefix = {"编号列表": f"{i}. ", "项目符号": "- ", "提示框": "> "}.get(mode, "")
                lines.append(prefix + str(point))
                if not prefix:
                    lines.append("")
            lines.append("")
            refs = section.get("evidence_refs")
            if refs:
                lines.append(f"（对应证据：{', '.join(refs)}）")
            lines.append("")
        if self.missing:
            lines.append("## 待补充")
            for item in self.missing:
                lines.append(f"- {item}")
        return "\n".join(lines).strip()


@dataclass
class ReviewIssue:
    """核查意见的一条。

    定位信息（``line`` / ``section``）让意见可以精确回到稿件位置，
    逐条核对时不用再全文搜索原文。
    """

    quote: str = ""
    type: str = ""
    detail: str = ""
    fix: str = ""
    severity: str = "medium"
    #: 原文行号（1 起）
    line: int = 0
    #: 所属章节标题
    section: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return vars(self).copy()

    @property
    def location(self) -> str:
        """人类可读的位置标签。"""
        parts: List[str] = []
        if self.section:
            parts.append(self.section)
        if self.line:
            parts.append(f"第 {self.line} 行")
        return " · ".join(parts)


@dataclass
class Review:
    """科学性审核报告。"""

    verdict: str = "pass"
    summary: str = ""
    issues: List[ReviewIssue] = field(default_factory=list)
    citation_check: Dict[str, Any] = field(default_factory=dict)
    status: str = STATUS_VERIFIED
    raw: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict,
            "summary": self.summary,
            "issues": [issue.to_dict() for issue in self.issues],
            "citation_check": self.citation_check,
            "status": self.status,
        }

    def to_markdown(self) -> str:
        lines = ["# 科学性审核报告", ""]
        verdict_label = {
            "pass": "通过",
            "needs_revision": "需要修改",
            "blocked": "存在阻断性问题",
        }.get(self.verdict, self.verdict)
        lines.append(f"**结论：{verdict_label}**")
        lines.append("")
        if self.summary:
            lines.append(self.summary)
            lines.append("")
        if self.issues:
            lines.append("## 逐条意见")
            lines.append("")
            lines.append("| # | 位置 | 类型 | 严重度 | 原文摘录 | 问题 | 建议改法 |")
            lines.append("|---|------|------|--------|----------|------|----------|")
            for idx, issue in enumerate(self.issues, start=1):
                quote = (issue.quote or "").replace("|", "\\|").replace("\n", " ")
                detail = (issue.detail or "").replace("|", "\\|").replace("\n", " ")
                fix = (issue.fix or "").replace("|", "\\|").replace("\n", " ")
                location = issue.location or "—"
                lines.append(
                    f"| {idx} | {location} | {issue.type} | {issue.severity} | {quote} | {detail} | {fix} |"
                )
            lines.append("")
        if self.citation_check:
            lines.append("## 引用核对")
            lines.append("")
            lines.append(f"- 文中已引用编号：{self.citation_check.get('referenced', [])}")
            lines.append(f"- 清单中未被引用：{self.citation_check.get('unused', [])}")
            missing = self.citation_check.get("missing", [])
            lines.append(
                f"- 文中引用但清单缺失：{missing if missing else '无'}"
            )
            lines.append("")
        lines.append(f"> 执行状态标注：{self.status}")
        return "\n".join(lines).strip()


@dataclass
class LayoutPlan:
    """排版方案。"""

    suggested_theme: str = "academic"
    lead_paragraph: bool = False
    rationale: str = ""
    blocks: List[Dict[str, Any]] = field(default_factory=list)
    status: str = STATUS_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return vars(self).copy()


@dataclass
class ArticlePackage:
    """Agent 1 的完整交付物。"""

    topic: str
    plan: Optional[ResearchPlan] = None
    evidence: Optional[EvidenceBundle] = None
    outline: Optional[Outline] = None
    markdown: str = ""
    references: List[Dict[str, Any]] = field(default_factory=list)
    review: Optional[Review] = None
    reflection_rounds: List[Dict[str, Any]] = field(default_factory=list)
    language_report: Dict[str, Any] = field(default_factory=dict)
    evidence_items: List[Dict[str, Any]] = field(default_factory=list)
    evidence_batches: Dict[str, Any] = field(default_factory=dict)
    status: str = STATUS_VERIFIED
    demo: bool = False
    log: List[str] = field(default_factory=list)
    run_id: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "status": self.status,
            "demo": self.demo,
            "run_id": self.run_id,
            "parameters": self.parameters,
            "plan": self.plan.to_dict() if self.plan else None,
            "evidence": self.evidence.to_dict() if self.evidence else None,
            "outline": self.outline.to_dict() if self.outline else None,
            "references": self.references,
            "review": self.review.to_dict() if self.review else None,
            "reflection_rounds": self.reflection_rounds,
            "language_report": self.language_report,
            "evidence_items": self.evidence_items,
            "evidence_batches": self.evidence_batches,
            "log": self.log,
        }
