"""A session workspace with explicit per-task credentials and no project store."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

import streamlit as st

from sciweaver.agents.types import STATUS_VERIFIED
from sciweaver.config import LLMConfig, Settings, ToolConfig
from sciweaver.llm.byok import MAX_REQUESTS, PROVIDERS, make_client
from sciweaver.llm.client import LLMError
from sciweaver.pipeline.orchestrator import ArticlePipeline
from sciweaver.ui import public_layout, public_proof

# Only admission control is shared. Never cache a client, file or result.
_CAPACITY = BoundedSemaphore(4)
_STAGES = {"plan": "制定研究计划", "research": "检索文献", "evidence": "核对证据",
           "outline": "拟定大纲", "write": "撰写正文", "review": "科学性审核",
           "reflect": "复核与修订", "done": "整理结果"}
_MODES = ("智能体 1 · 科普创作", "智能体 2 · 公众号排版", "智能体 3 · 稿件校对")
_LIMIT = 30000


def _clear_probe():
    st.session_state.pop("_probe_result", None)


def _reset_credentials():
    _clear_probe()
    for field in ("visitor_key", "visitor_model"):
        st.session_state.pop(field, None)


@contextmanager
def current_client(*, probe=False):
    state = st.session_state
    key = state.get("visitor_key", "").strip()
    if not key:
        st.warning("请在侧栏填写自己的 API Key，再点击执行。")
        st.stop()
    if not _CAPACITY.acquire(blocking=False):
        st.info("当前正在执行的任务较多，请稍后再试。")
        st.stop()
    try:
        client = make_client(state["visitor_provider"], state.get("visitor_model", ""), key)
        try:
            yield client
        finally:
            client.close()
            if not probe:
                state["_last_count"] = client.request_count
    finally:
        _CAPACITY.release()


def _connection_test():
    st.caption("测试会向所选模型发送一次固定短消息，可能产生少量费用，不发送稿件。")
    if st.button("测试连接", key="visitor_test", width="stretch"):
        _clear_probe()
        try:
            with current_client(probe=True) as client:
                with st.spinner("正在验证密钥和模型…"):
                    client.test_connection()
            st.session_state["_probe_result"] = (True, "连接成功，所选模型已返回有效响应。")
        except LLMError as exc:
            st.session_state["_probe_result"] = (False, str(exc))
    result = st.session_state.get("_probe_result")
    if result:
        (st.success if result[0] else st.error)(result[1])


def _sidebar():
    with st.sidebar:
        st.title("SciWeaver")
        st.caption("个人工作区  /  当前会话")
        provider = st.selectbox("模型服务商", tuple(PROVIDERS), key="visitor_provider",
                                on_change=_reset_credentials)
        endpoint, default = PROVIDERS[provider]
        st.text_input("模型 ID", key="visitor_model", placeholder=default, max_chars=128,
                      on_change=_clear_probe)
        st.text_input("你的 API Key", type="password", key="visitor_key",
                      max_chars=512, autocomplete="off", on_change=_clear_probe)
        st.caption(f"留空模型 ID 时使用 {default}。请求发往 {endpoint}。")
        st.caption("密钥经本站服务器转发至所选服务商，只保留在本次会话。"
                   "模型费用由你的账号承担。请使用有限额的密钥，并先将稿件脱敏。")
        _connection_test()
        if "_last_count" in st.session_state:
            st.caption(f"上次任务发起了 {st.session_state['_last_count']} 次模型请求。")
        st.button("清除密钥", on_click=_reset_credentials, width="stretch")
        st.divider()
        st.caption("请及时下载成果。刷新或关闭页面可能丢失稿件，离开共用设备前请清空会话。")
        st.button("清空本次会话", on_click=st.session_state.clear, width="stretch")


def _generate(topic, client, notify):
    with TemporaryDirectory(prefix="sciweaver-task-") as directory:
        path = Path(directory)
        settings = Settings(root=path, data_dir=path, db_path=path / "unused.db",
                            export_dir=path, upload_dir=path, log_dir=path,
                            llm=LLMConfig(), tools=ToolConfig(request_timeout=15, max_retries=1))
        pipeline = ArticlePipeline(settings=settings, store=None, client=client)

        def progress(stage, *_):
            # The local planner can fall back to a template. An unsuccessful
            # first model call must not start public research jobs.
            if stage == "research" and client.first_request_failed:
                raise LLMError("首次模型请求未成功。")
            if stage in _STAGES:
                notify(_STAGES[stage])

        return pipeline.run(
            topic, research_rounds=2, reflection_rounds=1,
            on_step=progress,
        )


def _writer():
    st.subheader("从选题开始")
    topic = st.text_input("科普选题", placeholder="输入物质名称或具体的科普问题", max_chars=160)
    st.caption(f"选题和检索词将发送至文献数据库。所选模型会处理选题、证据和生成的稿件。"
               f"每次任务最多 2 轮检索、1 轮改稿和 {MAX_REQUESTS} 次模型请求，失败的请求也可能计费。")
    if st.button("检索文献并生成初稿", type="primary", disabled=not topic.strip()):
        with current_client() as client, st.spinner("正在执行创作流程…"):
            stage = st.empty()
            try:
                package = _generate(topic.strip(), client, stage.text)
            finally:
                stage.empty()
        if not package.markdown:
            st.warning("未生成正文。请核对选题、检索结果和模型配置。")
            return
        report = package.review.to_markdown() if package.review else "科学性审核未完成。"
        st.session_state["_result"] = (package.markdown, report, package.status == STATUS_VERIFIED)
    if "_result" not in st.session_state:
        return
    article, report, reviewed = st.session_state["_result"]
    if reviewed:
        st.info("自动审核已通过，请在发布前人工核对事实和引文。")
    else:
        st.warning("此稿尚未通过完整的科学性审核，请先核对证据和审稿意见。")
    with st.expander("科学性审核报告", expanded=not reviewed):
        st.code(report, language=None, wrap_lines=True)
    st.code(article, language="markdown", wrap_lines=True, height=380)
    public_layout.download("下载初稿", article, "科普初稿.md", "text/markdown")
    if len(article) <= _LIMIT:
        st.button("将初稿放入编辑器（替换当前文本）", on_click=_import_article)
    else:
        st.info("初稿较长，请下载后分段粘贴到编辑器。")


def _import_article():
    st.session_state["_draft"] = st.session_state["_result"][0]
    st.session_state["visitor_mode"] = _MODES[1]


def _save_edit():
    st.session_state["_draft"] = st.session_state["visitor_editor"]


def workspace(*, admin=""):
    _sidebar()
    st.title("科学写作工作台")
    st.caption("编校初筛和本地排版无需密钥。仅测试连接或使用 AI 功能时才会向服务商发送请求。")
    mode = st.radio("切换智能体", _MODES, horizontal=True, key="visitor_mode",
                    label_visibility="collapsed")
    st.divider()
    if mode == _MODES[0]:
        _writer()
        return
    if mode == _MODES[2]:
        public_proof.render(st.session_state.get("_draft", ""), current_client)
        return
    st.subheader("编辑稿件")
    if "visitor_editor" not in st.session_state:
        st.session_state["visitor_editor"] = st.session_state.get("_draft", "")
    text = st.text_area("正文", height=245, key="visitor_editor", max_chars=_LIMIT,
                        placeholder="粘贴纯文本或 Markdown，首次校对可带入这份稿件。",
                        label_visibility="collapsed", on_change=_save_edit)
    if len(text) > _LIMIT:
        st.warning("请将稿件分成每部分不超过 3 万字的段落。")
        return
    public_layout.render(text, current_client, admin=admin)


def run(*, admin=""):
    try:
        workspace(admin=admin)
    except LLMError:
        st.error("模型请求未完成。请核对服务商、模型 ID、密钥、用量及网络，再手动重试。")
    except Exception:
        # Never surface arbitrary provider responses, article contents or server paths.
        st.error("本次处理没有完成。请检查输入或稍后重试，已发起的请求可能产生费用。")
