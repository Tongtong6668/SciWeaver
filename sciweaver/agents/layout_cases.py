"""公众号排版案例库智能体侧。

对应任务书 4.1。

**参数从哪来——只有三种，都如实标记**

1. **浏览器实测**（``browser``）——把 HTML 交给 Chromium，
   用 ``getComputedStyle()`` 读出**真正生效**的计算样式。
   这是 HTML 案例的默认路径。官方主题底板与自定义样式同时存在于
   同一份 CSS 里，谁生效由层叠规则决定，正则扫不出来，只有浏览器算得准。
2. **人工录入**（``manual``）——截图案例与公众号链接案例的默认路径。
   没有视觉模型时**绝不**把人工配置冒充成 AI 视觉分析结果。
3. **渲染配置**（``rendered``）——从自家品牌主题的配置读参数，
   参数本来就在主题里，是确定性的。

**不做的事**

* 不批量抓取未授权文章；只支持用户自己发布的、已授权的、或本地稿件。
* 不把未加载的外部样式当成已验证的样式——外部样式被拦截时，
  提取结果标记为**不完整**。
* 浏览器不可用时**如实返回不可用**，不静默退回正则推断。

**多视口**

同一份 HTML 在手机端（375px）与桌面端（1440px）下样式可能不同
（媒体查询）。两个尺寸**分别保存**，不合并成一个值。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..llm.client import LLMClient, LLMError
from ..rendering.browser_styles import (
    CASE_SOURCE_LABELS,
    DEFAULT_VIEWPORTS,
    PROBE_TARGETS,
    SOURCE_BROWSER,
    SOURCE_MANUAL,
    SOURCE_MODEL,
    SOURCE_RENDERED,
    ProbeResult,
    detected_elements,
    params_from_probe,
    probe_html_styles,
)

#: 参数来源标记（与 rendering.browser_styles 一致）
__all__ = [
    "LayoutCaseAgent",
    "LayoutCaseDraft",
    "PARAM_FIELDS",
    "PARAM_LABELS",
    "PARAM_DEFAULTS",
    "SOURCE_MANUAL",
    "SOURCE_RENDERED",
    "SOURCE_MODEL",
    "SOURCE_BROWSER",
    "SOURCE_SCREENSHOT",
    "SOURCE_HTML",
    "SOURCE_MARKDOWN",
    "SOURCE_SELF_PUBLISHED",
    "SOURCE_LINK",
    "SOURCE_LABELS",
    "CASE_SOURCE_LABELS",
]

#: 案例来源类型
SOURCE_SCREENSHOT = "screenshot"
SOURCE_HTML = "html"
SOURCE_MARKDOWN = "markdown"
SOURCE_SELF_PUBLISHED = "self_published"
SOURCE_LINK = "link"

SOURCE_LABELS: Dict[str, str] = {
    SOURCE_MANUAL: "人工录入",
    SOURCE_RENDERED: "渲染配置",
    SOURCE_MODEL: "模型推断",
    SOURCE_BROWSER: "浏览器实测",
}

#: 排版参数的规范键（与视觉审美偏好的 PARAM_KEYS 对齐）
PARAM_FIELDS: List[str] = [
    "primary_color",
    "secondary_color",
    "body_font_size",
    "line_height",
    "letter_spacing",
    "paragraph_gap",
    "heading_levels",
    "image_layout",
    "quote_style",
    "caption_style",
]

PARAM_LABELS: Dict[str, str] = {
    "primary_color": "主色",
    "secondary_color": "辅助色",
    "body_font_size": "正文字号",
    "line_height": "行高",
    "letter_spacing": "字间距",
    "paragraph_gap": "段落间距",
    "heading_levels": "标题层级",
    "image_layout": "图片布局",
    "quote_style": "引用样式",
    "caption_style": "图注样式",
}

#: 排版参数默认值——手动录入时用
PARAM_DEFAULTS: Dict[str, str] = {
    "primary_color": "#28594B",
    "secondary_color": "#F5F6F5",
    "body_font_size": "16px",
    "line_height": "1.85",
    "letter_spacing": "0.05em",
    "paragraph_gap": "18px",
    "heading_levels": "H1 下划线 / H2 左竖线 / H3 字号",
    "image_layout": "正文居中，单图",
    "quote_style": "浅灰底 + 左侧竖线",
    "caption_style": "居中小字灰",
}


@dataclass
class LayoutCaseDraft:
    """一个待入库的排版案例。"""

    title: str
    source: str = SOURCE_HTML
    url: str = ""
    style_name: str = ""
    article_type: str = ""
    params: Dict[str, str] = field(default_factory=dict)
    rating: int = 0
    liked_reason: str = ""
    disliked_reason: str = ""
    asset_path: str = ""
    #: 参数从哪来——manual / rendered / model / browser
    params_source: str = SOURCE_MANUAL
    #: 提取过程中的说明（哪些参数没提取到、为什么）
    notes: List[str] = field(default_factory=list)
    #: 提取时的屏幕宽度 → 该视口下的参数（手机端与桌面端分别保存）
    viewport_params: Dict[int, Dict[str, str]] = field(default_factory=dict)
    #: 提取时的屏幕宽度 → 各元素是否存在
    viewport_detected: Dict[int, Dict[str, bool]] = field(default_factory=dict)
    #: 提取时间
    extracted_at: float = 0.0
    #: 提取是否完整（外部样式没加载全就是 False）
    is_complete: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "source": self.source,
            "source_label": CASE_SOURCE_LABELS.get(self.source, self.source),
            "url": self.url,
            "style_name": self.style_name,
            "article_type": self.article_type,
            "params": dict(self.params),
            "params_source": self.params_source,
            "params_source_label": SOURCE_LABELS.get(self.params_source, self.params_source),
            "rating": self.rating,
            "liked_reason": self.liked_reason,
            "disliked_reason": self.disliked_reason,
            "asset_path": self.asset_path,
            "notes": list(self.notes),
            "viewport_params": {str(k): dict(v) for k, v in self.viewport_params.items()},
            "viewport_detected": {str(k): dict(v) for k, v in self.viewport_detected.items()},
            "extracted_at": self.extracted_at,
            "is_complete": self.is_complete,
        }


class LayoutCaseAgent:
    """排版案例库智能体。

    HTML 案例走**浏览器实测**；截图与链接案例走**手动录入**。
    """

    def __init__(self, client: LLMClient | None = None) -> None:
        self.client = client

    @property
    def model_ready(self) -> bool:
        return self.client is not None and not getattr(self.client, "demo", False)

    # ------------------------------------------------------------------ #
    # HTML 案例：浏览器实测
    # ------------------------------------------------------------------ #

    def extract_from_html(
        self,
        html: str,
        *,
        title: str = "",
        source: str = SOURCE_HTML,
        url: str = "",
        viewports: Optional[List[int]] = None,
        timeout: float = 180.0,
    ) -> LayoutCaseDraft:
        """从 HTML 里提取排版参数——**用浏览器实测，不做正则推断**。

        参数
        ----
        html
            完整 HTML（含 ``<style>``）。
        viewports
            视口宽度列表，默认 ``[375, 1440]``。两个尺寸的结果**分别保存**。

        说明
        ----
        浏览器不可用时返回 ``params_source=manual`` 的空稿并写明原因，
        **不**退回正则推断出一份看起来像样的参数。
        """
        draft = LayoutCaseDraft(
            title=title or _extract_title(html),
            source=source,
            url=url,
            params={},
            params_source=SOURCE_MANUAL,
        )
        widths = list(viewports or DEFAULT_VIEWPORTS)

        result = probe_html_styles(html, viewports=widths, timeout=timeout)
        if not result.ok:
            draft.notes.append(f"浏览器实测不可用：{result.error}")
            draft.notes.append("参数需手动录入（未做任何正则推断，避免给出未经核实的样式）")
            draft.is_complete = False
            return draft

        import time

        draft.extracted_at = time.time()
        draft.params_source = SOURCE_BROWSER
        draft.notes.append(f"浏览器实测（{result.engine}），视口 {' / '.join(str(w) for w in widths)} px")

        for width in widths:
            params = params_from_probe(result, width)
            detected = detected_elements(result, width)
            if params:
                draft.viewport_params[width] = params
            draft.viewport_detected[width] = detected

        # 主参数取手机端——公众号以手机阅读为主；桌面端另存
        primary_width = widths[0] if widths else 375
        draft.params = dict(draft.viewport_params.get(primary_width, {}))

        missing = [PARAM_LABELS[f] for f in PARAM_FIELDS if not draft.params.get(f)]
        if missing:
            draft.notes.append(f"以下参数在 {primary_width}px 视口未能测得：{'、'.join(missing)}")

        for width, missing_styles in (result.missing_external_styles or {}).items():
            if missing_styles:
                draft.notes.append(
                    f"{width}px：{len(missing_styles)} 个外部样式表未能加载，该视口结果不完整"
                )

        draft.is_complete = result.is_complete
        if not result.is_complete:
            draft.notes.append("提取不完整：存在未加载的外部样式，未加载部分未计入")
        for warning in result.warnings:
            if warning not in draft.notes:
                draft.notes.append(warning)
        return draft

    def extract_from_html_probe(
        self,
        result: ProbeResult,
        *,
        title: str = "",
        source: str = SOURCE_HTML,
        url: str = "",
    ) -> LayoutCaseDraft:
        """从**已完成的浏览器探测结果**整理案例——供测试与批量复用。"""
        draft = LayoutCaseDraft(
            title=title,
            source=source,
            url=url,
            params={},
            params_source=SOURCE_MANUAL,
        )
        if not result.ok:
            draft.notes.append(f"浏览器实测不可用：{result.error}")
            draft.is_complete = False
            return draft
        import time

        draft.extracted_at = time.time()
        draft.params_source = SOURCE_BROWSER
        draft.notes.append(f"浏览器实测（{result.engine}）")
        widths = sorted(result.viewports)
        for width in widths:
            params = params_from_probe(result, width)
            if params:
                draft.viewport_params[width] = params
            draft.viewport_detected[width] = detected_elements(result, width)
        primary_width = widths[0] if widths else 375
        draft.params = dict(draft.viewport_params.get(primary_width, {}))
        draft.is_complete = result.is_complete
        if not result.is_complete:
            draft.notes.append("提取不完整：存在未加载的外部样式")
        return draft

    # ------------------------------------------------------------------ #
    # 截图 / 链接案例：手动录入
    # ------------------------------------------------------------------ #

    def extract_from_screenshot(
        self,
        *,
        title: str = "",
        asset_path: str = "",
        source: str = SOURCE_SCREENSHOT,
        url: str = "",
    ) -> LayoutCaseDraft:
        """截图案例——没有视觉模型时**必须手动录入**。

        绝不用"看图猜参数"冒充视觉分析：这里直接返回一份带默认值的草稿，
        并把 ``params_source`` 标成 ``manual``，在备注里写清楚原因。
        """
        draft = LayoutCaseDraft(
            title=title,
            source=source,
            url=url,
            asset_path=asset_path,
            params=dict(PARAM_DEFAULTS),
            params_source=SOURCE_MANUAL,
        )
        draft.notes.append("截图参数需人工录入（未配置视觉模型，不会自动分析截图）")
        return draft

    def extract_from_link(
        self, url: str, *, title: str = "", source: str = SOURCE_LINK
    ) -> LayoutCaseDraft:
        """公众号链接案例——只存标题与链接，参数手动补。

        不抓取正文，也不批量抓取；只登记用户自己提供的合法链接。
        """
        draft = LayoutCaseDraft(
            title=title or url,
            source=source,
            url=url,
            params=dict(PARAM_DEFAULTS),
            params_source=SOURCE_MANUAL,
        )
        draft.notes.append("链接案例仅登记标题与链接；排版参数需人工录入（不抓取他人正文）")
        return draft

    def extract_from_markdown_case(
        self,
        markdown: str,
        *,
        title: str = "",
        theme_key: str = "weitu",
        article_type: str = "",
    ) -> LayoutCaseDraft:
        """从"自己排过的 Markdown 案例"读参数——参数就来自主题配置。"""
        from ..rendering.brand_themes import get_brand_theme_with_overrides

        theme = get_brand_theme_with_overrides(theme_key)
        draft = LayoutCaseDraft(
            title=title or (markdown or "").splitlines()[0].strip().lstrip("# ").strip(),
            source=SOURCE_MARKDOWN,
            style_name=theme.label,
            article_type=article_type,
            params={
                "primary_color": theme.primary_color,
                "secondary_color": theme.surface_color,
                "body_font_size": theme.font_size,
                "line_height": theme.line_height,
                "letter_spacing": "0.05em",
                "paragraph_gap": theme.paragraph_spacing,
                "heading_levels": "H1 下划线 / H2 左竖线 / H3 字号",
                "image_layout": "正文居中，单图",
                "quote_style": "浅灰底 + 左侧竖线",
                "caption_style": "居中小字灰",
            },
            params_source=SOURCE_RENDERED,
        )
        draft.notes.append(f"参数来自品牌主题「{theme.label}」配置，非视觉分析结果")
        return draft

    # ------------------------------------------------------------------ #
    # 检索
    # ------------------------------------------------------------------ #

    def match_cases(
        self,
        cases: List[Dict[str, Any]],
        *,
        article_type: str = "",
        min_rating: int = 0,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """按文章类型与评分挑出可参考的案例。"""
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for case in cases:
            score = float(case.get("rating") or 0)
            if article_type and case.get("article_type") == article_type:
                score += 3
            if min_rating and score < min_rating:
                continue
            scored.append((score, case))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [case for _score, case in scored[:limit]]


# --------------------------------------------------------------------------- #
# 解析辅助
# --------------------------------------------------------------------------- #


def _extract_title(html: str) -> str:
    m = re.search(r"<title>(.*?)</title>", html or "", re.S | re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html or "", re.S | re.I)
    if m:
        return re.sub(r"<[^>]+>", "", m.group(1)).strip()
    return ""
