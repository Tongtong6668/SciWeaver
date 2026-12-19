"""SciWeaver · 科普创作、微信排版与医学期刊编校。"""

from __future__ import annotations

import html as html_lib
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sciweaver import __version__
from sciweaver.agents.editorial_style import writing_hint, layout_hint, recall_style
from sciweaver.agents.layout_agent import LayoutPlanner
from sciweaver.agents.semantic_layout import (
    ROLE_LABELS,
    IllustrationAgent,
    SemanticLayoutAgent,
)
from sciweaver.agents.types import STATUS_NOT_RUN, STATUS_VERIFIED
from sciweaver.config import get_settings
from sciweaver.llm.runtime import TaskModels
from sciweaver.knowledge.model_store import TASK_WRITING, TASK_LAYOUT
from sciweaver.llm import secrets
from sciweaver.ingest import ingest_file, ingest_text
from sciweaver.knowledge.store import Store
from sciweaver.ui import workspace as ws
from sciweaver.pipeline.orchestrator import ArticlePipeline, LayoutPipeline
from sciweaver.pipeline.task_manager import (
    TaskBusyError,
    get_task_manager,
    package_from_payload,
)
from sciweaver.pipeline.task_state import is_active, status_label
from sciweaver.rendering.engine import (
    RenderError,
    render_html_document,
    render_markdown_fragment,
    render_preview_document,
    verify_fidelity,
)
from sciweaver.rendering.markdown_parser import parse_markdown
from sciweaver.rendering.preview import editor_preview
from sciweaver.rendering import doocs as doocs_renderer
from sciweaver.rendering.brand_themes import (
    BRAND_THEME_ORDER,
    get_brand_theme,
    get_brand_theme_with_overrides,
)

st.set_page_config(
    page_title="SciWeaver · 医学编辑工作台",
    page_icon=str(ROOT / "assets" / "favicon.svg"),
    layout="wide",
    initial_sidebar_state="expanded",
)

# --------------------------------------------------------------------------- #
# 全局样式
# --------------------------------------------------------------------------- #

PRIMARY = "#2F5D50"
INK = "#1F2624"
MUTED = "#5C6764"
HAIRLINE = "#E3E7E5"
PAPER = "#F5F7F6"

#: 流水线阶段名 → 中文标签（创作页「实际执行阶段」用）
_STAGE_LABELS = {
    "plan": "制定研究计划",
    "research": "检索权威证据",
    "evidence": "筛选与提取证据",
    "outline": "确定文章切入点与大纲",
    "write": "撰写初稿",
    "review": "科学事实核查",
    "reflect": "反思改稿",
    "done": "完成",
    "error": "中断",
}

_SW_AGENTS = {"科普文章创作": 1, "微信公众号排版": 2, "医学期刊编校": 3}
_SW_NAV = ("科普文章创作", "微信公众号排版", "知识库与风格库", "模型与 API 设置", "历史稿件", "医学期刊编校")


def _stylesheet():
    from urllib.parse import quote

    icons = [
        "M15 5l4 4M4 20l5-1L21 7l-4-4L5 15zM14 20h7",
        "M4 4h16v16H4zM4 10h16M10 10v10",
        "M3 4q5-1 9 2 4-3 9-2v15q-5-1-9 2-4-3-9-2zM12 6v15",
        "M3 6h4m4 0h10M3 18h10m4 0h4M3 12h11m4 0h3M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M14 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
        "M3 5v5h5M3.4 10A9 9 0 1 1 5 18M12 7v5l4 2",
        "M13 21H5V3h10l4 4v5M9 9h5M9 13h3M14 17l2 2 5-6",
    ]
    css = (ROOT / "assets/desk.css").read_text(encoding="utf-8")
    for i, path in enumerate(icons, 1):
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="black" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.7"><path d="{path}"/></svg>')
        css += (f'.st-key-nav [role=radiogroup] label:nth-of-type({i})'
                + '{--icon:url("data:image/svg+xml,' + quote(svg) + '")}')
    for page, number in _SW_AGENTS.items():
        position = _SW_NAV.index(page) + 1
        selector = f'.st-key-nav [role=radiogroup] label:nth-of-type({position})'
        css += selector + ' {--sw-agent-label: "智能体 ' + str(number) + '";}'
        css += selector + '::after {content:var(--sw-agent-label);}'
    return "<style>" + css + "</style>"


CSS = _stylesheet()
st.markdown(CSS, unsafe_allow_html=True)


# --------------------------------------------------------------------------- #
# 示例稿件
# --------------------------------------------------------------------------- #

SAMPLE_ARTICLE = """# 石棉：被写进教科书的致癌物，和你家的关系

石棉是一类天然形成的纤维状矿物，在二十世纪被广泛用于保温、防火与绝缘。历史建筑、船舶、刹车片里都可能找到它。它同时也是 IARC 认定的 1 类致癌物——证据充分到没有争议。

但"物质有致癌性"和"你会不会得癌"是两个问题。把这件事分开，是理解所有化学致癌物科普的起点。

## 危害是怎么被确认的

上世纪中叶 asbestos 矿工群体中出现了异常集中的间皮瘤与支气管肺癌。工人生存分析揭示了一条清晰的剂量—反应关系曲线。IARC 在汇总流行病学证据后将其列为 1 类致癌物，即对人类致癌证据充分。

需要说明的是，这类结论来自**人群观察**，不是把物质喂给动物做实验——后者受限于剂量换算，不能直接推及人。

## 真正危险的是暴露，不是物质本身

暴露取决于三件事：接触了什么形式的纤维、接触了多少、接触了多久。

- **职业暴露**是风险最高的场景。开采、纺织、建筑拆除的工人长期吸入高浓度纤维，肺内负荷可达普通人的数十倍。
- **建筑材料中的石棉**在完好使用时释放量极低。风险主要出现在拆除、翻修等扰动环节。
- **家庭接触**通常来自老旧建材的缓慢风化，剂量远低于职业暴露。

## 数字比形容词更有用

理解风险时，把"多少人因它生病"摆在前面比"它有多可怕"更有效。WHO 全球卫生观察站的数据显示，职业致癌物归因死亡率在不同区域相差数十倍——这一差异主要来自产业结构与职业防护水平，而非物质本身的毒性差异。

## 我们还在争论什么

石棉的替代品并非没有新问题。人工合成的替代纤维多为不可降解细颗粒，其长期健康效应尚缺乏足够长的随访队列。职业健康监护的覆盖不足也是现实问题。

> 权威机构对公众的建议是明确的：普通公众无需恐慌；存在职业接触的群体应遵循所在国的职业防护与定期体检规定。

## 参考文献

1. IARC. Asbestos. IARC Monographs on the Identification of Carcinogenic Hazards to Humans, Vol 100C.
2. WHO. Asbestos: elimination of asbestos-related diseases. Geneva: World Health Organization.
"""


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #


@st.cache_resource(show_spinner=False)
def _store_for_path(db_path: str) -> Store:
    return Store(Path(db_path))


def get_store() -> Store:
    settings = get_settings()
    settings.ensure_dirs()
    return _store_for_path(str(settings.db_path))


def sidebar_brand() -> None:
    import base64

    logo = base64.b64encode((ROOT / "assets/favicon.svg").read_bytes()).decode("ascii")
    with st.sidebar:
        st.markdown(f'<div class="sw-brand"><img alt="" src="data:image/svg+xml;base64,{logo}">'
                    '<div><div class="sw-brand-name">SciWeaver</div>'
                    '<div class="sw-brand-sub">医学编辑工作台</div></div></div>',
                    unsafe_allow_html=True)


