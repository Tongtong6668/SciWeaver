"""排版主题定义。

三套主题（对应需求「学术科普 / 极简杂志 / 现代医学」）：

``academic`` 学术科普
    深绿主色，标题靠左侧竖条 + 字号拉开层次，引文用细色条。严谨、克制。
``minimal`` 极简杂志
    近黑单色，所有装饰归零，只用字号、字重与留白分层。适合观点型长文。
``modern`` 现代医学
    石青主色，标题下压一条细发丝线，表格为三线表。适合含数据与表格的专业内容。

明确排除的元素（贯穿全部主题）：
Emoji 装饰、彩色卡片、渐变、阴影、多余分割线、圆角气泡。

所有颜色为低饱和度，接近印刷品而非屏幕营销页。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

# --------------------------------------------------------------------------- #
# 字体栈
# --------------------------------------------------------------------------- #

#: 正文首选无衬线（微信客户端 iOS / Android 均有良好回退）
#: 注意：字体名必须用**单引号**——样式最终会被拼进双引号包裹的 style 属性，
#: 双引号会让属性提前闭合，整段样式失效。
FONT_SANS = (
    "-apple-system, BlinkMacSystemFont, 'Helvetica Neue', 'PingFang SC', "
    "'Hiragino Sans GB', 'Microsoft YaHei', 'Source Han Sans SC', "
    "'Noto Sans CJK SC', sans-serif"
)

#: 标题专用（略收紧字距，用于建立视觉层级）
FONT_HEADING = (
    "-apple-system, BlinkMacSystemFont, 'Helvetica Neue', 'PingFang SC', "
    "'Hiragino Sans GB', 'Source Han Sans SC', 'Noto Sans CJK SC', sans-serif"
)

#: 等宽（代码块 / 数值）
FONT_MONO = "'SFMono-Regular', Menlo, Consolas, 'Liberation Mono', 'Courier New', monospace"


@dataclass(frozen=True)
class Theme:
    """一套完整的排版 token。

    渲染引擎只读取本 dataclass，不含任何分支式魔法值。
    """

    key: str
    label: str
    description: str

    # 颜色
    primary: str
    text: str
    muted: str
    bg: str
    surface: str
    border: str
    border_strong: str
    code_bg: str
    code_text: str
    link: str

    # 字体与度量
    font_body: str = FONT_SANS
    font_heading: str = FONT_HEADING
    font_mono: str = FONT_MONO
    font_size: str = "16px"
    line_height: str = "1.9"
    letter_spacing: str = "0.03em"
    para_margin: str = "1.35em"

    # 标题处理策略：bar（左侧竖条）/ plain（纯字号）/ rule（下细线）
    heading_style: str = "bar"
    # 引文处理策略：bar / hairline / panel
    quote_style: str = "bar"
    # 表格策略：three_line（三线表）/ ruled（横线表）
    table_style: str = "three_line"
    # 列表符号样式
    list_marker: str = "disc"
    # 首段是否加粗（杂志感）
    lead_paragraph: bool = False

    h1_size: str = "22px"
    h2_size: str = "19px"
    h3_size: str = "17px"
    h4_size: str = "16px"

    extra: Dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------------ #
    def public_dict(self) -> Dict[str, str]:
        """给 UI 展示用的浅层信息。"""
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "primary": self.primary,
            "text": self.text,
            "bg": self.bg,
            "font_size": self.font_size,
            "line_height": self.line_height,
        }


THEMES: Dict[str, Theme] = {
    "academic": Theme(
        key="academic",
        label="学术科普",
        description="深绿主色，标题左侧细竖条，层级靠字号与留白拉开。适合含证据与引文的严谨科普。",
        primary="#2F5D50",
        text="#1F2624",
        muted="#5C6764",
        bg="#FFFFFF",
        surface="#F4F6F5",
        border="#E3E7E5",
        border_strong="#CBD3D0",
        code_bg="#F4F6F5",
        code_text="#33403C",
        link="#2F5D50",
        font_size="16px",
        line_height="1.9",
        letter_spacing="0.03em",
        para_margin="1.35em",
        heading_style="bar",
        quote_style="bar",
        table_style="three_line",
        list_marker="disc",
        h1_size="22px",
        h2_size="19px",
        h3_size="17px",
        h4_size="16px",
    ),
    "minimal": Theme(
        key="minimal",
        label="极简杂志",
        description="近黑单色，去掉一切色块与线条，仅以字号、字重与宽松留白分层。适合观点型长文。",
        primary="#1F2624",
        text="#1F2624",
        muted="#6B7472",
        bg="#FFFFFF",
        surface="#FAFAF9",
        border="#E8E9E7",
        border_strong="#D5D8D6",
        code_bg="#FAFAF9",
        code_text="#2B3230",
        link="#1F2624",
        font_size="17px",
        line_height="2.0",
        letter_spacing="0.015em",
        para_margin="1.55em",
        heading_style="plain",
        quote_style="hairline",
        table_style="ruled",
        list_marker="disc",
        lead_paragraph=True,
        h1_size="24px",
        h2_size="20px",
        h3_size="17px",
        h4_size="16px",
    ),
    "modern": Theme(
        key="modern",
        label="现代医学",
        description="石青主色，标题下压一条细发丝线，表格采用三线表。适合含数据、表格的专业向内容。",
        primary="#33605E",
        text="#20282A",
        muted="#5E6A6B",
        bg="#FFFFFF",
        surface="#F3F6F6",
        border="#E1E7E6",
        border_strong="#C7D2D0",
        code_bg="#F3F6F6",
        code_text="#2C3A39",
        link="#33605E",
        font_size="16px",
        line_height="1.85",
        letter_spacing="0.02em",
        para_margin="1.3em",
        heading_style="rule",
        quote_style="panel",
        table_style="three_line",
        list_marker="dash",
        h1_size="21px",
        h2_size="18px",
        h3_size="17px",
        h4_size="16px",
    ),
}

#: UI 下拉框顺序
THEME_ORDER: List[str] = ["academic", "minimal", "modern"]

DEFAULT_THEME = "academic"


def get_theme(key: str) -> Theme:
    """按 key 取主题；未知 key 回落到默认主题（不抛异常，保证 UI 不崩）。"""
    if not key:
        return THEMES[DEFAULT_THEME]
    return THEMES.get(str(key).strip().lower(), THEMES[DEFAULT_THEME])


def theme_options() -> List[Theme]:
    return [THEMES[key] for key in THEME_ORDER]
