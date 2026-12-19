"""微信公众号论文推荐。与其他品牌视觉共用选单，不发送稿件。"""
from hashlib import sha256

import streamlit as st

from sciweaver.rendering import publication
from sciweaver.rendering.preview import preview_rendered_html


def render_publication(text, column, preview, embed_preview):
    with column:
        st.caption("固定版式 · 居中红色题名、黑色正文、两端对齐。仅在本地处理。")
        with st.expander("原稿怎么填", expanded=not text.strip()):
            st.write("首行为论文题名，作者和单位各占一段。摘要各分项可写在同一行或分行。")
            st.code("论文题名\n作者甲1)，作者乙2)\n1). 单位一　2). 单位二\n\n"
                    "摘要：目的：… 方法：… 结果：… 结论：…\n\n"
                    "关键词：…\n\n引用格式：中文引文\n英文引文", language=None)
            st.caption("保留原稿中的作者编号、引文、数据与标点。截图中的微信标题和作者在下方单独填写。")
        if not text.strip():
            preview.info("在左侧粘贴或导入论文，右侧将显示定稿预览。")
            return

        # 切换稿件后，避免沿用另一篇论文的署名或二维码。
        stamp = sha256(text.encode()).hexdigest()[:20]
        headline = st.text_input("公众号标题", placeholder="留空时预览按“论文推荐｜题名”显示",
                                 key="pub_head_" + stamp)
        author = st.text_input("公众号作者", placeholder="请输入作者", key="pub_author_" + stamp)
        credits = ""
        if publication.has_credits(text):
            st.caption("已识别原稿中的编校署名，将按原文居中排版。")
        else:
            credits = st.text_area("编校署名（每行一项）", height=152, key="pub_credits_" + stamp,
                                   placeholder="\n".join(f"{role}｜姓名" for role in publication.ROLES))
        file = st.file_uploader("文章二维码（可选）", type=["png", "jpg", "jpeg"], key="pub_qr_" + stamp)
        st.caption("更换或编辑原稿后，请重新核对标题、署名和二维码。请使用本文对应的二维码。")
        try:
            paper = publication.render(text, credits=credits, qr=file.getvalue() if file else b"")
        except ValueError as exc:
            st.error(str(exc))
            return

    with preview:
        st.markdown('<div class="sw-sec">手机端预览（375px）</div>', unsafe_allow_html=True)
        heading = headline.strip() or (f"论文推荐｜{paper.title}" if paper.title else "")
        embed_preview(preview_rendered_html(paper.document(heading, author.strip(), editor=True)), height=820)
        st.caption("发表定稿 · 正文 16 px · 两倍行距。微信标题栏仅在完整预览中显示。")
        st.download_button("导出微信正文 HTML", paper.document(), "发表定稿_正文.html", "text/html",
                           type="primary", width="stretch", on_click="ignore")
        st.download_button("下载完整预览 HTML", paper.document(heading, author.strip()), "发表定稿_完整预览.html",
                           "text/html", width="stretch", on_click="ignore")
        st.download_button("下载 Markdown 源稿", text, "发表定稿_源稿.md", "text/markdown",
                           width="stretch", on_click="ignore")
        st.caption("用浏览器打开正文 HTML，复制到公众号编辑器。复制后核对署名、上标与二维码，必要时重新上传二维码。")
