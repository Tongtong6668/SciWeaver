"""SQLite 存储层测试（全部使用临时数据库，不污染真实数据）。"""

from __future__ import annotations

import pytest

from sciweaver.knowledge.store import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


def test_save_and_get_draft(store):
    draft_id = store.save_draft(
        content_md="# 标题\n\n正文",
        title="石棉",
        topic="石棉",
        agent="writer",
        status="review",
        meta={"k": 1},
    )
    draft = store.get_draft(draft_id)
    assert draft is not None
    assert draft.title == "石棉"
    assert draft.meta == {"k": 1}
    assert draft.status == "review"


def test_update_draft_keeps_id(store):
    draft_id = store.save_draft(content_md="a", title="t")
    same_id = store.save_draft(content_md="b", title="t2", draft_id=draft_id)
    assert same_id == draft_id
    assert store.get_draft(draft_id).content_md == "b"


def test_list_drafts_filter(store):
    store.save_draft(content_md="石棉科普", title="石棉", agent="writer")
    store.save_draft(content_md="苯科普", title="苯", agent="writer")
    store.save_draft(content_md="排版稿", title="x", agent="layout")

    assert len(store.list_drafts()) == 3
    assert len(store.list_drafts(agent="layout")) == 1
    assert len(store.list_drafts(keyword="石棉")) == 1


def test_soft_delete_marks_archived(store):
    draft_id = store.save_draft(content_md="a", title="t")
    assert store.delete_draft(draft_id, soft=True) is True
    assert store.get_draft(draft_id).status == "archived"


def test_hard_delete(store):
    draft_id = store.save_draft(content_md="a", title="t")
    assert store.delete_draft(draft_id, soft=False) is True
    assert store.get_draft(draft_id) is None


def test_preferences_roundtrip(store):
    store.set_preference("default_length", "短")
    assert store.get_preference("default_length") == "短"
    assert store.get_preference("missing", "fallback") == "fallback"
    store.set_preference("default_length", "中")
    assert store.get_preference("default_length") == "中"
    assert "default_length" in store.all_preferences()


def test_style_profile_lifecycle(store):
    profile_id = store.add_style_profile(
        name="学术杂志风",
        tone="克制",
        preferred_terms=["暴露水平"],
        forbidden_terms=["触目惊心"],
        is_active=True,
    )
    profiles = store.list_style_profiles()
    assert len(profiles) == 1
    assert profiles[0]["preferred_terms"] == ["暴露水平"]
    assert store.get_active_style()["id"] == profile_id

    second = store.add_style_profile(name="口语风", is_active=True)
    assert store.get_active_style()["id"] == second
    assert len([p for p in store.list_style_profiles() if p["is_active"]]) == 1

    assert store.update_style_profile(second, tone="口语化") is True
    assert store.delete_style_profile(second) is True


def test_evidence_cache_upsert(store):
    store.cache_evidence(
        source="Europe PMC", identifier="pmid:1", title="A", url="https://x", payload={"a": 1}
    )
    store.cache_evidence(
        source="Europe PMC", identifier="pmid:1", title="A2", url="https://x", payload={"a": 2}
    )
    cached = store.get_cached_evidence("Europe PMC", "pmid:1")
    assert cached is not None
    assert cached["title"] == "A2"
    assert len(store.list_cached_evidence()) == 1


def test_run_lifecycle(store):
    run_id = store.start_run("writer", "石棉")
    store.finish_run(run_id, status="done", stats={"records": 3}, log_text="log")
    runs = store.list_runs()
    assert len(runs) == 1
    assert runs[0]["stats"]["records"] == 3
    assert runs[0]["status"] == "done"


def test_articles_saved(store):
    run_id = store.start_run("writer", "石棉")
    store.save_article(run_id=run_id, title="T", doi="10.1/x", authors="A")
    articles = store.list_articles(run_id=run_id)
    assert len(articles) == 1
    assert articles[0]["doi"] == "10.1/x"


def test_transaction_rollback(store):
    with pytest.raises(RuntimeError):
        with store.transaction() as conn:
            conn.execute(
                "INSERT INTO drafts (id, agent, created_at, updated_at) VALUES ('x','a',0,0)"
            )
            raise RuntimeError("boom")
    assert store.get_draft("x") is None
