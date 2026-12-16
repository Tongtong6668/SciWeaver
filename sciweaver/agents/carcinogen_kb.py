"""致癌物档案智能体：建立可检索、可维护的致癌物科学档案。

核心约束（对应任务书 3.2）：

* **IARC 分类必须以正式官方评估为依据**。本模块把分类来源分成四类
  （官方评估 / 论文检索 / 降级路径 / 人工录入），只有**官方评估**类才允许
  被当作"IARC 官方分类"引用，其余一律降级为线索。
* **危害与暴露分离**。档案里"致癌危害"（分类、机制、证据）与"暴露风险"
  （暴露来源、途径、职业暴露、防护）分列存放，不混作一谈。
* **证据层级分离**。人体研究与动物实验分开记录，不互相替代。
* **可追溯**。每条档案带最后核实时间与来源说明。

本轮**不批量研究**全部致癌物，只提供档案的数据结构、来源判定与导入管理。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..knowledge.editorial import (
    SOURCE_DEGRADED,
    SOURCE_MANUAL,
    SOURCE_OFFICIAL,
    SOURCE_PAPER,
    Carcinogen,
)

#: IARC 官方评估来源的识别特征——命中才算官方评估
OFFICIAL_MARKERS = (
    "iarc monographs",
    "iarc monograph",
    "monographs on the evaluation of carcinogenic risks to humans",
    "iarc publications",
    "iarc官网",
    "iarc 官网",
    "iarc 正式评估",
)

#: 降级路径的识别特征（检索到 IARC 出版物，但不是官方分类页）
DEGRADED_MARKERS = (
    "europe pmc",
    "pubmed",
    "检索到的 iarc",
    "搜索结果",
    "search result",
)

#: IARC 分类取值
IARC_CLASSES = ("1", "2A", "2B", "3", "4", "")

#: 分类说明——写进档案，避免读者误读
CLASS_EXPLANATIONS = {
    "1": "1 类：对人类致癌性证据充分（证据等级，不是危险程度排序）",
    "2A": "2A 类：对人类致癌性证据有限（很可能致癌）",
    "2B": "2B 类：对人类致癌性证据有限（可能致癌）",
    "3": "3 类：对人类致癌性证据不足",
    "4": "4 类：证据表明基本不具致癌性",
}


@dataclass
class ClassificationVerdict:
    """一次分类来源判定。"""

    iarc_class: str = ""
    #: 官方评估 / 论文检索 / 降级路径 / 人工录入
    source_type: str = SOURCE_MANUAL
    source: str = ""
    #: 能否作为官方分类引用
    usable_as_official: bool = False
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "iarc_class": self.iarc_class,
            "source_type": self.source_type,
            "source": self.source,
            "usable_as_official": self.usable_as_official,
            "note": self.note,
        }


def classify_source(source: str, *, iarc_class: str = "") -> ClassificationVerdict:
    """判定一段来源说明属于哪一类。

    这是**保守判定**：识别不出官方特征就降级，绝不"看起来像官方"就放行。
    """
    text = (source or "").strip()
    lowered = text.lower()

    if not text:
        return ClassificationVerdict(
            iarc_class=iarc_class,
            source_type=SOURCE_MANUAL,
            source=text,
            usable_as_official=False,
            note="未提供来源，按人工录入处理；发布前需人工核实 IARC 官方分类",
        )

    if any(marker in lowered for marker in DEGRADED_MARKERS):
        return ClassificationVerdict(
            iarc_class=iarc_class,
            source_type=SOURCE_DEGRADED,
            source=text,
            usable_as_official=False,
            note="来源是文献检索结果，不等同 IARC 官方分类结论；发布前必须人工核实",
        )

    if any(marker in lowered for marker in OFFICIAL_MARKERS):
        return ClassificationVerdict(
            iarc_class=iarc_class,
            source_type=SOURCE_OFFICIAL,
            source=text,
            usable_as_official=True,
            note="来源指向 IARC 正式评估（Monographs 卷）",
        )

    if "iarc" in lowered:
        # 提到 IARC 但不像官方评估
        return ClassificationVerdict(
            iarc_class=iarc_class,
            source_type=SOURCE_PAPER,
            source=text,
            usable_as_official=False,
            note="来源提及 IARC 但不是正式评估出处，不能作为官方分类依据",
        )

    return ClassificationVerdict(
        iarc_class=iarc_class,
        source_type=SOURCE_MANUAL,
        source=text,
        usable_as_official=False,
        note="来源无法识别为官方评估，按人工录入处理",
    )


def extract_class_mention(text: str) -> str:
    """从文本里抽取 IARC 分类取值。

    只认明确的 "1 类 / Group 1 / 2A" 这类表述，
    不从"与 IARC 相关的讨论"里推断分类。
    """
    if not text:
        return ""
    patterns = (
        r"(?:iarc\s*)?(?:classified\s+as\s+)?group\s*([12]\s*[AB]?)\b",
        r"([12])\s*类(?:致癌物)?",
        r"\b([12][AB]?)\s*类",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = match.group(1).upper().replace(" ", "")
            if value in ("1", "2A", "2B"):
                return value
            if value == "2":
                return ""  # 2 类不等于 2A，须查原始评估
    return ""


@dataclass
class CarcinogenDraft:
    """档案草稿（尚未落库）。"""

    name_cn: str = ""
    name_en: str = ""
    synonyms: List[str] = field(default_factory=list)
    cas: str = ""
    iarc_class: str = ""
    iarc_year: str = ""
    iarc_volume: str = ""
    iarc_source: str = ""
    iarc_source_type: str = SOURCE_MANUAL
    exposure_sources: str = ""
    exposure_routes: str = ""
    occupational: str = ""
    cancer_types: str = ""
    human_evidence: str = ""
    animal_evidence: str = ""
    mechanism: str = ""
    dose_conditions: str = ""
    protection_advice: str = ""
    limitations: str = ""
    last_verified: str = ""
    notes: str = ""

    def to_store_fields(self) -> Dict[str, Any]:
        return {
            "name_cn": self.name_cn,
            "name_en": self.name_en,
            "synonyms": self.synonyms,
            "cas": self.cas,
            "iarc_class": self.iarc_class,
            "iarc_year": self.iarc_year,
            "iarc_volume": self.iarc_volume,
            "iarc_source": self.iarc_source,
            "iarc_source_type": self.iarc_source_type,
            "iarc_verified": self.iarc_source_type == SOURCE_OFFICIAL,
            "exposure_sources": self.exposure_sources,
            "exposure_routes": self.exposure_routes,
            "occupational": self.occupational,
            "cancer_types": self.cancer_types,
            "human_evidence": self.human_evidence,
            "animal_evidence": self.animal_evidence,
            "mechanism": self.mechanism,
            "dose_conditions": self.dose_conditions,
            "protection_advice": self.protection_advice,
            "limitations": self.limitations,
            "last_verified": self.last_verified,
            "notes": self.notes,
        }


class CarcinogenAgent:
    """致癌物档案构建器。

    有 API Key 时，模型可从给定材料里抽取档案字段；
    无 Key 时只能靠人工录入与确定性规则，**不编造档案内容**。
    """

    def __init__(self, client: Any = None) -> None:
        self.client = client

    @property
    def model_ready(self) -> bool:
        return self.client is not None and getattr(self.client, "available", True)

    # ------------------------------------------------------------------ #
    def draft_from_manual(self, **fields: Any) -> CarcinogenDraft:
        """人工录入 → 草稿。分类来源按保守规则判定。"""
        source = fields.get("iarc_source", "") or ""
        verdict = classify_source(source, iarc_class=fields.get("iarc_class", "") or "")
        return CarcinogenDraft(
            name_cn=fields.get("name_cn", "") or "",
            name_en=fields.get("name_en", "") or "",
            synonyms=list(fields.get("synonyms") or []),
            cas=fields.get("cas", "") or "",
            iarc_class=verdict.iarc_class,
            iarc_year=fields.get("iarc_year", "") or "",
            iarc_volume=fields.get("iarc_volume", "") or "",
            iarc_source=source,
            iarc_source_type=verdict.source_type,
            exposure_sources=fields.get("exposure_sources", "") or "",
            exposure_routes=fields.get("exposure_routes", "") or "",
            occupational=fields.get("occupational", "") or "",
            cancer_types=fields.get("cancer_types", "") or "",
            human_evidence=fields.get("human_evidence", "") or "",
            animal_evidence=fields.get("animal_evidence", "") or "",
            mechanism=fields.get("mechanism", "") or "",
            dose_conditions=fields.get("dose_conditions", "") or "",
            protection_advice=fields.get("protection_advice", "") or "",
            limitations=fields.get("limitations", "") or "",
            last_verified=fields.get("last_verified", "") or "",
            notes=fields.get("notes", "") or "",
        )

    # ------------------------------------------------------------------ #
    def classify_from_text(self, text: str, *, source: str = "") -> ClassificationVerdict:
        """从一段材料里判定分类与来源。

        只有当来源本身指向官方评估时，抽取到的分类才算官方分类。
        """
        verdict = classify_source(source)
        extracted = extract_class_mention(text)
        if extracted:
            verdict.iarc_class = extracted
        elif text.strip():
            verdict.note = (
                verdict.note + "；材料中未找到明确的 IARC 分类表述，未做推断"
            ).lstrip("；")
        return verdict

    # ------------------------------------------------------------------ #
    @staticmethod
    def class_explanation(iarc_class: str) -> str:
        return CLASS_EXPLANATIONS.get(iarc_class, "")

    @staticmethod
    def hazard_risk_separator(draft: CarcinogenDraft) -> Dict[str, List[str]]:
        """把档案拆成"危害"与"暴露风险"两组。

        这是**呈现层的分离**，不改变存储——存储本来就是分列的。
        """
        return {
            "危害识别": [
                f"IARC 分类：{draft.iarc_class or '未录入'}"
                + (f"（{CarcinogenAgent.class_explanation(draft.iarc_class)}）"
                   if draft.iarc_class else ""),
                f"相关癌症类型：{draft.cancer_types or '未录入'}",
                f"人体研究证据：{draft.human_evidence or '未录入'}",
                f"动物实验证据：{draft.animal_evidence or '未录入'}",
                f"致癌机制：{draft.mechanism or '未录入'}",
            ],
            "暴露与风险": [
                f"常见暴露来源：{draft.exposure_sources or '未录入'}",
                f"暴露途径：{draft.exposure_routes or '未录入'}",
                f"职业暴露情况：{draft.occupational or '未录入'}",
                f"剂量与暴露条件：{draft.dose_conditions or '未录入'}",
                f"科学防护建议：{draft.protection_advice or '未录入'}",
                f"争议及证据局限：{draft.limitations or '未录入'}",
            ],
        }

    # ------------------------------------------------------------------ #
    def check_completeness(self, draft: CarcinogenDraft) -> List[str]:
        """列出档案里还缺的字段。

        缺项**只报告不补**——不允许用检索结果自动填充危害相关字段，
        那正是"把论文检索冒充官方评估"的路子。
        """
        missing: List[str] = []
        checks = {
            "中文名称": draft.name_cn,
            "英文名称": draft.name_en,
            "IARC 分类": draft.iarc_class,
            "IARC 评估来源": draft.iarc_source,
            "IARC 评估年份": draft.iarc_year,
            "常见暴露来源": draft.exposure_sources,
            "暴露途径": draft.exposure_routes,
            "相关癌症类型": draft.cancer_types,
            "人体研究证据": draft.human_evidence,
            "动物实验证据": draft.animal_evidence,
            "致癌机制": draft.mechanism,
            "剂量与暴露条件": draft.dose_conditions,
            "科学防护建议": draft.protection_advice,
            "争议及证据局限": draft.limitations,
            "最后核实时间": draft.last_verified,
        }
        for label, value in checks.items():
            if not (value or "").strip():
                missing.append(label)
        return missing


def carcinogen_prompt(draft: CarcinogenDraft) -> str:
    """给模型的档案抽取指令（仅在有 Key 时使用）。"""
    return (
        "请把下列材料整理成一份致癌物科学档案。\n"
        "硬性规则：\n"
        "1. **只写材料里有的**。材料没提的字段留空，不要用常识补齐；\n"
        "2. 人体研究与动物实验**分开**写，不要互相替代；\n"
        "3. 危害（分类、机制、证据）与暴露风险（来源、途径、防护）**分开**写；\n"
        "4. 涉及相对风险与绝对风险、相关与因果时，保留原文限定语；\n"
        "5. 有争议或证据不足的地方，写进「争议及证据局限」，不要抹平。\n\n"
        "输出为 JSON，字段与下列一致：\n"
        "name_cn, name_en, synonyms, cas, iarc_class, iarc_year, iarc_volume,\n"
        "exposure_sources, exposure_routes, occupational, cancer_types,\n"
        "human_evidence, animal_evidence, mechanism, dose_conditions,\n"
        "protection_advice, limitations\n\n"
        f"当前材料：\n{draft.notes or '（无）'}"
    )
