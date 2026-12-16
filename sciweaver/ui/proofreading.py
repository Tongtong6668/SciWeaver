"""期刊初筛区。稿件和报告只用于当前页面。"""
import streamlit as st

from sciweaver.agents.proofreader import LABELS, MANUAL, ProofreadingAgent, ReviewContext
from sciweaver.ingest import ingest_file


def render_proofreading():
    st.caption("本地规则检查 · 不调用模型或查重服务 · 不改写稿件 · 不存入历史库")
    mode = st.segmented_control("稿件来源", ["粘贴文本", "上传文件"], default="粘贴文本",
                                selection_mode="single", key="proof_source")
    word = None
    text = ""
    if mode == "上传文件":
        file = st.file_uploader("选择稿件", type=["docx", "md", "markdown", "txt"], key="proof_file")
        if file:
            doc = ingest_file(file.name, file.getvalue())
            if not doc.ok:
                st.error(doc.note)
                return
            text = doc.markdown
            if doc.source_type == "docx":
                word = file.getvalue()
            with st.expander("查看提取文本及行号"):
                st.code(text, language=None, line_numbers=True)
    else:
        text = st.text_area("稿件全文", height=230, key="proof_text",
                            placeholder="粘贴标题、摘要、关键词、正文和编号参考文献。")
    st.caption("行号按导入文本计算。Word 脚注、斜体、上下标、图片及表格边框请回到原件核对。")
    st.subheader("前置核验")
    left, right = st.columns(2)
    ethics = left.selectbox("伦理批件", ["未核验", "已核对一致", "不适用或已确认豁免", "缺失或不匹配"])
    submission = right.selectbox("投稿声明与重合来源", ["未核验", "已核对无异常", "发现重复投稿或发表线索"])
    ratio = left.number_input("检测报告复制比（%）", 0.0, 100.0, value=None, placeholder="没有报告请留空")
    limit = right.number_input("编辑部上限（%）", 0.0, 100.0, value=None, placeholder="按本刊要求填写")
    policy = st.checkbox("本刊要求核验 AIGC 披露")
    if not st.button("开始编校初筛", type="primary", key="proof_run"):
        return
    if not text.strip():
        st.warning("请先粘贴或上传稿件。")
        return
    report = ProofreadingAgent().run(text, ReviewContext(ethics, submission, ratio, limit, policy), word=word)
    st.divider()
    st.subheader("编校初筛报告")
    st.caption(report.scope)
    if report.paused:
        st.error("前置核验发现风险，已暂停。以下仅列前置问题，未扫描正文格式。")
    elif any(f.grade == "A" for f in report.findings):
        st.warning("存在需作者补正的项目，请编辑核实后处理。")
    else:
        st.info("已完成文本扫描。未核验项目仍须人工确认，本报告不代表通过审稿。")
    for grade, title in LABELS.items():
        group = [f for f in report.findings if f.grade == grade]
        if report.paused and grade == "B":
            continue
        with st.expander(f"{grade} · {title}（{len(group)}）", expanded=bool(group)):
            for result in group:
                st.markdown(f"**{result.item}**")
                if result.line:
                    st.text(f"第 {result.line} 行  {result.excerpt}")
                elif result.excerpt:
                    st.text(result.excerpt)
                st.write(result.action)
    if not report.paused:
        with st.expander("原件复核清单", expanded=True):
            for item in MANUAL:
                st.write("• " + item)
    st.download_button("下载初筛报告（TXT）", report.export().encode("utf-8-sig"),
                       "编校初筛报告.txt", "text/plain", on_click="ignore")
