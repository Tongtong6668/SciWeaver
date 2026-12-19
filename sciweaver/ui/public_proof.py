"""Session-only proofreading with a visitor-supplied model and no usage database."""
from hashlib import sha256
from uuid import uuid4

import streamlit as st

from sciweaver.agents.ai_proofreader import (
    FOCI, SecondRead, Target, _request, _validate, split_batches,
)
from sciweaver.agents.proofreader import ProofreadingAgent, ReviewContext
from sciweaver.llm.client import LLMError


def _checks():
    with st.expander("前置核验 · 未提供的项目保留待核"):
        ethics = st.selectbox("伦理批件", ["未核验", "已核对一致", "不适用或已确认豁免", "缺失或不匹配"])
        submission = st.selectbox("投稿声明与重合来源", ["未核验", "已核对无异常", "发现重复投稿或发表线索"])
        left, right = st.columns(2)
        ratio = left.number_input("检测报告复制比（%）", 0.0, 100.0, value=None, placeholder="未提供")
        limit = right.number_input("本刊上限（%）", 0.0, 100.0, value=None, placeholder="未设定")
        policy = st.checkbox("本刊要求核验 AIGC 披露")
    return ReviewContext(ethics, submission, ratio, limit, policy)


def _read(client, groups, focus, last):
    """Reuse the original agent's prompts and quotation checks without its private model router."""
    target = Target(client.model_id, client.base_url, ())
    job = SecondRead(target, focus, 1, last, len(groups))
    for index, group in enumerate(groups):
        job.requests += 1
        try:
            raw = client.think_json(_request(group, focus), temperature=0.1, default=None)
            findings, rejected = _validate(raw, group)
        except LLMError:
            job.error = f"第 {index + 1} 批模型请求失败，请检查密钥、模型权限和额度。"
            break
        except ValueError:
            job.error = f"第 {index + 1} 批格式异常或引文无法定位，已停止。"
            break
        job.completed[index] = findings
        job.rejected += rejected
    return job


def render(text: str, client_factory):
    ctx = _checks()
    state = st.session_state
    stamp = sha256(repr((text, ctx)).encode()).hexdigest()
    if state.get("_guest_proof_stamp") != stamp:
        state["_guest_proof_stamp"] = stamp
        state.pop("_guest_proof_local", None)
        state.pop("_guest_proof_ai", None)
    if not text.strip():
        st.caption("请先输入稿件，再开始初筛。")
        return
    if st.button("开始编校初筛", type="primary", key="guest_proof_run"):
        state["_guest_proof_local"] = ProofreadingAgent().run(text, ctx)
    st.caption("初筛不调用模型，不进行查重。稿件或核验条件改变后需重新初筛。")
    report = state.get("_guest_proof_local")
    if not report:
        return
    local = report.export()
    if report.paused:
        st.error("前置核验发现风险，正文扫描和 AI 复核均已暂停。")
    elif any(row.grade == "A" for row in report.findings):
        st.warning("存在需作者补正的项目，请逐项核对。")
    st.code(local, language=None, wrap_lines=True, height=320)
    if report.paused:
        return

    st.subheader("AI 复核")
    focus = st.selectbox("复核重点", list(FOCI), key="guest_proof_focus")
    last = len(text.splitlines())
    try:
        groups = split_batches(text, 1, last)
    except ValueError:
        st.warning("全文超过单次复核上限，请分段粘贴并重新初筛。")
        return
    st.caption(f"将向所选服务商发送全文、行号和校稿指令，最多 {len(groups)} 次请求。"
               "每批独立检查。重复执行会重新发送全文，服务商可能计费并留存内容。")
    nonce = state.setdefault("_guest_proof_nonce", uuid4().hex)
    consent = st.checkbox("我已核对脱敏和授权范围，同意发送全文并承担费用。",
                          key=f"guest_proof_ok_{stamp}_{focus}_{nonce}")
    if st.button("开始 AI 复核", disabled=not consent, key=f"guest_proof_send_{stamp}_{focus}_{nonce}") and consent:
        state["_guest_proof_nonce"] = uuid4().hex
        with client_factory() as client, st.spinner("正在复核…"):
            state["_guest_proof_ai"] = _read(client, groups, focus, last)
        st.rerun()
    job = state.get("_guest_proof_ai")
    if job:
        if job.error:
            st.warning(job.error + " 已完成批次的建议仍可查看。未完成请求也可能计费。")
        st.caption("上次复核报告 · 建议须由编辑核实")
        st.code(job.export(), language=None, wrap_lines=True, height=280)
