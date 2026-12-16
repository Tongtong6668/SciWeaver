"""编辑工作台数据层测试。

覆盖 6 类新增存储：范文库、致癌物档案、证据卡片、结论映射、版本链、排版案例与审美偏好。
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from sciweaver.knowledge.editorial import (  # noqa: E402
    ACCESS_ABSTRACT,
    ACCESS_FULLTEXT,
    ACCESS_METADATA,
    REASON_CODES,
    SOURCE_DEGRADED,
    SOURCE_OFFICIAL,
    STYLE_MANUAL,
    STYLE_MODEL,
    VERSION_AI_DRAFT,
    VERSION_AI_REVIEWED,
    VERSION_HUMAN_EDITED,
    VERSION_PUBLISHED,
    VERIFY_CHECKED,
)
from sciweaver.knowledge.store import Store  # noqa: E402


@pytest.fixture()
def store(tmp_path: pathlib.Path) -> Store:
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


# --------------------------------------------------------------------------- #
# 3.1 范文库
# --------------------------------------------------------------------------- #


def test_exemplar_crud_and_style_fields(store: Store) -> None:
    eid = store.add_exemplar(
        title="石棉：从实验室到工地",
        author="某作者",
        source="某公众号",
        url="https://example.org/a",
        article_type="深度科普",
        audience="大众",
        tags=["石棉", "职业健康"],
        rating=5,
        liked_reason="开头从场景切入，不吓人",
        license_note="本人作品",
        content_md="# 石棉\n\n正文…",
        style={
            "title_design": "疑问式 + 副标",
            "opening": "生活场景",
            "narrative": "现象→机制→意义",
            "concept": "类比解释",
            "term_usage": "首次出现给全称",
            "paragraph": "3-5 句一段",
            "rhythm": "长短交替",
            "citation": "文末编号",
            "risk_comm": "危害与风险分开",
            "ending": "给行动建议",
        },
        style_source=STYLE_MODEL,
        topic="石棉",
        length_bucket="long",
    )
    ex = store.get_exemplar(eid)
    assert ex is not None
    assert ex.title == "石棉：从实验室到工地"
    assert ex.tags == ["石棉", "职业健康"]
    assert ex.style["opening"] == "生活场景"
    assert ex.style["risk_comm"] == "危害与风险分开"
    assert ex.style_source == STYLE_MODEL

    ok = store.update_exemplar(eid, rating=4, style={"opening": "历史发现"})
    assert ok is True
    ex2 = store.get_exemplar(eid)
    assert ex2.rating == 4
    assert ex2.style["opening"] == "历史发现"
    # 未提供的维度保持原值
    assert ex2.style["ending"] == "给行动建议"

    assert store.delete_exemplar(eid) is True
    assert store.get_exemplar(eid) is None


def test_exemplar_search_by_topic_and_rating(store: Store) -> None:
    store.add_exemplar(title="石棉科普", topic="石棉", rating=5, article_type="深度科普")
    store.add_exemplar(title="石棉职业史", topic="石棉", rating=2)
    store.add_exemplar(title="苯科普", topic="苯", rating=4)

    hit = store.list_exemplars(topic="石棉")
    assert len(hit) == 2
    # 按评分降序
    assert hit[0].rating >= hit[1].rating

    assert len(store.list_exemplars(min_rating=4)) == 2
    assert len(store.list_exemplars(article_type="深度科普")) == 1


# --------------------------------------------------------------------------- #
# 3.2 致癌物档案
# --------------------------------------------------------------------------- #


def test_carcinogen_record_fields(store: Store) -> None:
    cid = store.add_carcinogen(
        name_cn="石棉",
        name_en="asbestos",
        synonyms=["chrysotile", "crocidolite"],
        cas="1332-21-6",
        iarc_class="1",
        iarc_year="2012",
        iarc_volume="100",
        iarc_source="IARC Monographs Vol 100",
        iarc_source_type=SOURCE_OFFICIAL,
        iarc_verified=True,
        exposure_sources="石棉开采、纺织、水泥生产",
        exposure_routes="吸入为主",
        occupational="石棉工、拆解工",
        cancer_types="间皮瘤、支气管肺泡癌",
        human_evidence="队列研究充分",
        animal_evidence="动物实验阳性",
        mechanism="纤维沉积引发慢性炎症",
        dose_conditions="剂量-反应关系存在",
        protection_advice="不自行拆除",
        limitations="阈值尚无共识",
        last_verified="2026-12-14",
    )
    c = store.get_carcinogen(cid)
    assert c is not None
    assert c.name_cn == "石棉"
    assert c.synonyms == ["chrysotile", "crocidolite"]
    assert c.iarc_class == "1"
    # 官方评估来源才算可引用
    assert c.classifiable is True
    assert c.source_label == "官方评估"

    ok = store.update_carcinogen(cid, iarc_year="1997", last_verified="2026-12-15")
    assert ok is True
    assert store.get_carcinogen(cid).iarc_year == "1997"


def test_carcinogen_degraded_source_is_not_classifiable(store: Store) -> None:
    """降级路径的分类结果不能当作官方分类用。"""
    cid = store.add_carcinogen(
        name_cn="测试物",
        iarc_class="2B",
        iarc_source_type=SOURCE_DEGRADED,
        iarc_source="Europe PMC 检索到的 IARC 出版物",
    )
    c = store.get_carcinogen(cid)
    assert c is not None
    assert c.classifiable is False
    assert c.source_label == "降级路径"


def test_carcinogen_search(store: Store) -> None:
    store.add_carcinogen(name_cn="石棉", name_en="asbestos", cas="1332-21-6")
    store.add_carcinogen(name_cn="苯", name_en="benzene", cas="71-43-2")

    assert len(store.list_carcinogens(keyword="石棉")) == 1
    assert len(store.list_carcinogens(keyword="benz")) == 1
    assert len(store.list_carcinogens(keyword="71-43-2")) == 1
    assert len(store.list_carcinogens()) == 2


# --------------------------------------------------------------------------- #
# 3.3 证据卡片
# --------------------------------------------------------------------------- #


def test_evidence_card_access_levels(store: Store) -> None:
    cid = store.add_evidence_card(
        evidence_no="E1",
        conclusion="石棉纤维可致间皮瘤",
        excerpt="We found a significant increase…",
        title="Asbestos and mesothelioma",
        authors="Mossman BT et al.",
        year="1989",
        doi="10.1056/NEJM198906293202604",
        pmid="2655604",
        url="https://example.org/p/1",
        data_source="PubMed",
        study_type="队列研究",
        population="石棉工人",
        applicability="职业暴露人群",
        limitations="回顾性设计",
        access_level=ACCESS_ABSTRACT,
        verify_status=VERIFY_CHECKED,
    )
    card = store.get_evidence_card(cid)
    assert card is not None
    assert card.access_level == ACCESS_ABSTRACT
    assert card.access_label == "已获摘要"
    assert card.verify_status == VERIFY_CHECKED
    # 有摘要即可支撑结论
    assert card.supports_conclusion is True

    assert store.update_evidence_card(cid, access_level=ACCESS_FULLTEXT) is True
    assert store.get_evidence_card(cid).access_label == "已获全文"


def test_metadata_only_card_cannot_support_conclusion(store: Store) -> None:
    """仅元数据（只有题名与作者）不能支撑具体研究结论。"""
    cid = store.add_evidence_card(
        evidence_no="E2",
        conclusion="某结论",
        title="Some paper title",
        access_level=ACCESS_METADATA,
    )
    card = store.get_evidence_card(cid)
    assert card is not None
    assert card.access_label == "仅元数据"
    assert card.supports_conclusion is False


def test_evidence_search_and_claim_mapping(store: Store) -> None:
    cid = store.add_evidence_card(
        evidence_no="E1",
        conclusion="石棉致癌",
        title="Asbestos",
        access_level=ACCESS_FULLTEXT,
    )
    store.add_evidence_card(
        evidence_no="E2", conclusion="苯与白血病", title="Benzene", access_level=ACCESS_METADATA
    )

    assert len(store.list_evidence_cards(evidence_no="E1")) == 1
    assert len(store.list_evidence_cards(access_level=ACCESS_METADATA)) == 1
    assert len(store.list_evidence_cards(keyword="苯")) == 1

    # 正文结论 ↔ 证据编号映射
    store.map_claim_to_evidence(
        draft_id="dft_1",
        claim_text="石棉是 1 类致癌物",
        evidence_no="E1",
        section="权威机构怎么定性",
        line_no=12,
    )
    maps = store.list_claim_mappings("dft_1")
    assert len(maps) == 1
    assert maps[0]["evidence_no"] == "E1"
    assert maps[0]["line_no"] == 12
    assert maps[0]["section"] == "权威机构怎么定性"


# --------------------------------------------------------------------------- #
# 3.6 版本链与反馈
# --------------------------------------------------------------------------- #


def test_draft_version_chain(store: Store) -> None:
    v1 = store.add_version(draft_id="dft_1", version_kind=VERSION_AI_DRAFT, content_md="初稿")
    v2 = store.add_version(draft_id="dft_1", version_kind=VERSION_AI_REVIEWED, content_md="改稿")
    v3 = store.add_version(draft_id="dft_1", version_kind=VERSION_HUMAN_EDITED, content_md="人改")
    v4 = store.add_version(draft_id="dft_1", version_kind=VERSION_PUBLISHED, content_md="发布")

    versions = store.list_versions("dft_1")
    assert len(versions) == 4
    assert versions[0].kind_label == "AI 初稿"
    assert versions[3].kind_label == "最终发布稿"


def test_published_version_is_unique(store: Store) -> None:
    """标记发布稿时，原发布稿应退回 AI 初稿状态，避免出现两个发布稿。"""
    store.add_version(draft_id="dft_1", version_kind=VERSION_AI_DRAFT, content_md="a")
    store.add_version(draft_id="dft_1", version_kind=VERSION_PUBLISHED, content_md="b")
    v3 = store.add_version(draft_id="dft_1", version_kind=VERSION_HUMAN_EDITED, content_md="c")

    assert store.set_published_version("dft_1", v3) is True
    versions = store.list_versions("dft_1")
    published = [v for v in versions if v.version_kind == VERSION_PUBLISHED]
    assert len(published) == 1
    assert published[0].id == v3


def test_edit_feedback_records_reason(store: Store) -> None:
    store.add_edit_feedback(
        draft_id="dft_1",
        reason_code="fact_error",
        reason_text="把 1 类写成了 2 类",
        from_version="v1",
        to_version="v2",
        diff={"added": 3, "removed": 1},
    )
    fb = store.list_edit_feedback("dft_1")
    assert len(fb) == 1
    assert fb[0]["reason_code"] == "fact_error"
    assert fb[0]["reason_label"] == "科学事实错误"
    assert fb[0]["diff"]["added"] == 3


def test_reason_codes_cover_all_categories() -> None:
    assert len(REASON_CODES) == 8
    assert "fact_error" in REASON_CODES
    assert "title_dissatisfied" in REASON_CODES


# --------------------------------------------------------------------------- #
# 4.1 / 4.6 排版案例与审美偏好
# --------------------------------------------------------------------------- #


def test_layout_case_params(store: Store) -> None:
    cid = store.add_layout_case(
        title="某公众号排版案例",
        source="截图",
        style_name="卫途品牌风",
        article_type="深度科普",
        params={
            "primary_color": "#28594B",
            "secondary_color": "#F5F6F5",
            "body_font_size": "16px",
            "line_height": "1.85",
            "letter_spacing": "0.5px",
            "paragraph_gap": "18px",
            "heading_levels": "H1/H2/H3",
            "image_layout": "居中带图注",
            "quote_style": "左侧竖线",
            "caption_style": "居中小字",
        },
        rating=5,
        liked_reason="留白舒服",
        disliked_reason="正文行高偏小",
        params_source="manual",
    )
    case = store.get_layout_case(cid)
    assert case is not None
    assert case.params["primary_color"] == "#28594B"
    assert case.params["line_height"] == "1.85"
    assert case.params_source == "manual"

    assert store.update_layout_case(cid, rating=4, params={"body_font_size": "17px"}) is True
    assert store.get_layout_case(cid).params["body_font_size"] == "17px"
    # 未传的参数保持不变
    assert store.get_layout_case(cid).params["line_height"] == "1.85"


def test_preference_requires_confirmation(store: Store) -> None:
    pid = store.add_preference_candidate(
        scope="visual",
        payload={"primary_color": "#28594B", "line_height": "1.85"},
        reason="这次排版用户把行高调大了",
        draft_id="dft_1",
    )
    # 新偏好默认 pending——不能直接进长期库
    pending = store.list_pending_preferences("visual")
    assert len(pending) == 1
    assert pending[0]["status"] == "pending"
    # 默认只返回已确认的
    assert len(store.list_preferences(scope="visual")) == 0

    assert store.confirm_preference(pid) is True
    confirmed = store.list_preferences(scope="visual")
    assert len(confirmed) == 1
    assert confirmed[0]["payload"]["primary_color"] == "#28594B"


def test_rejected_preference_is_not_returned(store: Store) -> None:
    pid = store.add_preference_candidate(scope="visual", payload={"x": 1})
    assert store.confirm_preference(pid, confirm=False) is True
    assert len(store.list_preferences(scope="visual")) == 0
    assert len(store.list_pending_preferences("visual")) == 0


# --------------------------------------------------------------------------- #
# 4.4 配图规划
# --------------------------------------------------------------------------- #


def test_illustration_plan(store: Store) -> None:
    pid = store.add_illustration_plan(
        draft_id="dft_1",
        anchor="危害是怎么发生的",
        kind="机制示意图",
        caption="纤维在肺泡内的沉积过程",
        description="示意纤维从吸入到沉积的路径",
        size_hint="900×600",
        style_hint="低饱和线稿",
    )
    plans = store.list_illustration_plans("dft_1")
    assert len(plans) == 1
    assert plans[0]["kind"] == "机制示意图"

    assert store.update_illustration_plan(pid, status="uploaded", asset_path="data/x.png") is True
    updated = store.list_illustration_plans("dft_1")[0]
    assert updated["status"] == "uploaded"
    assert updated["asset_path"] == "data/x.png"


# --------------------------------------------------------------------------- #
# 既有数据不受影响
# --------------------------------------------------------------------------- #


def test_existing_tables_unchanged(store: Store) -> None:
    """新增表不得影响既有表的读写。"""
    did = store.save_draft(content_md="正文", title="标题", topic="石棉")
    assert store.get_draft(did) is not None
    store.set_preference("k", {"v": 1})
    assert store.get_preference("k") == {"v": 1}
    sid = store.add_style_profile(name="学术", is_active=True)
    assert store.get_active_style() is not None
    assert len(store.list_drafts()) == 1
