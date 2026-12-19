"""Opt-in proofreading. Only the review button can send text."""
from hashlib import sha256
from html import escape
from uuid import uuid4

import streamlit as st

from sciweaver.agents.proofreader import LABELS, MANUAL, ProofreadingAgent, ReviewContext
from sciweaver.agents.ai_proofreader import FOCI, SecondRead, current_target, review, split_batches
from sciweaver.ingest import ingest_file
from sciweaver.llm.runtime import TaskModels
from sciweaver.ui import workspace as ws

def _heading(number, title, note):
    st.markdown(f'<div class="sw-step"><b>{number}</b><strong>{title}</strong>'
                f'<small>{note}</small></div>', unsafe_allow_html=True)


def _drop_upload():
    st.session_state.pop("_proof_upload_text", None)


def _toggle_checked(ident):
    checked = st.session_state.setdefault("_proof_checked", set())
    checked.symmetric_difference_update({ident})


def _manuscript():
    _heading("01", "稿件", "仅在本次会话使用")
    mode = st.segmented_control("稿件来源", ["粘贴文本", "上传文件"], default="粘贴文本",
                                label_visibility="collapsed", selection_mode="single",
                                key="proof_source", on_change=_drop_upload)
    text, word = "", None
    if mode == "上传文件":
        file = st.file_uploader("选择稿件", type=["docx", "md", "markdown", "txt"],
                                key="proof_file", on_change=_drop_upload)
        if file:
            doc = ingest_file(file.name, file.getvalue())
            if not doc.ok:
                st.error(doc.note)
            else:
                text = doc.markdown
                st.session_state["_proof_upload_text"] = text
                if doc.source_type == "docx":
                    word = file.getvalue()
        elif st.session_state.get("_proof_upload_text"):
            text = st.session_state["_proof_upload_text"]
            st.caption("当前保留的是上传稿件的提取文本。如需核对 Word 格式，请重新选择原文件。")
    elif mode == "粘贴文本":
        text = st.text_area("稿件全文", height=288, key="proof_text", label_visibility="collapsed",
                            placeholder="粘贴标题、摘要、关键词、正文和编号参考文献。")
    else:
        st.caption("请选择稿件来源。")
    a, b = st.columns([3, 1], vertical_alignment="center")
    a.caption(f"{len(text):,} 字符　·　{len(text.splitlines()):,} 行　·　保留原稿")
    b.button("清空", on_click=ws.clear_proof, key="proof_clear", width="stretch")
    if text:
        with st.expander("查看全文与行号"):
            st.code(text, language=None, line_numbers=True, wrap_lines=True, height=280)
    if word:
        st.caption("行号对应提取文本。请回到原件核对脚注、图表和字符样式。")
    return text, word


def _checks():
    _heading("02", "前置核验", "缺失项保留待核")
    ethics = st.selectbox("伦理批件", ["未核验", "已核对一致", "不适用或已确认豁免", "缺失或不匹配"],
                          key="proof_ethics")
    submission = st.selectbox("投稿声明与重合来源", ["未核验", "已核对无异常", "发现重复投稿或发表线索"],
                              key="proof_submission")
    left, right = st.columns(2)
    ratio = left.number_input("复制比（%）", 0.0, 100.0, value=None, placeholder="未提供",
                              key="proof_ratio", help="填写已有检测报告的复制比。此处不执行查重。")
    limit = right.number_input("本刊上限（%）", 0.0, 100.0, value=None, placeholder="未设定", key="proof_limit")
    policy = st.checkbox("本刊要求核验 AIGC 披露", key="proof_policy")
    run = st.button("开始编校初筛", type="primary", key="proof_run", width="stretch")
    st.caption("本地初筛不调用模型。前置核验触发暂停时，AI 复核同时关闭。")
    return ReviewContext(ethics, submission, ratio, limit, policy), run


