"""Session-only workspace navigation. No network, automatic saves or model calls."""
from __future__ import annotations

from hashlib import sha256

import streamlit as st

WRITER = "科普文章创作"
LAYOUT = "微信公众号排版"
PROOF = "医学期刊编校"
HISTORY = "历史稿件"
MODELS = "模型与 API 设置"

# Streamlit removes a widget's state when the user visits another page.
# Keep only editorial fields. Never retain credentials, consent or upload widgets here.
_FIELDS = {
    "write_topic", "write_audience", "write_kind", "write_length", "write_depth", "write_style",
    "write_search", "write_reflect", "layout_style", "layout_view", "proof_source", "proof_text",
    "proof_ethics", "proof_submission", "proof_ratio", "proof_limit", "proof_policy",
    "history_query", "history_type", "history_status", "history_limit",
}


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


def retain_fields():
    state = st.session_state
    for key in list(state):
        if key in _FIELDS or key.startswith(("bp_", "bt_", "bf_", "bl_", "bg_", "bj_")):
            state[key] = state[key]
    if state.get("nav") != PROOF:
        state.pop("_proof_nonce", None)


def cancel_pending():
    st.session_state.pop("_pending_copy", None)


def navigate(page):
    st.session_state.pop("_pending_copy", None)
    st.session_state["nav"] = page


def clear_proof():
    state = st.session_state
    for key in list(state):
        if key.startswith(("proof_", "_proof_")):
            state.pop(key, None)
    state.pop("_pending_copy", None)


def layout_changed():
    for key in ("layout_ai_result", "doocs_link", "_rendered", "_publication_info", "_saved_layout"):
        st.session_state.pop(key, None)


def _current(page):
    state = st.session_state
    if page == LAYOUT:
        return state.get(f"layout_input_{state.get('layout_version', 0)}", state.get("layout_draft", ""))
    return state.get("_proof_upload_text") or state.get("proof_text", "")


def _apply(target, text, source, status, theme):
    state = st.session_state
    if target == LAYOUT:
        layout_changed()
        state["layout_draft"] = text
        state["layout_version"] = state.get("layout_version", 0) + 1
        state["layout_topic"] = text.strip().splitlines()[0].lstrip("# ")[:100]
        if theme:
            state["layout_style"] = theme
        state.pop("layout_view", None)
        state["_layout_origin"] = (source, status)
    else:
        clear_proof()
        state["proof_text"] = text
        state["_proof_origin"] = (source, status)
    navigate(target)


def request_copy(target, text, source, status="", theme="", widget=None):
    """Called before the navigation radio is instantiated. Prefer just-submitted edits."""
    state = st.session_state
    if widget:
        text = state.get(widget, text)
    if not text or not text.strip():
        return
    previous = _current(target)
    if previous == text and (target != PROOF or state.get("proof_source") == "粘贴文本" or
                             state.get("_proof_upload_text") == text):
        if theme and target == LAYOUT:
            state["layout_style"] = theme
        navigate(target)
        return
    if previous and previous.strip():
        state["_pending_copy"] = (target, text, source, status, theme, fingerprint(previous))
        return
    _apply(target, text, source, status, theme)


def _confirm():
    state = st.session_state
    target, text, source, status, theme, expected = state.pop("_pending_copy")
    if fingerprint(_current(target)) != expected:
        state["_copy_warning"] = "目标稿件已经变化，本次没有覆盖。请重新选择要转入的稿件。"
        return
    _apply(target, text, source, status, theme)


def pending_copy():
    state = st.session_state
    if message := state.pop("_copy_warning", ""):
        st.warning(message)
    if not state.get("_pending_copy"):
        return
    target, text, source, _, _, _ = state["_pending_copy"]
    old = _current(target)
    with st.container(border=True, key="copy_notice"):
        st.markdown("**目标工作区已有另一份稿件**")
        st.caption(f"「{target}」中有 {len(old):,} 字符。正在从「{source}」复制 {len(text):,} 字符。"
                   "替换会清除目标页上与旧稿关联的临时结果，历史稿件不受影响。")
        with st.expander("比较两份稿件的开头"):
            for title, content in [("原有稿件", old), ("准备转入", text)]:
                st.caption(title)
                st.text(content[:180])
        with st.container(horizontal=True):
            st.button("保留原稿", key="keep_original", on_click=cancel_pending)
            st.button("确认替换并打开", key="confirm_copy", on_click=_confirm)


def origin(page):
    pair = st.session_state.get("_layout_origin" if page == LAYOUT else "_proof_origin")
    if pair:
        source, status = pair
        st.caption("来源 · " + source + (f"　原稿状态 · {status}" if status else "") + "　｜　当前为独立副本")
        if status in ("needs_revision", "需修改", "待修改", "待修订"):
            st.warning("原稿仍需修订。请核对审稿意见，排版和编校不会改变科学审核结论。")


def save_layout(store, text, theme):
    """A manual snapshot never updates a historical version or includes a proof report."""
    if not text.strip():
        return
    version = (fingerprint(text), theme)
    if st.session_state.get("_saved_layout") == version:
        return
    headline = text.strip().splitlines()[0].lstrip("# ")[:120]
    status = "needs_revision" if source_status(LAYOUT) in ("needs_revision", "需修改", "待修改", "待修订") else "待人工审核"
    store.save_draft(content_md=text, title=headline, agent="layout", status=status, theme=theme)
    st.session_state["_saved_layout"] = version


def source_status(page):
    pair = st.session_state.get("_layout_origin" if page == LAYOUT else "_proof_origin")
    return pair[1] if pair else ""
