"""语言质量审核测试。

重点验证两件事：

1. **不靠删词判断自然度**——一篇信息密度高的自然科普文不该被判差；
2. **模板腔能被抓住**——机械连接、空洞开头、问答式标题等能定位到原文。
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from sciweaver.agents.language_quality import (  # noqa: E402
    LanguageQualityAgent,
    compute_metrics,
    split_body_paragraphs,
)
from sciweaver.agents.types import STATUS_NOT_RUN  # noqa: E402

# 一篇"自然"的高信息密度科普稿——不应被判成差
NATURAL_ARTICLE = """# 石棉的 1 类分类到底意味着什么

国际癌症研究机构（IARC）在 2012 年的第 100 卷专论中，把石棉列为 1 类致癌物。

石棉不是单一物质，而是六类纤维状硅酸盐矿物的统称。其中温石棉（Chrysotile）呈卷曲状，
可弯曲，占历史使用量的九成以上；青石棉（Crocidolite）笔直而硬，致病性更强。

关键在于纤维能否进入肺泡。直径小于约 3～5 微米的纤维才能被深入吸入，
长度超过 40 微米的则难以被巨噬细胞完全包裹，反而造成持续炎症。

中国石棉厂的一项 30 年队列研究纳入 1200 名纺织工人， mesothelioma 发病率
显著高于对照人群，相对风险约 4.7 倍（95% CI 2.9–7.6）。

石棉水泥瓦在正常使用状态下纤维被水泥基体包裹，释放量很低。
但老旧建筑拆解时瞬间释放大量纤维，这是公众最常见的严重暴露场景。
"""

# 一篇"模板腔"的稿子——应被抓
TEMPLATED_ARTICLE = """# 震惊！石棉竟然这么危险？！

众所周知，石棉是一种非常有害的物质。

首先，石棉的危害很大。其次，石棉会导致很多疾病。最后，石棉的危害不容忽视。

## 什么是石棉？

石棉是一种矿物质。

## 为什么石棉致癌？

石棉致癌的原因很多。

综上所述，石棉的危害值得每一位读者重视。需要强调的是，我们都应该关注石棉。
"""


@pytest.fixture()
def agent() -> LanguageQualityAgent:
    return LanguageQualityAgent(None)


# --------------------------------------------------------------------------- #
# 段落切分与度量
# --------------------------------------------------------------------------- #


def test_split_body_paragraphs_skips_structure() -> None:
    md = """# 标题

> 引用块

- 列表项

正文第一段。

正文第二段。