def _second(models, local, text, stamp):
    _heading("03", "AI 复核", "可选 · 按次确认")
    target = current_target(models)
    if target is None:
        st.caption("当前没有可用的校稿模型。请在「模型与 API 设置 → 任务路由」配置医学期刊编校，"
                   "并确认未强制开启演示模式。本地初筛仍可使用。")
        st.button("前往模型设置", on_click=ws.navigate, args=(ws.MODELS,), key="proof_models")
        return
    st.markdown('<div class="sw-target"><b>' + escape(target.model) + '</b><span>接收地址　' +
                escape(target.origin) + '</span></div>', unsafe_allow_html=True)
    if not local or local.paused:
        st.caption("完成本地初筛并处理暂停事项后，可选择复核范围和重点。未经确认，稿件不会发送给模型。")
        return
    lines = text.splitlines()
    left, right = st.columns(2)
    focus = left.selectbox("复核重点", list(FOCI), key="proof_focus")
    scope = right.selectbox("发送范围", ["全文", "指定行"], key="proof_scope")
    first, last = 1, len(lines)
    if scope == "指定行":
        left, right = st.columns(2)
        first = left.number_input("起始行", 1, len(lines), 1, key="proof_first_" + stamp)
        last = right.number_input("结束行", 1, len(lines), len(lines), key="proof_last_" + stamp)
    try:
        groups = split_batches(text, first, last)
    except ValueError as exc:
        st.warning(str(exc))
        return
    signature = sha256(repr((stamp, target, target.url, focus, first, last)).encode()).hexdigest()
    prior = st.session_state.get("_proof_ai")
    same = prior and signature == st.session_state.get("_proof_signature")
    if same and len(prior.completed) == len(groups):
        st.success(f"本范围复核已完成，共 {len(prior.findings)} 条可定位建议。筛选和下载不会再次调用模型。")
        return
    pending = [(i, g) for i, g in enumerate(groups) if not same or i not in prior.completed]
    volume = sum(len(s) for _, g in pending for _, s in g)
    st.caption(f"待发送 {volume:,} 字符，最多 {len(pending)} 次请求。只发送所列文字、行号和校稿指令。"
               "各批独立检查，跨批一致性需人工复核。服务商可能计费并留存内容。")
    with st.expander("核对待发送的文本"):
        st.code("\n\n".join(f"第 {idx + 1} 批\n" + "\n".join(f"{n}  {s}" for n, s in group)
                            for idx, group in pending), language=None, wrap_lines=True, height=260)
    if prior and not same:
        st.caption("下方仍显示上次复核结果。执行新的复核将替换它，请先下载需要保留的报告。")
    nonce = st.session_state.setdefault("_proof_nonce", uuid4().hex)
    confirmed = st.checkbox("我已核对脱敏和授权范围，同意向上述模型发送所选文本并承担可能的费用。",
                            key=f"proof_consent_{signature}_{nonce}")
    run = st.button("继续未完成批次" if same else "开始 AI 复核", disabled=not confirmed,
                    key=f"proof_start_{signature}_{nonce}", type="primary", width="stretch")
    if run and confirmed:
        job = prior if same else SecondRead(target, focus, first, last, len(groups))
        st.session_state["_proof_nonce"] = uuid4().hex
        st.session_state["_proof_ai"] = job
        st.session_state["_proof_signature"] = signature
        bar = st.progress(0, text="准备校稿模型…")
        try:
            review(models, local, text, job, confirmed=True,
                   progress=lambda i, n: bar.progress(i / n, text=f"正在复核第 {i + 1} / {n} 批"))
        except ValueError as exc:
            job.error = str(exc)
        finally:
            bar.empty()
        st.rerun()