def _writer_result_actions(package, topic, run_status):
    status = "needs_revision" if run_status == "needs_revision" or (
        package.review and package.review.verdict == "needs_revision"
    ) else package.status
    text = package.markdown or ""
    if not text.strip():
        st.caption("正文生成后可下载、排版或编校。")
        return
    with st.container(horizontal=True, key="writer_actions"):
        st.button("送去排版", type="primary", key="writer_layout", icon=":material/view_quilt:",
                  on_click=ws.request_copy, args=(ws.LAYOUT, text, "创作成果", status))
        st.button("送去编校", key="writer_proof", icon=":material/fact_check:",
                  on_click=ws.request_copy, args=(ws.PROOF, text, "创作成果", status))
        st.download_button("下载 Markdown 稿件", text, f"{topic}_稿件.md",
                           "text/markdown", on_click="ignore", icon=":material/download:")
    st.caption("仅复制当前正文，审稿意见与研究记录保留在创作页。")


def mode_badge() -> str:
    settings = get_settings()
    store = get_store()
    models = TaskModels(settings, store)
    if not models.demo:
        config = models.factory.resolve_config(TASK_WRITING)
        label = models.label()
        has_key = bool(secrets.has_secret(config.id)) if config else settings.llm.configured
        if not has_key:
            status = "模型缺少密钥"
        elif config is not None and config.last_test_ok:
            status = "真实模型（已连接）"
        elif config is not None and store.has_successful_usage(config.id):
            status = "真实模型（已响应）"
        elif config is not None and config.last_test_at:
            status = "真实模型（测试失败）"
        else:
            status = "真实模型（未测试）"
        return (
            f'<span class="sw-badge sw-badge-live"><span class="sw-dot"></span>'
            f"{status} · {html_lib.escape(label)}</span>"
        )
    return '<span class="sw-badge sw-badge-demo"><span class="sw-dot"></span>演示模式</span>'


def page_header(title: str, desc: str) -> None:
    labels = {"科普文章创作": "SCIENCE WRITING", "微信公众号排版": "WECHAT LAYOUT",
              "知识库与风格库": "LIBRARY", "模型与 API 设置": "MODEL SETTINGS",
              "历史稿件": "ARCHIVE", "医学期刊编校": "JOURNAL PROOFREADING"}
    number = _SW_AGENTS.get(title)
    badge = f'<span class="sw-agent">智能体 {number}</span>' if number else ""
    st.markdown(
        f'<div class="sw-page-head"><div class="sw-kicker">{labels.get(title, "SCIWEAVER")}</div>'
        f'<div class="sw-page-title" role="heading" aria-level="1">{badge}<span>{html_lib.escape(title)}</span></div>'
        f'<div class="sw-page-desc">{desc}</div></div>',
        unsafe_allow_html=True,
    )


def metric_row(items: List[Dict[str, str]]) -> None:
    if not items:
        return
    cards = "".join(
        '<div class="sw-metric">' +
        "".join(f'<div class="sw-metric-{key}">{html_lib.escape(str(item[key]))}</div>'
                for key in ("k", "v", "n")) + '</div>' for item in items)
    st.markdown(f'<div class="sw-metrics">{cards}</div>', unsafe_allow_html=True)


def status_tag(status: str) -> str:
    css = "sw-status-run" if status == STATUS_VERIFIED else "sw-status-wait"
    return f'<span class="sw-status {css}">{html_lib.escape(status)}</span>'


def embed_preview(html: str, height: int = 760) -> None:
    """在页面中嵌入预览 HTML。

    Streamlit 1.68 起推荐用 ``st.iframe``（支持 HTML 字符串 + JS 执行），
    旧的 ``st.components.v1.html`` 已标记废弃。这里做版本兼容。
    """
    if hasattr(st, "iframe"):
        st.iframe(html, height=height, width="stretch")
        return
    import streamlit.components.v1 as components

    components.html(html, height=height, scrolling=True)


# --------------------------------------------------------------------------- #
# 页面 1：科普文章创作
# --------------------------------------------------------------------------- #


def _fmt_duration(seconds: float) -> str:
    try:
        seconds = max(0, int(seconds))
    except Exception:  # noqa: BLE001
        return "—"
    if seconds < 60:
        return f"{seconds} 秒"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} 分 {sec} 秒"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 小时 {minutes} 分"


