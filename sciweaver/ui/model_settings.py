"""模型与 API 设置页面（V0.4 阶段 A）。

对应 V0.4 任务书第二、五、六、七、十节。

**安全边界（本页面严格遵守）**

* API Key 用**密码类型输入框**，默认隐藏，**永不回显明文**；
* 密钥**不写入 SQLite**，只走 :mod:`sciweaver.llm.secrets`
  （系统凭据优先，不可用时落到受保护的 ``.env``，并明确标注明文风险）；
* 密钥不进 URL、不进日志、不混入 Prompt、不传给任何无关服务；
* 自定义 Base URL 非官方地址时，明确提示"密钥与请求内容将发送至该地址"；
* 公网接口默认要求 HTTPS，仅本机回环允许 HTTP。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List

import streamlit as st

from sciweaver.ui import workspace as ws
from sciweaver.llm import secrets
from sciweaver.llm.endpoints import validate_endpoint, is_loopback_http
from sciweaver.llm.connection_test import list_models, probe_connection
from sciweaver.llm.factory import DAILY_BUDGET_USD, ModelFactory
from sciweaver.knowledge.model_store import (
    DEFAULT_ROUTE_SUGGESTION,
    PROVIDERS,
    PROVIDER_BASE_URLS,
    TASK_EDIT_FEEDBACK,
    TASK_EVIDENCE,
    TASK_FACT_REVIEW,
    TASK_LAYOUT,
    TASK_LABELS,
    TASK_OUTLINE,
    TASK_POLISH,
    TASK_PROOFREADING,
    TASK_RESEARCH_PLAN,
    TASK_VISUAL_REVIEW,
    TASK_WRITING,
    ModelConfig,
    supports_thinking,
    supports_vision,
)

#: 全部可路由的任务（顺序即页面展示顺序）
ROUTABLE_TASKS: List[str] = [
    TASK_RESEARCH_PLAN,
    TASK_EVIDENCE,
    TASK_OUTLINE,
    TASK_WRITING,
    TASK_FACT_REVIEW,
    TASK_POLISH,
    TASK_LAYOUT,
    TASK_VISUAL_REVIEW,
    TASK_EDIT_FEEDBACK,
    TASK_PROOFREADING,
]


def _status_badge(config: ModelConfig) -> str:
    """配置状态标签——明确区分未配置 / 未测试 / 连接成功 / 连接失败。"""
    return config.connection_state


def render_model_settings(store) -> None:
    """渲染「模型与 API 设置」页面。"""
    st.caption(
        "在此配置 DeepSeek / OpenAI / 通义千问 / 本地兼容服务。"
        "API Key 只保存在本机（系统凭据或受保护的 .env），"
        "不会写入数据库，也不会显示在页面上。"
    )

    # 上一个操作留下的提示。保存 / 测试连接后都要 st.rerun()，
    # 直接 st.success 会被 rerun 冲掉，所以先存起来这里再显示。
    if st.session_state.pop("_cfg_clear_input", False):
        st.session_state["cfg_api_key"] = ""
    flash = st.session_state.pop("_cfg_flash", None)
    if flash:
        kind, message = flash[0], flash[1]
        detail = flash[2] if len(flash) > 2 else ""
        if kind == "success":
            st.success(message)
        else:
            st.error(message)
        if detail:
            st.caption(detail)

    factory = ModelFactory(store)
    configs = store.list_model_configs()

    tested = sum(bool(c.last_test_at and c.last_test_ok) for c in configs)
    routes = store.get_routes()
    assigned = sum(bool(routes.get(task)) for task in ROUTABLE_TASKS)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.caption(f"已保存 {len(configs)} 个模型　·　最近测试成功 {tested} 个　·　"
                   f"已指定模型的任务 {assigned}/{len(ROUTABLE_TASKS)}")
        for page, label in ((ws.WRITER, "创作"), (ws.LAYOUT, "排版"), (ws.PROOF, "编校")):
            st.button(label, key="settings_" + page, on_click=ws.navigate, args=(page,), type="tertiary")

    tab_configs, tab_routes, tab_usage, tab_help = st.tabs(
        ["模型配置", "任务路由", "用量与成本", "说明"]
    )

    # ------------------------------------------------------------------ #
    with tab_configs:
        _render_configs_tab(store, factory, configs)

    with tab_routes:
        _render_routes_tab(store, factory, configs)

    with tab_usage:
        _render_usage_tab(store, factory)

    with tab_help:
        _render_help_tab()


# --------------------------------------------------------------------------- #
# 模型配置
# --------------------------------------------------------------------------- #


def _render_configs_tab(store, factory: ModelFactory, configs: List[ModelConfig]) -> None:
    st.markdown("**已保存的配置**")
    if configs:
        for config in configs:
            _render_config_card(store, config)
    else:
        st.caption("还没有配置任何模型。")

    st.divider()
    st.markdown("**新增 / 修改配置**")

    edit_id = st.selectbox(
        "要编辑的配置",
        options=[""] + [c.id for c in configs],
        format_func=lambda i: "（新增配置）" if not i else next(
            (f"{c.name or c.model_id} · {c.provider_label} · {c.id}" for c in configs if c.id == i), i
        ),
        key="cfg_edit_id",
    )
    existing = next((c for c in configs if c.id == edit_id), None)

    # -- 表单与所选配置保持同步 ---------------------------------------- #
    # Streamlit 的 widget 一旦创建，``value`` / ``index`` 参数就不再生效
    # （session_state 优先）。切换"要编辑的配置"时必须显式写回状态，
    # 否则表单还停在上一个配置上。这里在对应 widget 渲染**之前**写入——
    # 已实例化的 widget 再赋值会抛 StreamlitWidgetAlreadyInstantiatedError。
    if st.session_state.get("_cfg_loaded_edit") != edit_id:
        st.session_state["_cfg_loaded_edit"] = edit_id
        st.session_state["cfg_api_key"] = ""
        provider_default = existing.provider if existing else list(PROVIDERS.keys())[0]
        st.session_state["cfg_name"] = existing.name if existing else ""
        st.session_state["cfg_provider"] = provider_default
        st.session_state["cfg_base_url"] = (
            existing.base_url if existing else PROVIDER_BASE_URLS.get(provider_default, "")
        )
        st.session_state["cfg_model_id"] = existing.model_id if existing else (
            "deepseek-flash" if provider_default == "deepseek" else ""
        )
        st.session_state["cfg_max_tokens"] = existing.max_tokens if existing else 8192
        st.session_state["cfg_timeout"] = existing.timeout if existing else 120
        st.session_state["cfg_max_retries"] = existing.max_retries if existing else 3
        st.session_state["cfg_budget"] = (
            existing.task_budget_usd if existing else 1.0
        )
        st.session_state["cfg_thinking"] = (
            existing.thinking_enabled if existing else False
        )
        st.session_state["cfg_default"] = existing.is_default if existing else False
        # 记下当时的服务商，避免下面把刚同步进来的地址又覆盖掉
        st.session_state["_cfg_provider_seen"] = provider_default

    c1, c2 = st.columns(2)
    name = c1.text_input(
        "配置名称",
        placeholder="例如：DeepSeek Flash",
        key="cfg_name",
    )
    provider_key = c2.selectbox(
        "服务商",
        options=list(PROVIDERS.keys()),
        format_func=lambda k: PROVIDERS[k],
        key="cfg_provider",
    )

    # 换了服务商就让 Base URL 跟着换成新的官方地址——
    # 但用户手填过的自定义地址保留，不覆盖。
    if st.session_state.get("_cfg_provider_seen") != provider_key:
        st.session_state["_cfg_provider_seen"] = provider_key
        current_url = st.session_state.get("cfg_base_url", "") or ""
        known_defaults = {v for v in PROVIDER_BASE_URLS.values() if v}
        if not current_url or current_url in known_defaults:
            st.session_state["cfg_base_url"] = PROVIDER_BASE_URLS.get(provider_key, "")

    base_url = st.text_input(
        "API Base URL",
        placeholder="https://api.deepseek.com",
        key="cfg_base_url",
        help="官方地址会自动填入，可自行修改。",
    )

    c3, c4 = st.columns(2)
    model_id = c3.text_input(
        "模型 ID",
        placeholder="deepseek-flash",
        key="cfg_model_id",
    )
    max_tokens = c4.number_input(
        "最大输出 Token",
        min_value=256,
        max_value=384000,
        step=256,
        key="cfg_max_tokens",
    )

    c5, c6 = st.columns(2)
    timeout = c5.number_input(
        "请求超时（秒）",
        min_value=10,
        max_value=600,
        key="cfg_timeout",
    )
    max_retries = c6.number_input(
        "最大重试次数",
        min_value=1,
        max_value=10,
        key="cfg_max_retries",
    )

    budget = st.number_input(
        "单次任务预算（美元）",
        min_value=0.01,
        max_value=100.0,
        step=0.1,
        key="cfg_budget",
    )

    thinking_ok = supports_thinking(model_id)
    thinking = st.checkbox(
        "推理模式（thinking）",
        disabled=not thinking_ok,
        key="cfg_thinking",
        help=(
            "当前模型支持推理模式。推理模式下 temperature 不生效，"
            "推理内容不会混入正文。"
            if thinking_ok
            else "当前模型 ID 不在已核实的支持列表内，无法开启推理模式。"
        ),
    )

    is_default = st.checkbox(
        "设为默认模型",
        key="cfg_default",
    )

    # -- 密钥输入（密码框，默认隐藏）------------------------------------ #
    st.markdown("**API Key**")
    if existing and existing.has_key:
        st.caption(f"已保存密钥：{existing.masked_key or '（已保存）'}（不会显示明文）")
    api_key = st.text_input(
        "输入 API Key（密码类型，不会显示明文）",
        type="password",
        placeholder="sk-..." if not existing else "留空表示不修改现有密钥",
        key="cfg_api_key",
    )
    if not secrets.keyring_available():
        st.warning(
            "本机未安装系统凭据存储（keyring），密钥将保存到项目根目录的 "
            "`.env` 文件——**这是本地明文存储**，Windows 文件权限须由用户自行确认。"
            "请确认这台机器的使用环境可接受该风险。"
        )
    else:
        st.caption("密钥将保存到操作系统凭据存储，不落盘为明文。")

    # -- 非官方地址的安全提示 -------------------------------------------- #
    is_official = (
        provider_key in ("deepseek", "openai", "qwen")
        and base_url.rstrip("/") == PROVIDER_BASE_URLS[provider_key].rstrip("/")
    )
    is_loopback = is_loopback_http(base_url)
    try:
        validate_endpoint(base_url)
        valid_url = True
    except ValueError:
        valid_url = False
    if base_url.startswith("http://") and not is_loopback:
        st.error(
            "公网接口必须使用 HTTPS。当前是明文 HTTP，"
            "API Key 与请求内容会暴露在网络传输中——请改成 https://"
        )
    elif not is_official and base_url:
        st.warning(
            f"Base URL `{base_url}` 不是 {PROVIDERS.get(provider_key, provider_key)} 的官方地址。"
            "**API Key 与模型请求内容将发送至该地址**，请确认它可信。"
        )

    if not supports_vision(model_id):
        st.info(
            "当前模型不支持图片输入——不会用于「视觉截图审核」任务，"
            "只提供文本语义排版。"
        )

    # -- 操作 ---------------------------------------------------------- #
    c7, c8, c9 = st.columns(3)
    needs_endpoint_confirmation = bool(base_url and not is_official)
    endpoint_confirmed = (st.checkbox("我确认信任该自定义地址并允许向它发送密钥与请求内容", key=f"trust_{edit_id}_{__import__('hashlib').sha256(base_url.encode()).hexdigest()[:16]}")
                          if needs_endpoint_confirmation and valid_url else not needs_endpoint_confirmation)
    if c7.button("保存配置", type="primary"):
        if not base_url.strip():
            st.error("请填写 API Base URL")
        elif not valid_url:
            st.error("模型地址不安全或格式错误。")
        elif not endpoint_confirmed:
            st.error("请先确认自定义地址可信。")
        elif existing and base_url.strip().rstrip("/") != existing.base_url.rstrip("/"):
            st.error("为避免旧密钥发送到新服务，变更服务地址请新增一条独立配置。")
        elif not model_id.strip():
            st.error("请填写模型 ID")
        else:
            payload: Dict[str, Any] = {
                "name": name.strip() or model_id.strip(),
                "provider": provider_key,
                "base_url": base_url.strip(),
                "model_id": model_id.strip(),
                "max_tokens": int(max_tokens),
                "timeout": int(timeout),
                "max_retries": int(max_retries),
                "thinking_enabled": bool(thinking and thinking_ok),
                "task_budget_usd": float(budget),
                "is_default": bool(is_default),
            }
            if existing:
                store.save_model_config(existing.id, **payload)
                config_id = existing.id
            else:
                config_id = store.add_model_config(**payload)
            extra = ""
            if api_key.strip():
                result = secrets.save_secret(config_id, api_key.strip())
                if result.ok:
                    store.save_model_config(
                        config_id, has_key=True, masked_key=result.masked,
                        last_test_at=0, last_test_ok=False, last_test_message=""
                    )
                    extra = f"密钥已保存（{result.message}）"
                else:
                    st.session_state["_cfg_flash"] = (
                        "error",
                        f"配置已保存，但密钥保存失败：{result.message}",
                    )
                    st.rerun()
            st.session_state["_cfg_clear_input"] = True
            st.session_state["_cfg_flash"] = (
                "success",
                f"配置已保存：{config_id}",
                extra,
            )
            st.rerun()

    if existing and c8.button("测试连接（已保存配置）"):
        key = secrets.load_secret(existing.id)
        if not key:
            st.session_state["_cfg_flash"] = (
                "error",
                "没有找到已保存的 API Key——请先填写并保存密钥。",
            )
            st.rerun()
        else:
            with st.spinner("正在发起一次最小请求…"):
                outcome = probe_connection(
                    model_id=existing.model_id,
                    api_key=key,
                    base_url=existing.base_url,
                    timeout=existing.timeout,
                    thinking_enabled=existing.thinking_enabled,
                )
            store.record_connection_test(existing.id, outcome.ok, outcome.message)
            detail = ""
            if outcome.reply:
                detail = f"模型返回：{outcome.reply}"
                if outcome.served_model:
                    detail += f" ｜ 服务端实际模型：{outcome.served_model}"
            st.session_state["_cfg_flash"] = (
                "success" if outcome.ok else "error",
                outcome.message,
                detail,
            )
            st.rerun()

    if existing and c9.button("获取模型列表"):
        key = secrets.load_secret(existing.id)
        with st.spinner("正在获取…"):
            models = list_models(api_key=key, base_url=existing.base_url)
        if models:
            st.success(f"共 {len(models)} 个模型")
            st.code("\n".join(models))
        else:
            st.warning(
                "该服务商不支持模型列表接口（或请求失败）——请手动填写模型 ID。"
            )

    if existing:
        st.divider()
        c10, c11 = st.columns(2)
        if c10.button("清除密钥", key="cfg_clear_key"):
            result = secrets.clear_secret(existing.id)
            store.save_model_config(existing.id, has_key=False, masked_key="", last_test_at=0, last_test_ok=False, last_test_message="")
            st.session_state["_cfg_clear_input"] = True
            st.session_state["_cfg_flash"] = (
                "success" if result.ok else "error",
                result.message,
            )
            st.rerun()
        if c11.button("删除配置", key="cfg_delete"):
            secrets.clear_secret(existing.id)
            store.delete_model_config(existing.id)
            st.session_state["_cfg_clear_input"] = True
            st.session_state.pop("_cfg_loaded_edit", None)
            st.session_state["_cfg_flash"] = ("success", "已删除配置。")
            st.rerun()


def _render_config_card(store, config: ModelConfig) -> None:
    """单个配置的展示卡片。"""
    badge = _status_badge(config)
    title = f"{config.name or config.model_id} · {config.provider_label} · {badge}"
    with st.expander(title):
        st.caption(
            f"模型 ID：{config.model_id} ｜ Base URL：{config.base_url} ｜ "
            f"最大输出：{config.max_tokens} token ｜ 超时：{config.timeout}s ｜ "
            f"重试：{config.max_retries} 次 ｜ 单任务预算：${config.task_budget_usd:.2f}"
        )
        flags: List[str] = []
        if config.is_default:
            flags.append("默认模型")
        if config.thinking_enabled:
            flags.append("推理模式")
        if supports_vision(config.model_id):
            flags.append("支持视觉")
        if config.is_official_endpoint:
            flags.append("官方地址")
        else:
            flags.append("⚠ 非官方地址")
        if flags:
            st.caption(" ｜ ".join(flags))
        if config.last_test_at:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(config.last_test_at))
            st.caption(f"最近一次连接测试：{stamp} —— {config.last_test_message}")
        if config.masked_key:
            st.caption(f"密钥：{config.masked_key}")


# --------------------------------------------------------------------------- #
# 任务路由
# --------------------------------------------------------------------------- #


def _render_routes_tab(store, factory: ModelFactory, configs: List[ModelConfig]) -> None:
    st.markdown("**任务路由**")
    st.caption(
        "可为每个任务指定模型。留空表示使用默认模型。"
        "医学期刊编校可单独选择本地模型，稿件发送前需要在编校页确认。"
        "「视觉截图审核」只有路由到支持图片输入的模型才会启用。"
    )

    if not configs:
        st.info("先在「模型配置」里添加一个配置。")
        return

    routes = store.get_routes()
    options = ["（使用默认模型）"] + [c.id for c in configs]

    def _label(config_id: str) -> str:
        if not config_id:
            return "（使用默认模型）"
        config = next((c for c in configs if c.id == config_id), None)
        if config is None:
            return "（使用默认模型）"
        return f"{config.name or config.model_id} · {config.model_id}"

    new_routes: Dict[str, str] = {}
    for task in ROUTABLE_TASKS:
        current = routes.get(task, "")
        chosen = st.selectbox(
            TASK_LABELS[task],
            options=options,
            index=options.index(current) if current in options else 0,
            format_func=_label,
            key=f"route_{task}",
        )
        new_routes[task] = "" if chosen == options[0] else chosen
        if task == TASK_VISUAL_REVIEW:
            target = next((c for c in configs if c.id == chosen), None)
            if target and not supports_vision(target.model_id):
                st.caption("⚠ 该模型不支持图片输入，视觉截图审核将不可用。")

    if st.button("保存路由", type="primary"):
        for task, config_id in new_routes.items():
            store.set_route(task, config_id)
        st.session_state["_cfg_flash"] = ("success", "路由已保存。")
        st.rerun()

    st.divider()
    st.markdown("**当前实际生效的模型**")
    st.caption("路由 → 默认模型 → 首个启用的配置，逐级回退。")
    effective_rows = []
    for task in ROUTABLE_TASKS:
        resolved = factory.resolve_config(task)
        if resolved is None:
            effective_rows.append(
                {
                    "任务": TASK_LABELS[task],
                    "实际模型": "（无可用配置）",
                    "来源": "—",
                    "支持图片输入": "—",
                }
            )
            continue
        if routes.get(task):
            source = "任务路由"
        elif resolved.is_default:
            source = "默认模型"
        else:
            source = "首个启用配置"
        effective_rows.append(
            {
                "任务": TASK_LABELS[task],
                "实际模型": resolved.model_id,
                "来源": source,
                "支持图片输入": "是" if supports_vision(resolved.model_id) else "否",
            }
        )
    st.dataframe(effective_rows, use_container_width=True, hide_index=True)

    st.divider()
    st.markdown("**推荐配置参考**")
    st.caption(
        "研究及证据提取 → deepseek-flash；写作及科学审核 → deepseek-v4-pro；"
        "排版及视觉分析 → deepseek-flash。模型 ID 按实际配置填写。"
    )
    st.dataframe(
        [
            {"任务": TASK_LABELS[task], "推荐模型": model}
            for task, model in DEFAULT_ROUTE_SUGGESTION.items()
        ],
        use_container_width=True,
        hide_index=True,
    )


# --------------------------------------------------------------------------- #
# 用量与成本
# --------------------------------------------------------------------------- #


def _render_usage_tab(store, factory: ModelFactory) -> None:
    st.markdown("**用量统计**")
    today = time.time() - 86400
    month = time.time() - 86400 * 30

    today_summary = store.usage_summary(since=today)
    month_summary = store.usage_summary(since=month)
    all_summary = store.usage_summary()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("今日请求", today_summary["requests"])
    c2.metric("今日 token", today_summary["input_tokens"] + today_summary["output_tokens"])
    c3.metric("今日预估费用", _cost_text(today_summary))
    c4.metric("本月预估费用", _cost_text(month_summary))

    daily_spend = factory.daily_spend()
    st.progress(
        min(daily_spend / DAILY_BUDGET_USD, 1.0),
        text=f"今日预估费用 {daily_spend:.4f} / 每日预算 {DAILY_BUDGET_USD:.2f} 美元",
    )
    if daily_spend >= DAILY_BUDGET_USD:
        st.warning("今日预算已用尽——后续任务会被预算守卫拦下，已有成果保留。")

    if today_summary.get("cost_unknown"):
        st.caption(
            "部分请求的模型价格未知，费用为**已知部分之和**，"
            "实际账单以服务商为准。"
        )
    st.caption(
        "费用为**预估值**，按官方价格表估算（记录了价格版本与更新时间）；"
        "与服务商实际账单可能有差异（峰谷价格、缓存命中折扣等）。"
    )

    st.divider()
    st.markdown("**按模型**")
    if all_summary["by_model"]:
        st.dataframe(
            [
                {
                    "模型": model,
                    "请求数": data["requests"],
                    "输入 token": data["input_tokens"],
                    "输出 token": data["output_tokens"],
                    "预估费用": f"${data['usd']:.6f}",
                }
                for model, data in all_summary["by_model"].items()
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("暂无用量记录")

    st.markdown("**按任务**")
    if all_summary["by_task"]:
        st.dataframe(
            [
                {
                    "任务": task,
                    "请求数": data["requests"],
                    "输入 token": data["input_tokens"],
                    "输出 token": data["output_tokens"],
                    "预估费用": f"${data['usd']:.6f}",
                }
                for task, data in all_summary["by_task"].items()
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("暂无用量记录")

    st.divider()
    st.markdown("**最近请求**")
    rows = store.usage_rows(limit=50)
    if rows:
        st.dataframe(
            [
                {
                    "时间": time.strftime("%m-%d %H:%M:%S", time.localtime(r.created_at)),
                    "模型": r.model_id,
                    "任务": r.stage,
                    "稿件": r.draft_id[:12],
                    "输入": r.input_tokens,
                    "输出": r.output_tokens,
                    "缓存命中": r.cached_input_tokens,
                    "耗时 ms": r.latency_ms,
                    "预估费用": "未知" if r.estimated_usd is None else f"${r.estimated_usd:.6f}",
                    "状态": "成功" if r.success else "失败",
                }
                for r in rows
            ],
            use_container_width=True,
            hide_index=True,
            height=360,
        )
    else:
        st.caption("暂无请求记录")


def _cost_text(summary: Dict[str, Any]) -> str:
    if summary.get("cost_unknown"):
        return f"≥${summary['estimated_usd']:.4f}"
    return f"${summary['estimated_usd']:.4f}"


# --------------------------------------------------------------------------- #
# 说明
# --------------------------------------------------------------------------- #


def _render_help_tab() -> None:
    st.markdown("**状态说明**")
    st.dataframe(
        [
            {"状态": "未配置 API", "含义": "没有可用密钥，产出带【演示数据】标记"},
            {"状态": "API 已配置但未测试", "含义": "密钥已保存，尚未验证连通性"},
            {"状态": "API 连接成功", "含义": "测试请求成功，模型可正常返回正文"},
            {"状态": "API 连接失败", "含义": "测试请求失败，按状态码给出具体原因"},
            {"状态": "真实模型模式", "含义": "实际调用服务商接口"},
            {"状态": "演示模式", "含义": "规则检测与占位产出，**不是**真实模型结果"},
        ],
        use_container_width=True,
        hide_index=True,
    )

    st.markdown("**密钥存储**")
    if secrets.keyring_available():
        st.caption("已启用操作系统凭据存储（Windows 凭据管理器 / macOS 钥匙串 / Secret Service）。")
    else:
        st.warning(
            "本机无系统凭据存储能力，密钥保存在项目根目录 `.env`——"
            "**本地明文存储**，Windows 文件权限须由用户自行确认。请确认使用环境可接受该风险。"
        )
    st.caption(
        "无论哪种方式：密钥不写入 SQLite、不进日志、不进 URL、不混入 Prompt、"
        "不发送给任何无关服务。"
    )

    st.markdown("**已核实的服务商信息（2026-12-14）**")
    st.dataframe(
        [
            {
                "模型 ID": "deepseek-flash",
                "对应版本": "DeepSeek-V4.1-Flash",
                "视觉": "支持",
                "思考模式": "支持",
                "官方地址": "https://api.deepseek.com",
            },
            {
                "模型 ID": "deepseek-v4-pro",
                "对应版本": "DeepSeek-V4-Pro",
                "视觉": "不支持",
                "思考模式": "支持",
                "官方地址": "https://api.deepseek.com",
            },
        ],
        use_container_width=True,
        hide_index=True,
    )
    st.caption(
        "旧的 deepseek-chat / deepseek-reasoner 已于 2026-07-24 下线，不要使用。"
        "推理模式下 temperature 不生效，且 tool_choice 不能设为 required。"
    )
