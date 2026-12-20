"""Session-only proofreading with a visitor-supplied model and no usage database."""
from hashlib import sha256
from uuid import uuid4

import streamlit as st

from sciweaver.agents.ai_proofreader import (
    FOCI, SecondRead, Target, _request, _validate, split_batches,
)
from sciweaver.agents.proofreader import ProofreadingAgent, ReviewContext
from sciweaver.llm.client import LLMError



from base64 import b64encode
from html import escape
from io import BytesIO
import re
from zipfile import ZipFile

from sciweaver.agents.proofreader import Finding, LABELS, MANUAL
from sciweaver.ui.public_layout import download

LIMIT = 30000
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CONFIRMED = {
    "基金位置或编号与证书不符": "请作者核对证书，在文题页左下方按基金项目、名称（编号）列出，多项用分号隔开。",
    "近五年文献严重不足或引用非正式文献": "请作者补充正式发表文献，复核近五年占比是否达到 50%。",
    "同一分析集样本量矛盾": "请作者逐一核对摘要、方法、结果、流程图及各表分母。",
    "统计方法无对应结果": "请作者补充对应检验统计量和结果，不能只列 P 值。",
    "统计软件或版本确实缺失": "请作者按统计报告清单补齐软件名称和版本。",
    "图表须退回重制": "请作者重制三线表或清晰、标注完整的黑白图。",
}
STEPS = ("伦理、查重报告与投稿声明", "本刊格式与参考文献", "数字、统计符号与单位",
         "图表、题注与有效位数", "医学术语与缩略语", "数据一致性、结论与披露")


def _import(name, raw):
    """Read only the main Word XML, without extracting files or following relationships."""
    if len(raw) > 5 * 1024**2:
        raise ValueError
    if name.lower().endswith(".txt"):
        text = raw.decode("utf-8-sig")
        styles = []
    elif name.lower().endswith(".docx"):
        from lxml import etree
        with ZipFile(BytesIO(raw)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 4 * 1024**2 or len(z.infolist()) > 1500:
                raise ValueError
            root = etree.fromstring(z.read(info), etree.XMLParser(
                resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False))
        if root.getroottree().docinfo.doctype or root.tag != W+"document":
            raise ValueError
        lines, styles = [], []
        body = root.find(W+"body")
        size = 0
        for p in body.iter(W+"p"):
            if any(a.tag in (W+"del", W+"moveFrom", W+"txbxContent") for a in p.iterancestors()):
                continue
            chunks, flags = [], []
            for r in p.iter(W+"r"):
                ancestors = list(r.iterancestors())
                if next(a for a in ancestors if a.tag == W+"p") != p or any(
                        a.tag in (W+"del", W+"moveFrom") for a in ancestors):
                    continue
                value = "".join((n.text or "") if n.tag == W+"t" else " " for n in r
                                if n.tag in (W+"t", W+"br", W+"tab", W+"cr"))
                value = " ".join(value.splitlines()) if value else ""
                size += len(value)
                if size > LIMIT:
                    raise ValueError
                italic = r.find(W+"rPr/"+W+"i")
                flag = None if italic is None else italic.get(W+"val","1") not in ("0","false","off")
                sup = r.find(W+"rPr/"+W+"vertAlign")
                flags.extend([(flag, sup is not None and sup.get(W+"val") == "superscript")]*len(value))
                chunks.append(value)
            line = "".join(chunks)
            if line.strip():
                if len(lines) >= 2500:
                    raise ValueError
                lines.append(line)
                styles.append(flags)
        text = "\n".join(lines)
    else:
        raise ValueError
    if not text.strip() or len(text) > LIMIT or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text):
        raise ValueError
    return text, styles


def _scan(text, ctx, styles, confirmed):
    report = ProofreadingAgent().run(text, ctx)
    if report.paused:
        return report
    for item in confirmed:
        report.findings.append(Finding("A", item, CONFIRMED[item]))
    if styles:
        report.findings = [f for f in report.findings if f.item != "指数上标"]
        for n, (line, flags) in enumerate(zip(text.splitlines(), styles), 1):
            if re.fullmatch(r"\s*(参考文献|References)[：:]?\s*", line, re.I):
                break
            for pattern, flag, action in (
                (r"(?<![A-Za-z])([PnstFrχν])(?=[²2]?\s*(?:值|[=＝<>≤≥]))", False, "统计符号请核为斜体。"),
                (r"\d\s*(mg|mmHg|mmol|mL|kg|U/L)(?![A-Za-z])", True, "单位符号请核为正体。"),
            ):
                hit = next((m for m in re.finditer(pattern, line) if flags[m.start(1)][0] is flag), None)
                if hit:
                    report.findings.append(Finding("B", "Word 正斜体", action, n, hit[0]))
            if any("^" in m[0] or not flags[m.start(1)][1] for m in re.finditer(r"×\s*10\^?(9)/L", line)):
                report.findings.append(Finding("C", "指数上标", "请对照原稿核实 ×10⁹/L。", n, line[:65]))
    return report


