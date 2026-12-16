"""视觉 AI 味审核与审美偏好学习测试。

固化任务书 4.5 / 4.6 的判别要求：

* AI 味稿必须被检出，干净稿不能被误报；
* 判据是**版面结构**，不是删某些词；
* 审美偏好必须**经用户确认**才进长期库；
* 偏好不得凌驾于科学准确性之上。
"""

from __future__ import annotations

import pytest

from sciweaver.agents.visual_audit import (
    PARAM_LABELS,
    REASON_COLOR,
    REASON_SIZE,
    REASON_SPACING,
    AestheticDiff,
    VisualAiTasteAuditor,
    classify_aesthetic_reason,
    diff_layout_params,
    summarize_preferences,
)

AI_MD = """# 🔥 重磅！石棉的真相，看完惊了

## 一、什么是石棉

石棉**非常危险**，**致癌**，**要命**！😱😱😱

---

## 二、石棉的危害

石棉会导致**癌症**，**间皮瘤**，**肺癌**！⚠️

- **职业暴露**
- **家庭暴露**
- **环境暴露**

---

## 三、怎么办

戴**口罩**！开**通风**！找**专业机构**！

---

## 四、结语

石棉**很可怕**，**很危险**，**要重视**！💪💪
"""

CLEAN_MD = """# 石棉：被写进教科书的致癌物，与你隔着几层关系

石棉是一类天然形成的纤维状矿物，在二十世纪被广泛用于保温、防火与绝缘。历史建筑、船舶、刹车片里都可能找到它。

## 危害是怎么被确认的

上世纪中叶矿工群体中出现了异常集中的间皮瘤与支气管肺癌。工人生存分析揭示了一条清晰的剂量—反应关系曲线。

> IARC 1 类的含义是证据等级，不是危险程度排序。

## 现实中的暴露有多大

这里必须把危害识别和暴露风险分开：职业暴露是主要场景，一般公众接触极低。

## 普通人该怎么做

关注职业防护，避免在无防护条件下接触石棉建材。定期检查老旧房屋的建材状况。必要时咨询专业机构。
"""


@pytest.fixture()
def auditor() -> VisualAiTasteAuditor:
    return VisualAiTasteAuditor()


def test_clean_article_has_no_issues(auditor):
    report = auditor.audit(CLEAN_MD)
    assert report.issues == [], f"干净稿被误报：{[i.label for i in report.issues]}"
    assert report.score == 100


def test_ai_article_detected(auditor):
    report = auditor.audit(AI_MD)
    keys = {i.key for i in report.issues}
    assert "emoji_overuse" in keys
    assert "uniform_numbering" in keys
    assert "bold_overuse" in keys
    assert "divider_overuse" in keys
    assert report.score < 60, f"AI 味稿评分应偏低，实际 {report.score}"


def test_ai_article_scores_lower_than_clean(auditor):
    assert auditor.audit(AI_MD).score < auditor.audit(CLEAN_MD).score


def test_issue_counts_are_positive(auditor):
    """未检出的检查项不应出现在报告里（count 必须 > 0）。"""
    report = auditor.audit(CLEAN_MD)
    assert all(issue.count > 0 for issue in report.issues)


def test_gradient_and_border_detected_in_css(auditor):
    css = """
.container p { background: #F5F6F5; border: 1px solid #E3E6E5; }
.container h2 { background: linear-gradient(90deg, #28594B, #3C7A69); }
"""
    report = auditor.audit(CLEAN_MD, theme_css=css)
    keys = {i.key for i in report.issues}
    assert "gradient_overuse" in keys
    assert "border_overuse" in keys


def test_card_per_paragraph_detected(auditor):
    css = ".container p { background: #F5F6F5; color: #333; }"
    report = auditor.audit(CLEAN_MD, theme_css=css)
    keys = {i.key for i in report.issues}
    assert "card_per_paragraph" in keys


