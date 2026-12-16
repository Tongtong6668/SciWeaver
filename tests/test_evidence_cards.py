"""证据卡片与致癌物档案的测试。

覆盖：全文提取（离线 XML）、访问级别判定、分类来源判定、档案完整度检查。
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from sciweaver.agents.carcinogen_kb import (  # noqa: E402
    CarcinogenAgent,
    classify_source,
    extract_class_mention,
)
from sciweaver.agents.evidence_cards import EvidenceCardAgent  # noqa: E402
from sciweaver.knowledge.editorial import (  # noqa: E402
    ACCESS_ABSTRACT,
    ACCESS_FULLTEXT,
    ACCESS_METADATA,
    SOURCE_DEGRADED,
    SOURCE_MANUAL,
    SOURCE_OFFICIAL,
    SOURCE_PAPER,
)
from sciweaver.tools.fulltext import parse_fulltext_xml  # noqa: E402

# 一段精简的 Europe PMC 风格全文 XML（结构与真实响应一致）
SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<pmc-articleset>
 <article article-type="research-article">
  <front>
   <article-meta>
    <title-group>
     <article-title>Asbestos and pleural disease in workers</article-title>
    </title-group>
    <license><license-p>Creative Commons Attribution License</license-p></license>
   </article-meta>
  </front>
  <body>
   <sec id="s1">
    <title>Background</title>
    <body>
     <p>Asbestos has been used in industry for more than a century.</p>
     <p>Workers in the textile industry had the highest exposure levels.</p>
    </body>
   </sec>
   <sec id="s2">
    <title>Methods</title>
    <body>
     <p>We followed 1200 workers for 30 years.</p>
     <sec id="s2-1">
      <title>Statistical analysis</title>
      <body>
       <p>Cox proportional hazards models were applied to the cohort.</p>
      </body>
     </sec>
    </body>
   </sec>
   <sec id="s3">
    <title>Conclusions</title>
    <body>
     <p>Asbestos exposure was associated with increased mesothelioma risk.</p>
    </body>
   </sec>
  </body>
 </article>
</pmc-articleset>
"""


# --------------------------------------------------------------------------- #
# 全文提取
# --------------------------------------------------------------------------- #


def test_fulltext_parses_sections_and_paragraphs() -> None:
    doc = parse_fulltext_xml(SAMPLE_XML, pmcid="PMC123456")
    assert doc.ok is True
    assert doc.title == "Asbestos and pleural disease in workers"
    assert "Creative Commons" in doc.license

    titles = {s.title for s in doc.sections}
    assert "Background" in titles
    assert "Methods" in titles
    assert "Conclusions" in titles
    # 嵌套小节保留自己的标题
    assert "Statistical analysis" in titles


def test_fulltext_paragraph_locator_is_stable() -> None:
    doc = parse_fulltext_xml(SAMPLE_XML, pmcid="PMC123456")
    hit = doc.find_paragraphs("mesothelioma risk")
    assert len(hit) == 1
    assert hit[0].title == "Conclusions"
    assert "Conclusions" in hit[0].locator
    assert "第 1 段" in hit[0].locator


def test_fulltext_empty_body_is_reported() -> None:
    doc = parse_fulltext_xml("<pmc-articleset><article></article></pmc-articleset>", pmcid="PMC0")
    assert doc.ok is False
    assert doc.error


# --------------------------------------------------------------------------- #
# 证据卡片
# --------------------------------------------------------------------------- #


def test_card_access_level_upgrades_with_abstract_and_fulltext() -> None:
    agent = EvidenceCardAgent(None)

    meta_only = agent.build([{"title": "A paper", "doi": "10.1/x"}])
    assert meta_only.cards[0].access_level == ACCESS_METADATA
    assert meta_only.cards[0].supports_conclusion is False

    with_abs = agent.build([{"title": "B paper", "abstract": "We found that..."}])
    assert with_abs.cards[0].access_level == ACCESS_ABSTRACT
    assert with_abs.cards[0].supports_conclusion is True

    doc = parse_fulltext_xml(SAMPLE_XML, pmcid="PMC123456")
    with_ft = agent.build(
        [{"title": "C paper", "pmcid": "PMC123456"}],
        fulltexts={"PMC123456": doc},
    )
    card = with_ft.cards[0]
    assert card.access_level == ACCESS_FULLTEXT
    assert card.excerpt
    assert card.locator


def test_card_excerpt_uses_fulltext_when_claim_matches() -> None:
    agent = EvidenceCardAgent(None)
    doc = parse_fulltext_xml(SAMPLE_XML, pmcid="PMC123456")
    result = agent.build(
        [{"title": "C paper", "pmcid": "PMC123456", "claim": "mesothelioma risk"}],
        fulltexts={"PMC123456": doc},
    )
    card = result.cards[0]
    assert "mesothelioma" in card.excerpt
    assert "Conclusions" in card.locator


