"""浏览器实测样式提取的测试。

覆盖任务书要求的关键点：

* 官方 CSS 与自定义 CSS 的覆盖关系（h2 深绿底 vs 透明底 + 左竖线）；
* ``border: none`` 后接 ``border-left`` 是否正确；
* ``!important`` 是否正确生效；
* 样式继承是否正确；
* 媒体查询是否按视口宽度分别生效；
* 未出现的元素是否被错误推断。

**需要真实浏览器**：标记为 ``slow``，用 ``-m "not slow"`` 可跳过。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sciweaver.agents.layout_cases import (
    PARAM_FIELDS,
    SOURCE_BROWSER,
    SOURCE_MANUAL,
    LayoutCaseAgent,
)
from sciweaver.rendering.browser_styles import (
    ProbeResult,
    _rgb_to_hex,
    describe_heading,
    describe_quote,
    params_from_probe,
    probe_html_styles,
)

pytestmark = pytest.mark.slow

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "data" / "exports" / "web_editor"


# --------------------------------------------------------------------------- #
# 纯函数测试（不需要浏览器）
# --------------------------------------------------------------------------- #


def test_rgb_to_hex_handles_transparent():
    assert _rgb_to_hex("rgb(40, 89, 75)") == "#28594B"
    assert _rgb_to_hex("rgba(0, 0, 0, 0)") == ""
    assert _rgb_to_hex("transparent") == ""
    assert _rgb_to_hex("#ABCDEF") == "#ABCDEF"
    assert _rgb_to_hex("") == ""


def test_describe_heading_detects_traits():
    styles = {
        "borderBottom": "1px solid rgb(0, 0, 0)",
        "borderLeft": "0px none rgb(0, 0, 0)",
        "borderRadius": "0px",
        "backgroundColor": "rgba(0, 0, 0, 0)",
        "textAlign": "left",
    }
    assert "下划线" in describe_heading(styles)
    assert "左竖线" not in describe_heading(styles)


def test_describe_quote_distinguishes_radius():
    with_radius = {
        "backgroundColor": "rgb(245, 246, 245)",
        "borderLeft": "3px solid rgb(227, 230, 229)",
        "borderRadius": "6px",
    }
    without_radius = dict(with_radius, borderRadius="0px")
    assert "圆角" in describe_quote(with_radius)
    assert "圆角" not in describe_quote(without_radius)


def test_params_from_probe_skips_absent_elements():
    """未检测到的元素不产生参数——不做推断。"""
    result = ProbeResult(ok=True, engine="test")
    result.viewports[375] = {
        "h2": {"detected": True, "count": 1, "styles": {
            "color": "rgb(40, 89, 75)",
            "backgroundColor": "rgba(0, 0, 0, 0)",
            "borderLeft": "3px solid rgb(40, 89, 75)",
            "borderBottom": "0px none rgb(0, 0, 0)",
            "borderRadius": "0px",
            "textAlign": "left",
        }},
        "p": {"detected": True, "count": 2, "styles": {
            "fontSize": "16px",
            "lineHeight": "29.6px",
            "letterSpacing": "0.8px",
            "marginTop": "18px",
            "marginBottom": "18px",
        }},
        # img 存在但未检测到（该页无图）
        "img": {"detected": False, "count": 0, "styles": {}},
    }
    params = params_from_probe(result, 375)
    assert params["primary_color"] == "#28594B"
    assert params["body_font_size"] == "16px"
    assert params["paragraph_gap"] == "18px"
    # img 未检测到 → 不产生 image_layout
    assert "image_layout" not in params
    # 未设置引用样式 → 不产生 quote_style
    assert "quote_style" not in params


# --------------------------------------------------------------------------- #
# 浏览器实测测试
# --------------------------------------------------------------------------- #


def _probe(html: str, viewports):
    return probe_html_styles(html, viewports=viewports)


def test_official_css_overridden_by_custom_css():
    """官方 h2 深绿底被自定义 .container h2 覆盖为透明底 + 左竖线。

    这是任务书要求重点验证的一条：正则扫描会看到官方底板的
    ``background: #28594B``，只有浏览器才知道最终是透明。
    """
    html = """
    <html><head><style>
      h2 { background: #28594B; color: #fff; display: table; }
      .container h2 { background: transparent; border-left: 3px solid #28594B; }
    </style></head>
    <body><section class="container"><h2>标题</h2></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    styles = result.styles(375, "h2")
    # 自定义生效：透明底 + 左竖线
    assert styles["backgroundColor"] == "rgba(0, 0, 0, 0)"
    assert "3px solid" in styles["borderLeft"]
    # 官方未被覆盖的部分仍在（color）
    assert styles["color"] == "rgb(255, 255, 255)"


def test_border_none_then_border_left():
    """``border: none`` 之后接 ``border-left`` —— 只有左边有竖线。"""
    html = """
    <html><head><style>
      .container h2 { border: none; }
      .container h2 { border-left: 3px solid #28594B; }
    </style></head>
    <body><section class="container"><h2>标题</h2></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    styles = result.styles(375, "h2")
    assert "3px solid" in styles["borderLeft"]
    assert styles["borderBottom"].startswith("0px")
    assert styles["borderRight"].startswith("0px")


def test_important_wins():
    """``!important`` 正确生效。"""
    html = """
    <html><head><style>
      .container p { color: #111111; }
      .container p { color: #222222 !important; }
    </style></head>
    <body><section class="container"><p>正文</p></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    assert result.styles(375, "p")["color"] == "rgb(34, 34, 34)"


def test_inheritance_applies():
    """继承正确：p 未设 color 时继承 .container 的 color。"""
    html = """
    <html><head><style>
      .container { color: #123456; font-size: 20px; }
      .container p { margin: 0; }
    </style></head>
    <body><section class="container"><p>正文</p></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    styles = result.styles(375, "p")
    assert styles["color"] == "rgb(18, 52, 86)"
    assert styles["fontSize"] == "20px"


def test_media_query_responds_to_viewport():
    """媒体查询按视口宽度分别生效——两个尺寸结果不同。"""
    html = """
    <html><head><style>
      .container p { font-size: 16px; }
      @media (min-width: 1024px) {
        .container p { font-size: 20px; }
      }
    </style></head>
    <body><section class="container"><p>正文</p></section></body></html>
    """
    result = _probe(html, [375, 1440])
    assert result.ok, result.error
    assert result.styles(375, "p")["fontSize"] == "16px"
    assert result.styles(1440, "p")["fontSize"] == "20px"
    # 两个视口的结果分别保存，不合并
    params_mobile = params_from_probe(result, 375)
    params_desktop = params_from_probe(result, 1440)
    assert params_mobile["body_font_size"] == "16px"
    assert params_desktop["body_font_size"] == "20px"


def test_absent_elements_not_inferred():
    """页面里没有的元素标记为未检测，不产生样式。"""
    html = """
    <html><head><style>p { font-size: 16px; }</style></head>
    <body><p>只有段落</p></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    for key in ("img", "figure", "figcaption", "table", "blockquote", "pre"):
        entry = result.element(375, key)
        assert entry["detected"] is False
        assert entry["styles"] == {}


def test_scripts_are_not_executed():
    """安全：导入的 HTML 里的脚本不得执行。"""
    html = """
    <html><head><script>window.__pwned = 1;</script></head>
    <body><section class="container"><p>正文</p></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    # 探针本身没报脚本错误，说明页面脚本被禁用
    assert result.styles(375, "p")["fontSize"] == "16px"


def test_external_styles_marked_incomplete():
    """外部样式被拦截 → 结果标记为不完整，不当作已验证。"""
    html = """
    <html><head>
      <link rel="stylesheet" href="https://example.com/theme.css">
      <style>.container p { font-size: 16px; }</style>
    </head>
    <body><section class="container"><p>正文</p></section></body></html>
    """
    result = _probe(html, [375])
    assert result.ok, result.error
    assert result.is_complete is False
    assert result.missing_external_styles.get(375)


# --------------------------------------------------------------------------- #
# 四套卫途主题
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "theme,primary,gap",
    [
        ("weitu", "#28594B", "18px"),
        ("magazine", "#1F3A34", "20px"),
        ("medical", "#2F5F6B", "16px"),
        ("minimal_editor", "#1A1A1A", "22px"),
    ],
)
def test_four_brand_themes_extract_correctly(theme, primary, gap):
    """四套卫途主题的实测结果与主题配置一致。"""
    path = EXPORT_DIR / f"brand_{theme}.html"
    if not path.exists():
        pytest.skip(f"缺少渲染产物：{path}")
    html = path.read_text(encoding="utf-8")
    result = _probe(html, [375, 1440])
    assert result.ok, result.error
    params = params_from_probe(result, 375)
    assert params["primary_color"] == primary
    assert params["paragraph_gap"] == gap
    assert params["body_font_size"] == "16px"


def test_weitu_h2_is_transparent_with_green_left_border():
    """卫途主题：h2 透明底 + 品牌绿左竖线（官方深绿底已被覆盖）。"""
    path = EXPORT_DIR / "brand_weitu.html"
    if not path.exists():
        pytest.skip(f"缺少渲染产物：{path}")
    html = path.read_text(encoding="utf-8")
    result = _probe(html, [375])
    assert result.ok, result.error
    styles = result.styles(375, "h2")
    assert styles["backgroundColor"] == "rgba(0, 0, 0, 0)"
    assert styles["borderLeft"] == "3px solid rgb(40, 89, 75)"


def test_agent_extract_from_html_marks_browser_source():
    """智能体入口：来源标记为 browser，手机与桌面分别保存。"""
    path = EXPORT_DIR / "brand_weitu.html"
    if not path.exists():
        pytest.skip(f"缺少渲染产物：{path}")
    agent = LayoutCaseAgent()
    draft = agent.extract_from_html(
        path.read_text(encoding="utf-8"), title="卫途主题案例"
    )
    assert draft.params_source == SOURCE_BROWSER
    assert draft.is_complete is True
    assert set(draft.viewport_params.keys()) == {375, 1440}
    assert draft.params["primary_color"] == "#28594B"
    assert draft.params["paragraph_gap"] == "18px"
    # 未出现的元素被标记
    assert draft.viewport_detected[375]["img"] is False
    assert draft.extracted_at > 0


def test_agent_falls_back_to_manual_when_browser_unavailable(monkeypatch):
    """浏览器不可用时如实标记 manual，不静默退回正则推断。"""
    import sciweaver.agents.layout_cases as lc

    monkeypatch.setattr(lc, "probe_html_styles", lambda *a, **k: ProbeResult(ok=False, error="模拟不可用"))
    agent = LayoutCaseAgent()
    draft = agent.extract_from_html("<html><body><p>x</p></body></html>", title="测试")
    assert draft.params_source == SOURCE_MANUAL
    assert draft.params == {}
    assert draft.is_complete is False
    assert any("浏览器实测不可用" in note for note in draft.notes)


def test_screenshot_case_stays_manual():
    """截图案例仍为人工录入，不冒充视觉分析。"""
    draft = LayoutCaseAgent().extract_from_screenshot(title="截图案例")
    assert draft.params_source == SOURCE_MANUAL
    assert any("人工录入" in note for note in draft.notes)