def _fix(row, lines):
    if row.grade != "B" or not row.line:
        return None
    pairs = {"组合单位": ("mg/kg/d", "mg/(kg·d)"), "容量单位": ("cc", "mL")}
    if row.item not in pairs:
        return None
    old, new = pairs[row.item]
    line = lines[row.line-1]
    if line.count(old) != 1 or old not in row.excerpt:
        return None
    pattern = r"(?<![A-Za-z/])mg/kg/d(?![A-Za-z/])" if old == "mg/kg/d" else r"(?<=\d)\s*cc(?![A-Za-z/])"
    return (old, new) if re.search(pattern, line) else None


def _outputs(lines, rows, decisions, local_count):
    revised, notes, log = list(lines), {}, []
    for i, row in enumerate(rows):
        status = decisions.get(i, "待核")
        pair = _fix(row, lines) if i < local_count else None
        if pair and status == "采纳":
            revised[row.line-1] = revised[row.line-1].replace(*pair, 1)
        source = "初筛" if i < local_count else "AI"
        msg = f"{source} · {row.grade} · {row.item} · {status}\n{row.action}"
        if row.line:
            notes.setdefault(row.line, []).append(msg)
        log.append(f"{i+1}. " + (f"第 {row.line} 行 " if row.line else "全稿 ") + msg)
    return revised, notes, log


def _word(lines, notes):
    from docx import Document
    doc = Document()
    for n, line in enumerate(lines, 1):
        run = doc.add_paragraph().add_run(line)
        if n in notes:
            doc.add_comment(run, text="\n\n".join(notes[n]), author="SciWeaver", initials="SW")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _word_link(label, data, name):
    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    st.iframe(f'<a download="{name}.docx" href="data:{mime};base64,{b64encode(data).decode()}" '
              'style="display:inline-block;padding:10px 14px;background:#145b74;color:white;'
              f'border-radius:8px;text-decoration:none;font:15px sans-serif">{label}</a>', height=58)


def _checks(source):
    with st.expander("前置核验 · 未提供的项目保留待核", expanded=True):
        ethics = st.selectbox("伦理批件", ["未核验", "已核对一致", "不适用或已确认豁免", "缺失或不匹配"], key="desk_check_e"+source)
        submission = st.selectbox("投稿声明与重合来源", ["未核验", "已核对无异常", "发现重复投稿或发表线索"], key="desk_check_s"+source)
        left, right = st.columns(2)
        ratio = left.number_input("检测报告复制比（%）", 0.0, 100.0, value=None, placeholder="未提供", key="desk_check_r"+source)
        limit = right.number_input("本刊上限（%）", 0.0, 100.0, value=None, placeholder="未设定", key="desk_check_l"+source)
        policy = st.checkbox("本刊要求核验 AIGC 披露", key="desk_check_p"+source)
    return ReviewContext(ethics, submission, ratio, limit, policy)


def _read(client, groups, focus, last):
    """Reuse the original agent's prompts and quotation checks without its private model router."""
    target = Target(client.model_id, client.base_url, ())
    job = SecondRead(target, focus, 1, last, len(groups))
    progress = st.progress(0, text="准备 AI 复核")
    for index, group in enumerate(groups):
        progress.progress(index / len(groups), text=f"正在复核第 {index+1} / {len(groups)} 批")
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
    progress.empty()
    return job



def _reset():
    state = st.session_state
    for k in list(state):
        if k.startswith(("_guest_proof_", "guest_proof_", "desk_")):
            del state[k]
    state["desk_id"] = uuid4().hex
    state["_guest_proof_detached"] = True


