"""写作智能体：大纲 + 成稿。

两个关键约束（在提示词里强制，也在代码里兜底）：

1. **危害 ≠ 风险**：正文必须显式区分"物质本身是否有致癌性"（危害识别）与
   "特定人群在特定场景下的实际暴露与致病风险"。成稿后由 :mod:`reviewer`
   逐句核查。
2. **不编造文献**：参考文献清单只来自检索到的真实记录，编号一一对应。
   成稿中的引用编号若不在清单里，核查环节会标为 ``flag``。
"""

from __future__ import annotations

import re
import hashlib
from dataclasses import replace
from typing import Any, Dict, List, Optional

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import (
    EVIDENCE_SYSTEM,
    EVIDENCE_USER,
    OUTLINE_SYSTEM,
    OUTLINE_USER,
    STYLE_INJECTION,
    WRITER_SYSTEM,
    WRITER_USER,
)
from ..tools.base import format_records_for_llm
from .types import (
    STATUS_NOT_RUN,
    STATUS_VERIFIED,
    Evidence,
    EvidenceBundle,
    Outline,
    section_presentation,
)


# --------------------------------------------------------------------------- #
# 证据整理
# --------------------------------------------------------------------------- #


class EvidenceOrganizer:
    """把检索记录整理成带编号的证据条目。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client

    def organize(self, topic: str, bundle: EvidenceBundle, *, cache=None, on_batch=None) -> List[Evidence]:
        if not bundle.records:
            return []
        # Corpus is selected once by the pipeline; numbers below are stable reference IDs.

        if getattr(self.client, "demo", False):
            return self._organize_deterministic(bundle)

        cache = {} if cache is None else cache
        merged = []
        seen = set()

        def process(start, records):
            source = format_records_for_llm(records, max_field_chars=6000)
            digest = hashlib.sha256((topic + EVIDENCE_SYSTEM + EVIDENCE_USER + source).encode()).hexdigest()
            key = f"v1:{start}:{len(records)}:{digest}"
            saved = cache.get(key)
            if saved is None:
                try:
                    items = self._extract(topic, records, source)
                except LLMError as exc:
                    if getattr(exc, "error_kind", "") != "length" or len(records) == 1:
                        raise
                    saved = "split"
                else:
                    saved = [vars(item).copy() for item in items]
                cache[key] = saved
                if on_batch:
                    on_batch(start, len(records), "截断，拆分" if saved == "split" else "已保存")
            elif on_batch:
                on_batch(start, len(records), "复用")
            if saved == "split":
                mid = len(records) // 2
                process(start, records[:mid])
                process(start + mid, records[mid:])
                return
            for row in saved:
                item = Evidence(**row)
                item.reference_index += start
                identity = (item.reference_index, _normalized(item.claim), _normalized(item.excerpt))
                if identity not in seen:
                    seen.add(identity)
                    item.eid = f"E{len(merged)+1}"
                    merged.append(item)

        start = size = 0
        for i, record in enumerate(bundle.records):
            chars = len(format_records_for_llm([record], max_field_chars=6000))
            if i > start and (i-start >= 4 or size+chars > 10000):
                process(start, bundle.records[start:i])
                start, size = i, 0
            size += chars
        process(start, bundle.records[start:])
        if not merged:
            raise LLMError("没有可追溯的有效证据摘录；请补充真实摘要或开放全文后重试")
        return merged

    def _extract(self, topic, records, source):
        messages = [
            {"role": "system", "content": EVIDENCE_SYSTEM + "\n本批按局部编号，每篇最多两条关键证据，取最短充分连续摘录。无支持时返回空 claims。"},
            {
                "role": "user",
                "content": EVIDENCE_USER.format(
                    topic=topic, records=source
                ),
            },
        ]
        payload = self.client.think_json(messages, temperature=0.1)
        claims = payload.get("claims") if isinstance(payload, dict) else None
        if not isinstance(claims, list):
            raise LLMError("证据整理返回格式无效；不能继续生成未经支撑的正式科普稿")
        evidences: List[Evidence] = []
        counts = {}
        for claim in claims[:40]:
            if not isinstance(claim, dict):
                continue
            text = str(claim.get("claim") or "").strip()
            excerpt = str(claim.get("excerpt") or "").strip()
            n = claim.get("reference_index")
            if type(n) is not int or not 1 <= n <= len(records) or not text or not excerpt:
                continue
            record = records[n-1]
            access, source_text = _source_excerpt(record)
            if access == "fulltext" and _normalized(excerpt) not in _normalized(source_text):
                access, source_text = "abstract", str(record.get("abstract") or "")[:6000]
            # The model is never allowed to treat titles alone as scientific findings.
            # Exact substring check validates provenance, NOT semantic entailment.
            if not source_text or _normalized(excerpt) not in _normalized(source_text):
                continue
            if counts.get(n, 0) >= 2:
                continue
            counts[n] = counts.get(n, 0) + 1
            category = claim.get("category")
            if category not in {"hazard", "exposure_risk", "mechanism", "background"}:
                category = "background"
            evidences.append(Evidence(eid=f"E{len(evidences)+1}", claim=text,
                category=category, sources=[str(record.get("source") or "未注明")],
                confidence="medium", status=STATUS_VERIFIED,
                url=canonical_url(record),
                study_type=str(claim.get("study_type") or record.get("pub_type") or "未知"),
                applicability=str(claim.get("applicability") or "未说明，不外推"),
                limitations=str(claim.get("limitations") or "未知，需核实混杂及偏倚"),
                locator=str(record.get("fulltext_locator") if access == "fulltext" else access), year=str(record.get("year") or ""),
                reference_index=n, excerpt=excerpt, access_level=access,
                note="已核对摘录存在；论断与原文含义是否一致仍需人工核查。"))
        if claims and not evidences:
            raise LLMError("当前批次摘录均未匹配原文，未保存该批次")
        return evidences

    def _organize_deterministic(self, bundle: EvidenceBundle) -> List[Evidence]:
        """不依赖模型的兜底整理：每条记录本身就是一条证据。

        分类靠关键词规则，**只做粗粒度归类**，不生成新的论断，
        因此不存在编造风险。
        """
        evidences: List[Evidence] = []
        for idx, record in enumerate(bundle.records[:40], start=1):
            title = str(record.get("title") or "").strip()
            if not title:
                continue
            evidences.append(
                Evidence(
                    eid=f"E{idx}",
                    claim=title,
                    category=_guess_category(f"{title} {record.get('abstract', '')}"),
                    sources=[str(record.get("source") or "未知来源")],
                    confidence="low" if bundle.demo else "medium",
                    status=STATUS_NOT_RUN,
                    reference_index=idx, access_level="metadata", note="演示线索：题名不等于科学结论",
                    url=str(record.get("url") or ""),
                    year=str(record.get("year") or ""),
                )
            )
        return evidences


_HAZARD_WORDS = (
    "carcinogen",
    "carcinogenic",
    "cancer",
    "tumou",
    "tumor",
    "neoplas",
    "mutagen",
    "genotoxic",
    "iarc",
    "monograph",
    "hazards classification",
)
_EXPOSURE_WORDS = (
    "exposure",
    "occupational",
    "dose",
    "dose-response",
    "risk",
    "incidence",
    "mortality",
    "prevalence",
    "workers",
    "inhalation",
    "ingestion",
    "dermal",
)


def _guess_category(text: str) -> str:
    lowered = (text or "").lower()
    if any(word in lowered for word in _EXPOSURE_WORDS):
        return "exposure_risk"
    if any(word in lowered for word in _HAZARD_WORDS):
        return "hazard"
    return "background"


# --------------------------------------------------------------------------- #
# 大纲
# --------------------------------------------------------------------------- #


class OutlineWriter:
    """文章大纲生成。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client

    def build(self, topic: str, evidences: List[Evidence], brief: str = "") -> Outline:
        if not evidences:
            return Outline(
                title=topic,
                status=STATUS_NOT_RUN,
                missing=["当前没有任何可用证据条目，无法生成大纲"],
            )

        evidence_text = _format_evidences(evidences)

        if getattr(self.client, "demo", False):
            return self._build_deterministic(topic, evidences)

        messages = [
            {"role": "system", "content": OUTLINE_SYSTEM + "\n" + brief},
            {"role": "user", "content": OUTLINE_USER.format(topic=topic, evidence=evidence_text)},
        ]
        try:
            payload = self.client.think_json(messages, temperature=0.2)
        except LLMError as exc:
            outline = self._build_deterministic(topic, evidences)
            outline.raw = f"模型大纲生成失败（{exc}），已回退到结构化模板大纲。"
            return outline

        if not isinstance(payload, dict) or not payload.get("sections"):
            return self._build_deterministic(topic, evidences)

        sections: List[Dict[str, Any]] = []
        for section in payload.get("sections") or []:
            if not isinstance(section, dict):
                continue
            heading = str(section.get("heading") or "").strip()
            if not heading:
                continue
            sections.append(
                {
                    "heading": heading,
                    "presentation": section_presentation(section),
                    "purpose": str(section.get("purpose") or ""),
                    "points": [str(p) for p in (section.get("points") or [])],
                    "evidence_refs": [str(r) for r in (section.get("evidence_refs") or [])],
                    "target_chars": int(section.get("target_chars") or 400),
                }
            )

        return Outline(
            title=str(payload.get("title") or topic),
            subtitle=str(payload.get("subtitle") or ""),
            sections=sections,
            missing=[str(m) for m in (payload.get("missing") or [])],
            status=STATUS_VERIFIED,
        )

    def _build_deterministic(self, topic: str, evidences: List[Evidence]) -> Outline:
        """结构化模板大纲（演示模式 / 模型失败时使用）。

        只做**结构**层面的安排，不产生新的科学论断。
        """
        hazard = [e for e in evidences if e.category == "hazard"]
        exposure = [e for e in evidences if e.category == "exposure_risk"]
        mechanism = [e for e in evidences if e.category == "mechanism"]
        other = [e for e in evidences if e.category == "background"]

        sections: List[Dict[str, Any]] = [
            {
                "heading": "它是什么",
                "purpose": "给出该物质的定义与基本属性，让读者知道在说谁",
                "points": [e.claim for e in other[:3]] or ["（证据不足，待补充该物质的背景资料）"],
                "evidence_refs": [e.eid for e in other[:3]],
                "target_chars": 300,
            },
            {
                "heading": "权威机构怎么定性",
                "purpose": "说明危害识别的结论来自哪个机构、依据是什么",
                "points": [e.claim for e in hazard[:3]] or ["（尚未检索到权威分类证据，待补充）"],
                "evidence_refs": [e.eid for e in hazard[:3]],
                "target_chars": 450,
            },
            {
                "heading": "可能通过什么途径伤害人体",
                "purpose": "用通俗语言说明作用机制，解释因果链条",
                "points": [e.claim for e in mechanism[:3]] or ["（尚未检索到机制证据，待补充）"],
                "evidence_refs": [e.eid for e in mechanism[:3]],
                "target_chars": 450,
            },
            {
                "heading": "真实世界里暴露有多大",
                "purpose": "讲清楚危害识别不等于日常风险，暴露场景与剂量才是关键",
                "points": [e.claim for e in exposure[:3]] or ["（尚未检索到暴露与风险证据，待补充）"],
                "evidence_refs": [e.eid for e in exposure[:3]],
                "target_chars": 500,
            },
            {
                "heading": "普通人该怎么办",
                "purpose": "转述权威机构的公共健康建议，不给个体化医疗建议",
                "points": [
                    "优先转述 WHO / 疾控机构对该物质的公开建议（需在证据中确认后引用）",
                    "说明哪些场景属于高暴露人群（如职业接触）",
                ],
                "evidence_refs": [],
                "target_chars": 350,
            },
            {
                "heading": "我们还不知道什么",
                "purpose": "说明证据的局限与仍存在的争议",
                "points": [
                    "现有证据在哪些环节存在不一致或缺口",
                    "哪些问题需要更长期的人群随访才能回答",
                ],
                "evidence_refs": [],
                "target_chars": 300,
            },
        ]
        return Outline(
            title=f"{topic}：危害是什么，风险有多大",
            subtitle="区分物质本身的致癌性与日常接触的实际风险",
            sections=sections,
            missing=[
                "权威机构对该物质的正式分类结论原文",
                "本地区实际暴露水平数据",
            ],
            status=STATUS_NOT_RUN if getattr(self.client, "demo", False) else STATUS_VERIFIED,
        )


