"""视觉 AI 味审核与审美偏好学习。

对应任务书 4.5 / 4.6。

**4.5 减少视觉 AI 味**——不是靠删某些词，而是看**版面结构**本身
有没有"AI 生成排版"的典型特征：

===========================  ==========================================
要检出的特征                  为什么算 AI 味
===========================  ==========================================
大量 Emoji                   装饰性符号挤占注意力，与内容无关
每段都放进彩色卡片            把正文切碎，读起来像幻灯片不是文章
大量渐变                      廉价视觉噪声，且微信端渲染不稳定
不必要的边框                  线条堆叠后层级反而读不出来
每节强制相同编号              "一、二、三"式机械结构
随机加粗                      满篇加粗等于没有重点
连续装饰分割线                每节之间加横线，分割成碎片
过多强调色                    主色之外再堆颜色，层级失焦
信息密度过高                  一屏塞满，读者没有呼吸空间
内容很少却大量装饰            短文配大图大留白是凑篇幅
===========================  ==========================================

**4.6 审美偏好学习**——保存 AI 推荐的排版参数与用户最终选择的参数，
逐项对比出"用户改了什么"，按修改原因分桶，经用户确认后存入长期偏好库。

**核心纪律**：这里只**报告**问题，**不自动改样式**。
审美是用户的事；系统最多给出"你上次把主色从 A 调成了 B，这次要不要沿用"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .types import STATUS_NOT_RUN, STATUS_VERIFIED

# --------------------------------------------------------------------------- #
# 4.5 视觉 AI 味检测
# --------------------------------------------------------------------------- #

#: 检测项的严重级别
SEVERITY_HIGH = "high"
SEVERITY_MEDIUM = "medium"
SEVERITY_LOW = "low"

#: 检测项定义——(键, 标签, 严重级别, 修复方向)
CHECK_ITEMS: List[Tuple[str, str, str, str]] = [
    ("emoji_overuse", "Emoji 过多", SEVERITY_MEDIUM, "去掉装饰性 Emoji，或仅保留正文里有实义的一两个"),
    ("card_per_paragraph", "每段都放进彩色卡片", SEVERITY_HIGH, "只对结论段/风险提示做强调块，正文保持连续"),
    ("gradient_overuse", "渐变过多", SEVERITY_MEDIUM, "改用纯色块或细线分隔"),
    ("border_overuse", "不必要的边框", SEVERITY_MEDIUM, "去掉装饰边框，只保留标题层级线与表格三线"),
    ("uniform_numbering", "每节强制相同编号", SEVERITY_LOW, "去掉机械的「一二三」式编号，让标题自然分节"),
    ("bold_overuse", "加粗过多", SEVERITY_MEDIUM, "只保留关键概念的加粗，一屏不超过两三处"),
    ("divider_overuse", "连续装饰分割线", SEVERITY_MEDIUM, "删掉节间横线，靠段落间距与标题区分"),
    ("too_many_accents", "强调色过多", SEVERITY_MEDIUM, "主色之外最多再留一个辅助色"),
    ("density_too_high", "页面信息密度过高", SEVERITY_LOW, "增加段间距与留白，让读者有喘息"),
    ("content_too_thin", "内容少却大量装饰", SEVERITY_HIGH, "删掉装饰，把篇幅用在实质内容上"),
]

#: Emoji 字符范围（不含常用标点）
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF⬀-⯿]"
)

#: 装饰性分割线的 Markdown 写法
_DIVIDER_RE = re.compile(r"^\s*([-*_]\s*){3,}\s*$", re.M)

#: 机械编号的小标题
_NUMBERED_HEADING_RE = re.compile(r"^\s*#{2,4}\s*[（(]?[一二三四五六七八九十\d]+[）)、.．]\s*", re.M)

#: 加粗标记
_BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__")


@dataclass
class VisualIssue:
    """一条视觉问题。"""

    key: str
    label: str
    severity: str
    suggestion: str
    #: 命中的具体位置（行号或片段），便于定位
    locations: List[str] = field(default_factory=list)
    count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "severity": self.severity,
            "suggestion": self.suggestion,
            "locations": self.locations[:8],
            "count": self.count,
        }


@dataclass
class VisualAuditReport:
    """视觉审核报告。"""

    issues: List[VisualIssue] = field(default_factory=list)
    #: 统计量——供 UI 展示
    metrics: Dict[str, Any] = field(default_factory=dict)
    #: 总体评分 0~100（越高越干净）
    score: int = 100
    status: str = STATUS_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "issues": [i.to_dict() for i in self.issues],
            "metrics": self.metrics,
            "score": self.score,
            "status": self.status,
        }

    @property
    def high_severity(self) -> List[VisualIssue]:
        return [i for i in self.issues if i.severity == SEVERITY_HIGH]


class VisualAiTasteAuditor:
    """视觉 AI 味审核器（纯确定性，不依赖模型）。"""

    def audit(
        self,
        markdown: str,
        *,
        theme_css: str = "",
        paragraphs: Optional[List[str]] = None,
    ) -> VisualAuditReport:
        """审核一份稿件的视觉 AI 味。

        ``theme_css`` 是当前主题的 CSS——用来查渐变、边框、强调色等
        **样式层面**的问题；``paragraphs`` 是已解析的正文段落——
        用来查"每段都放进彩色卡片"这种需要结构信息才能判断的问题。
        """
        text = markdown or ""
        report = VisualAuditReport()
        lines = text.splitlines()

        # -- 统计量 ---------------------------------------------------- #
        emoji_hits = _EMOJI_RE.findall(text)
        bold_hits = _BOLD_RE.findall(text)
        dividers = _DIVIDER_RE.findall(text)
        numbered = _NUMBERED_HEADING_RE.findall(text)
        css = (theme_css or "").lower()
        gradients = css.count("gradient")
        borders = len(re.findall(r"border\s*:", css))

        para_list = paragraphs if paragraphs is not None else _split_paragraphs(text)
        para_count = len(para_list)
        char_count = len(_EMOJI_RE.sub("", text))

        report.metrics = {
            "emoji_count": len(emoji_hits),
            "bold_count": len(bold_hits),
            "divider_count": len(dividers),
            "numbered_heading_count": len(numbered),
            "gradient_count": gradients,
            "border_rule_count": borders,
            "paragraph_count": para_count,
            "char_count": char_count,
            "avg_paragraph_chars": int(char_count / para_count) if para_count else 0,
        }

        # -- 逐项检测 -------------------------------------------------- #
        checks = {
            "emoji_overuse": self._check_emoji(text, lines),
            "card_per_paragraph": self._check_card_per_paragraph(para_list, theme_css),
            "gradient_overuse": self._check_gradient(css, gradients),
            "border_overuse": self._check_border(borders, theme_css),
            "uniform_numbering": self._check_numbering(numbered, lines),
            "bold_overuse": self._check_bold(bold_hits, para_count),
            "divider_overuse": self._check_divider(dividers, lines),
            "too_many_accents": self._check_accents(theme_css),
            "density_too_high": self._check_density(report.metrics),
            "content_too_thin": self._check_thin(report.metrics),
        }

        for key, label, severity, suggestion in CHECK_ITEMS:
            hit = checks.get(key)
            if not hit:
                continue
            locations, count = hit
            # count 为 0 表示未命中——必须过滤掉，否则每条检查都会出现在报告里
            if count <= 0:
                continue
            report.issues.append(
                VisualIssue(
                    key=key,
                    label=label,
                    severity=severity,
                    suggestion=suggestion,
                    locations=locations,
                    count=count,
                )
            )

        report.score = self._score(report)
        return report

    # ------------------------------------------------------------------ #

    def _check_emoji(self, text: str, lines: List[str]) -> Tuple[List[str], int]:
        hits = _EMOJI_RE.findall(text)
        if len(hits) < 3:
            return [], 0
        locations = [
            f"第 {i + 1} 行：{line.strip()[:40]}"
            for i, line in enumerate(lines)
            if _EMOJI_RE.search(line)
        ]
        return locations, len(hits)

    def _check_card_per_paragraph(
        self, paragraphs: List[str], theme_css: str
    ) -> Tuple[List[str], int]:
        """每段都成卡片——需要主题里有"段落级背景块"才成立。"""
        css = (theme_css or "").lower()
        # 段落级底色 = p 或段落类规则里带 background
        para_has_bg = bool(
            re.search(r"\.container\s+p\s*\{[^}]*background\s*:\s*(?!transparent|inherit)", css)
            or re.search(r"\.card|paragraph-box|\.p-card", css)
        )
        if not para_has_bg:
            return [], 0
        if len(paragraphs) < 4:
            return [], 0
        return ["正文段落带背景块"], len(paragraphs)

    def _check_gradient(self, css: str, count: int) -> Tuple[List[str], int]:
        # 官方三套主题都不用渐变——正文样式里出现即为可疑
        real = len(re.findall(r"(?:linear|radial|conic)-gradient\s*\(", css))
        if real < 1:
            return [], 0
        return [f"CSS 中出现 {real} 处渐变"], real

    def _check_border(self, borders: int, theme_css: str) -> Tuple[List[str], int]:
        """正文块级元素的装饰边框。

        只算 `p` / `blockquote` / `li` 上**实际生效**的边框——
        `border: none` 是重置声明，不算；`border-left` 引用竖线是结构线，也不算。
        """
        css = theme_css or ""
        block_borders = 0
        for match in re.finditer(
            r"\.container\s+(p|blockquote|li)\s*\{([^}]*)\}", css, re.I
        ):
            body = match.group(2)
            # 拆成单条声明，逐条判断
            for decl in body.split(";"):
                decl = decl.strip()
                if not decl.startswith("border"):
                    continue
                prop, _, value = decl.partition(":")
                prop = prop.strip().lower()
                value = value.strip().lower()
                if value in ("", "none", "0", "0px"):
                    continue
                # border-left / border-right 是引用竖线与强调线，属结构线
                if prop in ("border-left", "border-right"):
                    continue
                block_borders += 1
                break
        if block_borders < 1:
            return [], 0
        return [f"{block_borders} 处正文块级元素带装饰边框"], block_borders

    def _check_numbering(self, numbered: List[str], lines: List[str]) -> Tuple[List[str], int]:
        if len(numbered) < 3:
            return [], 0
        locations = [
            f"第 {i + 1} 行：{line.strip()[:40]}"
            for i, line in enumerate(lines)
            if _NUMBERED_HEADING_RE.match(line)
        ]
        return locations, len(numbered)

    def _check_bold(self, bold_hits: List[str], para_count: int) -> Tuple[List[str], int]:
        if para_count == 0:
            return [], 0
        per_para = len(bold_hits) / para_count
        if per_para < 0.8 or len(bold_hits) < 6:
            return [], 0
        return [f"平均每段 {per_para:.1f} 处加粗"], len(bold_hits)

    def _check_divider(self, dividers: List[str], lines: List[str]) -> Tuple[List[str], int]:
        if len(dividers) < 3:
            return [], 0
        locations = [
            f"第 {i + 1} 行：分隔线" for i, line in enumerate(lines) if _DIVIDER_RE.match(line)
        ]
        return locations, len(dividers)

    def _check_accents(self, theme_css: str) -> Tuple[List[str], int]:
        css = (theme_css or "").lower()
        colors = set(re.findall(r"#[0-9a-f]{6}\b", theme_css or ""))
        # 主色 + 正文色 + 辅助色算正常；超过 5 种独立颜色就偏多
        if len(colors) <= 5:
            return [], 0
        return [f"主题定义了 {len(colors)} 种颜色"], len(colors)

    def _check_density(self, metrics: Dict[str, Any]) -> Tuple[List[str], int]:
        """段落过长 → 一屏塞满，读者没有喘息空间。"""
        avg = metrics.get("avg_paragraph_chars", 0)
        if avg < 260:
            return [], 0
        return [f"平均段长 {avg} 字，单段偏长"], 1

    def _check_thin(self, metrics: Dict[str, Any]) -> Tuple[List[str], int]:
        """装饰密度相对内容过高——"用结构充篇幅"。

        判据不是绝对字数，而是**装饰量与内容量的比值**：
        一篇 222 字的稿子塞了 7 个 Emoji + 15 处加粗 + 3 条分割线 + 4 个机械编号，
        装饰量远超内容——这才是问题。一篇 292 字、9 段的正常短科普不该报。
        """
        chars = metrics.get("char_count", 0)
        paras = metrics.get("paragraph_count", 0)
        if paras < 4 or chars <= 0:
            return [], 0

        decoration = (
            metrics.get("emoji_count", 0)
            + metrics.get("bold_count", 0)
            + metrics.get("divider_count", 0)
            + metrics.get("numbered_heading_count", 0)
        )
        # 每 100 字超过 3 处装饰 = 装饰压过内容
        per_100 = decoration * 100.0 / chars
        if per_100 < 3:
            return [], 0
        return [
            f"{chars} 字里有 {decoration} 处装饰（每百字 {per_100:.1f} 处），"
            "装饰量压过了内容"
        ], decoration

    def _score(self, report: VisualAuditReport) -> int:
        penalty = 0
        for issue in report.issues:
            penalty += {
                SEVERITY_HIGH: 18,
                SEVERITY_MEDIUM: 9,
                SEVERITY_LOW: 4,
            }.get(issue.severity, 5)
        return max(0, min(100, 100 - penalty))


# --------------------------------------------------------------------------- #
# 4.6 审美偏好学习
# --------------------------------------------------------------------------- #

#: 排版参数的规范键——用于逐项对比
PARAM_KEYS: List[str] = [
    "primary_color",
    "text_color",
    "font_size",
    "line_height",
    "paragraph_spacing",
    "blockquote_background",
    "is_use_justify",
    "heading_style",
    "image_position",
    "quote_style",
    "emphasis_style",
]

PARAM_LABELS: Dict[str, str] = {
    "primary_color": "主色",
    "text_color": "正文色",
    "font_size": "正文字号",
    "line_height": "行高",
    "paragraph_spacing": "段落间距",
    "blockquote_background": "引用底色",
    "is_use_justify": "正文对齐",
    "heading_style": "标题样式",
    "image_position": "图片位置",
    "quote_style": "引用框样式",
    "emphasis_style": "强调方式",
}

#: 用户可能给出的修改原因
REASON_COLOR = "color_mismatch"
REASON_SIZE = "size_mismatch"
REASON_SPACING = "spacing_mismatch"
REASON_STRUCTURE = "structure_mismatch"
REASON_CONTRAST = "contrast_issue"
REASON_OTHER = "other"

REASON_LABELS: Dict[str, str] = {
    REASON_COLOR: "颜色不合适",
    REASON_SIZE: "字号不合适",
    REASON_SPACING: "间距不合适",
    REASON_STRUCTURE: "结构不合适",
    REASON_CONTRAST: "对比度问题",
    REASON_OTHER: "其他",
}


@dataclass
class ParamChange:
    """AI 推荐参数与用户最终选择之间的一处差异。"""

    key: str
    label: str
    ai_value: Any
    user_value: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "ai_value": self.ai_value,
            "user_value": self.user_value,
        }


@dataclass
class AestheticDiff:
    """AI 推荐排版 → 用户最终排版 的差异。"""

    changes: List[ParamChange] = field(default_factory=list)
    #: 用户是否给了原因
    reason: str = ""
    reason_label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "changes": [c.to_dict() for c in self.changes],
            "reason": self.reason,
            "reason_label": self.reason_label,
            "change_count": len(self.changes),
        }


def diff_layout_params(
    ai_params: Dict[str, Any],
    user_params: Dict[str, Any],
) -> AestheticDiff:
    """逐项对比 AI 推荐参数与用户最终选择。"""
    diff = AestheticDiff()
    for key in PARAM_KEYS:
        if key not in ai_params and key not in user_params:
            continue
        ai_value = ai_params.get(key)
        user_value = user_params.get(key)
        if ai_value is None or user_value is None:
            continue
        if str(ai_value).strip() != str(user_value).strip():
            diff.changes.append(
                ParamChange(
                    key=key,
                    label=PARAM_LABELS.get(key, key),
                    ai_value=ai_value,
                    user_value=user_value,
                )
            )
    return diff


def classify_aesthetic_reason(
    diff: AestheticDiff,
    *,
    user_comment: str = "",
) -> str:
    """从差异与用户备注推断修改原因。"""
    comment = (user_comment or "").strip()
    if comment:
        for code, label in REASON_LABELS.items():
            if label in comment:
                return code
        # 关键词兜底
        if any(w in comment for w in ("色", "深", "浅")):
            return REASON_COLOR
        if any(w in comment for w in ("字号", "大", "小")):
            return REASON_SIZE
        if any(w in comment for w in ("间距", "留白", "挤")):
            return REASON_SPACING
        if any(w in comment for w in ("结构", "层级", "标题")):
            return REASON_STRUCTURE
        if any(w in comment for w in ("对比", "看不清")):
            return REASON_CONTRAST

    keys = {c.key for c in diff.changes}
    if keys & {"primary_color", "text_color", "blockquote_background"}:
        return REASON_COLOR
    if keys & {"font_size"}:
        return REASON_SIZE
    if keys & {"line_height", "paragraph_spacing"}:
        return REASON_SPACING
    if keys & {"heading_style", "quote_style", "image_position"}:
        return REASON_STRUCTURE
    return REASON_OTHER


def summarize_preferences(
    diffs: List[AestheticDiff],
) -> List[Dict[str, Any]]:
    """把多次修改归纳成候选偏好（**未经确认不进长期库**）。

    只在同一个参数被改到**同一个值**至少 2 次时才算倾向——
    偶尔一次不代表长期偏好。
    """
    from collections import Counter

    counter: Counter = Counter()
    values: Dict[str, Counter] = {}
    for diff in diffs:
        for change in diff.changes:
            counter[change.key] += 1
            values.setdefault(change.key, Counter())[str(change.user_value)] += 1

    out: List[Dict[str, Any]] = []
    for key, count in counter.most_common():
        if count < 2:
            continue
        top_value, top_count = values[key].most_common(1)[0]
        if top_count < 2:
            continue
        out.append(
            {
                "key": key,
                "label": PARAM_LABELS.get(key, key),
                "suggested_value": top_value,
                "times": top_count,
                "basis": f"基于 {top_count} 次同类修改",
            }
        )
    return out


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #


def _split_paragraphs(text: str) -> List[str]:
    """按空行切段。"""
    parts = re.split(r"\n\s*\n", text or "")
    return [p.strip() for p in parts if p.strip()]