def _review(text, report, stamp):
    state = st.session_state
    job = state.get("_guest_proof_ai")
    local_count = len(report.findings)
    rows = report.findings + (job.findings if job else [])
    lines = text.splitlines()
    decisions = state.setdefault("_guest_proof_decisions", {})
    st.subheader("校对结果")
    st.caption(f"共 {len(rows)} 项提示　·　已处理 {len(decisions)} 项　·　初筛 {local_count} 项　·　" +
               (f"AI 复核 {job.status}" if job else "AI 复核未运行"))
    if job and job.error:
        st.warning(job.error + " 当前仅显示已完成批次。")
    filters = {"全部": list(range(len(rows)))}
    filters.update({g+" · "+label: [i for i, f in enumerate(rows) if f.grade == g]
                    for g, label in LABELS.items()})
    filters["待核"] = [i for i in range(len(rows)) if i not in decisions]
    filters["已处理"] = sorted(i for i in decisions if i < len(rows))
    kind = st.radio("筛选问题", list(filters), horizontal=True,
                    format_func=lambda s: f"{s}  {len(filters[s])}", label_visibility="collapsed",
                    key="desk_filter_"+stamp)
    ids = filters[kind]
    left, right = st.columns([1.55, 1], gap="medium")
    current = None
    with right, st.container(border=True):
        if ids:
            pick = st.selectbox("问题定位", ids, format_func=lambda i:
                f"{i+1} · {rows[i].item}  /  " + (f"第 {rows[i].line} 行" if rows[i].line else "全稿"),
                key="desk_pick_"+stamp+kind)
            current = rows[pick]
            st.caption(("规则初筛" if pick < local_count else "AI 复核") +
                       f"   /   {current.grade} · {LABELS[current.grade]}   /   "+decisions.get(pick, "待核"))
            if current.excerpt:
                st.text(current.excerpt)
            st.text(current.action)
            if not report.paused:
                pair = _fix(current, lines) if pick < local_count else None
                if pair:
                    st.success("仅此行　" + " → ".join(pair))
                choices = ["待核", "采纳" if pair else ("退修" if current.grade=="A" else "已核对" if current.grade=="B" else "询问作者"), "误报"]
                def mark(value):
                    if value == "待核":
                        decisions.pop(pick, None)
                    else:
                        decisions[pick] = value
                for col, value in zip(st.columns(3), choices):
                    col.button(value, key=f"desk_choice_{stamp}_{pick}_{value}", on_click=mark,
                               args=(value,), width="stretch", disabled=decisions.get(pick,"待核")==value)
                st.caption("只有“采纳”会改动导出的文字。点击“待核”可撤销处理。")
        else:
            st.info("本组没有待显示的问题。请继续核对原件。")
    with left:
        pos = current.line if current else 0
        st.caption(f"原文对照   /   {len(lines)} 行   ·   {len(text)} 字符")
        if current and not pos:
            st.caption("全稿核验项，请对照原件、附件或投稿材料。")
        start = max(1, pos-3)
        parts = []
        for n in range(start, min(len(lines)+1, start+15)):
            content = escape(lines[n-1])
            if n == pos:
                q = escape(current.excerpt)
                if q:
                    content = content.replace(q, "<mark>"+q+"</mark>", 1)
            bg = "#fff1ce" if n == pos else "#ffffff"
            parts.append(f'<div style="background:{bg};padding:7px 10px"><small style="color:#537586">{n:02}　</small>{content}</div>')
        with st.container(height=365, border=True):
            st.html('<div style="color:#172b40;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.85">'+
                    "".join(parts)+'</div>')
    revised, notes, log = _outputs(lines, rows, decisions, local_count)
    with st.expander("查看完整原文和处理记录"):
        st.code(text, language=None, height=290, wrap_lines=True)
        st.text("\n\n".join(log) or "暂无问题记录")
    manual = []
    if not report.paused:
        with st.expander("原件复核清单 · 逐项勾选"):
            st.caption("请按本刊通知核对 GB/T 7714 版本。血压、血糖和酶活性单位分别核对 mmHg、mmol/L、U/L。")
            for i, item in enumerate(MANUAL):
                done = st.checkbox(item, key=f"desk_manual_{stamp}_{i}")
                manual.append(("已核对　" if done else "待核　")+item)
    st.subheader("导出文件")
    summary = report.export() + ("\n\n"+job.export() if job else "")
    summary += "\n\n处理记录\n" + "\n\n".join(log) + "\n" + "\n".join(manual)
    download("下载校对报告 · TXT", summary, "编校快速检查报告.txt", "text/plain")
    if not report.paused:
        st.caption("Word 按提取文本重新排版，不保留图片、表格版式、脚注和原修订。批注按行标注，全稿项见报告。修订稿只应用已采纳的替换。")
        if st.toggle("生成 Word 批注稿和修订稿", key="desk_word_"+stamp):
            try:
                a, b = st.columns(2)
                with a:
                    _word_link("下载批注稿", _word(lines, notes), "编校批注稿")
                with b:
                    _word_link("下载修订稿", _word(revised, {}), "编校修订稿")
            except Exception:
                st.warning("Word 导出未完成，请确认 python-docx ≥ 1.2，仍可下载报告和修订文本。")
                download("下载修订文本", "\n".join(revised), "修订稿.txt", "text/plain")


