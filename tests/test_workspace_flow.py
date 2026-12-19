"""Cross-page AppTest with a temporary store. No research, models or real drafts."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from sciweaver.config import get_settings
from sciweaver.knowledge.store import Store
from sciweaver.pipeline.task_manager import reset_task_managers
from sciweaver.rendering import publication
from sciweaver.rendering.preview import editor_preview, preview_rendered_html
from sciweaver.ui import workspace as ws


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("SCIWEAVER_DB_PATH", str(tmp_path / "desk.db"))
    monkeypatch.setenv("SCIWEAVER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCIWEAVER_DEMO_MODE", "true")
    get_settings.cache_clear()
    reset_task_managers()
    store = Store(get_settings().db_path)
    try:
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=40).run()
        assert not app.exception
        yield app, store
    finally:
        store.close()
        reset_task_managers()
        get_settings.cache_clear()


def visit(app, page):
    app.radio(key="nav").set_value(page).run()
    assert not app.exception


def click(app, key):
    button = app.button(key=key)
    assert not button.disabled
    button.click().run()
    assert not app.exception


def test_round_trip_retains_edits_and_only_saves_on_request(desk):
    app, store = desk
    text = "样稿题名\n作者甲1)\n1). 测试单位\n\n摘要：目的：占位文字。\n\n关键词：测试"
    app.text_input(key="write_topic").set_value("稍后继续").run()
    visit(app, ws.LAYOUT)
    app.selectbox(key="layout_style").select(publication.KEY).run()
    app.text_area[0].set_value(text).run()
    next(x for x in app.text_input if x.label == "公众号作者").set_value("编辑甲").run()
    app.button_group(key="layout_view").select("专注编辑").run()
    assert not app.exception and not app.get("iframe")
    app.button_group(key="layout_view").select("宽屏预览").run()
    assert not app.exception and app.get("iframe")
    assert app.text_area[0].value == text
    click(app, "layout_to_proof")
    assert app.text_area(key="proof_text").value == text
    click(app, "proof_run")
    mark = next(b.key for b in app.button if (b.key or "").startswith("proof_mark_"))
    click(app, mark)
    assert app.button(key=mark).label == "撤销核对"
    app.checkbox(key="proof_pending_only").check().run()
    assert mark not in {b.key for b in app.button}
    click(app, "proof_to_layout")
    assert app.text_area[0].value == text
    assert app.selectbox(key="layout_style").value == publication.KEY
    assert next(x.value for x in app.text_input if x.label == "公众号作者") == "编辑甲"
    assert store.count_drafts() == 0
    click(app, "save_layout")
    assert store.count_drafts() == 1
    draft = store.list_drafts()[0]
    assert (draft.content_md, draft.theme, draft.agent) == (text, publication.KEY, "layout")
    visit(app, ws.WRITER)
    assert app.text_input(key="write_topic").value == "稍后继续"


def test_conflict_and_full_length_transfer(desk):
    app, store = desk
    text = "长稿\n" + "数据段落" * 1100 + "\n末行必须保留"
    ident = store.save_draft(content_md=text, status="needs_revision", theme=publication.KEY)
    visit(app, ws.LAYOUT)
    app.selectbox(key="layout_style").select(publication.KEY).run()
    app.text_area[0].set_value("原来的稿件").run()
    visit(app, ws.HISTORY)
    click(app, "to_layout_" + ident)
    click(app, "keep_original")
    visit(app, ws.LAYOUT)
    assert app.text_area[0].value == "原来的稿件"
    visit(app, ws.HISTORY)
    click(app, "to_layout_" + ident)
    click(app, "confirm_copy")
    assert app.text_area[0].value == text
    assert any("仍需修订" in w.value for w in app.warning)
    click(app, "save_layout")
    assert store.list_drafts(agent="layout")[0].status == "needs_revision"
    assert store.get_draft(ident).content_md == text
    click(app, "layout_sample")
    click(app, "keep_original")
    assert app.text_area[0].value == text


def test_replacing_proof_resets_checks_report_and_consent(desk):
    app, store = desk
    ident = store.save_draft(content_md="新稿")
    visit(app, ws.PROOF)
    app.text_area(key="proof_text").set_value("旧稿").run()
    app.selectbox(key="proof_ethics").select("缺失或不匹配").run()
    click(app, "proof_run")
    assert app.button(key="proof_to_layout").disabled
    app.session_state["_proof_nonce"] = "old"
    visit(app, ws.HISTORY)
    assert "_proof_nonce" not in app.session_state
    click(app, "to_proof_" + ident)
    click(app, "confirm_copy")
    assert app.text_area(key="proof_text").value == "新稿"
    assert app.selectbox(key="proof_ethics").value == "未核验"
    assert "_proof_local" not in app.session_state
    assert "_proof_ai" not in app.session_state
    assert store.count_drafts() == 1


def test_archive_search_and_pages_use_the_same_filters(tmp_path):
    store = Store(tmp_path / "archive.db")
    try:
        for i in range(13):
            store.save_draft(agent="layout", content_md=f"段落 {i}")
        archived = store.save_draft(agent="layout", title="段落")
        store.delete_draft(archived)
        store.save_draft(agent="writer", title="段落")
        store.save_draft(agent="layout", title="其他")
        filters = dict(keyword="段落", agent="layout", archived=False)
        first = store.list_drafts(limit=10, **filters)
        second = store.list_drafts(offset=10, limit=10, **filters)
        assert len(first) == 10 and len(second) == 3
        assert len({d.id for d in first + second}) == store.count_drafts(**filters) == 13
        assert store.count_drafts(archived=True) == 1
        assert store.count_drafts() == 16
    finally:
        store.close()


def test_preview_width_never_changes_export_body():
    body = '<p style="color:red">保留颜色</p>'
    for width in (375, 680):
        preview = preview_rendered_html("<body>" + body + "</body>", width=width)
        assert f"max-width: {width}px" in preview and body in preview


def test_copy_selection_excludes_wechat_heading_and_controls():
    from bs4 import BeautifulSoup

    paper = publication.render("测试题名\n\n摘要：测试正文。")
    doc = paper.document("公众号标题栏", "编辑甲", editor=True)
    assert "<script" not in doc and "复制微信正文" not in doc
    view = BeautifulSoup(editor_preview(doc, publication=True), "html.parser")
    article = view.select_one(".sw-phone > div > section:last-child")
    assert view.select_one("#sw-tools button").get_text() == "复制微信正文"
    assert "测试正文" in article.get_text()
    assert "公众号标题栏" not in article.get_text() and "编辑甲" not in article.get_text()
    assert "ARTICLE_NODE" not in view.script.get_text()