| 表 | 格 |
|---|---|
"""
    paras = split_body_paragraphs(md)
    assert len(paras) == 2
    assert "正文第一段" in paras[0]


def test_metrics_detects_concrete_density() -> None:
    metrics = compute_metrics(NATURAL_ARTICLE)
    assert metrics.paragraph_count >= 4
    # 具体实体：数字、英文术语、括号说明、书名号
    assert metrics.concrete_density > 1.5


def test_metrics_tracks_paragraph_length_variance() -> None:
    """段落长度变异系数是真实度量，不是"超过阈值就报错"。"""
    uniform = "\n\n".join(["这是一段长度几乎完全一样的文字内容。" for _ in range(6)])
    varied = "\n\n".join(
        [
            "短。",
            "这一段明显更长一些，包含更多的信息与细节，用来形成对比。",
            "中。",
            "又一段长度居中的话。",
            "这又是一段比较长的段落，长度明显超过前面几段的内容规模。",
            "短。",
        ]
    )
    assert compute_metrics(uniform).paragraph_cv < compute_metrics(varied).paragraph_cv


def test_metrics_detect_question_ratio() -> None:
    md = "你会好奇吗？为什么呢？答案是什么？你说呢？"
    assert compute_metrics(md).question_ratio > 0.8


# --------------------------------------------------------------------------- #
# 维度评价
# --------------------------------------------------------------------------- #


def test_natural_article_scores_well(agent: LanguageQualityAgent) -> None:
    report = agent.audit(NATURAL_ARTICLE)
    dims = {d.key: d for d in report.dimensions}
    assert dims["information_gain"].rating in {"好", "一般"}
    assert dims["template_presence"].rating == "好"
    assert dims["editing_habit"].rating == "好"
    # 自然文不该有虚构叙事问题
    assert not [i for i in report.issues if i.type == "疑似虚构个人经历"]


def test_template_article_is_flagged(agent: LanguageQualityAgent) -> None:
    report = agent.audit(TEMPLATED_ARTICLE)
    types = {i.type for i in report.issues}
    assert "空洞开头" in types
    assert "机械连接" in types
    assert "问答式标题" in types
    assert "夸张标题" in types

    dims = {d.key: d for d in report.dimensions}
    assert dims["template_presence"].rating == "差"
    assert dims["information_gain"].rating == "差"


def test_dimensions_cover_six_focus_areas(agent: LanguageQualityAgent) -> None:
    report = agent.audit(NATURAL_ARTICLE)
    keys = {d.key for d in report.dimensions}
    assert keys == {
        "information_gain", "coherence", "explanation",
        "editing_habit", "concrete_detail", "template_presence",
    }


# --------------------------------------------------------------------------- #
# 逐项检测
# --------------------------------------------------------------------------- #


def test_fabricated_narrative_is_high_severity(agent: LanguageQualityAgent) -> None:
    md = "我曾经在工厂工作，亲眼看到工人咳嗽。某专家表示石棉的危害被低估了。"
    report = agent.audit(md)
    issues = [i for i in report.issues if "虚构" in i.type]
    assert issues
    assert all(i.severity == "high" for i in issues)


def test_unexplained_abbreviation_detected(agent: LanguageQualityAgent) -> None:
    md = "IARC 的评估结论如下。WHO 也给出了同样的判断。这两个机构的结论一致。"
    report = agent.audit(md)
    assert any(i.type == "术语未解释" for i in report.issues)


def test_explained_abbreviation_not_flagged(agent: LanguageQualityAgent) -> None:
    md = "国际癌症研究机构（IARC）与世界卫生组织（WHO）都认定石棉具有致癌性。"
    report = agent.audit(md)
    assert not [i for i in report.issues if i.type == "术语未解释"]


def test_translation_marker_detected(agent: LanguageQualityAgent) -> None:
    report = agent.audit("该物质被称作致癌物。对于这种情况来说，我们需要进行了一次分析。")
    assert any(i.type == "翻译腔" for i in report.issues)


def test_excessive_bold_flagged(agent: LanguageQualityAgent) -> None:
    md = "**石棉**是**致癌物**，**1 类**是**最高等级**，**证据**充分。"
    report = agent.audit(md)
    assert any(i.type == "强调过多" for i in report.issues)


def test_no_issue_for_clean_text(agent: LanguageQualityAgent) -> None:
    md = (
        "石棉是六类纤维状硅酸盐矿物的统称。温石棉呈卷曲状，占历史使用量的九成以上。"
        "青石棉笔直而硬。直径小于 3 微米的纤维才能深入肺泡。"
    )
    report = agent.audit(md)
    assert report.issues == []


def test_uniform_paragraphs_flagged(agent: LanguageQualityAgent) -> None:
    md = "\n\n".join(["这一段文字的长度刻意保持一致。" for _ in range(6)])
    report = agent.audit(md)
    assert any(i.type == "节奏单调" for i in report.issues)


# --------------------------------------------------------------------------- #
# 模型层
# --------------------------------------------------------------------------- #


def test_model_layer_marked_not_run_without_key(agent: LanguageQualityAgent) -> None:
    report = agent.audit(NATURAL_ARTICLE)
    report = agent.model_audit(NATURAL_ARTICLE, report)
    assert report.status == STATUS_NOT_RUN
    assert "未运行" in report.model_note


def test_demo_client_is_not_model_ready() -> None:
    """演示客户端的占位输出不能当语义审查结果。"""
    from sciweaver.llm.client import DemoClient

    agent = LanguageQualityAgent(DemoClient())
    assert agent.model_ready is False


def test_report_markdown_contains_dimensions_and_issues() -> None:
    report = LanguageQualityAgent(None).audit(TEMPLATED_ARTICLE)
    md = report.to_markdown()
    assert "# 语言质量审核报告" in md
    assert "信息增量" in md
    assert "逐条意见" in md
    assert "执行状态标注" in md
