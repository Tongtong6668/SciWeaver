"""Guest WeChat layout. All controls are scoped to the current session and article."""
from base64 import b64encode
from dataclasses import replace
from html import escape
from hashlib import sha256

import streamlit as st
from bs4 import BeautifulSoup

from sciweaver.agents.semantic_layout import SemanticLayoutAgent
from sciweaver.rendering import get_theme, publication, render_html_document
from sciweaver.rendering.brand_themes import BRAND_THEME_ORDER, get_brand_theme
from sciweaver.rendering.preview import editor_preview


def download(label, contents, filename, mime):
    """Transfer via this session only. No shared /media URL for unpublished drafts."""
    data = b64encode(contents.encode("utf-8")).decode("ascii")
    st.iframe(
        f'<a href="data:{escape(mime)};base64,{data}" download="{escape(filename)}" '
        'style="display:inline-block;font:15px sans-serif;padding:10px 16px;border-radius:8px;'
        f'background:#106353;color:white;text-decoration:none">{escape(label)}</a>',
        height=58,
    )


def _brand_document(text, key):
    """Apply brand tokens to the Python renderer without running external tools."""
    brand = get_brand_theme(key)
    base = {"weitu": "academic", "magazine": "minimal", "medical": "modern",
            "minimal_editor": "minimal"}[key]
    theme = replace(
        get_theme(base), primary=brand.primary_color, text=brand.text_color,
        muted=brand.muted_color, surface=brand.surface_color, border=brand.rule_color,
        bg=brand.bg_color, font_size=brand.font_size, line_height=brand.line_height,
        para_margin=brand.paragraph_spacing, lead_paragraph=key == "magazine",
    )
    # Only parse the renderer's escaped output. No external resources in the preview.
    doc = BeautifulSoup(render_html_document(text, theme), "html.parser")
    for image in doc.find_all("img"):
        image.replace_with("【图片：" + (image.get("alt") or "请在公众号编辑器中插入") + "】")
    for link in doc.find_all("a"):
        link.unwrap()
    return str(doc)


def _paper(text, stamp, width, credits_text=""):
    source = dict(line.split("｜", 1) for line in publication.source_credits(credits_text or text).splitlines())
    default = "\n".join(f"{role}｜{source.get(role, '')}" for role in publication.ROLES)
    with st.expander("公众号标题、署名与原文"):
        headline = st.text_input("公众号标题", placeholder="论文推荐｜题名",
                                 key="p_head_" + stamp, max_chars=160)
        author = st.text_input("公众号作者", key="p_author_" + stamp, max_chars=100)
        credits = st.text_area("编校署名", default, height=160, key="p_credits_" + stamp,
                               help="清空后隐藏。更改稿件时按新稿中的署名重新填写。", max_chars=1200)
        url = st.text_input("文章链接", key="p_url_" + stamp, placeholder="https://", max_chars=2048)
        qr = st.file_uploader("二维码（可选）", type=["png", "jpg", "jpeg"],
                              key="p_qr_" + stamp, max_upload_size=2)
    paper = publication.render(text, credits=credits, url=url, qr=qr.getvalue() if qr else b"")
    heading = headline.strip() or publication.headline(paper.title)
    return paper.document(), paper.document(heading, author.strip(), width=width)


def _advice(text, stamp, client_factory):
    with st.expander("AI 排版建议"):
        st.caption("点击后将各段摘录发给你选择的模型，可能产生 API 费用。建议不会改动正文。")
        if st.button("发送摘录并分析排版", key="p_analyze"):
            st.session_state.pop("_p_plan", None)
            with client_factory() as client, st.spinner("正在分析段落结构…"):
                plan = SemanticLayoutAgent(client).plan(text)
            if plan.model_used:
                st.session_state["_p_plan"] = (stamp, plan)
            else:
                st.warning("模型未返回可用建议。仍可复制或下载排版稿。")
        saved = st.session_state.get("_p_plan")
        if saved and saved[0] == stamp:
            plan = saved[1]
            st.text(plan.reading_path)
            st.text(plan.rhythm)
            for edit in plan.text_edits:
                st.text(f"第 {edit['block_index'] + 1} 块 · {edit['suggestion']}\n{edit['reason']}")


def render(text: str, client_factory, *, admin=""):
    controls, preview = st.columns([2, 3])
    with controls:
        key = st.selectbox("样式预设", [publication.KEY, *BRAND_THEME_ORDER],
                           format_func=lambda k: publication.LABEL if k == publication.KEY
                           else get_brand_theme(k).label, key="p_theme")
        final = key == publication.KEY
        width = st.radio("预览宽度", [375, 680], format_func=lambda n: f"{n} px",
                         horizontal=True, key="p_width")
        if final:
            with st.expander("论文推荐示例", expanded=not text.strip()):
                st.code(publication.SAMPLE, language=None)
            st.caption("红色题名、居中署名、双语引文。复制正文时会略过公众号标题和作者栏。")
        else:
            st.caption("使用品牌配色与本地排版引擎。外链保留文字，图片请在公众号编辑器中插入。")
        if not text.strip():
            preview.info("在编辑器中填写稿件即可预览。")
            return
        stamp = sha256(text.encode()).hexdigest()[:24]
        if final:
            try:
                body, document = _paper(text, stamp, width, admin)
            except ValueError as exc:
                st.error(str(exc))
                return
        else:
            body = document = _brand_document(text, key)
        download("下载微信正文 HTML", body, "微信正文.html", "text/html")
        if final:
            download("下载完整预览 HTML", document, "发表定稿.html", "text/html")
        _advice(text, stamp, client_factory)
    with preview:
        st.iframe(editor_preview(document, width=width, publication=final),
                  height=660, width="stretch")