def _render_model_status(settings, store) -> None:
    """模型服务状态。

    「是否已配置」「连接测试结果」「是否真的收到过模型响应」是**三件事**，
    分开显示，不合并成一个笼统的"可用"。
    """
    models = TaskModels(settings, store)
    config = models.factory.resolve_config(TASK_WRITING) if models.factory else None
    model_label = models.label()
    if config is not None:
        key_label = "已保存" if secrets.has_secret(config.id) else "未配置"
        base_label = config.base_url
        if not config.last_test_at:
            conn_label = "未测试连接"
        elif config.last_test_ok:
            conn_label = "连接测试成功"
        else:
            conn_label = "连接测试失败"
        if store.has_successful_usage(config.id):
            conn_label += " · 已收到真实响应"
    else:
        key_label = "未配置"
        base_label = settings.llm.base_url
        conn_label = "未配置模型"

    st.markdown(
        f"""
        <div class="sw-metric" style="margin-bottom:.6rem">
          <div class="sw-metric-k">模型服务</div>
          <div class="sw-metric-v" style="font-size:1rem">{html_lib.escape(model_label or "未配置")}</div>
          <div class="sw-metric-n">Key {html_lib.escape(key_label)} ·
          Base {html_lib.escape(base_label or "未配置")}</div>
          <div class="sw-metric-n">{html_lib.escape(conn_label)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if models.demo:
        # 演示模式说明只在演示模式下出现
        st.caption(
            "演示模式下：**检索接口是真实的**（来源见侧栏），"
            "只有写作与审核环节为占位文本，且会明确标记。"
        )
    else:
        st.caption("真实模型模式：写作与审核环节会实际调用上面配置的模型。")


def _cancel_task_cb(run_id: str) -> None:
    settings = get_settings()
    get_task_manager(settings.db_path, settings).cancel(run_id)


def _paint_task_panel(store, run: Optional[Dict[str, Any]], *, expanded: bool = False) -> None:
    """任务进度面板。

    所有数字都来自 runs / model_usage 的真实记录——**不根据页面是否打开推断状态**。
    """
    if not run:
        st.markdown(
            '<div class="sw-steps"><div><b>01</b>制定计划与检索证据</div>'
            '<div><b>02</b>整理大纲与撰写初稿</div>'
            '<div><b>03</b>科学审核与修订</div></div>', unsafe_allow_html=True)
        st.caption("开始后可切换页面。任务完成时，正文和审稿意见会自动显示。")
        return

    status = str(run.get("status") or "")
    run_id = str(run.get("id") or "")
    topic = str(run.get("topic") or "")
    stage = str(run.get("stage") or "")
    started = float(run.get("started_at") or 0)
    finished = run.get("finished_at")
    elapsed = (float(finished) - started) if finished else (time.time() - started)
    usage = store.usage_for_run(run_id)

    total_tokens = usage["input_tokens"] + usage["output_tokens"]
    cost_text = "费用未知" if usage["cost_unknown"] else f"${usage['estimated_usd']:.6f}"

    st.markdown(
        '<div class="sw-run">'
        f'<strong>{html_lib.escape(topic or "未命名")}</strong>'
        f'<span>{html_lib.escape(status_label(status))}</span></div>', unsafe_allow_html=True)
    st.caption("当前阶段 · " + _STAGE_LABELS.get(stage, stage or "—"))
    message = str(run.get("stage_message") or "")
    if message:
        st.caption(message[:200])

    # 右栏只有页面宽度的 2/5，四列并排会把中文挤成竖排——拆成 2×2
    metric_items = [
        {"k": "已执行时间", "v": _fmt_duration(elapsed), "n": "自任务开始"},
        {"k": "模型调用", "v": str(usage["requests"]), "n": f"失败 {usage['failed']} 次"},
        {
            "k": "已耗 Token",
            "v": str(total_tokens),
            "n": f"入 {usage['input_tokens']} / 出 {usage['output_tokens']}",
        },
        {"k": "预估费用", "v": cost_text, "n": "按已返回用量估算"},
    ]
    metric_row(metric_items[:2])
    metric_row(metric_items[2:])

    if is_active(status):
        st.button(
            "取消任务",
            key=f"cancel_task_{run_id}",
            on_click=_cancel_task_cb,
            args=(run_id,),
        )
        st.caption(
            "取消是协作式的：在下一个安全检查点停止后续模型调用，"
            "已完成的成果与真实用量都会保留。"
        )

    log_text = str(run.get("log_text") or "")
    with st.expander("执行日志", expanded=expanded):
        st.caption("任务 ID · " + run_id)
        st.code(log_text or "暂无日志")


@st.fragment(run_every="2s")
def _auto_refresh_task_panel(store, run_id: str, expanded: bool = False) -> None:
    """运行中仅刷新进度，结束时刷新一次全文和操作区。"""
    run = store.get_run(run_id)
    if not run or not is_active(str(run.get("status") or "")):
        if st.session_state.get("_completed_refresh") != run_id:
            st.session_state["_completed_refresh"] = run_id
            st.rerun()
    _paint_task_panel(store, run, expanded=expanded)


def page_writer() -> None:
    page_header(
        "科普文章创作",
        "从选题到证据、初稿与科学审核，分别说明致癌危害与实际暴露风险。",
    )

    settings = get_settings()
    store = get_store()
    manager = get_task_manager(settings.db_path, settings)

    left, right = st.container(key="writer_row").columns([1.45, 1], gap="medium")

    with left.container(border=True, key="writer_form"):
        st.markdown('<div class="sw-sec">选题</div>', unsafe_allow_html=True)
        topic = st.text_input(
            "致癌物名称", key="write_topic",
            placeholder="例如：石棉 / 石棉（asbestos）/ 苯 / 烟草烟雾",
            label_visibility="collapsed",
        )

        # ---- 创作定位（任务书第五章：创作页需展示的要素） ------------- #
        st.markdown('<div class="sw-sec">创作定位</div>', unsafe_allow_html=True)
        c_aud, c_type = st.columns(2)
        audience = c_aud.selectbox(
            "目标读者", key="write_audience",
            options=["大众读者", "科普爱好者", "临床与公卫从业者", "非专业学生"],
            index=0,
        )
        article_type = c_type.selectbox(
            "文章类型", key="write_kind",
            options=["知识科普", "风险提示", "深度解读", "职业健康", "研究综述", "专题文献解读"],
            index=0,
        )
        c_len, c_depth = st.columns(2)
        length_target = c_len.selectbox(
            "篇幅", key="write_length",
            options=["短（800 字内）", "中（1500 字左右）", "长（2500 字以上）"],
            index=1,
        )
        research_depth = c_depth.selectbox(
            "研究深度", key="write_depth",
            options=["标准（权威机构为主）", "深入（含原始研究与机制）", "速览（结论与要点）"],
            index=0,
        )

        # ---- 运行参数：检索/反思轮数与调试信息收进高级设置 ------------- #
        with st.expander("高级设置（检索轮数、反思轮数、调试信息）", expanded=False):
            c1, c2 = st.columns(2)
            research_rounds = c1.slider("检索轮数", 1, 5, settings.max_research_rounds, key="write_search")
            reflection_rounds = c2.slider("反思轮数", 0, 4, settings.max_reflection_rounds, key="write_reflect")
            show_debug = st.checkbox("执行时输出调试信息", value=False)
            st.caption(
                "检索轮数影响证据覆盖广度，反思轮数影响稿件打磨次数；"
                "两者都直接对应耗时与模型调用量。"
            )

        profiles = store.list_style_profiles()
        style_options = ["（不使用风格库）"] + [p["name"] for p in profiles]
        examples = {"范文 · " + ex.title: ex for ex in store.list_exemplars()}
        style_options += ["个人偏好与高分范文", *examples]
        style_choice = st.selectbox("写作风格", style_options, index=0, key="write_style")

        style_text = ""
        for profile in profiles:
            if profile["name"] == style_choice:
                parts = []
                if profile.get("tone"):
                    parts.append(f"语气：{profile['tone']}")
                if profile.get("preferred_terms"):
                    parts.append("偏好用词：" + "、".join(profile["preferred_terms"]))
                if profile.get("forbidden_terms"):
                    parts.append("禁用词：" + "、".join(profile["forbidden_terms"]))
                style_text = "\n".join(parts)

        if style_choice in examples:
            style_text = writing_hint(examples[style_choice])
        elif style_choice == "个人偏好与高分范文":
            style_text = recall_style(store, topic)
        positioning = "\n".join(
            [
                f"目标读者：{audience}",
                f"文章类型：{article_type}",
                f"篇幅要求：{length_target}",
                f"研究深度：{research_depth}",
            ]
        )
        style_text = (
            f"{positioning}\n{style_text}" if style_text else positioning
        )

        # 按钮与进度共用同一份任务快照，避免任务在两次查询间完成后按钮仍被禁用。
        # 提交时任务管理器还会在锁内复查数据库。
        current = manager.current_run()
        active = bool(current and is_active(str(current.get("status") or "")))
        if TaskModels(settings, store).demo:
            st.caption("演示模式仍会联网检索。写作和审核只使用占位文本。")
        else:
            st.caption("开始后将联网检索并调用当前模型，可能产生费用。")
        run_clicked = st.button(
            "开始研究并创作",
            type="primary",
            width="stretch",
            disabled=(not topic.strip()) or active,
        )
        if active:
            st.caption("已有任务正在执行；请等待完成，或在右侧取消后再开始新任务。")

    saved_runs = store.resumable_runs()
    if saved_runs and not active:
        with st.expander("从已保存的研究继续 · 跳过检索", expanded=True):
            saved = st.selectbox("未完成的研究", saved_runs,
                                 format_func=lambda r: f"{r['topic']} · {r['hits']} 条 · {r['id']}")
            st.caption("沿用原任务的读者、篇幅、风格和检索结果，保留原失败记录。不会补查缺失来源。"
                       "已保存的证据批次不重复请求。未完成步骤将使用当前模型，可能产生费用。")
            if st.button("继续创作（可能计费）", key="resume_research"):
                try:
                    manager.resume(saved["id"])
                except (TaskBusyError, ValueError) as exc:
                    st.session_state["task_submit_error"] = str(exc)
                st.rerun()

    if run_clicked:
        # 提交到后台执行器后立即返回——切页、刷新都不再影响正在跑的任务
        try:
            manager.submit(
                topic,
                research_rounds=research_rounds,
                reflection_rounds=reflection_rounds,
                style_text=style_text,
                options=dict(audience=audience, article_type=article_type, length=length_target,
                             depth=research_depth, style=style_choice),
            )
            st.session_state.pop("task_submit_error", None)
        except (TaskBusyError, ValueError) as exc:
            # 重跑后仍要把提示显示出来，不能只 st.warning 一句就被 rerun 吞掉
            st.session_state["task_submit_error"] = str(exc)
        st.rerun()

    submit_error = st.session_state.pop("task_submit_error", "")
    if submit_error:
        st.warning(submit_error)

    with right.container(border=True, key="writer_progress"):
        st.markdown('<div class="sw-sec">创作进度</div>', unsafe_allow_html=True)
        if active and current:
            _auto_refresh_task_panel(store, current["id"], show_debug)
        else:
            _paint_task_panel(store, current, expanded=show_debug)
        with st.expander("模型与连接状态"):
            _render_model_status(settings, store)
            st.button("管理模型", on_click=ws.navigate, args=(ws.MODELS,), key="writer_models")

    package = package_from_payload((current or {}).get("payload"))
    if package is None or not (
        package.markdown or package.plan or package.outline or package.evidence or package.review
    ):
        if not active:
            if current:
                st.info("这次任务没有产出可展示的成果，详见上方执行日志与用量。")
            _render_history_hint()
        return

    st.divider()
    topic = package.topic or (current or {}).get("topic") or ""

    evidence = package.evidence
    review = package.review
    plan = package.plan
    outline = package.outline

    metric_row(
        [
            {
                "k": "检索记录",
                "v": str(evidence.count if evidence else 0),
                "n": f"失败 {len(evidence.failures) if evidence else 0} 项",
            },
            {
                "k": "参考文献",
                "v": str(len(package.references)),
                "n": "条真实条目",
            },
            {
                "k": "审核结论",
                "v": (review.verdict if review else "—"),
                "n": f"待处理 {len(review.issues) if review else 0} 条",
            },
            {
                "k": "执行状态",
                "v": status_label(package.status),
                "n": "演示模式" if package.demo else "真实模型",
            },
        ]
    )
    st.write("")

    tabs = st.tabs(
        ["稿件", "科学证据", "审稿意见", "研究计划", "大纲", "参考文献"]
    )

    with tabs[0]:
        if package.markdown and package.markdown.strip():
            _writer_result_actions(package, topic, (current or {}).get("status"))
            st.markdown(package.markdown)
        else:
            st.caption("尚未生成正文，可先查看已有证据和研究计划。")

    with tabs[1]:
        st.caption(
            "证据卡片按访问级别标注：仅元数据的条目**不能**用来支撑具体研究结论。"
            "「核查状态」需人工核实原文后手工更新。"
        )
        if evidence and evidence.records:
            from sciweaver.agents.evidence_cards import EvidenceCardAgent

            build = EvidenceCardAgent().build(evidence.records)
            if package.evidence_items:
                st.markdown("**实际参与本次写作的证据摘录与引用编号**")
                st.dataframe(package.evidence_items, hide_index=True)
            st.caption("下方为原始检索线索，编号与写作引用独立；不得据此推断已核查。")
            st.dataframe(
                [
                    {
                        "编号": card.evidence_no,
                        "科学结论": (card.conclusion or "（未提取）")[:90],
                        "文献标题": card.title[:70],
                        "年份": card.year,
                        "访问级别": card.access_level,
                        "核查状态": card.verify_status,
                        "DOI/PMID": card.doi or card.pmid,
                    }
                    for card in build.cards
                ],
                width="stretch",
                hide_index=True,
                height=300,
            )
            for card in build.cards:
                with st.expander(f"{card.evidence_no} · {card.title[:60]}"):
                    st.markdown(f"**科学结论**：{card.conclusion or '（未提取）'}")
                    if card.excerpt:
                        st.markdown(f"**原文支持片段**：{card.excerpt[:600]}")
                        if card.locator:
                            st.caption(f"定位：{card.locator}")
                    st.caption(
                        f"{card.authors or '作者缺失'} · {card.year or '年份缺失'} · "
                        f"{card.study_type or '研究类型未标注'} · "
                        f"访问级别 {card.access_level} · 核查 {card.verify_status}"
                    )
                    if card.limitations:
                        st.caption(f"局限：{card.limitations}")
            if build.notes:
                with st.expander("证据说明"):
                    for note in build.notes:
                        st.text(note)
            if evidence.tool_summaries:
                with st.expander("工具执行摘要"):
                    for line in evidence.tool_summaries:
                        st.text(line)
            if evidence.failures:
                with st.expander(f"失败项（{len(evidence.failures)}）"):
                    for line in evidence.failures:
                        st.text(line)
        else:
            st.caption("本次运行没有检索到证据记录。")

    with tabs[2]:
        if review:
            st.markdown(status_tag(review.status), unsafe_allow_html=True)
            st.markdown(review.to_markdown())
            if package.language_report:
                with st.expander("语言质量（规则提示及模型语义意见）"):
                    st.caption("状态：" + str(package.language_report.get("status", "未运行")))
                    st.write(package.language_report.get("model_note", ""))
                    st.dataframe(package.language_report.get("issues", []), hide_index=True)
            if package.reflection_rounds:
                st.markdown("#### 反思轨迹")
                for item in package.reflection_rounds:
                    st.text(
                        f"第 {item.get('round')} 轮 · {item.get('action')} · {item.get('reason')}"
                    )
        else:
            st.caption("无审核报告")

    with tabs[3]:
        if plan:
            st.markdown(status_tag(plan.status), unsafe_allow_html=True)
            if plan.note:
                st.caption(plan.note)
            for idx, step in enumerate(plan.steps, start=1):
                st.markdown(f"**{idx}. {step.step}**")
                meta = [x for x in (step.source, step.evidence_type, step.purpose) if x]
                if meta:
                    st.caption(" · ".join(meta))
        else:
            st.caption("无计划")

    with tabs[4]:
        if outline:
            st.markdown(status_tag(outline.status), unsafe_allow_html=True)
            st.markdown(outline.to_markdown())
        else:
            st.caption("无大纲")

    with tabs[5]:
        if package.references:
            for idx, ref in enumerate(package.references, start=1):
                st.markdown(
                    f"**[{idx}]** {ref.get('authors') or '作者缺失'}. "
                    f"{ref.get('title') or '标题缺失'}. "
                    f"{ref.get('journal') or '来源缺失'} · {ref.get('year') or '年份缺失'} · "
                    f"`{ref.get('doi') or ref.get('url') or ref.get('pmid') or '无标识'}`"
                )
                st.divider()
        else:
            st.caption("无参考文献")

    # 稿件已由后台任务自动写入历史（草稿状态：待人工审核 / 待修改）
    draft_id = str((current or {}).get("draft_id") or "")
    if draft_id:
        draft = store.get_draft(draft_id)
        if draft is not None:
            st.caption(
                f"已自动保存到「历史稿件」：{draft.title or draft.topic}"
                f"（状态：{draft.status}）。不会自动发布，需人工审核后再取用。"
            )


def _render_history_hint() -> None:
    store = get_store()
    drafts = store.list_drafts(limit=3, archived=False)
    if not drafts:
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown('<div class="sw-sec">最近稿件</div>', unsafe_allow_html=True)
        st.button("查看全部", type="tertiary", on_click=ws.navigate, args=(ws.HISTORY,))
    for draft in drafts:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.text((draft.title or draft.topic or "未命名")[:48] + f" · {draft.status}")
            for target, label in ((ws.LAYOUT, "排版"), (ws.PROOF, "编校")):
                st.button(label, key=f"recent_{target}_{draft.id}", disabled=not draft.content_md.strip(),
                          on_click=ws.request_copy, args=(target, draft.content_md, ws.HISTORY, draft.status))


# --------------------------------------------------------------------------- #
# 页面 2：微信公众号排版
# --------------------------------------------------------------------------- #


def page_layout() -> None:
    """原稿和预览并排，复杂参数与 AI 建议按需展开。"""
    from sciweaver.rendering import publication

    page_header("微信公众号排版", "编辑、预览和导出使用同一份正文。需要核对内容时，可把副本送去编校。")
    with st.container(key="layout_bar", horizontal=True, vertical_alignment="center"):
        brand_key = st.selectbox(
            "样式预设", options=[*BRAND_THEME_ORDER, publication.KEY],
            format_func=lambda v: publication.LABEL if v == publication.KEY else get_brand_theme(v).label,
            key="layout_style", width=192, label_visibility="collapsed",
        )
        view = st.segmented_control("排版视图", ["并排", "专注编辑", "宽屏预览"], default="并排",
                                    key="layout_view", label_visibility="collapsed") or "并排"
        st.button("历史稿件", icon=":material/history:", on_click=ws.navigate, args=(ws.HISTORY,))
    ws.origin(ws.LAYOUT)
    if view == "并排":
        row = st.container(key="layout_row")
        edit, output = row.columns([1.12, 1], gap="medium")
    elif view == "宽屏预览":
        output = st.container()
        edit = st.container()
    else:
        edit = st.container()
        output = None
    editor = edit.container(border=True, key="layout_edit")
    preview = output.container(border=True, key="layout_preview") if output is not None else None
    width = 680 if view == "宽屏预览" else 375
    with editor:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown('<div class="sw-sec">原始稿件</div>', unsafe_allow_html=True)
            st.button("载入示例稿", key="layout_sample", icon=":material/article:", type="tertiary",
                      on_click=ws.request_copy, args=(ws.LAYOUT, publication.SAMPLE if brand_key == publication.KEY
                                                      else SAMPLE_ARTICLE, "示例稿"))
        version = st.session_state.get("layout_version", 0)
        widget = f"layout_input_{version}"
        markdown_text = st.text_area(
            "稿件内容（Markdown / 纯文本）", value=st.session_state.get("layout_draft", ""),
            key=widget, height=610 if view == "专注编辑" else 396, label_visibility="collapsed",
            placeholder="粘贴正文，或从下方导入 Word、Markdown 和 TXT 文件。\n\n# 文章标题\n\n正文段落……",
        )
        if markdown_text != st.session_state.get("layout_draft", ""):
            ws.layout_changed()
            st.session_state["layout_draft"] = markdown_text
            st.session_state["layout_topic"] = markdown_text.strip().split("\n")[0].lstrip("# ")[:100]

        if markdown_text.strip():
            info = LayoutPlanner().analyze(markdown_text)
            st.caption(f"{info['char_count']:,} 字　·　{info['paragraph_count']} 段　·　"
                       f"{info['heading_count']} 个标题　·　{info['table_count']} 张表　·　"
                       f"{info['citation_count']} 处引用")
        with st.container(horizontal=True, key="layout_actions"):
            with st.popover("导入文件", icon=":material/upload_file:"):
                uploaded = st.file_uploader("Word、Markdown 或 TXT", type=["md", "markdown", "txt", "docx"])
                if uploaded is not None:
                    result = ingest_file(uploaded.name, uploaded.getvalue())
                    if result.ok:
                        import_key = "imported_" + ws.fingerprint(result.markdown)
                        imported = st.text_area("已导入内容（可继续编辑）", value=result.markdown,
                                                height=180, key=import_key)
                        st.button("使用导入的内容", on_click=ws.request_copy, disabled=not imported.strip(),
                                  args=(ws.LAYOUT, imported, "文件导入", "", "", import_key))
                    else:
                        st.error(result.note)
            st.button("送去编校", icon=":material/fact_check:", key="layout_to_proof",
                      on_click=ws.request_copy, disabled=not markdown_text.strip(),
                      args=(ws.PROOF, markdown_text, "排版页", ws.source_status(ws.LAYOUT), "", widget))
            saved = st.session_state.get("_saved_layout") == (ws.fingerprint(markdown_text), brand_key)
            with st.popover("已保存" if saved else "保存副本", icon=":material/bookmark:",
                            disabled=saved or not markdown_text.strip()):
                st.caption("把正文和预设名称存到本机历史稿件。请先确认正文已脱敏。署名栏、二维码和报告不随副本保存。")
                if st.button("确认保存到历史稿件", key="save_layout", type="primary"):
                    ws.save_layout(get_store(), markdown_text, brand_key)
                    st.rerun()

    if view == "专注编辑":
        st.caption("切回「并排」或「宽屏预览」即可查看版式和导出文件。")
        return
    controls = edit.container(border=True, key="layout_controls")
    if brand_key == publication.KEY:
        from sciweaver.ui.publication import render_publication

        render_publication(markdown_text, controls, preview, embed_preview, width=width)
        return
    with controls:
        theme_obj = get_brand_theme(brand_key)
        st.caption(theme_obj.description)

        # -- 参数设置（任务书 4.2：这些是初值，可调） ------------------- #
        with st.expander("参数设置（可调）", expanded=False):
            p_color = st.color_picker("主色", theme_obj.primary_color, key=f"bp_{brand_key}")
            t_color = st.color_picker("正文色", theme_obj.text_color, key=f"bt_{brand_key}")
            f_size = st.text_input("正文字号", theme_obj.font_size, key=f"bf_{brand_key}").strip()
            l_height = st.text_input("行高", theme_obj.line_height, key=f"bl_{brand_key}").strip()
            p_gap = st.text_input(
                "段落间距", theme_obj.paragraph_spacing, key=f"bg_{brand_key}"
            ).strip()
            justify = st.checkbox(
                "正文两端对齐", theme_obj.is_use_justify, key=f"bj_{brand_key}"
            )
            st.caption("只调整版式。保存副本只记录预设名称，不保存本次微调值。")

        overrides = {
            "primary_color": p_color,
            "text_color": t_color,
            "font_size": f_size,
            "line_height": l_height,
            "paragraph_spacing": p_gap,
            "is_use_justify": justify,
        }

    with edit.expander("排版建议与配图", expanded=False):
        # -- AI 设计建议（语义排版 + 配图） ---------------------------- #
        st.markdown('<div class="sw-sec">AI 设计建议</div>', unsafe_allow_html=True)
        if not markdown_text.strip():
            st.info("填入稿件即可查看本地排版建议。")
        else:
            from hashlib import sha256
            cases = {case.title: case for case in get_store().list_layout_cases()}
            selected = st.selectbox("视觉案例", ["不使用案例", *cases])
            hint = layout_hint(cases[selected]) if selected in cases else ""
            key = sha256((markdown_text + "\0" + hint).encode()).hexdigest()
            layout_models = TaskModels(get_settings(), get_store(), agent="layout")
            with st.popover("AI 分析排版与配图", disabled=layout_models.demo):
                st.caption("会向排版模型发送稿件片段和案例摘要，可能产生费用。请先核对脱敏与授权。")
                analyze = st.button("确认发送并分析", disabled=layout_models.demo)
            if analyze:
                try:
                    layout_client = layout_models.for_task(TASK_LAYOUT)
                    semantic = SemanticLayoutAgent(layout_client).plan(markdown_text, reference=hint)
                    illus, illus_status = IllustrationAgent(layout_client).plan(semantic, topic=st.session_state.get("layout_topic", ""))
                    st.session_state["layout_ai_result"] = (key, semantic, illus, illus_status)
                except Exception:
                    st.error("排版分析未完成。请核对模型设置和额度，本地排版仍可用。")
            cached = st.session_state.get("layout_ai_result")
            if cached and cached[0] == key:
                _, semantic, illus, illus_status = cached
                st.caption("模型建议状态：" + semantic.status + "；建议尚未自动应用到 HTML。")
            else:
                semantic = SemanticLayoutAgent().plan(markdown_text, reference=hint)
                illus, illus_status = IllustrationAgent().plan(semantic, topic=st.session_state.get("layout_topic", ""))
                st.caption("确定性规则建议；未调用 AI 模型。")

            role_counts: Dict[str, int] = {}
            for block in semantic.blocks:
                role_counts[block.role] = role_counts.get(block.role, 0) + 1
            chips = " · ".join(
                f"{ROLE_LABELS.get(k, k)} {v}" for k, v in role_counts.items()
            )
            st.caption(chips)

            st.markdown(
                f'<div class="sw-metric"><div class="sw-metric-k">阅读动线</div>'
                f'<div class="sw-metric-v" style="font-size:.9rem;line-height:1.7">'
                f"{html_lib.escape(semantic.reading_path)}</div>"
                f'<div class="sw-metric-n">{html_lib.escape(semantic.rhythm)}</div></div>',
                unsafe_allow_html=True,
            )

            with st.expander("逐块排版方案", expanded=False):
                rows = [
                    {
                        "块": b.index,
                        "语义": ROLE_LABELS.get(b.role, b.role),
                        "强调": b.emphasis,
                        "间距": b.spacing,
                        "视觉": b.visual,
                        "留白": "是" if b.whitespace else "",
                        "配图": "建议" if b.needs_figure else "",
                        "判定依据": b.reason,
                    }
                    for b in semantic.blocks
                ]
                st.dataframe(rows, width="stretch", hide_index=True)

            with st.expander("配图建议", expanded=False):
                if not illus:
                    st.caption("当前稿件没有必须配图的段落。")
                for item in illus:
                    st.markdown(
                        f"**{item.to_dict()['kind_label']}** — {item.anchor}\n\n"
                        f"{item.description}\n\n"
                        f"· 尺寸：{item.size_hint} · 风格：{item.style_hint}\n\n"
                        f"· 来源：{item.source_note}"
                        + (
                            "\n\n> ⚠️ 机制示意图须人工核对科学内容后再使用"
                            if item.needs_science_review
                            else ""
                        )
                    )
                st.caption(
                    f"配图状态：{illus_status}"
                    + ("（模型未配置，以上为确定性规则建议）" if illus_status == STATUS_NOT_RUN else "")
                )

            if semantic.text_edits:
                with st.expander("文字修改建议（需你确认，不会自动改稿）", expanded=False):
                    for edit in semantic.text_edits:
                        st.markdown(
                            f"**第 {edit['block_index']} 块**\n\n"
                            f"现：{edit['current']}\n\n"
                            f"建议：{edit['suggestion']}\n\n"
                            f"理由：{edit['reason']}"
                        )
    with preview:
        st.markdown(f'<div class="sw-sec">{"手机端预览（375px）" if width == 375 else "宽屏预览（680px）"}</div>',
                    unsafe_allow_html=True)
        if not markdown_text.strip():
            st.markdown(
                '<div class="sw-empty-preview"><div class="sw-paper" aria-hidden="true">'
                '<strong></strong><i></i><i></i><i></i><b></b><i></i><i></i></div>'
                '<strong>等待原稿</strong><span>粘贴正文、导入文件或载入示例稿</span></div>',
                unsafe_allow_html=True,
            )
            return

        effective = get_brand_theme_with_overrides(brand_key, overrides)
        cache_key = (ws.fingerprint(markdown_text), brand_key, tuple(sorted(overrides.items())))
        cached = st.session_state.get("_rendered")
        if cached and cached[0] == cache_key:
            result = cached[1]
        else:
            with st.spinner("正在生成预览…"):
                result = doocs_renderer.render_brand_theme(
                    markdown_text, brand_key, overrides=overrides, verify=True, timeout=120
                )
            if result.ok and not result.fallback:
                st.session_state["_rendered"] = (cache_key, result)
        if not result.ok:
            st.error(f"预览失败：{result.error}")
            return
        if result.fallback:
            st.warning("当前使用本地备用样式。导出前请核对版式，或选择「发表定稿」。")

        with st.container(horizontal=True):
            st.download_button("导出 HTML", result.html, f"sciweaver_{brand_key}.html", "text/html",
                               type="primary", icon=":material/download:", on_click="ignore")
            st.download_button("下载 Markdown 源稿", markdown_text, "sciweaver_源稿.md",
                               "text/markdown", on_click="ignore")
        st.caption(f"{'回退引擎' if result.fallback else 'doocs/md 官方'}　·　{result.theme or effective.label}"
                   + ("" if result.fallback else f"　·　{effective.font_size} / 行高 {effective.line_height}"))
        embed_preview(editor_preview(result.html, width=width), height=660)
        with st.expander("在本机 doocs/md 编辑器中精修"):
            st.caption("需要先启动本机编辑器。点击后会在本机导出目录保存正文，供编辑器导入。")
            if st.button("准备发送至官方编辑器"):
                st.session_state.pop("doocs_link", None)
                if doocs_renderer.web_editor_available():
                    url = doocs_renderer.web_editor_url(markdown_text)
                    if url == doocs_renderer.WEB_EDITOR_BASE:
                        st.warning("未能生成导入链接，请下载源稿后手动导入。")
                    else:
                        st.session_state["doocs_link"] = (ws.fingerprint(markdown_text), url)
                else:
                    st.warning("未连接到本机编辑器，未发送稿件。可直接下载 HTML 或 Markdown。")
            link = st.session_state.get("doocs_link")
            if link and link[0] == ws.fingerprint(markdown_text):
                st.link_button("打开当前稿件", link[1])


# --------------------------------------------------------------------------- #
# 页面 3：知识库与风格库
# --------------------------------------------------------------------------- #


def page_knowledge() -> None:
    page_header(
        "知识库与风格库",
        "写作偏好与范文用于创作，视觉案例用于排版。检索缓存可按需查看。",
    )

    store = get_store()
    with st.container(horizontal=True):
        st.button("返回创作页", key="library_writer", on_click=ws.navigate, args=(ws.WRITER,))
        st.button("查看排版工作区", key="library_layout", on_click=ws.navigate, args=(ws.LAYOUT,))
    tab_prefs, tab_styles, tab_cache, tab_cases, tab_exemplars = st.tabs(
        ["写作偏好", "风格库", "证据缓存", "排版案例库", "科普范文"]
    )

    with tab_prefs:
        prefs = store.all_preferences()
        default_style = prefs.get("default_style_text", "")
        default_length = prefs.get("default_length", "中等（1800–2500 字）")
        default_audience = prefs.get("default_audience", "普通成年读者，无医学背景")
        default_words = prefs.get("forbidden_words", [])

        st.markdown("**默认语气与长度**")
        c1, c2 = st.columns(2)
        new_style = c1.text_area("默认风格描述", value=default_style, height=110, key="pref_style")
        new_length = c2.text_input("默认篇幅", value=default_length, key="pref_length")
        new_audience = st.text_input("目标读者", value=default_audience, key="pref_audience")
        new_forbidden = st.text_input(
            "禁用词（逗号分隔）",
            value="、".join(default_words) if isinstance(default_words, list) else "",
            key="pref_forbidden",
        )

        if st.button("保存偏好", type="primary"):
            store.set_preference("default_style_text", new_style)
            store.set_preference("default_length", new_length)
            store.set_preference("default_audience", new_audience)
            store.set_preference(
                "forbidden_words",
                [w.strip() for w in new_forbidden.replace("，", ",").split(",") if w.strip()],
            )
            st.success("偏好已保存")

        st.divider()
        st.markdown("**系统信息**")
        settings = get_settings()
        st.json(
            {
                "版本": __version__,
                "模型": settings.llm.public_dict(),
                "演示模式": settings.demo_mode,
                "检索轮数上限": settings.max_research_rounds,
                "反思轮数上限": settings.max_reflection_rounds,
                "数据库": str(settings.db_path),
            },
            expanded=False,
        )

    with tab_styles:
        profiles = store.list_style_profiles()
        if profiles:
            st.dataframe(
                [
                    {
                        "名称": p["name"],
                        "语气": p["tone"][:40],
                        "偏好用词": "、".join(p["preferred_terms"])[:40],
                        "禁用词": "、".join(p["forbidden_terms"])[:40],
                        "启用": "是" if p["is_active"] else "否",
                    }
                    for p in profiles
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("暂无风格条目")

        st.divider()
        st.markdown("**新增风格条目**")
        c1, c2 = st.columns(2)
        name = c1.text_input("名称", placeholder="例如：学术杂志风")
        tone = c2.text_input("语气", placeholder="克制、准确、少形容词")
        preferred = st.text_input("偏好用词（逗号分隔）", placeholder="暴露水平,剂量,证据等级")
        forbidden = st.text_input("禁用词（逗号分隔）", placeholder="触目惊心,无一幸免")
        sample = st.text_area("示例文本（可选）", height=110, placeholder="粘贴一段你认可的文风样例")
        activate = st.checkbox("设为当前启用风格")

        if st.button("新增风格条目", type="primary", disabled=not name.strip()):
            store.add_style_profile(
                name=name.strip(),
                tone=tone.strip(),
                preferred_terms=[w.strip() for w in preferred.replace("，", ",").split(",") if w.strip()],
                forbidden_terms=[w.strip() for w in forbidden.replace("，", ",").split(",") if w.strip()],
                sample_text=sample,
                is_active=activate,
            )
            st.success("已新增")
            st.rerun()

        if profiles:
            st.divider()
            st.markdown("**启用 / 删除**")
            c1, c2 = st.columns(2)
            target = c1.selectbox("选择条目", [p["id"] for p in profiles], format_func=lambda i: next(p["name"] for p in profiles if p["id"] == i))
            if c2.button("设为启用"):
                store.update_style_profile(target, is_active=True)
                st.rerun()
            if c2.button("删除"):
                store.delete_style_profile(target)
                st.rerun()

    with tab_cache:
        cached = store.list_cached_evidence(limit=300)
        st.caption(f"共 {len(cached)} 条缓存记录")
        if cached:
            st.dataframe(
                [
                    {
                        "来源": item["source"],
                        "标题": item["title"][:80],
                        "年份": item["year"],
                        "链接": item["url"][:60],
                    }
                    for item in cached
                ],
                width="stretch",
                hide_index=True,
                height=360,
            )

    with tab_cases:
        _render_layout_cases_tab(store)
    with tab_exemplars:
        from sciweaver.agents.editorial_style import STYLE_FIELDS
        st.caption("保存你认可的编辑特征。评分4–5星且填写风格描述的案例可进入写作提示词；原文不会自动作为科学依据发送。")
        with st.form("add_exemplar"):
            ex_title = st.text_input("范文标题")
            ex_url = st.text_input("来源链接（可选）")
            ex_topic = st.text_input("主题标签")
            ex_text = st.text_area("范文原文（仅导入有权使用的文本，可留空）")
            ex_rating = st.slider("认可程度", 1, 5, 4)
            ex_style = {k: st.text_area(label, key=f"ex_{k}", height=72) for k,label in STYLE_FIELDS.items()}
            if st.form_submit_button("保存范文"):
                if ex_title.strip():
                    store.add_exemplar(title=ex_title.strip(), url=ex_url, topic=ex_topic,
                                       content_md=ex_text, rating=ex_rating, style=ex_style)
                    st.success("已保存范文及风格描述")
                else:
                    st.error("请填写范文标题")
        ex_search = st.text_input("按主题或标题查找范文")
        for ex in store.list_exemplars(topic=ex_search, limit=30):
            with st.expander(f"{ex.title} · {ex.rating} 星"):
                st.write(ex.url)
                with st.form(f"edit_{ex.id}"):
                    revised = {k: st.text_area(label, value=ex.style.get(k, ""), key=ex.id+k)
                               for k,label in STYLE_FIELDS.items()}
                    if st.form_submit_button("更新编辑偏好"):
                        store.update_exemplar(ex.id, style=revised)
                        st.rerun()
                if st.button("删除该范文", key=f"del_{ex.id}"):
                    store.delete_exemplar(ex.id)
                    st.rerun()


# --------------------------------------------------------------------------- #
# 4.1 排版案例库（子页）
# --------------------------------------------------------------------------- #


def _render_layout_cases_tab(store) -> None:
    """排版案例库——导入 HTML 案例，浏览器实测排版参数。

    参数来自**浏览器实测**（``getComputedStyle``），不是正则推断。
    手机端（375px）与桌面端（1440px）分别保存。
    """
    from sciweaver.agents.layout_cases import (
        CASE_SOURCE_LABELS,
        PARAM_LABELS,
        SOURCE_HTML,
        SOURCE_LINK,
        SOURCE_MANUAL,
        SOURCE_SCREENSHOT,
        LayoutCaseAgent,
    )
    from sciweaver.rendering.browser_styles import DEFAULT_VIEWPORTS

    st.markdown("**导入案例**")
    st.caption(
        "HTML 案例由 Chromium 实测计算样式（手机端与桌面端分别保存）；"
        "截图与公众号链接案例需人工录入参数，不会自动分析。"
    )

    src = st.selectbox(
        "案例来源",
        options=[SOURCE_HTML, SOURCE_SCREENSHOT, SOURCE_LINK],
        format_func=lambda k: CASE_SOURCE_LABELS.get(k, k),
    )

    if src == SOURCE_HTML:
        html_text = st.text_area(
            "粘贴 HTML（含 <style>）",
            height=180,
            placeholder="<html><head><style>…</style></head><body>…</body></html>",
            key="case_html_input",
        )
        case_title = st.text_input("案例标题", placeholder="例如：卫途品牌风（实测）")
        style_name = st.text_input("风格名称", placeholder="例如：卫途品牌风")
        article_type = st.text_input("适用文章类型", placeholder="例如：深度科普")
        if st.button("浏览器实测并保存", type="primary", disabled=not html_text.strip()):
            with st.spinner("正在用 Chromium 实测计算样式…"):
                agent = LayoutCaseAgent()
                draft = agent.extract_from_html(
                    html_text,
                    title=case_title.strip(),
                    source=SOURCE_HTML,
                )
                draft.style_name = style_name.strip()
                draft.article_type = article_type.strip()
            if draft.params_source == "browser":
                case_id = store.add_layout_case(
                    title=draft.title or "未命名案例",
                    source=draft.source,
                    url=draft.url,
                    style_name=draft.style_name,
                    article_type=draft.article_type,
                    params=draft.params,
                    params_source=draft.params_source,
                    viewport_params={str(k): v for k, v in draft.viewport_params.items()},
                    viewport_detected={str(k): v for k, v in draft.viewport_detected.items()},
                    extracted_at=draft.extracted_at,
                    is_complete=draft.is_complete,
                )
                st.success(f"已保存案例 {case_id}")
                for note in draft.notes:
                    st.caption(f"· {note}")
            else:
                st.warning("浏览器实测不可用，未保存。请查看下方备注。")
                for note in draft.notes:
                    st.caption(f"· {note}")

    else:
        st.info("截图与公众号链接案例需人工录入参数——不会自动分析，也不冒充 AI 视觉结果。")
        case_title = st.text_input("案例标题", key="case_manual_title")
        style_name = st.text_input("风格名称", key="case_manual_style")
        article_type = st.text_input("适用文章类型", key="case_manual_type")
        manual_params: Dict[str, str] = {}
        cols = st.columns(2)
        for idx, field in enumerate(PARAM_FIELDS):
            with cols[idx % 2]:
                manual_params[field] = st.text_input(
                    PARAM_LABELS[field], value="", key=f"case_param_{field}"
                )
        if st.button("保存人工录入案例", type="primary", disabled=not case_title.strip()):
            agent = LayoutCaseAgent()
            if src == SOURCE_SCREENSHOT:
                draft = agent.extract_from_screenshot(title=case_title.strip())
            else:
                draft = agent.extract_from_link(url="", title=case_title.strip())
            draft.style_name = style_name.strip()
            draft.article_type = article_type.strip()
            draft.params = {k: v for k, v in manual_params.items() if v.strip()}
            case_id = store.add_layout_case(
                title=draft.title,
                source=draft.source,
                url=draft.url,
                style_name=draft.style_name,
                article_type=draft.article_type,
                params=draft.params,
                params_source=SOURCE_MANUAL,
            )
            st.success(f"已保存案例 {case_id}")
            st.rerun()

    st.divider()
    st.markdown("**已保存案例**")
    cases = store.list_layout_cases(limit=100)
    if not cases:
        st.caption("暂无案例")
        return

    for case in cases:
        source_label = CASE_SOURCE_LABELS.get(case.source, case.source)
        params_source_label = {
            "browser": "浏览器实测",
            "manual": "人工录入",
            "rendered": "渲染配置",
            "model": "模型推断",
        }.get(case.params_source, case.params_source)
        head = f"{case.title or '未命名'} · {source_label} · {params_source_label}"
        if not case.is_complete:
            head += " · ⚠ 不完整"
        with st.expander(head):
            st.caption(f"风格：{case.style_name or '—'} ｜ 适用：{case.article_type or '—'} ｜ 评分：{case.rating}")
            if case.params:
                st.dataframe(
                    [{"参数": PARAM_LABELS.get(k, k), "值": v} for k, v in case.params.items()],
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.caption("未记录参数")

            with st.form("feedback_" + case.id):
                liked = st.text_input("希望保留", case.liked_reason, key="like_"+case.id)
                avoid = st.text_input("希望避免", case.disliked_reason, key="avoid_"+case.id)
                if st.form_submit_button("更新视觉偏好"):
                    store.update_layout_case(case.id, liked_reason=liked, disliked_reason=avoid)
                    st.rerun()
            viewport_params = case.viewport_params or {}
            if viewport_params:
                st.markdown("**各屏幕宽度的实测结果**")
                rows = []
                for width, params in sorted(viewport_params.items(), key=lambda kv: int(kv[0])):
                    detected = (case.viewport_detected or {}).get(width, {})
                    missing = [k for k, v in detected.items() if not v]
                    for key, value in params.items():
                        rows.append(
                            {
                                "宽度": f"{width}px",
                                "参数": PARAM_LABELS.get(key, key),
                                "值": value,
                                "该宽度未检测到的元素": "、".join(missing) if missing else "—",
                            }
                        )
                st.dataframe(rows, width="stretch", hide_index=True)

            if case.extracted_at:
                st.caption(f"提取时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(case.extracted_at))}")

            if st.button("删除", key=f"del_case_{case.id}"):
                store.delete_layout_case(case.id)
                st.rerun()


# --------------------------------------------------------------------------- #
# 页面 4：历史稿件
# --------------------------------------------------------------------------- #


def page_history() -> None:
    page_header(
        "历史稿件",
        "按来源、状态或关键词检索。再次编辑会使用副本，保留原记录。",
    )

    store = get_store()
    with st.container(key="archive_search", border=True):
        q, category, state, count = st.columns([3, 1.3, 1.4, 1])
        keyword = q.text_input("检索", placeholder="搜索标题、主题或正文", key="history_query")
        agents = {"全部": None, "创作": "writer", "排版": "layout"}
        agent = category.selectbox("稿件来源", list(agents), key="history_type")
        status = state.selectbox("稿件状态", ["使用中", "已归档", "全部"], key="history_status")
        limit = count.selectbox("每页", [10, 20, 50], key="history_limit")
    filters = dict(agent=agents[agent], keyword=keyword.strip(),
                   archived={"使用中": False, "已归档": True, "全部": None}[status])
    total = store.count_drafts(**filters)
    pages = max(1, (total + limit - 1) // limit)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(f"共 {total} 份稿件　·　按最后更新排序")
        page = 1
        if pages > 1:
            page = st.selectbox("页码", list(range(1, pages + 1)), format_func=lambda n: f"第 {n} / {pages} 页",
                                width=140, label_visibility="collapsed")
    drafts = store.list_drafts(**filters, limit=limit, offset=(page - 1) * limit)
    if not drafts:
        st.info("当前条件下没有稿件。可以调整筛选条件，或从创作和排版页开始。")

    for draft in drafts:
        title = draft.title or draft.topic or "（无标题）"
        text = draft.content_md or ""
        kind = {"writer": "创作", "layout": "排版"}.get(draft.agent, draft.agent)
        label = {"archived": "已归档", "needs_revision": "待修订"}.get(draft.status, draft.status)
        with st.expander(f"{title[:86]}　·　{kind}　·　{label}"):
            st.caption(f"{_fmt_time(draft.updated_at)} 更新　·　{len(text):,} 字符")
            from sciweaver.rendering import publication
            theme = draft.theme if draft.theme in [*BRAND_THEME_ORDER, publication.KEY] else ""
            with st.container(horizontal=True):
                st.button("送去排版", key=f"to_layout_{draft.id}", disabled=not text.strip(),
                          on_click=ws.request_copy, args=(ws.LAYOUT, text, ws.HISTORY, draft.status, theme))
                st.button("送去编校", key=f"to_proof_{draft.id}", disabled=not text.strip(),
                          on_click=ws.request_copy, args=(ws.PROOF, text, ws.HISTORY, draft.status))
                st.download_button("下载 Markdown", text, f"{title[:40]}.md", "text/markdown",
                                   key=f"dl_md_{draft.id}", on_click="ignore", disabled=not text.strip())
                if draft.status != "archived":
                    with st.popover("归档"):
                        st.caption("归档后可在「已归档」中查看、下载和取用。")
                        if st.button("确认归档", key=f"del_{draft.id}"):
                            store.delete_draft(draft.id, soft=True)
                            st.rerun()
            if len(text) > 4000:
                st.caption("仅预览前 4,000 字符。下载和转稿使用全文。")
            st.text(text[:4000])

    with st.expander("最近 20 次运行日志"):
        runs = store.list_runs(limit=20)
        if runs:
            st.dataframe(
                [
                    {
                        "运行": r["id"],
                        "类型": r["agent"],
                        "主题": r["topic"][:40],
                        "状态": status_label(r["status"]),
                        "开始": _fmt_time(r["started_at"]),
                        "统计": json.dumps(r.get("stats", {}), ensure_ascii=False)[:80],
                    }
                    for r in runs
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("暂无运行记录")


def _fmt_time(ts: float) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return "-"


# --------------------------------------------------------------------------- #
# 侧栏与路由
# --------------------------------------------------------------------------- #


def main() -> None:
    if "--publication-final" in sys.argv and "nav" not in st.session_state:
        from sciweaver.rendering.publication import KEY

        st.session_state["nav"] = ws.LAYOUT
        st.session_state["layout_style"] = KEY
    sidebar_brand()
    settings = get_settings()
    # 进程启动即做一次孤儿任务恢复：上次没跑完、执行器已消失的任务标成"运行中断"
    get_task_manager(settings.db_path, settings)

    with st.sidebar:
        st.markdown('<div class="sw-nav-group">工作区</div>', unsafe_allow_html=True)
        nav = st.radio(
            "工作区",
            options=list(_SW_NAV),
            label_visibility="collapsed",
            key="nav", on_change=ws.cancel_pending,
        )
        st.divider()
        active = get_store().active_runs("writer")
        if active:
            st.caption("后台创作中 · " + _STAGE_LABELS.get(active[0].get("stage"), "等待下一阶段"))
        st.markdown(mode_badge(), unsafe_allow_html=True)
        with st.expander("创作模型与检索来源"):
            from sciweaver.tools.registry import build_default_toolbox

            sources = build_default_toolbox()
            st.caption("可用来源　" + " · ".join(sources.get(n).source for n in sources.names()))
            latest = get_store().latest_run("writer") or {}
            info = ((latest.get("payload") or {}).get("package") or {}).get("evidence") or {}
            for summary in info.get("tool_summaries", []):
                st.text(summary)
            if not info.get("tool_summaries"):
                st.caption("暂无检索记录")
        st.caption(f"SciWeaver　v{__version__} · 本地工作台")

    ws.retain_fields()
    ws.pending_copy()

    if nav == "科普文章创作":
        page_writer()
    elif nav == "微信公众号排版":
        page_layout()
    elif nav == "医学期刊编校":
        from sciweaver.ui.proofreading import render_proofreading

        page_header("医学期刊编校", "先在本地检查稿件，再按需交给 AI 复核。按行定位问题，导出编辑建议。")
        render_proofreading(settings, get_store())
    elif nav == "知识库与风格库":
        page_knowledge()
    elif nav == "模型与 API 设置":
        from sciweaver.ui.model_settings import render_model_settings

        page_header("模型与 API 设置", "管理模型、任务路由与调用成本。")
        render_model_settings(get_store())
    else:
        page_history()


if __name__ == "__main__":
    main()