# --------------------------------------------------------------------------- #
# 成稿
# --------------------------------------------------------------------------- #


class ArticleWriter:
    """正文生成。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client

    def write(
        self,
        topic: str,
        outline: Outline,
        evidences: List[Evidence],
        references: List[Dict[str, Any]],
        *,
        style_text: str = "",
    ) -> str:
        evidence_text = _format_evidences(evidences)
        reference_text = _format_references(references)

        system = WRITER_SYSTEM
        if style_text.strip():
            system += "\n" + STYLE_INJECTION.format(style=style_text.strip())

        if getattr(self.client, "demo", False):
            return self._write_demo(topic, outline, evidences, references)

        messages = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": WRITER_USER.format(
                    topic=topic,
                    outline=outline.to_markdown(),
                    evidence=evidence_text,
                    references=reference_text,
                ),
            },
        ]
        article = self.client.think(messages, temperature=0.6)
        return attach_references(article, references)

    def _write_demo(
        self,
        topic: str,
        outline: Outline,
        evidences: List[Evidence],
        references: List[Dict[str, Any]],
        *,
        note: str = "",
    ) -> str:
        """演示模式正文。

        明确标注为占位文本，**不冒充成稿**；但引用的证据条目是真实检索结果。
        """
        lines: List[str] = [
            f"# {outline.title or topic}",
            "",
            "> 【演示数据】未配置 LLM_API_KEY，以下为结构占位文本，"
            "**不是**成稿。下方证据条目为真实检索结果。",
            "",
        ]
        if note:
            lines += [f"> 占位原因：{note}", ""]
        for section in outline.sections:
            lines.append(f"## {section.get('heading', '')}")
            lines.append("")
            lines.append(f"（本节回答：{section.get('purpose', '')}）")
            lines.append("")
            for point in section.get("points") or []:
                lines.append(f"- {point}")
            refs = section.get("evidence_refs") or []
            if refs:
                lines.append("")
                lines.append(f"对应证据：{', '.join(refs)}")
            lines.append("")
        if references:
            lines.append("## 参考文献")
            lines.append("")
            for idx, ref in enumerate(references, start=1):
                lines.append(f"{idx}. {_reference_line(ref)}")
        return "\n".join(lines).strip()


# --------------------------------------------------------------------------- #
# 参考文献
# --------------------------------------------------------------------------- #


def _normalized(text: str) -> str:
    return " ".join(str(text).split())


def _source_excerpt(record: Dict[str, Any]) -> tuple[str, str]:
    if record.get("is_retracted") or record.get("is_demo"):
        return "metadata", ""
    if (record.get("official_classification_verified") and not record.get("degraded")
            and record.get("url") == "https://monographs.iarc.who.int/list/"):
        return "official_classification", record.get("official_excerpt") or ""
    abstract = str(record.get("abstract") or "").strip()
    fulltext = str(record.get("fulltext_excerpt") or "").strip()
    if fulltext and record.get("fulltext_locator"):
        return "fulltext", fulltext[:6000]
    if abstract:
        return "abstract", abstract[:6000]
    return "metadata", ""


def reference_corpus(bundle: EvidenceBundle, limit: int = 15) -> EvidenceBundle:
    """Return a stable, deduplicated source set. The same ordering drives all stages."""
    from .selection import select
    if not isinstance(bundle, EvidenceBundle):
        return [r for r in bundle.records if r.get("title")][:limit]
    return replace(bundle, records=select(bundle, limit))


def build_references(bundle: EvidenceBundle, limit: int = 15, *, selected=False) -> List[Dict[str, Any]]:
    """Use the exact same source ordering as the evidence extractor."""
    corpus = bundle if selected else reference_corpus(bundle, limit)
    records = corpus.records if isinstance(corpus, EvidenceBundle) else corpus
    references = []
    for record in records:
        references.append({"index": len(references)+1,
            **{k: _clean_field(record.get(k)) for k in ("authors", "title", "journal", "year", "doi", "pmid", "pmcid", "url", "source")},
            "access_level": _source_excerpt(record)[0],
            "degraded": bool(record.get("degraded")),
            "classification": record.get("classification", ""),
            "official_classification_verified": _source_excerpt(record)[0] == "official_classification"})
    for ref in references:
        ref["url"] = canonical_url(ref)
    return references


def _clean_field(value: Any) -> str:
    """把字段洗成干净字符串。

    上游接口偶尔会给出 ``None``、字符串 ``"None"`` / ``"null"`` 这类占位值，
    直接落进参考文献会显示成 "None"，必须当空值处理。
    """
    text = str(value if value is not None else "").strip()
    if text.lower() in {"none", "null", "nan", "n/a", "unknown"}:
        return ""
    return text


def _reference_line(ref: Dict[str, Any]) -> str:
    fields = [_clean_field(ref.get(k)).rstrip(".。 ") for k in ("authors", "title", "journal", "year")]
    return (". ".join(filter(None, fields)) + ". " + canonical_url(ref)).strip()


def canonical_url(ref):
    doi = re.sub(r"^https?://(?:dx\.)?doi.org/", "", str(ref.get("doi") or ""), flags=re.I)
    if re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", doi):
        return "https://doi.org/" + doi
    if str(ref.get("pmid") or "").isdigit():
        return f"https://pubmed.ncbi.nlm.nih.gov/{ref['pmid']}/"
    if re.fullmatch(r"PMC\d+", str(ref.get("pmcid") or "")):
        return f"https://pmc.ncbi.nlm.nih.gov/articles/{ref['pmcid']}/"
    url = str(ref.get("url") or "")
    return url if re.fullmatch(r"https?://[^\s<>]+", url) and not re.search(r"sci[-.]?hub|\[svg\]", url, re.I) else ""


def _format_references(references: List[Dict[str, Any]]) -> str:
    if not references:
        return "（无可用参考文献）"
    return "\n".join(
        f"{idx}. {_reference_line(ref)}" for idx, ref in enumerate(references, start=1)
    )


def _format_evidences(evidences: List[Evidence]) -> str:
    if not evidences:
        return "（无可用证据）"
    lines = []
    for item in evidences:
        lines.append(
            f"[{item.eid}]（{item.category_label}｜置信度:{item.confidence}）{item.claim}"
            + (f"｜来源: {', '.join(item.sources)}" if item.sources else "")
            + (f"｜{item.url}" if item.url else "")
            + (f"｜对应正文引用 [{item.reference_index}]｜访问级别 {item.access_level}｜{item.study_type}｜{item.applicability}｜局限：{item.limitations}｜{item.verification}｜原文摘录：{item.excerpt}" if item.reference_index else "")
            + (f"｜说明：{item.note}" if item.note else "")
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 引用编号提取（供核查环节使用）
# --------------------------------------------------------------------------- #

_CITE_RE = re.compile(r"\[(\d{1,3}(?:\s*[,，、;；–—-]\s*\d{1,3})*)\]")
_REFERENCE_HEADING = re.compile(r"(?im)^\s{0,3}#{1,6}\s*(?:参考文献|资料来源|参考资料|References|Bibliography)\s*[:：]?\s*$")


def body_only(markdown: str) -> str:
    hit = _REFERENCE_HEADING.search(markdown or "")
    return markdown[:hit.start()] if hit else (markdown or "")


def attach_references(markdown: str, references: List[Dict[str, Any]]) -> str:
    """Rebuild bibliography from retrieved records, never from model-produced citations."""
    body = body_only(markdown).rstrip()
    if not references:
        return body
    return body + "\n\n## 参考文献\n\n" + "\n".join(
        f"{idx}. {_reference_line(ref)}" for idx, ref in enumerate(references, 1))


def extract_citation_numbers(markdown: str) -> List[int]:
    numbers = set()
    for match in _CITE_RE.findall(body_only(markdown)):
        for part in re.split(r"[,，、;；]", match):
            ends = re.split(r"[-–—]", part)
            try:
                a = int(ends[0]); b = int(ends[-1])
            except ValueError:
                continue
            if a <= b:
                numbers.update(range(a, b+1))
    return sorted(numbers)


def compact_citations(markdown, references, evidences):
    """在审核前建立发表编号，原始候选另存。越界编号保留明确错误标记。"""
    mapping = {}
    def convert(match):
        numbers = []
        for token in re.split(r"[,，、;；]", match.group(1)):
            part = extract_citation_numbers("[" + token.strip() + "]")
            if not part:
                return "【引用待核实】"
            numbers.extend(part)
        if not numbers or any(n < 1 or n > len(references) for n in numbers):
            return "【引用待核实】"
        return "[" + ",".join(str(mapping.setdefault(n, len(mapping)+1)) for n in numbers) + "]"
    body = _CITE_RE.sub(convert, body_only(markdown))
    body = re.sub(r"\[\d{4,}\]", "【引用待核实】", body)
    refs = [dict(references[n-1], index=i) for n,i in mapping.items()]
    items = [replace(e, reference_index=mapping[e.reference_index]) for e in evidences
             if e.reference_index in mapping]
    return attach_references(body, refs), refs, items


def body_length(markdown):
    text = re.split(r"(?m)^#{1,6}\s*(?:审核报告|证据附录|研究日志|内部研究日志)", body_only(markdown))[0]
    text = re.sub(r"(?m)^#\s+.*$|!\[.*?\]\(.*?\)", "", text)
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", _CITE_RE.sub("", text))
    return len(re.sub(r"[\s#*_~\x60>|]+|(?m:^\d+\.\s)", "", text))
