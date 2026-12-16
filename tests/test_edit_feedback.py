"""版本链与人工修改反馈学习的测试。

重点：版本对比能识别"用户实际改了什么"，偏好必须经确认才入库，
且科学事实类修改不沉淀为风格偏好。
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from sciweaver.agents.edit_feedback import (  # noqa: E402
    SCOPE_ARTICLE,
    SCOPE_GLOBAL,
    EditFeedbackAgent,
    build_version_ladder,
    diff_by_line,
    diff_versions,
)
from sciweaver.knowledge.editorial import (  # noqa: E402
    VERSION_AI_DRAFT,
    VERSION_AI_REVIEWED,
    VERSION_HUMAN_EDITED,
    VERSION_PUBLISHED,
)
from sciweaver.knowledge.store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path: pathlib.Path) -> Store:
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


# --------------------------------------------------------------------------- #
# 差异计算
# --------------------------------------------------------------------------- #


def test_diff_detects_title_change() -> None:
    old = "# 石棉很危险\n\n正文。\n"
    new = "# 石棉的 1 类分类意味着什么\n\n正文。\n"
    diff = diff_versions(old, new, old_label="初稿", new_label="人改")
    assert diff.changed is True
    tags = {c.tag for c in diff.chunks}
    assert "标题" in tags
    assert "改写" in diff.stats


def test_diff_detects_deletion_and_insertion() -> None:
    old = "第一段。\n\n第二段。\n\n第三段。\n"
    new = "第一段。\n\n第三段改过。\n"
    diff = diff_versions(old, new)
    assert diff.stats.get("删除", 0) >= 1
    assert diff.stats.get("改写", 0) + diff.stats.get("新增", 0) >= 1


def test_diff_identical_is_empty() -> None:
    text = "# 标题\n\n正文。\n"
    diff = diff_versions(text, text)
    assert diff.changed is False
    assert "一致" in diff.summary


def test_diff_classifies_data_change() -> None:
    old = "相对风险约 4.7 倍。\n"
    new = "相对风险约 3.2 倍。\n"
    diff = diff_versions(old, new)
    tags = {c.tag for c in diff.chunks}
    assert "数据" in tags


def test_diff_classifies_truncation_as_deletion() -> None:
    old = "这是一段相当长的描述性文字，包含很多具体的信息内容在里面。\n"
    new = "短。\n"
    diff = diff_versions(old, new)
    tags = {c.tag for c in diff.chunks}
    assert "删减" in tags


def test_diff_by_line_returns_readable_entries() -> None:
    entries = diff_by_line("A\nB\nC\n", "A\nB2\nC\n")
    assert entries
    assert entries[0]["old"] == "B"
    assert entries[0]["new"] == "B2"
    assert entries[0]["change_type"]


def test_diff_markdown_renders() -> None:
    diff = diff_versions("# A\n\nX。\n", "# B\n\nY。\n", old_label="初稿", new_label="终稿")
    md = diff.to_markdown()
    assert "初稿 → 终稿" in md
    assert "差异统计" in md


# --------------------------------------------------------------------------- #
# 版本链
# --------------------------------------------------------------------------- #


def test_version_ladder_marks_missing_versions(store: Store) -> None:
    store.add_version(draft_id="d1", version_kind=VERSION_AI_DRAFT, content_md="a")
    store.add_version(draft_id="d1", version_kind=VERSION_HUMAN_EDITED, content_md="c")
    ladder = build_version_ladder(store.list_versions("d1"))
    assert len(ladder) == 4
    assert ladder[0]["label"] == "AI 初稿"
    assert ladder[0]["exists"] is True
    assert ladder[1]["label"] == "AI 审核修改稿"
    assert ladder[1]["exists"] is False
    assert ladder[3]["label"] == "最终发布稿"


def test_compare_ai_draft_to_human_edit(store: Store) -> None:
    v1 = store.add_version(draft_id="d1", version_kind=VERSION_AI_DRAFT, content_md="# 标题\n\n很危险。\n")
    v2 = store.add_version(draft_id="d1", version_kind=VERSION_HUMAN_EDITED, content_md="# 新标题\n\n其实风险有限。\n")
    a = store.get_version(v1)
    b = store.get_version(v2)
    diff = diff_versions(a.content_md, b.content_md, old_label="AI 初稿", new_label="人工编辑稿")
    assert diff.changed is True
    assert "标题" in {c.tag for c in diff.chunks}


# --------------------------------------------------------------------------- #
# 反馈与偏好
# --------------------------------------------------------------------------- #


def test_fact_error_never_becomes_style_preference(store: Store) -> None:
    """科学事实错误是单篇问题，不能沉淀成风格偏好。"""
    store.add_edit_feedback(
        draft_id="d1", reason_code="fact_error", reason_text="把 1 类写成了 2 类"
    )
    store.add_edit_feedback(
        draft_id="d2", reason_code="fact_error", reason_text="又写错一次"
    )
    agent = EditFeedbackAgent(None)
    candidates = agent.mine_preferences(store.list_edit_feedback())
    assert candidates == []


def test_awkward_expression_becomes_preference(store: Store) -> None:
    store.add_edit_feedback(
        draft_id="d1", reason_code="awkward_expression", reason_text="句子太生硬"
    )
    store.add_edit_feedback(
        draft_id="d2", reason_code="awkward_expression", reason_text="读着别扭"
    )
    agent = EditFeedbackAgent(None)
    candidates = agent.mine_preferences(store.list_edit_feedback())
    assert len(candidates) == 1
    assert candidates[0].reason_code == "awkward_expression"
    assert candidates[0].scope == SCOPE_GLOBAL
    assert candidates[0].payload["occurrences"] == 2


def test_single_change_is_article_scoped(store: Store) -> None:
    """只改一处 → 更可能是单篇调整，不是长期偏好。"""
    store.add_edit_feedback(draft_id="d1", reason_code="structure", reason_text="换个顺序")
    agent = EditFeedbackAgent(None)
    diff = diff_versions("A\nB\n", "A\nC\n")
    scope = agent.classify_scope("structure", diff)
    assert scope == SCOPE_ARTICLE


def test_preference_requires_user_confirmation(store: Store) -> None:
    """候选偏好必须经用户确认才进长期库。"""
    agent = EditFeedbackAgent(None)
    store.add_edit_feedback(draft_id="d1", reason_code="verbose", reason_text="太长")
    candidates = agent.mine_preferences(store.list_edit_feedback())
    assert candidates

    pid = store.add_preference_candidate(
        scope="global",
        payload={"reason_code": "verbose"},
        reason=candidates[0].reason,
        draft_id="d1",
    )
    # 确认前不进长期库
    assert len(store.list_preferences(scope="global")) == 0
    assert len(store.list_pending_preferences("global")) == 1

    store.confirm_preference(pid)
    assert len(store.list_preferences(scope="global")) == 1


def test_preference_candidate_payload_is_preserved(store: Store) -> None:
    pid = store.add_preference_candidate(scope="global", payload={"k": "v"})
    store.confirm_preference(pid)
    item = store.list_preferences(scope="global")[0]
    assert item["payload"]["k"] == "v"


def test_render_candidates_explains_scope() -> None:
    agent = EditFeedbackAgent(None)
    store_feedback = [
        {"draft_id": "d1", "reason_code": "verbose", "reason_text": "太长", "scope": SCOPE_GLOBAL},
    ]
    candidates = agent.mine_preferences(store_feedback)
    text = agent.render_candidates(candidates)
    assert "适用于所有文章" in text
    assert "确认后才会进入长期风格库" in text


def test_model_layer_summarize_returns_empty_without_key() -> None:
    agent = EditFeedbackAgent(None)
    assert agent.model_ready is False
    assert agent.model_summarize([]) == ""


def test_demo_client_not_model_ready() -> None:
    from sciweaver.llm.client import DemoClient

    assert EditFeedbackAgent(DemoClient()).model_ready is False