def test_card_numbers_are_sequential() -> None:
    agent = EvidenceCardAgent(None)
    result = agent.build(
        [{"title": "A"}, {"title": "B"}, {"title": "C"}],
    )
    assert [c.evidence_no for c in result.cards] == ["E1", "E2", "E3"]


def test_card_skips_records_without_title() -> None:
    agent = EvidenceCardAgent(None)
    result = agent.build([{"doi": "10.1/x"}])
    assert len(result.cards) == 0
    assert len(result.skipped) == 1


def test_metadata_only_cards_are_flagged_in_notes() -> None:
    agent = EvidenceCardAgent(None)
    result = agent.build([{"title": "A paper"}])
    assert result.notes
    assert "仅元数据" in result.notes[0]


def test_evidence_summary_markdown() -> None:
    agent = EvidenceCardAgent(None)
    result = agent.build([{"title": "A paper", "abstract": "We found..."}])
    text = agent.summarize_for_prompt(result.cards)
    assert "[E1]" in text
    assert "可支撑结论" in text


# --------------------------------------------------------------------------- #
# 分类来源判定
# --------------------------------------------------------------------------- #


def test_official_source_is_usable() -> None:
    verdict = classify_source("IARC Monographs Vol 100（2012）")
    assert verdict.source_type == SOURCE_OFFICIAL
    assert verdict.usable_as_official is True


def test_degraded_source_is_not_usable_as_official() -> None:
    """降级路径（检索到的 IARC 出版物）不能冒充官方分类。"""
    verdict = classify_source("Europe PMC 检索到的 IARC 出版物")
    assert verdict.source_type == SOURCE_DEGRADED
    assert verdict.usable_as_official is False
    assert "不等同" in verdict.note or "核实" in verdict.note


def test_paper_source_mentioning_iarc_is_not_official() -> None:
    verdict = classify_source("某篇综述提到 IARC 分类")
    assert verdict.source_type == SOURCE_PAPER
    assert verdict.usable_as_official is False


def test_manual_source_is_not_official() -> None:
    verdict = classify_source("")
    assert verdict.source_type == SOURCE_MANUAL
    assert verdict.usable_as_official is False
    assert "核实" in verdict.note


def test_class_mention_extraction() -> None:
    assert extract_class_mention("IARC 已将其列为 1 类致癌物") == "1"
    assert extract_class_mention("classified as Group 2A") == "2A"
    assert extract_class_mention("Group 2B") == "2B"
    assert extract_class_mention("相关讨论") == ""


def test_classification_requires_official_source() -> None:
    agent = CarcinogenAgent(None)
    # 材料里有明确分类，但来源不是官方评估 → 不可引用
    verdict = agent.classify_from_text("列为 1 类致癌物", source="Europe PMC 检索结果")
    assert verdict.iarc_class == "1"
    assert verdict.usable_as_official is False


# --------------------------------------------------------------------------- #
# 档案
# --------------------------------------------------------------------------- #


def test_draft_from_manual_sets_verified_flag_by_source() -> None:
    agent = CarcinogenAgent(None)
    official = agent.draft_from_manual(
        name_cn="石棉",
        iarc_class="1",
        iarc_source="IARC Monographs Vol 100",
    )
    assert official.iarc_source_type == SOURCE_OFFICIAL
    assert official.to_store_fields()["iarc_verified"] is True

    manual = agent.draft_from_manual(name_cn="某物质", iarc_class="2B")
    assert manual.to_store_fields()["iarc_verified"] is False


def test_hazard_and_risk_are_separated() -> None:
    agent = CarcinogenAgent(None)
    draft = agent.draft_from_manual(
        name_cn="石棉",
        iarc_class="1",
        cancer_types="间皮瘤",
        human_evidence="队列研究充分",
        animal_evidence="阳性",
        exposure_sources="石棉开采",
        occupational="石棉工",
    )
    groups = agent.hazard_risk_separator(draft)
    assert "危害识别" in groups and "暴露与风险" in groups
    hazard_text = " ".join(groups["危害识别"])
    risk_text = " ".join(groups["暴露与风险"])
    assert "IARC 分类" in hazard_text
    assert "人体研究证据" in hazard_text
    assert "职业暴露" in risk_text
    # 风险组不应混入分类信息
    assert "IARC 分类" not in risk_text


def test_completeness_check_lists_missing_fields() -> None:
    agent = CarcinogenAgent(None)
    draft = agent.draft_from_manual(name_cn="石棉")
    missing = agent.check_completeness(draft)
    assert "英文名称" in missing
    assert "IARC 分类" in missing
    assert "最后核实时间" in missing
    assert "中文名称" not in missing


def test_class_explanation_present() -> None:
    assert "证据" in CarcinogenAgent.class_explanation("1")
    assert CarcinogenAgent.class_explanation("") == ""
