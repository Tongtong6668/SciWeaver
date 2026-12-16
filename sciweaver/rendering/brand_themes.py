"""卫途品牌视觉规范：四套可维护主题。

对应任务书 4.2。核心约束：

* **优先使用 doocs/md 官方主题及自定义样式能力**——不重新实现 Markdown 渲染引擎。
  官方 ``buildRenderedOutput()`` 原生接受 ``primaryColor`` / ``fontSize`` /
  ``lineHeight`` / ``blockSpacing`` / ``linkColor`` / ``blockquoteBackground``
  以及任意 ``customCSS``，卫途主题就是这些参数的组合。
* **参数是初值不是铁律**——每项都标注可调，用户在排版页改完会记入审美偏好库。
* **不修改 WEITU 正式网站代码**——本模块只产出公众号排版用的样式参数。
* **克制**：无 Emoji 装饰、无彩色卡片、无渐变、无阴影、无连续分割线。

选择器约定（踩过的坑，写在这里防止回退）
--------------------------------------------
官方 ``buildRenderedOutput()`` 产出的 HTML **不带 ``#output`` 包裹**，
正文根节点是 ``<section class="container">``；而 ``buildRenderedOutput()``
**不会**调用官方 Web 版的 ``wrapCSSWithScope()``，所以 ``customCSS``
是原样追加到主题 CSS 之后的裸选择器。

由此得出三条硬规则：

1. ``customCSS`` 一律用 ``.container`` 前缀——它比官方主题的裸元素选择器
   （``h2`` / ``p`` / ``blockquote``）权重更高，两条渲染路径都成立；
   官方 Web 预览路径会把它作用域化成 ``#output .container h2``，同样能匹配。
2. 官方主题给 ``h1/h2/h3`` 加了 ``display: table``、``background``、
   ``text-align: center``，给表格加了全框线——要恢复成"无彩色卡片 + 三线表"，
   必须**显式重置** ``display`` / ``background`` / ``border-*`` / ``border-radius``
   / ``box-shadow`` / ``text-shadow`` / ``text-align``，只写要改的属性不够。
3. 官方 ``blockSpacing`` 是**倍率**（0.75 / 0.9 / 1 / 1.15 / 1.35），
   不是像素值。传 ``"18px"`` 会让官方拼出 ``calc(1.5em * 18px)`` 这种
   非法 calc，浏览器会**整条丢弃**所有块间距声明。段落间距（18px）
   由本模块的 ``customCSS`` 显式控制，不走官方变量。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, List, Optional

#: 卫途品牌主色（任务书指定）
WEITU_PRIMARY = "#28594B"
#: 正文色（任务书指定）
WEITU_TEXT = "#333333"
#: 白底
WEITU_BG = "#FFFFFF"
#: 浅灰辅助区域
WEITU_SURFACE = "#F5F6F5"


# --------------------------------------------------------------------------- #
# CSS 模板
# --------------------------------------------------------------------------- #
#
# 占位符统一写成 ``{{token}}``，由 :meth:`BrandTheme.render_css` 替换。
# 好处：主色 / 正文色 / 段距只在 dataclass 里定义一份，
# 用户在排版页改了参数，CSS 与官方 CSS 变量同时跟着变。

#: 卫途品牌风——克制的层级：H1 细下划线、H2 左侧短竖线、H3 直接字号
_CSS_WEITU = """
.container {
  background: {{bg}};
}
.container h1 {
  display: block;
  font-size: 21px;
  font-weight: 600;
  letter-spacing: 0.02em;
  text-align: left;
  color: {{text}};
  background: transparent;
  padding: 0 0 8px 0;
  margin: 34px 0 22px;
  border: none;
  border-bottom: 1px solid {{rule}};
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h2 {
  display: block;
  font-size: 18px;
  font-weight: 600;
  text-align: left;
  color: {{primary}};
  background: transparent;
  padding: 0 0 0 10px;
  margin: 28px 0 14px;
  border: none;
  border-left: 3px solid {{primary}};
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h3 {
  display: block;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.5;
  text-align: left;
  color: {{muted}};
  background: transparent;
  padding: 0;
  margin: 22px 0 10px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h4 {
  display: block;
  font-size: 15px;
  font-weight: 600;
  text-align: left;
  color: {{muted}};
  background: transparent;
  margin: 18px 0 8px;
  border: none;
  padding: 0;
}
.container p {
  color: {{text}};
  font-size: {{font_size}};
  line-height: {{line_height}};
  letter-spacing: 0.05em;
  text-align: {{justify}};
  margin: {{para_spacing}} 0;
}
.container blockquote {
  margin: 20px 0;
  padding: 12px 16px;
  border: none;
  border-left: 3px solid {{rule}};
  border-radius: 0;
  background: {{surface}};
  color: {{muted}};
  font-style: normal;
  box-shadow: none;
}
.container blockquote > p {
  margin: 0;
  color: inherit;
  font-size: 15px;
  line-height: 1.8;
  letter-spacing: 0.04em;
}
.container ul,
.container ol {
  padding-left: 1.4em;
  margin: {{para_spacing}} 0;
  list-style: disc;
}
.container ol {
  list-style: decimal;
}
.container li {
  margin: 6px 0;
  padding-left: 0;
  color: {{text}};
}
.container table {
  width: 100%;
  margin: 20px 0;
  border-collapse: collapse;
  border: none;
  border-top: 1.5px solid {{primary}};
  border-bottom: 1.5px solid {{primary}};
  border-radius: 0;
  box-shadow: none;
  background: transparent;
  font-size: 14px;
}
.container table thead th {
  border: none;
  border-bottom: 1px solid {{primary}};
  background: transparent;
  color: {{primary}};
  font-weight: 600;
  text-align: left;
  padding: 8px 10px;
}
.container table tbody td {
  border: none;
  border-bottom: 1px solid {{rule}};
  padding: 8px 10px;
  color: {{text}};
}
.container table tbody tr:last-child td {
  border-bottom: none;
}
.container strong {
  color: {{primary}};
  font-weight: 600;
}
.container a {
  color: {{primary}};
  text-decoration: none;
}
.container hr {
  border: none;
  border-top: 1px solid {{rule}};
  height: 0;
  margin: 28px 0;
  background: transparent;
  transform: none;
}
.container img {
  border-radius: 2px;
  box-shadow: none;
  margin: 18px auto;
}
"""

#: 科学杂志风——居中标题 + 题下短线，正文两端对齐
_CSS_MAGAZINE = """
.container {
  background: {{bg}};
}
.container h1 {
  display: block;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: 0.01em;
  text-align: center;
  color: {{text}};
  background: transparent;
  padding: 0 0 12px 0;
  margin: 30px 0 30px;
  border: none;
  border-bottom: 1px solid {{rule}};
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h2 {
  display: block;
  font-size: 18px;
  font-weight: 700;
  text-align: center;
  color: {{primary}};
  background: transparent;
  padding: 0;
  margin: 34px 0 14px;
  border: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h2::after {
  content: "";
  display: block;
  width: 40px;
  margin: 10px auto 0;
  border-bottom: 2px solid {{primary}};
}
.container h3 {
  display: block;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.5;
  text-align: center;
  color: {{muted}};
  background: transparent;
  padding: 0;
  margin: 22px 0 10px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h4 {
  display: block;
  font-size: 15px;
  font-weight: 600;
  text-align: center;
  color: {{muted}};
  background: transparent;
  margin: 18px 0 8px;
  border: none;
  padding: 0;
}
.container p {
  color: {{text}};
  font-size: {{font_size}};
  line-height: {{line_height}};
  letter-spacing: 0.05em;
  text-align: {{justify}};
  margin: {{para_spacing}} 0;
}
.container blockquote {
  margin: 22px 0;
  padding: 4px 16px;
  border: none;
  border-left: 1px solid {{rule}};
  border-radius: 0;
  background: transparent;
  color: {{muted}};
  font-style: normal;
  box-shadow: none;
}
.container blockquote > p {
  margin: 0;
  color: inherit;
  font-size: 15px;
  line-height: 1.8;
  letter-spacing: 0.04em;
}
.container ul,
.container ol {
  padding-left: 1.4em;
  margin: {{para_spacing}} 0;
  list-style: disc;
}
.container ol {
  list-style: decimal;
}
.container li {
  margin: 6px 0;
  padding-left: 0;
  color: {{text}};
}
.container table {
  width: 100%;
  margin: 20px 0;
  border-collapse: collapse;
  border: none;
  border-top: 1.5px solid {{primary}};
  border-bottom: 1.5px solid {{primary}};
  border-radius: 0;
  box-shadow: none;
  background: transparent;
  font-size: 14px;
}
.container table thead th {
  border: none;
  border-bottom: 1px solid {{primary}};
  background: transparent;
  color: {{primary}};
  font-weight: 600;
  text-align: center;
  padding: 8px 10px;
}
.container table tbody td {
  border: none;
  border-bottom: 1px solid {{rule}};
  padding: 8px 10px;
  color: {{text}};
}
.container table tbody tr:last-child td {
  border-bottom: none;
}
.container strong {
  color: {{primary}};
  font-weight: 700;
}
.container a {
  color: {{primary}};
  text-decoration: none;
}
.container hr {
  border: none;
  border-top: 1px solid {{rule}};
  height: 0;
  margin: 28px 0;
  background: transparent;
  transform: none;
}
.container img {
  border-radius: 2px;
  box-shadow: none;
  margin: 18px auto;
}
"""

#: 现代医学风——石青主色，标题下压细线，表格三线表
_CSS_MEDICAL = """
.container {
  background: {{bg}};
}
.container h1 {
  display: block;
  font-size: 21px;
  font-weight: 600;
  letter-spacing: 0.02em;
  text-align: left;
  color: {{text}};
  background: transparent;
  padding: 0 0 10px 0;
  margin: 30px 0 22px;
  border: none;
  border-bottom: 2px solid {{primary}};
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h2 {
  display: block;
  font-size: 17px;
  font-weight: 600;
  text-align: left;
  color: {{primary}};
  background: transparent;
  padding: 0;
  margin: 26px 0 12px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h3 {
  display: block;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.5;
  text-align: left;
  color: {{muted}};
  background: transparent;
  padding: 0;
  margin: 20px 0 10px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h4 {
  display: block;
  font-size: 15px;
  font-weight: 600;
  text-align: left;
  color: {{muted}};
  background: transparent;
  margin: 18px 0 8px;
  border: none;
  padding: 0;
}
.container p {
  color: {{text}};
  font-size: {{font_size}};
  line-height: {{line_height}};
  letter-spacing: 0.05em;
  text-align: {{justify}};
  margin: {{para_spacing}} 0;
}
.container blockquote {
  margin: 18px 0;
  padding: 12px 16px;
  border: none;
  border-left: 3px solid {{primary}};
  border-radius: 0;
  background: {{surface}};
  color: {{muted}};
  font-style: normal;
  box-shadow: none;
}
.container blockquote > p {
  margin: 0;
  color: inherit;
  font-size: 15px;
  line-height: 1.8;
  letter-spacing: 0.04em;
}
.container ul,
.container ol {
  padding-left: 1.4em;
  margin: {{para_spacing}} 0;
  list-style: disc;
}
.container ol {
  list-style: decimal;
}
.container li {
  margin: 6px 0;
  padding-left: 0;
  color: {{text}};
}
.container table {
  width: 100%;
  margin: 20px 0;
  border-collapse: collapse;
  border: none;
  border-top: 1.5px solid {{primary}};
  border-bottom: 1.5px solid {{primary}};
  border-radius: 0;
  box-shadow: none;
  background: transparent;
  font-size: 14px;
}
.container table thead th {
  border: none;
  border-bottom: 1px solid {{primary}};
  background: transparent;
  color: {{primary}};
  font-weight: 600;
  text-align: left;
  padding: 8px 10px;
}
.container table tbody td {
  border: none;
  border-bottom: 1px solid {{rule}};
  padding: 8px 10px;
  color: {{text}};
}
.container table tbody tr:last-child td {
  border-bottom: none;
}
.container strong {
  color: {{primary}};
  font-weight: 600;
}
.container a {
  color: {{primary}};
  text-decoration: none;
}
.container hr {
  border: none;
  border-top: 1px solid {{rule}};
  height: 0;
  margin: 28px 0;
  background: transparent;
  transform: none;
}
.container img {
  border-radius: 2px;
  box-shadow: none;
  margin: 18px auto;
}
"""

#: 极简编辑风——近黑单色，无色块无线条，只靠字号与留白分层
_CSS_MINIMAL_EDITOR = """
.container {
  background: {{bg}};
}
.container h1 {
  display: block;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: -0.01em;
  text-align: left;
  color: {{text}};
  background: transparent;
  padding: 0;
  margin: 30px 0 34px;
  border: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h2 {
  display: block;
  font-size: 19px;
  font-weight: 600;
  text-align: left;
  color: {{text}};
  background: transparent;
  padding: 0;
  margin: 38px 0 14px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h3 {
  display: block;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.5;
  text-align: left;
  color: {{muted}};
  background: transparent;
  padding: 0;
  margin: 24px 0 10px;
  border: none;
  border-left: none;
  border-radius: 0;
  box-shadow: none;
  text-shadow: none;
}
.container h4 {
  display: block;
  font-size: 15px;
  font-weight: 600;
  text-align: left;
  color: {{muted}};
  background: transparent;
  margin: 18px 0 8px;
  border: none;
  padding: 0;
}
.container p {
  color: {{text}};
  font-size: {{font_size}};
  line-height: {{line_height}};
  letter-spacing: 0.05em;
  text-align: {{justify}};
  margin: {{para_spacing}} 0;
}
.container blockquote {
  margin: 24px 0;
  padding: 2px 16px;
  border: none;
  border-left: 1px solid {{rule}};
  border-radius: 0;
  background: transparent;
  color: {{muted}};
  font-style: normal;
  box-shadow: none;
}
.container blockquote > p {
  margin: 0;
  color: inherit;
  font-size: 15px;
  line-height: 1.9;
  letter-spacing: 0.04em;
}
.container ul,
.container ol {
  padding-left: 1.4em;
  margin: {{para_spacing}} 0;
  list-style: disc;
}
.container ol {
  list-style: decimal;
}
.container li {
  margin: 6px 0;
  padding-left: 0;
  color: {{text}};
}
.container table {
  width: 100%;
  margin: 22px 0;
  border-collapse: collapse;
  border: none;
  border-radius: 0;
  box-shadow: none;
  background: transparent;
  font-size: 14px;
}
.container table thead th {
  border: none;
  border-bottom: 1px solid {{primary}};
  background: transparent;
  color: {{text}};
  font-weight: 600;
  text-align: left;
  padding: 8px 10px;
}
.container table tbody td {
  border: none;
  border-bottom: 1px solid {{rule}};
  padding: 8px 10px;
  color: {{text}};
}
.container table tbody tr:last-child td {
  border-bottom: none;
}
.container strong {
  color: {{text}};
  font-weight: 700;
}
.container a {
  color: {{text}};
  text-decoration: underline;
}
.container hr {
  border: none;
  border-top: 1px solid {{rule}};
  height: 0;
  margin: 30px 0;
  background: transparent;
  transform: none;
}
.container img {
  border-radius: 0;
  box-shadow: none;
  margin: 18px auto;
}
"""


@dataclass(frozen=True)
class BrandTheme:
    """一套品牌主题的渲染参数。

    字段分三组：

    * **官方 CSS 变量**——直接对应官方 ``RenderMarkdownInput``，
      由 :meth:`to_render_options` 交给官方渲染引擎。
    * **品牌色板**——只存在于 ``customCSS`` 里，通过占位符注入。
    * **本模块自己控制的排版量**——段落间距、对齐方式等。
    """

    key: str
    label: str
    description: str
    #: 官方主题底板（default / grace / simple）
    base_theme: str = "default"

    # -- 官方 CSS 变量 ------------------------------------------------- #
    primary_color: str = WEITU_PRIMARY
    link_color: str = ""
    font_family: str = ""
    font_size: str = "16px"
    line_height: str = "1.85"
    #: 官方块间距**倍率**（0.75 / 0.9 / 1 / 1.15 / 1.35），不是像素值
    block_spacing: str = "1"
    blockquote_background: str = ""
    is_use_indent: bool = False
    is_use_justify: bool = True

    # -- 品牌色板（只进 customCSS） ------------------------------------ #
    text_color: str = WEITU_TEXT
    muted_color: str = "#4A5551"
    surface_color: str = WEITU_SURFACE
    rule_color: str = "#E3E6E5"
    bg_color: str = WEITU_BG

    # -- 本模块控制的排版量 -------------------------------------------- #
    #: 段落间距（像素）——官方 blockSpacing 是倍率，这里才是真正的段距
    paragraph_spacing: str = "18px"

    # -- 补充样式模板 --------------------------------------------------- #
    css_template: str = ""
    #: 参数说明——供 UI 展示"这些是可以调的"
    adjustable: Dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------------ #

    @property
    def justify(self) -> str:
        return "justify" if self.is_use_justify else "left"

    def tokens(self) -> Dict[str, str]:
        """CSS 模板占位符 → 实际值。"""
        return {
            "primary": self.primary_color,
            "text": self.text_color,
            "muted": self.muted_color,
            "surface": self.surface_color,
            "rule": self.rule_color,
            "bg": self.bg_color,
            "font_size": self.font_size,
            "line_height": self.line_height,
            "para_spacing": self.paragraph_spacing,
            "justify": self.justify,
        }

    def render_css(self) -> str:
        """渲染出最终 ``customCSS``。"""
        css = self.css_template
        for name, value in self.tokens().items():
            css = css.replace("{{" + name + "}}", value)
        return css.strip()

    def to_render_options(self) -> Dict[str, object]:
        """转成桥接脚本的入参。"""
        options: Dict[str, object] = {
            "theme": self.base_theme,
            "primaryColor": self.primary_color,
            "fontSize": self.font_size,
            "lineHeight": self.line_height,
            "blockSpacing": self.block_spacing,
            "isUseIndent": self.is_use_indent,
            "isUseJustify": self.is_use_justify,
        }
        if self.link_color:
            options["linkColor"] = self.link_color
        if self.blockquote_background:
            options["blockquoteBackground"] = self.blockquote_background
        if self.font_family:
            options["fontFamily"] = self.font_family
        css = self.render_css()
        if css:
            options["customCSS"] = css
        return options

    def public_dict(self) -> Dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "primary_color": self.primary_color,
            "text_color": self.text_color,
            "font_size": self.font_size,
            "line_height": self.line_height,
            "paragraph_spacing": self.paragraph_spacing,
            "adjustable": self.adjustable,
        }


# --------------------------------------------------------------------------- #
# 主题定义
# --------------------------------------------------------------------------- #

BRAND_THEMES: Dict[str, BrandTheme] = {
    "weitu": BrandTheme(
        key="weitu",
        label="卫途品牌风",
        description=(
            "卫途品牌视觉规范：深绿 #28594B 主色、正文 #333333、白底、浅灰辅助区，"
            "16px 正文 / 1.85 行高 / 18px 段距。层级清晰克制，适合作为默认。"
        ),
        base_theme="default",
        primary_color=WEITU_PRIMARY,
        link_color="#28594B",
        font_size="16px",
        line_height="1.85",
        block_spacing="1",
        blockquote_background="#F5F6F5",
        is_use_justify=True,
        text_color=WEITU_TEXT,
        muted_color="#4A5551",
        surface_color=WEITU_SURFACE,
        rule_color="#E3E6E5",
        bg_color=WEITU_BG,
        paragraph_spacing="18px",
        css_template=_CSS_WEITU,
        adjustable={
            "primary_color": "主色（默认 #28594B）",
            "text_color": "正文色（默认 #333333）",
            "font_size": "正文字号（默认 16px）",
            "line_height": "行高（默认 1.85）",
            "paragraph_spacing": "段落间距（默认 18px）",
            "blockquote_background": "引用底色（默认 #F5F6F5）",
        },
    ),
    "magazine": BrandTheme(
        key="magazine",
        label="科学杂志风",
        description=(
            "标题居中、题下短线，正文两端对齐；适合长篇深度科普与专题稿。"
        ),
        base_theme="default",
        primary_color="#1F3A34",
        link_color="#1F3A34",
        font_size="16px",
        line_height="1.9",
        block_spacing="1",
        blockquote_background="transparent",
        is_use_justify=True,
        text_color="#2E2E2E",
        muted_color="#4A4A4A",
        surface_color="#F7F7F7",
        rule_color="#E4E4E4",
        bg_color=WEITU_BG,
        paragraph_spacing="20px",
        css_template=_CSS_MAGAZINE,
        adjustable={
            "primary_color": "主色（默认 #1F3A34）",
            "text_color": "正文色（默认 #2E2E2E）",
            "line_height": "行高（默认 1.9）",
            "paragraph_spacing": "段落间距（默认 20px）",
        },
    ),
    "medical": BrandTheme(
        key="medical",
        label="现代医学风",
        description=(
            "石青主色，标题下压细线，表格为三线表；适合含数据、表格与临床数据的专业内容。"
        ),
        base_theme="default",
        primary_color="#2F5F6B",
        link_color="#2F5F6B",
        font_size="16px",
        line_height="1.8",
        block_spacing="1",
        blockquote_background="#F2F6F7",
        is_use_justify=True,
        text_color="#333333",
        muted_color="#3D4C50",
        surface_color="#F2F6F7",
        rule_color="#E3E8E9",
        bg_color=WEITU_BG,
        paragraph_spacing="16px",
        css_template=_CSS_MEDICAL,
        adjustable={
            "primary_color": "主色（默认 #2F5F6B）",
            "text_color": "正文色（默认 #333333）",
            "font_size": "正文字号（默认 16px）",
            "paragraph_spacing": "段落间距（默认 16px）",
        },
    ),
    "minimal_editor": BrandTheme(
        key="minimal_editor",
        label="极简编辑风",
        description=(
            "近黑单色，无色块无线条，只靠字号与留白分层；适合观点型、访谈型短文。"
        ),
        base_theme="default",
        primary_color="#1A1A1A",
        link_color="#1A1A1A",
        font_size="16px",
        line_height="2.0",
        block_spacing="1",
        blockquote_background="transparent",
        is_use_justify=True,
        text_color="#1A1A1A",
        muted_color="#555555",
        surface_color="#FAFAFA",
        rule_color="#EDEDED",
        bg_color=WEITU_BG,
        paragraph_spacing="22px",
        css_template=_CSS_MINIMAL_EDITOR,
        adjustable={
            "primary_color": "主色（默认 #1A1A1A）",
            "text_color": "正文色（默认 #1A1A1A）",
            "line_height": "行高（默认 2.0）",
            "paragraph_spacing": "段落间距（默认 22px）",
        },
    ),
}

#: UI 展示顺序
BRAND_THEME_ORDER: List[str] = ["weitu", "magazine", "medical", "minimal_editor"]

DEFAULT_BRAND_THEME = "weitu"


def get_brand_theme(key: str) -> BrandTheme:
    """按 key 取品牌主题；未知 key 回落到卫途品牌风（不抛异常，保证 UI 不崩）。"""
    if not key:
        return BRAND_THEMES[DEFAULT_BRAND_THEME]
    return BRAND_THEMES.get(str(key).strip().lower(), BRAND_THEMES[DEFAULT_BRAND_THEME])


def get_brand_theme_with_overrides(
    key: str, overrides: Optional[Dict[str, object]] = None
) -> BrandTheme:
    """取主题并应用用户改动的参数。

    改的是 dataclass 字段本身，所以 ``customCSS`` 里的占位符也会跟着变——
    这正是"改主色，CSS 变量和自定义样式一起变"的关键。
    """
    theme = get_brand_theme(key)
    if not overrides:
        return theme
    known = {
        "primary_color",
        "link_color",
        "font_family",
        "font_size",
        "line_height",
        "block_spacing",
        "blockquote_background",
        "is_use_indent",
        "is_use_justify",
        "text_color",
        "muted_color",
        "surface_color",
        "rule_color",
        "bg_color",
        "paragraph_spacing",
        "base_theme",
    }
    patch = {
        k: v for k, v in overrides.items() if k in known and v not in (None, "")
    }
    if not patch:
        return theme
    return replace(theme, **patch)


def brand_theme_options() -> List[BrandTheme]:
    return [BRAND_THEMES[key] for key in BRAND_THEME_ORDER]


def brand_theme_to_dicts() -> List[Dict[str, object]]:
    """给 UI / JSON 用的主题清单。"""
    return [BRAND_THEMES[key].public_dict() for key in BRAND_THEME_ORDER]