def render(text: str, client_factory):
    state = st.session_state
    task = state.setdefault("desk_id", uuid4().hex)
    with st.sidebar:
        st.button("＋ 新建校对任务", on_click=_reset, width="stretch")
        st.caption("新建会清空本次校对，请先下载结果。排版稿件不受影响。")
    st.html('<section style="padding:24px 28px;border-radius:16px;background:linear-gradient(115deg,#102941,#144d68 68%,#006f79);color:white">'
            '<div style="color:#9de5ef;letter-spacing:2px;font-weight:600">智能体 3　 /　郑州大学学报（医学版）</div>'
            '<div style="font-size:28px;font-weight:700;margin:6px 0">医学稿件校对</div>'
            '<div>01　导入稿件　　 02　前置核验　　 03　逐条校对　　 04　导出报告</div></section>')
    st.caption("请先脱敏，勿上传涉密材料或患者身份信息。初筛在本站服务器完成，无需 API，不执行查重。")
    mode = st.radio("稿件来源", ["上传文档", "粘贴文本"], horizontal=True,
                    index=1 if text.strip() and not state.get("_guest_proof_detached") else 0, key="desk_mode_"+task, label_visibility="collapsed")
    styles = []
    with st.container(border=True):
        if mode == "上传文档":
            upload = st.file_uploader("拖放或选择一份稿件", type=["docx", "txt"], max_upload_size=5,
                                      key="desk_file_"+task)
            st.caption("DOCX 或 UTF-8 TXT，最多 5 MB、3 万字符。提取正文和表格文字，不读取图片、页眉页脚或文本框。")
            if upload is None:
                st.caption("检查顺序　" + " → ".join(STEPS))
                return
            try:
                text, styles = _import(upload.name, upload.getvalue())
            except Exception:
                st.error("文档无法读取、为空或超过限制。请另存为未加密 DOCX 或粘贴分段文本后重试。")
                return
            with st.expander(f"已提取 {len(text)} 字符 · 核对内容"):
                st.code(text, language=None, wrap_lines=True, height=290)
        else:
            # Keep the shared layout editor until an explicit new task detaches it.
            editor = "desk_text" if state.get("_guest_proof_detached") else "visitor_editor"
            draft = "_guest_proof_draft" if editor == "desk_text" else "_draft"
            if editor not in state:
                state[editor] = state.get(draft, "" if editor == "desk_text" else text)
            text = st.text_area("校对正文", key=editor, height=245, max_chars=LIMIT,
                                placeholder="粘贴摘要、关键词、正文和参考文献，保留原有换行。")
            state[draft] = text
            if editor == "visitor_editor":
                st.caption("当前与公众号排版共用正文。要单独校对另一篇稿件，请先新建校对任务。")
            if not text.strip():
                return
    if len(text) > LIMIT or len(text.splitlines()) > 2500 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text):
        st.warning("请删除控制字符，或将稿件分至每段不超过 2500 行。")
        return
    source = sha256(repr((task, mode, text, styles)).encode()).hexdigest()
    ctx = _checks(source)
    confirmed = st.multiselect("原件已确认的退修问题（选填）", list(CONFIRMED), key="desk_check_confirmed"+source,
                               help="只勾选已有依据的项目。不同分析集、缺附件等疑点先与作者核实。")
    stamp = sha256(repr((source, ctx, confirmed)).encode()).hexdigest()
    if state.get("_guest_proof_stamp") != stamp:
        state["_guest_proof_stamp"] = stamp
        for name in ("local", "ai", "decisions"):
            state.pop("_guest_proof_"+name, None)
    if not state.get("_guest_proof_local"):
        st.caption("先核对伦理机构、批号、研究对象、题目与时间。复制比上限以编辑部规定为准。")
        if not st.button("开始编校初筛", type="primary", key="guest_proof_run", width="stretch"):
            return
        with st.status("核验伦理、复制比和投稿声明", expanded=True) as status:
            report = _scan(text, ctx, styles, confirmed)
            state["_guest_proof_local"] = report
            if report.paused:
                status.update(label="前置风险 · 已暂停", state="error")
            else:
                st.write("已完成规则扫描，图表与原件仍需人工核对。")
                status.update(label="初筛完成", state="complete", expanded=False)
    report = state["_guest_proof_local"]
    if report.paused:
        st.error("前置核验发现风险，正文扫描和 AI 复核均已暂停。请先联系作者并核对材料。")
    elif any(row.grade == "A" for row in report.findings):
        st.warning("存在需作者补正的项目，请逐项核对。")
    st.caption("核验顺序　" + " → ".join(STEPS[:1] if report.paused else STEPS))
    _review(text, report, stamp)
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
            job = _read(client, groups, focus, last)
            state["_guest_proof_ai"] = job
            state["_guest_proof_decisions"] = {i: v for i, v in state["_guest_proof_decisions"].items() if i < len(report.findings)}
        st.rerun()
    job = state.get("_guest_proof_ai")
    if job:
        st.caption("上次复核报告 · 建议须由编辑核实")
        st.code(job.export(), language=None, wrap_lines=True, height=280)
