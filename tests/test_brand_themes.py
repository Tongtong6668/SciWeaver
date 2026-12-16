"""卫途品牌主题测试。

固化的都是**实测踩过的坑**，防止回退：

* customCSS 选择器必须带 ``.container`` 前缀——官方 ``buildRenderedOutput()``
  产出的 HTML 没有 ``#output`` 包裹，裸元素选择器权重不够。
* ``blockSpacing`` 必须是倍率，传像素会让官方拼出非法 ``calc()``。
* 官方给 ``h2`` 加了 ``display:table`` + 彩色底，主题必须显式重置，
  否则违反"减少视觉 AI 味"的要求。
* 表格必须是真三线表（无竖线、无背景），不是官方默认的全框线。
"""

from __future__ import annotations

import re

import pytest

from sciweaver.rendering import doocs
from sciweaver.rendering.brand_themes import (
    BRAND_THEME_ORDER,
    BRAND_THEMES,
    DEFAULT_BRAND_THEME,
    WEITU_PRIMARY,
    WEITU_TEXT,
    get_brand_theme,
    get_brand_theme_with_overrides,
)

SAMPLE = """# 标题

正文一段，包含**加粗**与`行内代码`。

## 二级标题

> 引用一段。

| 机构 | 定性 |
| --- | --- |
| IARC | 1 类致癌物 |

- 列表项一
- 列表项二
"""


# --------------------------------------------------------------------------- #
# 主题定义
# --------------------------------------------------------------------------- #


def test_four_themes_registered():
    assert BRAND_THEME_ORDER == ["weitu", "magazine", "medical", "minimal_editor"]
    assert set(BRAND_THEMES) == set(BRAND_THEME_ORDER)


def test_default_theme_is_weitu():
    assert DEFAULT_BRAND_THEME == "weitu"
    assert get_brand_theme("").key == "weitu"
    assert get_brand_theme("不存在的主题").key == "weitu"


def test_weitu_spec_matches_task_book():
    """任务书 4.2 指定的默认参数。"""
    theme = BRAND_THEMES["weitu"]
    assert theme.primary_color == WEITU_PRIMARY == "#28594B"
    assert theme.text_color == WEITU_TEXT == "#333333"
    assert theme.bg_color == "#FFFFFF"
    assert theme.surface_color == "#F5F6F5"
    assert theme.font_size == "16px"
    assert theme.line_height == "1.85"
    assert theme.paragraph_spacing == "18px"


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_block_spacing_is_multiplier_not_pixels(key):
    """官方 blockSpacing 是倍率——传 px 会让官方拼出非法 calc()。"""
    value = BRAND_THEMES[key].block_spacing
    assert re.fullmatch(r"\d+(\.\d+)?", value), f"{key} 的 blockSpacing 必须是倍率，实际 {value!r}"


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_css_uses_container_prefix(key):
    """customCSS 必须用 .container 前缀——裸元素选择器权重不够。"""
    css = BRAND_THEMES[key].render_css()
    assert ".container h2" in css
    assert ".container p" in css
    assert "#nice-body" not in css
    # 不得出现裸的顶层 h2（会被官方主题按顺序覆盖）
    assert not re.search(r"(?m)^\s*h[1-6]\s*\{", css)


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_css_resets_official_h2_color_block(key):
    """官方 h2 是 display:table + 彩色底——必须显式重置。"""
    css = BRAND_THEMES[key].render_css()
    h2 = re.search(r"\.container h2\s*\{([^}]*)\}", css).group(1)
    assert "display: block" in h2
    assert "background: transparent" in h2


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_css_has_no_emoji_gradient_or_shadow(key):
    """4.5 减少视觉 AI 味：禁渐变、阴影。"""
    css = BRAND_THEMES[key].render_css().lower()
    assert "gradient" not in css
    assert "box-shadow" not in css.replace("box-shadow: none", "")
    assert "text-shadow" not in css.replace("text-shadow: none", "")


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_table_is_three_line(key):
    """三线表：表头下边框 + 行下边框，无竖线、无背景。"""
    css = BRAND_THEMES[key].render_css()
    thead = re.search(r"\.container table thead th\s*\{([^}]*)\}", css).group(1)
    assert "background: transparent" in thead
    assert "border-left: none" in thead or "border: none" in thead
    assert "border-bottom" in thead


@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_render_css_no_unresolved_tokens(key):
    css = BRAND_THEMES[key].render_css()
    assert "{{" not in css and "}}" not in css


# --------------------------------------------------------------------------- #
# 参数覆盖
# --------------------------------------------------------------------------- #


def test_overrides_change_css_and_official_options():
    """改主色，CSS 占位符与官方 CSS 变量必须同步变。"""
    theme = get_brand_theme_with_overrides("weitu", {"primary_color": "#AA0000"})
    assert theme.primary_color == "#AA0000"
    assert "#AA0000" in theme.render_css()
    assert theme.to_render_options()["primaryColor"] == "#AA0000"


def test_overrides_ignore_unknown_and_empty():
    theme = get_brand_theme_with_overrides(
        "weitu", {"primary_color": "", "不存在的字段": "x"}
    )
    assert theme.primary_color == WEITU_PRIMARY


def test_overrides_can_change_paragraph_spacing():
    theme = get_brand_theme_with_overrides("weitu", {"paragraph_spacing": "30px"})
    assert "margin: 30px 0" in theme.render_css()


def test_to_render_options_shape():
    options = BRAND_THEMES["weitu"].to_render_options()
    assert options["theme"] == "default"
    assert options["primaryColor"] == "#28594B"
    assert options["fontSize"] == "16px"
    assert options["lineHeight"] == "1.85"
    assert options["blockSpacing"] == "1"
    assert options["isUseJustify"] is True
    assert "customCSS" in options
    assert "{{" not in options["customCSS"]


# --------------------------------------------------------------------------- #
# 端到端渲染（需要 Node + doocs/md 检出）
# --------------------------------------------------------------------------- #


def _official_available() -> bool:
    return doocs.is_available()


@pytest.mark.slow
@pytest.mark.skipif(not _official_available(), reason="doocs/md 官方管线不可用")
@pytest.mark.parametrize("key", BRAND_THEME_ORDER)
def test_render_brand_theme_end_to_end(key):
    result = doocs.render_brand_theme(SAMPLE, key, verify=True, timeout=120)
    assert result.ok, result.error
    assert not result.fallback
    assert result.theme == BRAND_THEMES[key].label
    # customCSS 必须真的进了产物
    assert ".container h2" in result.html
    # 正文不能丢
    assert "二级标题" in result.html


@pytest.mark.slow
@pytest.mark.skipif(not _official_available(), reason="doocs/md 官方管线不可用")
def test_render_brand_theme_no_invalid_calc():
    """blockSpacing 传倍率后，产物里不应出现非法 calc（em * px）。"""
    result = doocs.render_brand_theme(SAMPLE, "weitu", verify=True, timeout=120)
    assert result.ok, result.error
    bad = re.findall(r"calc\([^)]*em[^)]*\*[^)]*px[^)]*\)", result.html)
    assert not bad, f"产物里出现非法 calc：{bad[:3]}"
