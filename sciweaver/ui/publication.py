"""微信公众号论文推荐。与其他品牌视觉共用选单，不发送稿件。"""
from hashlib import sha256

import streamlit as st

from sciweaver.rendering import publication
from sciweaver.rendering.preview import editor_preview


def render_publication(text, column, preview, embed_preview, *, width=375):
    with column:
        st.caption("固定版式 · 居中红色题名、黑色正文、两端对齐。仅在本地处理。")
        with st.expander("原稿怎么填", expanded=not text.strip()):
            st.write("首行为论文题名，作者和单位各占一段。摘要各分项可写在同一行或分行。")
            st.code("论文题名\n作者甲1)，作者乙2)\n1). 单位一　2). 单位二\n\n"
                    "摘要：目的：… 方法：… 结果：… 结论：…\n\n"
                    "关键词：…\n\n引用格式：中文引文\n英文引文", language=None)
            st.caption("保留原稿中的作者编号、引文、数据与标点。公众号标题和作者在下方单独填写。")
        if not text.strip():
            preview.info("粘贴或导入论文后，这里会显示定稿预览。")
            return

        # 切换稿件后，避免沿用另一篇论文的署名或二维码。
        stamp = sha256(text.encode()).hexdigest()[:20]
        info = st.session_state.get("_publication_info", {})
        if info.get("stamp") != stamp:
            info = {}
        headline = st.text_input("公众号标题", placeholder="留空时预览按“论文推荐｜题名”显示",
                                 key="pub_head_" + stamp, value=info.get("headline", ""))
        author = st.text_input("公众号作者", placeholder="请输入作者", key="pub_author_" + stamp, value=info.get("author", ""))
        credits = ""
        if publication.has_credits(text):
            st.caption("已识别原稿中的编校署名，将按原文居中排版。")
        else:
            credits = st.text_area("编校署名（每行一项）", height=152, key="pub_credits_" + stamp,
                                   value=info.get("credits", ""),
                                   placeholder="\n".join(f"{role}｜姓名" for role in publication.ROLES))
        st.session_state["_publication_info"] = dict(stamp=stamp, headline=headline, author=author,
                                                     credits=credits)
        file = st.file_uploader("文章二维码（可选）", type=["png", "jpg", "jpeg"], key="pub_qr_" + stamp)
        st.caption("更换或编辑正文后需重新填写。切页返回后，请核对并重新选择二维码。")
        try:
            paper = publication.render(text, credits=credits, qr=file.getvalue() if file else b"")
        except ValueError as exc:
            st.error(str(exc))
            return

    with preview:
        label = "手机端预览（375px）" if width == 375 else "宽屏预览（680px）"
        st.markdown(f'<div class="sw-sec">{label}</div>', unsafe_allow_html=True)
        heading = headline.strip() or (f"论文推荐｜{paper.title}" if paper.title else "")
        with st.container(horizontal=True):
            st.download_button("导出微信正文 HTML", paper.document(), "发表定稿_正文.html", "text/html",
                               type="primary", on_click="ignore", icon=":material/download:")
            with st.popover("更多下载"):
                st.download_button("下载完整预览 HTML", paper.document(heading, author.strip()),
                                   "发表定稿_完整预览.html", "text/html", on_click="ignore")
                st.download_button("下载 Markdown 源稿", text, "发表定稿_源稿.md",
                                   "text/markdown", on_click="ignore")
        st.caption("发表定稿 · 16 px · 两倍行距。正文导出不含上方的公众号标题栏。")
        document = paper.document(heading, author.strip(), editor=True)
        embed_preview(editor_preview(document, width=width, publication=True), height=660)
        st.caption("复制时不含公众号标题栏。粘贴后请检查上标、署名与二维码。")
