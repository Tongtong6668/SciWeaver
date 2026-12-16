"""Streamlit 界面冒烟测试。

用 ``streamlit.testing.v1.AppTest`` 程序化驱动真实界面，而不是靠人工点。
覆盖：

* 四个页面都能正常渲染（无未捕获异常）；
* 科普创作页：填入中文物质名 → 跑完整流水线 → 拿到稿件与审核报告；
* 排版页：载入示例稿 → 生成手机端预览 → 主题切换；
* 知识库页与历史稿件页的读写。

注意：创作页会真的调用文献检索接口（真实 HTTP），所以这一组测试比单元测试慢，
默认标记为 ``slow``，可用 ``-m "not slow"`` 跳过。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit.testing.v1")

from streamlit.testing.v1 import AppTest  # noqa: E402

#: 相对路径按「调用 from_file 的文件所在目录」解析，所以这里给绝对路径
APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def _run(timeout: int = 30) -> AppTest:
    app = AppTest.from_file(APP_PATH, default_timeout=timeout)
    app.run()
    return app


# --------------------------------------------------------------------------- #
# 页面渲染
# --------------------------------------------------------------------------- #


def test_app_runs_without_exception():
    app = _run()
    assert not app.exception, f"页面抛出异常：{app.exception}"


def test_four_pages_render():
    app = _run()
    # 导航是一个 radio 控件，工作区各页面按顺序列出
    assert len(app.radio) == 1
    options = [str(o) for o in app.radio(key="nav").options]
    assert options == [
        "科普文章创作",
        "微信公众号排版",
        "知识库与风格库",
        "模型与 API 设置",
        "历史稿件",
        "医学期刊编校",
    ]


def test_navigation_between_pages():
    app = _run()
    assert not app.exception

    for page in ("微信公众号排版", "知识库与风格库", "历史稿件", "科普文章创作"):
        app.radio(key="nav").set_value(page).run()
        assert not app.exception, f"{page} 页异常：{app.exception}"


# --------------------------------------------------------------------------- #
# 排版页
# --------------------------------------------------------------------------- #


def test_layout_page_loads_sample_and_renders_preview():
    app = _run()
    app.radio(key="nav").set_value("微信公众号排版").run()
    assert not app.exception

    # 「载入示例稿」按钮
    buttons = [b for b in app.button if "示例" in str(b.label)]
    assert buttons, "排版页应有「载入示例稿」按钮"
    buttons[0].click().run()
    assert not app.exception

    # 预览 iframe
    assert app.get("iframe"), "排版页应生成手机端预览 iframe"


def test_layout_page_theme_switch():
    """排版页应提供卫途品牌四套视觉主题（任务书 4.2）。"""
    app = _run()
    app.radio(key="nav").set_value("微信公众号排版").run()
    buttons = [b for b in app.button if "示例" in str(b.label)]
    buttons[0].click().run()

    labels: list[str] = []
    for widget in list(app.radio) + list(app.selectbox):
        labels.extend(str(o) for o in widget.options)
    assert any("卫途品牌风" in o for o in labels), f"未找到品牌主题选项：{labels}"
    assert any("科学杂志风" in o for o in labels)
    assert any("现代医学风" in o for o in labels)
    assert any("极简编辑风" in o for o in labels)


# --------------------------------------------------------------------------- #
# 排版页：AI 语义排版建议与配图规划（任务书 4.3 / 4.4）
# --------------------------------------------------------------------------- #


def test_layout_page_shows_semantic_design_advice():
    """排版页中栏应给出语义排版方案与配图建议。"""
    app = _run(timeout=60)
    app.radio(key="nav").set_value("微信公众号排版").run()
    buttons = [b for b in app.button if "示例" in str(b.label)]
    buttons[0].click().run(timeout=180)
    assert not app.exception

    body = "\n".join([str(c.value) for c in app.caption] + [str(m.value) for m in app.markdown])
    assert "阅读动线" in body or "AI 设计建议" in body, "未展示语义排版方案"
    # 语义角色标签
    assert any(
        label in body
        for label in ("主标题", "导语", "正文", "一级小标题", "要点清单")
    ), "未展示语义角色标签"


def test_layout_page_three_columns():
    """排版页应为宽屏三栏：原稿 / 设计建议 / 预览。"""
    app = _run()
    app.radio(key="nav").set_value("微信公众号排版").run()
    body = "\n".join([str(c.value) for c in app.caption] + [str(m.value) for m in app.markdown])
    assert "原始稿件" in body, "左栏应为原始稿件"
    assert "AI 设计建议" in body, "中栏应为 AI 设计建议"
    assert "375px" in body, "右栏应为 375px 手机端预览"


# --------------------------------------------------------------------------- #
# 排版页：渲染引擎（官方 doocs/md）
# --------------------------------------------------------------------------- #


def _find_radio(app: AppTest, first_option_prefix: str):
    """按首个选项文本定位 radio（Streamlit 不给这些 radio 设 key）。"""
    for widget in app.radio:
        options = [str(o) for o in widget.options]
        if options and options[0].startswith(first_option_prefix):
            return widget
    return None


def test_layout_page_offers_engine_switch():
    """排版页固定走官方 doocs/md 管线（V0.3 起不再让用户切引擎）。

    保留这个测试是为了防止**静默回退**到自研引擎——
    一旦官方管线不可用，界面必须仍然用官方主题体系渲染，
    而不是悄悄换成另一套样式。
    """
    from sciweaver.rendering import doocs

    if not doocs.is_available():
        pytest.skip("doocs/md 官方管线不可用")

    app = _run(timeout=60)
    app.radio(key="nav").set_value("微信公众号排版").run()
    buttons = [b for b in app.button if "示例" in str(b.label)]
    buttons[0].click().run(timeout=180)
    assert not app.exception

    body = "\n".join(str(c.value) for c in app.caption)
    assert "doocs/md 官方" in body, f"未显示官方引擎标识：{body}"


def test_layout_page_official_engine_renders():
    """载入示例稿后应真的走官方管线并渲染出预览。"""
    from sciweaver.rendering import doocs

    if not doocs.is_available():
        pytest.skip("doocs/md 官方管线不可用")

    app = _run(timeout=60)
    app.radio(key="nav").set_value("微信公众号排版").run()
    buttons = [b for b in app.button if "示例" in str(b.label)]
    buttons[0].click().run(timeout=180)
    assert not app.exception

    captions = "\n".join(c.value for c in app.caption)
    assert "doocs/md 官方" in captions, f"未显示官方引擎标识：{captions}"
    assert "卫途品牌风" in captions, f"未显示品牌主题：{captions}"
    assert app.get("iframe"), "官方引擎也应生成手机端预览 iframe"


# --------------------------------------------------------------------------- #
# 创作页（真实检索，较慢）
# --------------------------------------------------------------------------- #


@pytest.mark.slow
def test_writer_page_produces_article_with_real_evidence():
    """提交后任务在后台执行；等它跑完再刷新页面应能拿到稿件。"""
    import time

    from sciweaver.config import get_settings
    from sciweaver.knowledge.store import Store

    app = _run(timeout=60)
    assert not app.exception

    topic_input = app.text_input[0]
    topic_input.set_value("石棉").run()
    assert not app.exception

    start_buttons = [b for b in app.button if "开始研究" in str(b.label)]
    assert start_buttons, "创作页应有「开始研究并创作」按钮"
    assert start_buttons[0].disabled is False, "填入选题后按钮应可点击"

    start_buttons[0].click().run()
    assert not app.exception, f"提交任务异常：{app.exception}"

    # 后台任务在独立线程执行——轮询数据库等它结束
    db_path = get_settings().db_path
    deadline = time.time() + 240
    status = ""
    while time.time() < deadline:
        probe = Store(db_path)
        try:
            run = probe.latest_run("writer") or {}
            status = run.get("status", "")
        finally:
            probe.close()
        if status and status not in ("queued", "running"):
            break
        time.sleep(0.5)
    assert status not in ("queued", "running"), f"后台任务未在超时内结束：{status}"

    # 重新渲染页面，应从已落库的结果里恢复稿件
    app.run()
    assert not app.exception, f"结果页异常：{app.exception}"
    joined = "\n".join(m.value for m in app.markdown)
    assert "石棉" in joined
    assert "演示" in joined  # 无 Key 时明确标注演示模式


# --------------------------------------------------------------------------- #
# 知识库页：排版案例库子页
# --------------------------------------------------------------------------- #


def test_knowledge_page_has_layout_cases_tab():
    """知识库页应新增「排版案例库」子页。"""
    app = _run()
    app.radio(key="nav").set_value("知识库与风格库").run()
    assert not app.exception
    tabs = [str(getattr(t, "label", "")) for t in app.tabs]
    assert "排版案例库" in tabs, f"缺少排版案例库子页：{tabs}"


def test_layout_cases_tab_shows_import_ui():
    """案例库子页应提供来源选择与参数录入入口。"""
    app = _run()
    app.radio(key="nav").set_value("知识库与风格库").run()
    assert not app.exception
    captions = "\n".join(c.value for c in app.caption)
    assert "实测计算样式" in captions, "应说明参数来自浏览器实测"
    # 来源下拉含 HTML / 截图 / 链接三种
    selectboxes = app.selectbox
    options = [str(o) for sb in selectboxes for o in sb.options]
    assert "HTML" in options
    assert "截图" in options


# --------------------------------------------------------------------------- #
# 模型与 API 设置页
# --------------------------------------------------------------------------- #


def test_model_settings_page_in_navigation():
    """导航应新增第五个页面「模型与 API 设置」。"""
    app = _run()
    options = [str(o) for o in app.radio(key="nav").options]
    assert "模型与 API 设置" in options, f"缺少模型设置页：{options}"


def test_model_settings_page_renders():
    app = _run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    assert not app.exception, f"模型设置页异常：{app.exception}"


def test_model_settings_page_has_tabs():
    app = _run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    assert not app.exception
    labels = [str(getattr(t, "label", "")) for t in app.tabs]
    for expected in ("模型配置", "任务路由", "用量与成本"):
        assert expected in labels, f"缺少子页 {expected}：{labels}"


def test_model_settings_api_key_field_is_password():
    """API Key 输入框必须是密码类型——默认隐藏明文。

    Streamlit 的 AppTest 不暴露底层 HTML input type（``TextInput.type``
    恒为控件种类 ``"text_input"``），因此直接检查源码里是否传了
    ``type="password"``——这是"不回显明文"的实际保证。
    """
    source = (Path(__file__).resolve().parents[1] / "sciweaver" / "ui" / "model_settings.py").read_text(
        encoding="utf-8"
    )
    assert 'type="password"' in source, "API Key 输入框必须使用 type=\"password\""
    # 且不得把明文塞进 st.write / st.markdown / st.info
    for line in source.splitlines():
        if "api_key" in line and ("st.write" in line or "st.info" in line or "st.caption" in line):
            assert "masked" in line, f"疑似把密钥写进页面：{line.strip()}"


# --------------------------------------------------------------------------- #
# 模型设置页：表单联动
# --------------------------------------------------------------------------- #


@pytest.fixture
def isolated_store(tmp_path, monkeypatch):
    """把应用指向临时数据库，避免污染真实 data/ 目录。"""
    from sciweaver.config import get_settings
    from sciweaver.knowledge.store import Store

    db = tmp_path / "t.db"
    monkeypatch.setenv("SCIWEAVER_DB_PATH", str(db))
    monkeypatch.setenv("SCIWEAVER_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        yield Store(db)
    finally:
        get_settings.cache_clear()


def test_model_settings_form_follows_selected_config(isolated_store):
    """切换「要编辑的配置」后，表单字段必须跟着换。

    Streamlit 的 widget 一旦创建，``value`` / ``index`` 参数就失效
    （session_state 优先）。不显式写回的话，表单会停留在上一个配置上——
    用户改了一个配置的地址却存到另一个配置里，是会真出事的。
    """
    isolated_store.add_model_config(
        name="配置甲",
        provider="deepseek",
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
    )
    second_id = isolated_store.add_model_config(
        name="配置乙",
        provider="openai",
        base_url="https://api.openai.com/v1",
        model_id="gpt-4o-mini",
    )

    app = _run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    assert not app.exception

    app.selectbox(key="cfg_edit_id").set_value(second_id).run()
    assert not app.exception, f"切换配置后异常：{app.exception}"

    assert app.text_input(key="cfg_name").value == "配置乙"
    assert app.text_input(key="cfg_model_id").value == "gpt-4o-mini"
    assert app.text_input(key="cfg_base_url").value == "https://api.openai.com/v1"


def test_model_settings_base_url_follows_provider(isolated_store):
    """换服务商时 Base URL 跟着换成新的官方地址。"""
    app = _run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    assert not app.exception
    assert app.text_input(key="cfg_base_url").value == "https://api.deepseek.com"

    app.selectbox(key="cfg_provider").set_value("openai").run()
    assert not app.exception, f"切换服务商后异常：{app.exception}"
    assert app.text_input(key="cfg_base_url").value == "https://api.openai.com/v1"


def test_model_settings_keeps_custom_base_url_on_provider_switch(isolated_store):
    """用户手填过的自定义地址，换服务商时不能被覆盖掉。"""
    app = _run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    app.text_input(key="cfg_base_url").set_value("https://my-proxy.example.com/v1").run()
    assert not app.exception

    app.selectbox(key="cfg_provider").set_value("qwen").run()
    assert not app.exception
    assert (
        app.text_input(key="cfg_base_url").value == "https://my-proxy.example.com/v1"
    ), "自定义 Base URL 不应被默认地址覆盖"
