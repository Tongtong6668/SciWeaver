"""语义排版与配图规划测试。

固化任务书 4.3 / 4.4 的硬约束：

* **不改正文**——排版方案只给建议，文字修改必须走 ``text_edits`` 待确认；
* **不删参考文献、不改数据**；
* **不编造**——配图建议不虚构图片来源，机制图必须标记人工科学审核；
* 确定性路径**不依赖模型**——没 Key 也能出方案。
"""

from __future__ import annotations

import pytest

from sciweaver.agents.semantic_layout import (
    ILLU_COVER,
    ILLU_DATA_CHART,
    ILLU_MECHANISM,
    ROLE_DATA_RESULT,
    ROLE_H2,
    ROLE_KEY_CONCLUSION,
    ROLE_LEAD,
    ROLE_MAIN_TITLE,
    ROLE_POINT_LIST,
    ROLE_QUOTE,
    ROLE_REFERENCE,
    ROLE_RISK_WARNING,
    SemanticLayoutAgent,
    plan_illustrations,
)

SAMPLE = """# 石棉：被写进教科书的致癌物

石棉是一类天然形成的纤维状矿物，广泛用于保温与防火。它同时也是 IARC 认定的 1 类致癌物。

## 危害是怎么被确认的

上世纪中叶矿工群体中出现了异常集中的间皮瘤。研究显示存在清晰的剂量—反应关系曲线。

> 这类结论来自人群观察，不能直接推及个体。

## 关键数据

| 机构 | 定性 | 依据年份 |
| --- | --- | --- |
| IARC | 1 类致癌物 | 2012 |

## 普通人该怎么做

- 职业暴露是风险最高的场景：开采、纺织、拆除。
- 建筑材料中的石棉在完好使用时释放量极低。
- 家庭接触通常来自老旧建材的缓慢劣化。

## 结论

证据充分到没有争议，防护建议是佩戴防护装备并加强通风。

## 参考文献

[1] IARC Monographs Volume 100C. 2012.
"""


# --------------------------------------------------------------------------- #
# 语义识别
# --------------------------------------------------------------------------- #


def test_roles_recognized():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    roles = [b.role for b in plan.blocks]
    assert ROLE_MAIN_TITLE in roles
    assert ROLE_LEAD in roles
    assert ROLE_H2 in roles
    assert ROLE_QUOTE in roles
    assert ROLE_DATA_RESULT in roles
    assert ROLE_POINT_LIST in roles
    assert ROLE_REFERENCE in roles


def test_risk_paragraph_detected():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    assert any(b.role == ROLE_RISK_WARNING for b in plan.blocks), "防护建议段应判为风险提示"


def test_conclusion_paragraph_detected():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    assert any(b.role == ROLE_KEY_CONCLUSION for b in plan.blocks), "结论段应被判为重点结论"


def test_reference_section_marked_quiet():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    refs = [b for b in plan.blocks if b.role == ROLE_REFERENCE]
    assert refs, "参考文献章节应被识别"
    assert all(b.emphasis == "quiet" for b in refs)
    assert all(b.spacing == "tight" for b in refs)


def test_plan_never_changes_markdown():
    """排版规划绝不能改稿。"""
    before = SAMPLE
    plan = SemanticLayoutAgent().plan(SAMPLE)
    assert SAMPLE == before
    # 块里的文字只是**摘录**，不是改写后的版本
    for block in plan.blocks:
        if block.text:
            assert block.text[:20] in SAMPLE or block.role == ROLE_DATA_RESULT


def test_deterministic_without_model():
    """没模型也要能出方案。"""
    agent = SemanticLayoutAgent(client=None)
    plan = agent.plan(SAMPLE)
    assert plan.blocks
    assert plan.model_used is False
    assert plan.status in ("已运行", "理论推断", "未运行")


def test_demo_client_is_not_model_ready():
    class _Demo:
        demo = True

        def think_json(self, *a, **k):  # pragma: no cover - 不应被调用
            raise AssertionError("演示客户端不应触发模型调用")

        def think(self, *a, **k):  # pragma: no cover
            raise AssertionError("演示客户端不应触发模型调用")

    agent = SemanticLayoutAgent(client=_Demo())
    assert agent.model_ready is False
    plan = agent.plan(SAMPLE)
    assert plan.model_used is False
    assert plan.status == "未运行"


# --------------------------------------------------------------------------- #
# 配图规划
# --------------------------------------------------------------------------- #


def test_cover_always_planned():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    suggestions = plan_illustrations(plan, topic="石棉")
    assert suggestions[0].kind == ILLU_COVER


def test_illustration_count_is_bounded():
    """不滥配图——封面 1 张 + 正文至多 3 张。"""
    plan = SemanticLayoutAgent().plan(SAMPLE)
    suggestions = plan_illustrations(plan, topic="石棉", max_inline=3)
    assert len(suggestions) <= 4


def test_mechanism_figure_requires_science_review():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    suggestions = plan_illustrations(plan, topic="石棉", max_inline=5)
    for item in suggestions:
        if item.kind == ILLU_MECHANISM:
            assert item.needs_science_review is True


def test_data_figure_never_invents_numbers():
    """数据图表建议里不能出现稿件里没有的数值。"""
    import re

    plan = SemanticLayoutAgent().plan(SAMPLE)
    suggestions = plan_illustrations(plan, topic="石棉", max_inline=5)
    for item in suggestions:
        if item.kind != ILLU_DATA_CHART:
            continue
        nums = set(re.findall(r"\d+(?:\.\d+)?", item.description))
        # 描述里只允许出现"数据来源/单位"这类说明性数字，正文数值必须来自原稿
        for n in nums:
            assert n in SAMPLE, f"配图描述出现了原稿里没有的数字 {n}"


def test_no_fabricated_source():
    plan = SemanticLayoutAgent().plan(SAMPLE)
    for item in plan_illustrations(plan, topic="石棉"):
        assert "待用户提供" in item.source_note
        assert "http" not in item.source_note


# --------------------------------------------------------------------------- #
# 落库
# --------------------------------------------------------------------------- #


def test_plan_and_store_roundtrip(tmp_path):
    from sciweaver.agents.layout_service import (
        load_layout_plan,
        plan_and_store,
        save_illustration_plans,
    )
    from sciweaver.knowledge.store import Store

    store = Store(str(tmp_path / "t.db"))
    draft_id = store.save_draft(content_md=SAMPLE, title="石棉")
    result = plan_and_store(store, draft_id, SAMPLE, topic="石棉")

    assert result["layout"]["blocks"]
    assert len(store.list_illustration_plans(draft_id)) == len(result["illustrations"])

    saved = load_layout_plan(store, draft_id)
    assert saved is not None
    assert len(saved["blocks"]) == len(result["layout"]["blocks"])

    # 重排一次不应堆叠
    plan_and_store(store, draft_id, SAMPLE, topic="石棉")
    assert len(store.list_illustration_plans(draft_id)) == len(result["illustrations"])


def test_set_draft_meta_preserves_other_fields(tmp_path):
    """set_draft_meta 不能把稿件其他字段清空。"""
    from sciweaver.knowledge.store import Store

    store = Store(str(tmp_path / "t.db"))
    draft_id = store.save_draft(content_md=SAMPLE, title="石棉", topic="石棉")
    store.set_draft_meta(draft_id, "semantic_layout", "{}")
    draft = store.get_draft(draft_id)
    assert draft.title == "石棉"
    assert draft.topic == "石棉"
    assert draft.content_md == SAMPLE