def test_audit_is_deterministic(auditor):
    a = auditor.audit(AI_MD)
    b = auditor.audit(AI_MD)
    assert a.score == b.score
    assert [i.key for i in a.issues] == [i.key for i in b.issues]


# --------------------------------------------------------------------------- #
# 4.6 审美偏好
# --------------------------------------------------------------------------- #


def test_diff_detects_changed_params():
    diff = diff_layout_params(
        {"primary_color": "#28594B", "font_size": "16px", "paragraph_spacing": "18px"},
        {"primary_color": "#1F3A34", "font_size": "16px", "paragraph_spacing": "24px"},
    )
    keys = {c.key for c in diff.changes}
    assert keys == {"primary_color", "paragraph_spacing"}
    assert diff.changes[0].label == PARAM_LABELS["primary_color"]


def test_diff_empty_when_same():
    same = {"primary_color": "#28594B", "font_size": "16px"}
    assert diff_layout_params(same, dict(same)).changes == []


def test_reason_from_comment_wins():
    diff = diff_layout_params({"font_size": "16px"}, {"font_size": "18px"})
    assert classify_aesthetic_reason(diff, user_comment="字号太大了") == REASON_SIZE


def test_reason_inferred_from_params():
    diff = diff_layout_params({"primary_color": "#28594B"}, {"primary_color": "#000000"})
    assert classify_aesthetic_reason(diff) == REASON_COLOR

    diff2 = diff_layout_params({"line_height": "1.85"}, {"line_height": "2.2"})
    assert classify_aesthetic_reason(diff2) == REASON_SPACING


def test_summary_requires_repeated_tendency():
    """偶尔一次改动不算长期偏好。"""
    once = diff_layout_params({"primary_color": "#28594B"}, {"primary_color": "#1F3A34"})
    assert summarize_preferences([once]) == []

    twice = diff_layout_params(
        {"primary_color": "#28594B"}, {"primary_color": "#1F3A34"}
    )
    result = summarize_preferences([once, twice])
    assert result
    assert result[0]["key"] == "primary_color"
    assert result[0]["suggested_value"] == "#1F3A34"
    assert result[0]["times"] == 2
    # 必须写明依据——不能只给结论
    assert "2 次" in result[0]["basis"]


def test_preference_candidate_stays_pending_until_confirmed(tmp_path):
    """偏好候选必须等用户确认才进长期库。"""
    from sciweaver.knowledge.store import Store

    store = Store(str(tmp_path / "t.db"))
    pref_id = store.add_preference_candidate(
        scope="visual",
        payload={"key": "primary_color", "suggested_value": "#1F3A34"},
        reason="颜色不合适",
    )
    # 默认只返回已确认的
    assert store.list_preferences() == []
    assert len(store.list_pending_preferences()) == 1

    store.confirm_preference(pref_id, confirm=True)
    confirmed = store.list_preferences()
    assert len(confirmed) == 1
    assert confirmed[0]["id"] == pref_id
    assert confirmed[0]["payload"]["key"] == "primary_color"


def test_rejected_preference_not_in_library(tmp_path):
    """用户否决的偏好不能进长期库。"""
    from sciweaver.knowledge.store import Store

    store = Store(str(tmp_path / "t.db"))
    pref_id = store.add_preference_candidate(
        scope="visual", payload={"key": "font_size"}, reason="字号"
    )
    store.confirm_preference(pref_id, confirm=False)
    assert store.list_preferences() == []
    assert len(store.list_pending_preferences()) == 0


def test_aesthetic_scope_has_writing_and_visual(tmp_path):
    """写作偏好与视觉偏好必须分开，不能混。"""
    from sciweaver.knowledge.store import Store

    store = Store(str(tmp_path / "t.db"))
    store.add_preference_candidate(scope="writing", payload={"k": 1})
    store.add_preference_candidate(scope="visual", payload={"k": 2})
    visual = store.list_preferences(scope="visual", status="")
    assert len(visual) == 1
    assert visual[0]["scope"] == "visual"
