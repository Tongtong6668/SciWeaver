"""微信公众号论文推荐。与其他品牌视觉共用选单，不发送稿件。"""
from hashlib import sha256

import streamlit as st

from sciweaver.config import get_settings
from sciweaver.rendering import publication
from sciweaver.rendering.preview import editor_preview


def default_credits(text=""):
    """编校姓名只取本机配置，不能随公开代码发布。"""
    path = get_settings().data_dir / "publication_credits.txt"
    try:
        data = publication.source_credits(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        data = ""
    if not data and (original := publication.source_credits(text)):
        return original
    names = dict(line.split("｜", 1) for line in data.splitlines())
    return "\n".join(f"{role}｜{names.get(role, '')}" for role in publication.ROLES)


def render_publication(text, column, preview, embed_preview, *, width=375):
    with column:
        st.caption("论文推荐 · 红色题名、居中署名、双语引用。仅在本地排版。")
        with st.expander("原稿怎么填", expanded=not text.strip()):
            st.write("先写论文题名，下一行列作者，再按编号列单位。结构式摘要可分行，综述可直接填一段。")
            st.code(publication.SAMPLE, language=None)
            st.caption("示例为虚构稿件。请按原文填写中英文引用。上标和下标可写成 <sup>+</sup> 和 <sub>2</sub>。")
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
        credits = st.text_area("编校署名（每行一项）", height=158, key="pub_credits_" + stamp,
                               value=info.get("credits", default_credits(text)),
                               help="优先使用本机设置，未配置时沿用来稿署名。清空可隐藏署名。")
        url = st.text_input("文章链接（可选）", placeholder="https://", key="pub_url_" + stamp,
                            value=info.get("url", ""))
        file = st.file_uploader("文章二维码（可选）", type=["png", "jpg", "jpeg"], key="pub_qr_" + stamp)
        st.caption("填入链接后可点击二维码。只填链接时显示「点击阅读原文」。更改正文后请重新核对署名、链接和图片。")
        st.session_state["_publication_info"] = dict(stamp=stamp, headline=headline, author=author,
                                                     credits=credits, url=url)
        try:
            paper = publication.render(text, credits=credits, qr=file.getvalue() if file else b"", url=url)
        except ValueError as exc:
            st.error(str(exc))
            return

    with preview:
        label = "手机端预览（375px）" if width == 375 else "宽屏预览（680px）"
        st.markdown(f'<div class="sw-sec">{label}</div>', unsafe_allow_html=True)
        heading = headline.strip() or publication.headline(paper.title)
        with st.container(horizontal=True):
            st.download_button("导出微信正文 HTML", paper.document(), "发表定稿_正文.html", "text/html",
                               type="primary", on_click="ignore", icon=":material/download:")
            with st.popover("更多下载"):
                st.download_button("下载完整预览 HTML", paper.document(heading, author.strip()),
                                   "发表定稿_完整预览.html", "text/html", on_click="ignore")
                st.download_button("下载 Markdown 源稿", text, "发表定稿_源稿.md",
                                   "text/markdown", on_click="ignore")
        st.caption("发表定稿 · 正文 17 px，行距 1.95 倍。完整预览含公众号标题，复制与正文导出只保留红色题名及下方内容。")
        document = paper.document(heading, author.strip(), width=width)
        embed_preview(editor_preview(document, width=width, publication=True), height=660)
        st.caption("复制时不含公众号标题栏。粘贴后请检查上标、署名与二维码。")
