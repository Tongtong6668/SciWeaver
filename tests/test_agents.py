"""智能体层测试（离线）。"""

from __future__ import annotations

from sciweaver.agents.evidence_agent import EvidenceAgent, _dedupe, _parse_action, _parse_output
from sciweaver.agents.layout_agent import LayoutPlanner
from sciweaver.agents.planner import FALLBACK_STEPS, ResearchPlanner
from sciweaver.agents.reviewer import heuristic_review
from sciweaver.agents.types import (
    STATUS_NOT_RUN,
    STATUS_VERIFIED,
    Evidence,
    Review,
)
from sciweaver.agents.writer import build_references, extract_citation_numbers
from sciweaver.llm.client import DemoClient, parse_json_loose
from sciweaver.tools.base import ToolResult
from sciweaver.tools.registry import ToolBox


class FakeTool:
    def __init__(self):
        self.name = "fake_search"
        self.source = "Fake"
        self.description = "假工具"

    def run(self, query: str, **kwargs):
        return ToolResult(
            ok=True,
            content=f"结果: {query}",
            records=[{"title": f"{query} 标题", "doi": "10.1/" + str(abs(hash(query)) % 999)}],
            source=self.source,
        )


# --------------------------------------------------------------------------- #
# 引用编号
# --------------------------------------------------------------------------- #


def test_extract_citation_numbers():
    assert extract_citation_numbers("结论[1]。补充[2][3]。") == [1, 2, 3]


def test_extract_citation_range():
    assert extract_citation_numbers("见[1-3]") == [1, 2, 3]


def test_extract_citation_none():
    assert extract_citation_numbers("没有引用") == []


# --------------------------------------------------------------------------- #
# 确定性审核规则
# --------------------------------------------------------------------------- #


def test_missing_citation_is_high_severity():
    issues = heuristic_review("正文提到[5]。", references=[{"title": "A"}])
    missing = [i for i in issues if i.type == "文献"]
    assert missing
    assert missing[0].severity == "high"


def test_hazard_risk_conflation_detected():
    issues = heuristic_review("只要接触石棉就会得癌症。", references=[])
    assert any(i.type == "危害与风险混淆" for i in issues)


def test_overclaim_detected():
    issues = heuristic_review("研究一定会导致这种结果。", references=[])
    assert any(i.type == "越界结论" for i in issues)


def test_medical_advice_detected():
    issues = heuristic_review("建议你立即服用药物控制病情。", references=[])
    assert any(i.type == "误导性建议" for i in issues)


def test_ai_phrases_flagged():
    issues = heuristic_review("众所周知，令人不寒而栗。综上所述，如上所述。", references=[])
    assert any(i.type == "语言" for i in issues)


def test_emoji_flagged():
    issues = heuristic_review("这个结论很震惊😱", references=[])
    assert any("Emoji" in i.detail for i in issues)


def test_missing_hazard_evidence_flagged():
    issues = heuristic_review("普通正文。", references=[], evidence=[Evidence(eid="E1", claim="x", category="background")])
    assert any(i.type == "支撑" and i.severity == "high" for i in issues)


def test_clean_article_no_issues():
    text = "石棉是天然纤维状矿物[1]。国际癌症研究机构将其列为 1 类致癌物。" \
           "需要强调的是，这是一个关于物质属性的判断。"
    issues = heuristic_review(text, references=[{"title": "WHO"}])
    serious = [i for i in issues if i.severity in {"high", "medium"}]
    assert serious == []


# --------------------------------------------------------------------------- #
# 计划 / 演示模式
# --------------------------------------------------------------------------- #


def test_planner_demo_mode_uses_fallback():
    plan = ResearchPlanner(DemoClient()).plan("石棉")
    assert plan.status == STATUS_NOT_RUN
    assert len(plan.steps) == len(FALLBACK_STEPS)
    assert "演示模式" in plan.note


def test_planner_empty_topic():
    plan = ResearchPlanner(DemoClient()).plan("  ")
    assert plan.status == STATUS_NOT_RUN
    assert plan.steps == []


# --------------------------------------------------------------------------- #
# 证据
# --------------------------------------------------------------------------- #


def test_dedupe_records():
    records = [
        {"title": "A", "doi": "10.1/x"},
        {"title": "A", "doi": "10.1/x"},
        {"title": "B", "doi": "10.1/y"},
    ]
    assert len(_dedupe(records)) == 2