def _results(report, ai, store):
    rows = [("本地", f) for f in report.findings]
    if ai:
        rows.extend(("AI", f) for f in ai.findings)
    st.divider()
    _heading("04", "编校报告", "原稿保留 · 逐条核实")
    checked = st.session_state.setdefault("_proof_checked", set())
    indexed = [(ws.fingerprint(repr((i, src, f.grade, f.line, f.item, f.excerpt, f.action))), src, f)
               for i, (src, f) in enumerate(rows)]
    checked.intersection_update(k for k, _, _ in indexed)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(f"已核对 {len(checked)} / {len(rows)} 条　·　标记仅供本次会话跟进，报告保留全部问题。")
        st.download_button("下载完整编校报告（TXT）", (report.export() + "\n\n" +
                           (ai.export() if ai else "AI 复核未运行")).encode("utf-8-sig"),
                           "医学期刊编校报告.txt", "text/plain", on_click="ignore", key="proof_download")
    if report.paused:
        st.error("前置核验发现风险，已暂停。未扫描正文格式，也未发送稿件。")
    elif any(f.grade == "A" for _, f in rows):
        st.warning("存在需作者补正的项目，请编辑核实后处理。")
    st.caption(report.scope)
    if ai:
        usage = store.usage_for_run(ai.run_id)
        cost = "费用未知" if usage["cost_unknown"] or not ai.requests else "预估 $%.6f" % usage["estimated_usd"]
        st.text(f"AI {ai.status} · {ai.target.model} · {ai.focus} · 第 {ai.first}–{ai.last} 行 · "
                f"{len(ai.completed)}/{ai.total} 批 · {ai.requests} 次请求 · {cost}")
        if ai.error:
            st.warning(ai.error + " 本地结果和已完成批次已保留。未完成请求仍可能计费。")
        if ai.rejected:
            st.caption(f"已过滤 {ai.rejected} 条结构异常或无法在原文定位的建议。")
    counters = "".join(
        f'<div class="sw-count sw-{g}"><b>{g}</b><span>{label}</span>'
        f'<strong>{sum(f.grade == g for _, f in rows)}</strong></div>'
        for g, label in (("A", "暂停或补正"), ("B", "编辑核改"), ("C", "作者确认")))
    st.markdown('<div class="sw-counts">' + counters + '</div>', unsafe_allow_html=True)
    c1, c2, c3 = st.columns([1, 1, 2])
    grade = c1.selectbox("问题级别", ["全部", *LABELS], key="proof_grade")
    source = c2.selectbox("来源", ["全部", "本地", "AI"] if ai else ["全部", "本地"], key="proof_origin")
    query = c3.text_input("查找问题", placeholder="输入术语、原文或建议", key="proof_query").strip().casefold()
    pending_only = st.checkbox("只看未核对", key="proof_pending_only")
    selected = [(key, src, f) for key, src, f in indexed
                if grade in ("全部", f.grade) and source in ("全部", src)
                and (not pending_only or key not in checked)
                and query in " ".join((f.item, f.excerpt, f.action)).casefold()]
    if not selected:
        st.caption("当前条件下没有问题记录。请核对筛选条件及人工复核清单。")
    for g, title in LABELS.items():
        group = [(key, src, f) for key, src, f in selected if f.grade == g]
        if not group:
            continue
        with st.expander(f"{g} · {title}（{len(group)}）", expanded=True):
            for ident, origin, f in sorted(group, key=lambda x: x[2].line or 0):
                where = f"第 {f.line} 行" if f.line else "全文 / 原件"
                st.markdown(f'<div class="sw-issue"><b>{origin}</b><strong>{escape(f.item)}</strong>'
                            f'<small>{where}</small></div>', unsafe_allow_html=True)
                if f.excerpt:
                    st.text(f.excerpt)
                if origin == "本地":
                    st.write(f.action)
                else:
                    st.text(f.action)
                st.button("撤销核对" if ident in checked else "标为已核对", type="tertiary",
                          icon=":material/check_circle:" if ident in checked else ":material/circle:",
                          key="proof_mark_" + ident, on_click=_toggle_checked, args=(ident,))
    if not report.paused:
        with st.expander("原件复核清单"):
            for item in MANUAL:
                st.write("• " + item)
    st.caption("报告包含稿件摘录。请在本地妥善保存。初筛与 AI 建议均须由编辑复核。")


def render_proofreading(settings, store):
    ws.origin(ws.PROOF)
    left, right = st.container(key="proof_row").columns([1.35, 1], gap="medium")
    with left.container(border=True, key="proof_paper"):
        text, word = _manuscript()
    with right.container(border=True, key="proof_checks"):
        ctx, run = _checks()
    stamp = sha256(repr((text, ctx, sha256(word or b"").hexdigest())).encode()).hexdigest()
    if stamp != st.session_state.get("_proof_stamp"):
        for name in ("_proof_local", "_proof_ai", "_proof_signature", "_proof_nonce", "_proof_checked",
                     "proof_grade", "proof_origin", "proof_query", "proof_pending_only"):
            st.session_state.pop(name, None)
        st.session_state["_proof_stamp"] = stamp
    if run:
        if not text.strip():
            st.warning("请先粘贴或上传稿件。")
        else:
            st.session_state["_proof_local"] = ProofreadingAgent().run(text, ctx, word=word)
    local = st.session_state.get("_proof_local")
    with left:
        with st.container(horizontal=True):
            st.button("复制原文去排版", icon=":material/view_quilt:", key="proof_to_layout",
                      disabled=not text.strip() or bool(local and local.paused),
                      on_click=ws.request_copy, args=(ws.LAYOUT, text, "编校页", ws.source_status(ws.PROOF),
                                                      "", "proof_text" if st.session_state.get("proof_source")
                                                      == "粘贴文本" else None))
            st.caption("只转入原文，不自动应用建议。")
    with st.container(border=True, key="proof_model"):
        _second(TaskModels(settings, store, agent="proofreader"), local, text, stamp)
    if local:
        _results(local, st.session_state.get("_proof_ai"), store)
