"""证据卡片智能体：把检索记录转成可追溯的结构化证据。

设计要点（对应任务书 3.3）：

* **访问级别显式**——每张卡片记录正文拿到什么程度（仅元数据 / 已摘要 / 已全文）。
  只有元数据的卡片**不能**用来支撑具体研究结论。
* **原文片段带定位**——全文可得时，摘录段落并保留章节定位，
  用户能顺着定位回到原文，而不是只看到一句无出处的转述。
* **核查状态显式**——卡片默认"未核查"，人工核对后才改状态。
* **结论 ↔ 证据映射**——正文里的科学结论可以绑定证据编号，
  形成可点击追溯的关系。

有 API Key 时，模型负责从摘要/全文里抽取"结论 + 支持片段"；
无 Key 时只能保留原文片段并标【未运行】——**绝不编造结论**。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..knowledge.editorial import (
    ACCESS_ABSTRACT,
    ACCESS_FULLTEXT,
    ACCESS_METADATA,
    VERIFY_UNCHECKED,
    EvidenceCard,
)
from ..tools.base import ToolResult
from ..tools.fulltext import FullTextDocument
from .types import CATEGORY_LABELS

#: 证据编号前缀
EVIDENCE_PREFIX = "E"


def _access_level_for(record: Dict[str, Any], fulltext: Optional[FullTextDocument]) -> str:
    """判定一条记录的正文访问级别。"""
    if fulltext is not None and fulltext.ok and fulltext.sections:
        return ACCESS_FULLTEXT
    if (record.get("abstract") or "").strip():
        return ACCESS_ABSTRACT
    return ACCESS_METADATA


def _guess_category(text: str) -> str:
    """按关键词给证据分类（危害 / 暴露风险 / 机制 / 背景）。

    这是**线索性**分类，不是结论——分类结果需人工核对。
    """
    lowered = text.lower()
    if any(k in lowered for k in ("mechanism", "carcinogen", "tumorigen", "pathogen", "机制")):
        return "mechanism"
    if any(k in lowered for k in ("exposure", "occupational", "dose", "risk", "暴露", "剂量")):
        return "exposure_risk"
    if any(k in lowered for k in ("classification", "iarc", "monograph", "group 1", "分类")):
        return "hazard"
    return "background"


def _split_sentences(text: str) -> List[str]:
    """中英文混合的句子切分。"""
    parts = re.split(r"(?<=[。！；])|(?<=[.!?])\s+", text or "")
    return [p.strip() for p in parts if p and p.strip()]


@dataclass
class EvidenceBuildResult:
    """一次证据卡片构建的结果。"""

    cards: List[EvidenceCard] = field(default_factory=list)
    #: 未能建立卡片的记录与原因
    skipped: List[str] = field(default_factory=list)
    #: 执行状态标注
    status: str = "已运行"
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "card_count": len(self.cards),
            "cards": [
                {
                    "evidence_no": c.evidence_no,
                    "conclusion": c.conclusion,
                    "access_level": c.access_level,
                    "access_label": c.access_label,
                    "verify_status": c.verify_status,
                    "category": c.category,
                    "title": c.title,
                    "doi": c.doi,
                    "pmid": c.pmid,
                    "pmcid": c.pmcid,
                    "locator": c.locator,
                }
                for c in self.cards
            ],
            "skipped": self.skipped,
            "status": self.status,
            "notes": self.notes,
        }


class EvidenceCardAgent:
    """证据卡片构建器。

    ``client`` 是 :class:`~sciweaver.llm.client.LLMClient`；
    没有 Key 时传 ``None``，此时只做确定性抽取并如实标注。
    """

    def __init__(self, client: Any = None) -> None:
        self.client = client

    # ------------------------------------------------------------------ #
    @property
    def model_ready(self) -> bool:
        return self.client is not None and getattr(self.client, "available", True)

    # ------------------------------------------------------------------ #
    def build(
        self,
        records: List[Dict[str, Any]],
        *,
        fulltexts: Optional[Dict[str, FullTextDocument]] = None,
        start_index: int = 1,
        category: str = "",
    ) -> EvidenceBuildResult:
        """把检索记录转成证据卡片。

        ``fulltexts`` 以 PMCID 为键提供全文（可由 :class:`FullTextTool` 取得）。
        """
        result = EvidenceBuildResult()
        fulltexts = fulltexts or {}

        for offset, record in enumerate(records):
            number = f"{EVIDENCE_PREFIX}{start_index + offset}"
            pmcid = (record.get("pmcid") or "").strip()
            fulltext = fulltexts.get(pmcid) if pmcid else None

            title = record.get("title") or ""
            if not title:
                result.skipped.append(f"{number}：记录缺少标题，已跳过")
                continue

            access = _access_level_for(record, fulltext)
            excerpt = ""
            locator = ""

            if access == ACCESS_FULLTEXT and fulltext is not None:
                # 全文：摘取最能代表结论的段落
                conclusion = record.get("claim") or record.get("conclusion") or ""
                hits = fulltext.find_paragraphs(conclusion[:60]) if conclusion else []
                if not hits:
                    hits = fulltext.sections[:1]
                if hits:
                    excerpt = hits[0].text[:1200]
                    locator = hits[0].locator
            elif record.get("fulltext_excerpt") and record.get("fulltext_locator"):
                access = ACCESS_FULLTEXT
                excerpt, locator = record["fulltext_excerpt"][:1200], record["fulltext_locator"]
            elif access == ACCESS_ABSTRACT:
                excerpt = (record.get("abstract") or "")[:1200]

            card = EvidenceCard(
                id="",
                evidence_no=number,
                conclusion="" if access == ACCESS_METADATA else record.get("claim") or record.get("conclusion") or "",
                excerpt=excerpt,
                title=title,
                authors=record.get("authors") or "",
                year=str(record.get("year") or ""),
                doi=record.get("doi") or "",
                pmid=record.get("pmid") or "",
                pmcid=pmcid,
                url=record.get("url") or "",
                data_source=record.get("source") or "",
                study_type=record.get("pub_type") or record.get("study_type") or "",
                population=record.get("population") or "",
                applicability=record.get("applicability") or "",
                limitations=record.get("limitations") or "",
                access_level=access,
                verify_status=VERIFY_UNCHECKED,
                category=category or _guess_category(f"{title} {excerpt}"),
                locator=locator,
            )

            if access == ACCESS_METADATA:
                result.notes.append(
                    f"{number} 仅元数据（无摘要无全文），不能用于支撑具体研究结论"
                )
            result.cards.append(card)

        return result

    # ------------------------------------------------------------------ #
    def summarize_for_prompt(self, cards: List[EvidenceCard], *, limit: int = 20) -> str:
        """把卡片压成给写作模型看的证据摘要。"""
        lines: List[str] = []
        for card in cards[:limit]:
            label = CATEGORY_LABELS.get(card.category, card.category)
            support = "可支撑结论" if card.supports_conclusion else "仅元数据，不足以支撑具体结论"
            lines.append(
                f"[{card.evidence_no}] {card.title}（{card.year}）— {label} · {support}"
            )
            if card.conclusion:
                lines.append(f"    结论：{card.conclusion}")
            if card.excerpt:
                lines.append(f"    原文片段：{card.excerpt[:300]}")
            if card.limitations:
                lines.append(f"    局限：{card.limitations}")
            if card.locator:
                lines.append(f"    定位：{card.locator}")
        return "\n".join(lines) or "（无证据卡片）"


def claim_extractor_prompt(cards: List[EvidenceCard]) -> str:
    """给模型的抽取指令——只在有 Key 时使用。"""
    blocks: List[str] = []
    for card in cards:
        if not card.supports_conclusion or not card.excerpt:
            continue
        body = card.excerpt
        blocks.append(
            f"【{card.evidence_no}】{card.title}\n"
            f"正文片段：{body[:1500]}\n"
        )
    return (
        "请从下列文献片段中抽取**该片段直接支持的科学结论**。\n"
        "规则：\n"
        "1. 只写片段里明确写了的结论，不要外推、不要补充片段没说的机制；\n"
        "2. 每条结论标注对应的证据编号；\n"
        "3. 片段里没有的结论**不要写**，宁可少写；\n"
        "4. 涉及相对风险与绝对风险、相关与因果时，保留原文的限定语。\n\n"
        "输出格式（每条一行）：\n"
        "[编号] 结论文字\n\n"
        + "\n".join(blocks)
    )