def test_build_references_filters_empty_titles():
    bundle = type(
        "B",
        (),
        {
            "records": [
                {"title": "A", "doi": "10.1/x", "authors": "X", "journal": "J", "year": "2020"},
                {"title": "", "doi": "10.1/y"},
            ]
        },
    )()
    refs = build_references(bundle)
    assert len(refs) == 1
    assert refs[0]["title"] == "A"


def test_react_output_parsing():
    text = "Thought: 我需要先查分类\nAction: europe_pmc_search[asbestos]"
    thought, action = _parse_output(text)
    assert thought == "我需要先查分类"
    assert _parse_action(action) == ("europe_pmc_search", "asbestos")


def test_react_finish_action():
    _, action = _parse_output("Thought: 够了\nAction: Finish[结论如下]")
    assert action.startswith("Finish")


def test_evidence_agent_demo_uses_real_tools():
    """演示模式下模型是占位，但检索照常执行（这里用假工具代替真实接口）。"""
    toolbox = ToolBox([FakeTool()])
    agent = EvidenceAgent(DemoClient(), toolbox)
    plan = ResearchPlanner(DemoClient()).plan("石棉")
    bundle = agent.collect("石棉", plan)
    assert bundle.count > 0
    assert bundle.demo is True
    assert bundle.status == STATUS_VERIFIED


# --------------------------------------------------------------------------- #
# 排版方案
# --------------------------------------------------------------------------- #


def test_theme_recommendation_academic():
    planner = LayoutPlanner()
    md = "# 标题\n\n## 一\n\n正文[1]。\n\n## 二\n\n正文[2]。\n\n## 三\n\n正文[3]。\n\n## 四\n\n正文[4]。\n"
    theme, _ = planner.recommend_theme(md)
    assert theme in {"academic", "minimal", "modern"}


def test_theme_recommendation_modern_for_tables():
    planner = LayoutPlanner()
    md = "# 标题\n\n正文[1] [2] [3]。\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    theme, rationale = planner.recommend_theme(md)
    assert theme == "modern"
    assert "表格" in rationale


def test_theme_recommendation_minimal_for_long_prose():
    planner = LayoutPlanner()
    md = "# 标题\n\n" + "这是一段很长的正文内容。" * 100
    theme, _ = planner.recommend_theme(md)
    assert theme == "minimal"


def test_layout_plan_structure():
    planner = LayoutPlanner()
    plan = planner.plan("# 标题\n\n## 小节\n\n正文。\n\n- 列表\n")
    assert plan.blocks
    roles = {b["role"] for b in plan.blocks}
    assert "标题" in roles


# --------------------------------------------------------------------------- #
# JSON 宽松解析
# --------------------------------------------------------------------------- #


def test_parse_json_loose_plain():
    assert parse_json_loose('{"a": 1}') == {"a": 1}


def test_parse_json_loose_fenced():
    assert parse_json_loose('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_loose_embedded():
    assert parse_json_loose('好的，结果是：{"a": 2} 以上。') == {"a": 2}


def test_parse_json_loose_failure_returns_default():
    assert parse_json_loose("完全不是 JSON", default={"x": 1}) == {"x": 1}


# --------------------------------------------------------------------------- #
# 审核意见的定位追溯
# --------------------------------------------------------------------------- #

_LOCATOR_MD = """# 石棉科普

## 一、它是什么
石棉是一组纤维状硅酸盐矿物。

## 二、危害与风险
只要接触石棉就一定会得癌，这种说法不准确。

## 三、给读者的建议
你应该立即购买防护装备。
"""


def test_review_issue_has_line_and_section():
    issues = heuristic_review(_LOCATOR_MD, references=[])
    located = {i.type: i for i in issues}
    assert "越界结论" in located
    assert located["越界结论"].line == 7
    assert located["越界结论"].section == "二、危害与风险"
    assert "误导性建议" in located
    assert located["误导性建议"].line == 10
    assert located["误导性建议"].section == "三、给读者的建议"


def test_review_location_label():
    issues = heuristic_review(_LOCATOR_MD, references=[])
    for issue in issues:
        if issue.line:
            assert "第" in issue.location and "行" in issue.location


def test_review_markdown_includes_location_column():
    issues = heuristic_review(_LOCATOR_MD, references=[])
    from sciweaver.agents.types import Review

    report = Review(verdict="needs_revision", issues=issues).to_markdown()
    assert "| # | 位置 | 类型 |" in report
    assert "二、危害与风险" in report
