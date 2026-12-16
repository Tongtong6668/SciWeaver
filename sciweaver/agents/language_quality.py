"""语言质量审核：统计特征仅为编辑提示，不能判定作者或语义质量。

与 :mod:`sciweaver.agents.reviewer` 的分工：

* ``reviewer`` 管**科学性**——引用对账、危害风险混淆、越界结论、误导性建议。
* 本模块管**语言质量**——是否像模板生成的、是否真natural、有没有信息增量。

设计原则（任务书 3.5）：

1. **不靠删词判断自然度**。本模块算的是**结构度量**——信息增量、具体细节密度、
   段落长度变异系数、术语解释完整性——而不是"出现了某个词就算扣分"。
2. **评价重点是内容质量**：真实信息增量 / 连贯叙述 / 准确解释 / 符合中文科普编辑习惯 /
   有价值的具体细节。
3. **禁止虚构**。第一人称经历、虚构采访、虚构专家观点一旦出现即报。
4. **不删不改稿**。本模块只出意见，改法由人或模型执行；改完必须**重跑事实与引用核查**。

确定性层永远执行；模型层在有 Key 时补充语义判断（连贯性、解释准确性）。
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .types import STATUS_NOT_RUN, STATUS_VERIFIED, ReviewIssue

# --------------------------------------------------------------------------- #
# 词表
# --------------------------------------------------------------------------- #

#: 机械连接序列——同一段内按序出现即视为机械列举
#: （模板腔的典型形态是「首先…。其次…。最后…」三句并列，
#:  正则跨句匹配不可靠，改用段落级检测）
MECHANICAL_SEQUENCES = (
    ("first", "首先", "其次", "最后"),
    ("first", "第一", "第二", "第三"),
    ("one", "一方面", "另一方面", "但是"),
)

#: 夸张 / 恐吓性标题用词
HYPE_TITLE_WORDS = (
    "震惊", "必看", "速看", "不看后悔", "所有人", "一定要看", "揭秘", "可怕",
    "触目惊心", "闻所未闻", "细思极恐", "恐怖", "震惊了", "太可怕", "危险！",
)

#: 机械的问答式小标题
QA_HEADING_RE = re.compile(r"^#{2,4}\s*[^\n]{0,24}[?？]\s*$")
QA_HEADING_PATTERNS = (
    r"^#{2,4}\s*什么是[^？\n]{0,16}[?？]",
    r"^#{2,4}\s*[^？\n]{0,16}是什么[?？]",
    r"^#{2,4}\s*为什么[^？\n]{0,16}[?？]",
    r"^#{2,4}\s*[^？\n]{0,16}吗[?？]",
)

#: 翻译腔信号
TRANSLATION_MARKERS = (
    "被称作", "被称之为", "被证明是", "被广泛认为", "对于.{0,12}来说",
    "进行了一次", "进行了.{0,8}的", "的的", "该问题", "该物质.{0,6}是",
)

#: 第一人称 / 采访痕迹——科普文里出现即为虚构叙事嫌疑
FABRICATED_NARRATIVE = (
    (r"我(曾经|在|家|的)?(遇到|见过|听过|听|认识|从事|工作|做过)", "疑似虚构个人经历"),
    (r"我的(朋友|同事|老师|家人|客户|病人)", "疑似虚构个人经历"),
    (r"(记者|媒体|采访)问", "疑似虚构采访"),
    (r"(某|一位|多位)?(专家|教授|医生|研究员|权威)(表示|指出|认为|强调|坦言)", "疑似虚构专家观点"),
    (r"据(某|一位|多位)?(专家|教授|医生|研究员)介绍", "疑似虚构专家观点"),
    (r"他回忆(说|道)", "疑似虚构人物叙事"),
)

#: 无实际信息量的过渡词
FILLER_TRANSITIONS = (
    "因此", "然而", "此外", "同时", "总之", "首先", "其次", "最后",
    "另外", "而且", "所以", "但是", "不过", "于是", "接着", "随后",
)

#: 具体实体信号：数字 / 单位 / 英文术语 / 书名号 / 括号说明
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|‰|倍|年|月|日|小时|分钟|微米|毫米|厘米|米|毫克|克|千克|人|例|万|亿|℃|°C)?")
_EN_TERM_RE = re.compile(r"\b[A-Z][a-z]+(?:[- ][A-Za-z]+){1,3}\b")
_BRACKET_RE = re.compile(r"[（(][^）)]{2,20}[）)]")
_BOOK_TITLE_RE = re.compile(r"《[^》]{2,30}》")

#: 加粗标记
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")

#: 缩写（形如（IARC））
_ABBR_RE = re.compile(r"[（(]\s*([A-Z][A-Za-z0-9\-]{1,9})\s*[）)]")

#: 裸缩写（IARC 的评估结论 / WHO 认为）——首次出现也需给全称
_BARE_ABBR_RE = re.compile(r"(?<![A-Za-z])([A-Z]{2,10})(?![A-Za-z])(?=\s*(?:的|在|和|与|认为|指出|评估|认定|发布))")

#: 段落级结构（跳过标题、引用、列表、表格、代码）
_BODY_LINE_RE = re.compile(r"^(?!\s*$)(?!\s*#)(?!\s*>)(?!\s*[-*+]\s)(?!\s*\d+\.\s)(?!\s*\|)(?!\s*```)(?!\s*\[.*\]:)(.+)$")


# --------------------------------------------------------------------------- #
# 度量
# --------------------------------------------------------------------------- #


@dataclass
class TextMetrics:
    """一篇文章的可计算语言度量。"""

    char_count: int = 0
    paragraph_count: int = 0
    #: 每百字的具体实体数——信息增量的粗略代理
    concrete_density: float = 0.0
    #: 段落长度的变异系数（越小越整齐划一）
    paragraph_cv: float = 0.0
    #: 空信息段落占比
    empty_paragraph_ratio: float = 0.0
    #: 段落长度均值 / 中位数
    mean_paragraph_len: float = 0.0
    median_paragraph_len: float = 0.0
    #: 加粗词数占比
    bold_ratio: float = 0.0
    #: 疑问句占比
    question_ratio: float = 0.0
    #: 感叹句占比
    exclamation_ratio: float = 0.0
    #: 缩写首次出现未给中文全称的个数
    unexplained_abbr_count: int = 0
    #: 翻译腔信号数
    translation_marker_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "char_count": self.char_count,
            "paragraph_count": self.paragraph_count,
            "concrete_density": round(self.concrete_density, 2),
            "paragraph_cv": round(self.paragraph_cv, 3),
            "empty_paragraph_ratio": round(self.empty_paragraph_ratio, 3),
            "mean_paragraph_len": round(self.mean_paragraph_len, 1),
            "median_paragraph_len": round(self.median_paragraph_len, 1),
            "bold_ratio": round(self.bold_ratio, 4),
            "question_ratio": round(self.question_ratio, 3),
            "exclamation_ratio": round(self.exclamation_ratio, 3),
            "unexplained_abbr_count": self.unexplained_abbr_count,
            "translation_marker_count": self.translation_marker_count,
        }


@dataclass
class DimensionVerdict:
    """一个评价维度的结论。"""

    key: str
    label: str
    rating: str = "一般"
    basis: str = ""
    status: str = STATUS_VERIFIED

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "label": self.label, "rating": self.rating,
                "basis": self.basis, "status": self.status}


@dataclass
class LanguageReport:
    """语言质量审核报告。"""

    issues: List[ReviewIssue] = field(default_factory=list)
    metrics: TextMetrics = field(default_factory=TextMetrics)
    dimensions: List[DimensionVerdict] = field(default_factory=list)
    status: str = STATUS_VERIFIED
    model_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "issues": [i.to_dict() for i in self.issues],
            "metrics": self.metrics.to_dict(),
            "dimensions": [d.to_dict() for d in self.dimensions],
            "status": self.status,
            "model_note": self.model_note,
        }

    def to_markdown(self) -> str:
        lines = ["# 语言质量审核报告", ""]
        lines.append("| 维度 | 评价 | 依据 |")
        lines.append("|---|---|---|")
        for d in self.dimensions:
            lines.append(f"| {d.label} | {d.rating} | {d.basis} |")
        lines.append("")
        lines.append("## 量化度量")
        lines.append("")
        lines.append("| 指标 | 值 |")
        lines.append("|---|---|")
        for key, value in self.metrics.to_dict().items():
            lines.append(f"| {key} | {value} |")
        lines.append("")
        if self.issues:
            lines.append("## 逐条意见")
            lines.append("")
            lines.append("| # | 位置 | 类型 | 严重度 | 原文摘录 | 问题 | 建议改法 |")
            lines.append("|---|---|---|---|---|---|---|")
            for idx, issue in enumerate(self.issues, start=1):
                quote = (issue.quote or "").replace("|", "\\|").replace("\n", " ")
                detail = (issue.detail or "").replace("|", "\\|").replace("\n", " ")
                fix = (issue.fix or "").replace("|", "\\|").replace("\n", " ")
                lines.append(
                    f"| {idx} | {issue.location or '—'} | {issue.type} | {issue.severity} "
                    f"| {quote} | {detail} | {fix} |"
                )
            lines.append("")
        else:
            lines.append("未发现语言质量问题。")
            lines.append("")
        if self.model_note:
            lines.append(f"> 语义层说明：{self.model_note}")
        lines.append("")
        lines.append(f"> 执行状态标注：{self.status}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #


def split_body_paragraphs(markdown: str) -> List[str]:
    """拆出正文段落（跳过标题、引用、列表、表格、代码、脚注定义）。"""
    paragraphs: List[str] = []
    current: List[str] = []
    for line in (markdown or "").splitlines():
        if _BODY_LINE_RE.match(line):
            current.append(line.strip())
        else:
            if current:
                paragraphs.append(" ".join(current))
                current = []
    if current:
        paragraphs.append(" ".join(current))
    return [p for p in paragraphs if p]


def _concrete_hits(text: str) -> int:
    """一段里"具体实体"的个数：数字+单位、英文术语、书名号、括号说明。"""
    hits = len(_NUMBER_RE.findall(text))
    hits += len(_EN_TERM_RE.findall(text))
    hits += len(_BRACKET_RE.findall(text))
    hits += len(_BOOK_TITLE_RE.findall(text))
    return hits


def _is_filler_paragraph(text: str) -> bool:
    """空信息段落：只有连接词/代词，没有具体实体，且很短。"""
    stripped = re.sub(r"[\s，。、；：,.]", "", text)
    if len(stripped) > 40:
        return False
    if _concrete_hits(text) > 0:
        return False
    filler = sum(text.count(word) for word in FILLER_TRANSITIONS)
    return filler > 0 or len(stripped) <= 12


def compute_metrics(markdown: str) -> TextMetrics:
    """计算结构度量。"""
    text = markdown or ""
    metrics = TextMetrics(char_count=len(text))

    paragraphs = split_body_paragraphs(text)
    metrics.paragraph_count = len(paragraphs)
    if not paragraphs:
        return metrics

    lengths = [len(p) for p in paragraphs]
    metrics.mean_paragraph_len = statistics.fmean(lengths)
    metrics.median_paragraph_len = statistics.median(lengths)
    if len(lengths) > 1 and metrics.mean_paragraph_len:
        metrics.paragraph_cv = statistics.pstdev(lengths) / metrics.mean_paragraph_len

    body_text = "\n".join(paragraphs)
    concrete = sum(_concrete_hits(p) for p in paragraphs)
    metrics.concrete_density = concrete * 100.0 / max(1, len(body_text))
    metrics.empty_paragraph_ratio = (
        sum(1 for p in paragraphs if _is_filler_paragraph(p)) / len(paragraphs)
    )

    bold_words = sum(len(m.group(1)) for m in _BOLD_RE.finditer(body_text))
    metrics.bold_ratio = bold_words / max(1, len(body_text))

    # 句子切分：把句末标点**留在句尾**，才能统计疑问/感叹句
    # （直接用标点做分隔符会把问号吃掉，导致疑问句统计永远为 0）
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[。！？!?])|(?<=[.!?])\s+|\n", body_text)
        if s.strip()
    ]
    if sentences:
        metrics.question_ratio = sum(1 for s in sentences if s.endswith("？")) / len(sentences)
        metrics.exclamation_ratio = sum(1 for s in sentences if s.endswith("！")) / len(sentences)

    metrics.translation_marker_count = sum(
        len(re.findall(marker, text)) for marker in TRANSLATION_MARKERS
    )

    # 缩写首次出现是否给了中文全称
    metrics.unexplained_abbr_count = _count_unexplained_abbreviations(paragraphs)

    return metrics


def _count_unexplained_abbreviations(paragraphs: List[str]) -> int:
    """统计"首次出现缩写但没给中文全称"的次数。

    覆盖两种形态：括号内缩写 ``（IARC）`` 与裸缩写 ``IARC 的评估结论``。

    判定：缩写所在段落里，缩写前 40 字内没有连续 4 个以上汉字 → 视为未解释。
    """
    seen: set[str] = set()
    count = 0
    for para in paragraphs:
        candidates: List[Tuple[int, str]] = []
        for match in _ABBR_RE.finditer(para):
            candidates.append((match.start(), match.group(1)))
        for match in _BARE_ABBR_RE.finditer(para):
            candidates.append((match.start(), match.group(1)))
        for position, abbr in sorted(candidates):
            if abbr in seen:
                continue
            seen.add(abbr)
            before = para[max(0, position - 40): position]
            if not re.search(r"[一-鿿]{4,}", before):
                count += 1
    return count


def _find_parallel_runs(paragraph: str) -> List[str]:
    """找排比：同一段里连续 3 个长度相近的短句。"""
    sentences = [
        s.strip()
        for s in re.split(r"[。！？!?；;]", paragraph)
        if 6 <= len(s.strip()) <= 28
    ]
    runs: List[str] = []
    for i in range(len(sentences) - 2):
        trio = sentences[i: i + 3]
        lengths = [len(s) for s in trio]
        if max(lengths) - min(lengths) <= 8 and all(abs(l - statistics.fmean(lengths)) <= 6 for l in lengths):
            runs.append(" / ".join(trio))
    return runs


# --------------------------------------------------------------------------- #
# 审核主体
# --------------------------------------------------------------------------- #


class LanguageQualityAgent:
    """语言质量审核器。

    确定性层永远执行；模型层在有 Key 时补充语义判断。
    """

    def __init__(self, client: Any = None) -> None:
        self.client = client

    @property
    def model_ready(self) -> bool:
        """模型层是否可用。

        演示客户端（``demo=True``）**不算**——它的输出是占位文本，
        拿它当语义审查结果等于把假数据冒充真结果。
        """
        if self.client is None:
            return False
        if getattr(self.client, "demo", False):
            return False
        return bool(getattr(self.client, "available", True))

    # ------------------------------------------------------------------ #
    def audit(self, markdown: str) -> LanguageReport:
        """确定性语言审核。"""
        report = LanguageReport()
        text = markdown or ""
        metrics = compute_metrics(text)
        report.metrics = metrics
        paragraphs = split_body_paragraphs(text)

        # --- 1) 空洞 / 模板化开头 ------------------------------------- #
        # 判据是「首段没有任何具体实体」，长度门槛只用于防止把极短段落误判
        if paragraphs:
            first = paragraphs[0]
            if _concrete_hits(first) == 0 and len(first) >= 12:
                report.issues.append(
                    ReviewIssue(
                        quote=first[:60],
                        type="空洞开头",
                        detail="首段没有任何具体信息（数字、专有名词、括号说明都没有），"
                        "读者读完不知道文章要讲什么。",
                        fix="把首句换成有实指的内容：给出一个具体场景、数字或事实。",
                        severity="medium",
                    )
                )

        # --- 2) 机械的首先/其次/最后 ----------------------------------- #
        # 同一段内按序出现三个序号词 → 机械列举
        for _key, *markers in MECHANICAL_SEQUENCES:
            for para in paragraphs:
                positions = [para.find(m) for m in markers]
                if all(p >= 0 for p in positions) and positions == sorted(positions):
                    report.issues.append(
                        ReviewIssue(
                            quote=para[:60],
                            type="机械连接",
                            detail=f"同一段里按序出现「{'、'.join(markers)}」，"
                                   "这种序号式罗列会让文章像模板生成。",
                            fix="改用内容本身的逻辑关系承接（因果、递进、对比），不要靠序号词。",
                            severity="low",
                        )
                    )
                    break

        # --- 3) 排比句 ------------------------------------------------ #
        parallel_found = 0
        for para in paragraphs:
            for run in _find_parallel_runs(para):
                parallel_found += 1
                if parallel_found > 3:
                    break
                report.issues.append(
                    ReviewIssue(
                        quote=run[:80],
                        type="排比堆砌",
                        detail="连续多个长度相近的短句排比，请人工确认各句是否提供了新信息。",
                        fix="合并其中两句，或把其中一个换成有具体信息的句子。",
                        severity="low",
                    )
                )

        # --- 4) 段落长度过度一致 --------------------------------------- #
        # 变异系数随样本量减小而天然偏低，段数少时容易误报，
        # 因此同时要求「段数够多」且「CV 明显偏低」才提示。
        if metrics.paragraph_count >= 6 and metrics.paragraph_cv < 0.18:
            report.issues.append(
                ReviewIssue(
                    quote="",
                    type="节奏单调",
                    detail=f"{metrics.paragraph_count} 个段落长度高度一致"
                           f"（变异系数 {metrics.paragraph_cv:.2f}），"
                           "读起来像按模板切分。",
                    fix="让长短段落交替：把某段拆短，或把两段合并成一段更长的叙述。",
                    severity="low",
                )
            )

        # --- 5) 空过渡句 ------------------------------------------------ #
        for para in paragraphs:
            if _is_filler_paragraph(para):
                report.issues.append(
                    ReviewIssue(
                        quote=para[:50],
                        type="无信息过渡",
                        detail="这一段只有过渡语，没有承载任何信息。",
                        fix="删除该段，或把它并入相邻段落。",
                        severity="low",
                    )
                )

        # --- 6) 夸张 / 恐吓性标题 --------------------------------------- #
        for line in text.splitlines():
            if line.startswith("#"):
                title = line.lstrip("#").strip()
                hit = [w for w in HYPE_TITLE_WORDS if w in title]
                if hit:
                    report.issues.append(
                        ReviewIssue(
                            quote=title[:60],
                            type="夸张标题",
                            detail=f"标题含恐吓性/夸张用词（{'、'.join(hit[:3])}），"
                                   "对科普文章会损伤可信度。",
                            fix="改成陈述具体信息点的标题，如「石棉的 IARC 分类与实际暴露风险」。",
                            severity="medium",
                        )
                    )

        # --- 7) 机械的问答式小标题 ------------------------------------- #
        for line in text.splitlines():
            if not line.startswith("#"):
                continue
            heading = line.strip()
            if QA_HEADING_RE.match(heading) or any(
                re.match(p, heading) for p in QA_HEADING_PATTERNS
            ):
                report.issues.append(
                    ReviewIssue(
                        quote=heading[:60],
                        type="问答式标题",
                        detail="小标题是机械的问答式，读起来像 FAQ 而不是叙述文章。",
                        fix="换成有实指的名词短语（如「纤维如何进入肺泡」）。",
                        severity="low",
                    )
                )

        # --- 8) 翻译腔 --------------------------------------------------- #
        for marker in TRANSLATION_MARKERS:
            for match in re.finditer(marker, text):
                report.issues.append(
                    ReviewIssue(
                        quote=match.group(0)[:50],
                        type="翻译腔",
                        detail="句式带英文直译痕迹（被动堆叠 / 「进行…的」/「对于…来说」）。",
                        fix="改写为中文主动语态：说明谁做了什么，而不是「被…」。",
                        severity="low",
                    )
                )
                break  # 每类只报一次，避免刷屏

        # --- 9) 加粗过量 ------------------------------------------------- #
        if metrics.bold_ratio > 0.02:
            report.issues.append(
                ReviewIssue(
                    quote="",
                    type="强调过多",
                    detail=f"加粗文字占比 {metrics.bold_ratio:.1%}，"
                           "加粗会失去强调作用。",
                    fix="只保留一处最关键的加粗，其余改为普通文字或小标题。",
                    severity="low",
                )
            )

        # --- 10) 反问句过多 ---------------------------------------------- #
        if metrics.question_ratio > 0.2:
            report.issues.append(
                ReviewIssue(
                    quote="",
                    type="反问过多",
                    detail=f"疑问句占全部句子的 {metrics.question_ratio:.0%}，"
                           "连续设问会显得刻意。",
                    fix="保留一两个关键设问，其余改写为陈述句。",
                    severity="low",
                )
            )

        # --- 11) 术语未给全称 -------------------------------------------- #
        if metrics.unexplained_abbr_count > 0:
            report.issues.append(
                ReviewIssue(
                    quote="",
                    type="术语未解释",
                    detail=f"{metrics.unexplained_abbr_count} 处英文缩写首次出现时没有给出中文全称，"
                           "非专业读者会读不下去。",
                    fix="首次出现写成「中文全称（缩写）」，例如「国际癌症研究机构（IARC）」。",
                    severity="medium",
                )
            )

        # --- 12) 虚构叙事 ------------------------------------------------ #
        for pattern, label in FABRICATED_NARRATIVE:
            for match in re.finditer(pattern, text):
                report.issues.append(
                    ReviewIssue(
                        quote=match.group(0)[:50],
                        type=label,
                        detail="科普文章不应包含第一人称经历、采访或专家表态——"
                               "这些内容若无真实来源就是虚构。",
                        fix="删除该处，或改为有明确出处的机构结论表述。",
                        severity="high",
                    )
                )

        report.dimensions = self._dimension_verdicts(metrics, paragraphs, report.issues)
        return report

    # ------------------------------------------------------------------ #
    @staticmethod
    def _dimension_verdicts(
        metrics: TextMetrics,
        paragraphs: List[str],
        issues: List[ReviewIssue],
    ) -> List[DimensionVerdict]:
        """按任务书的六个重点给出维度评价。"""
        dims: List[DimensionVerdict] = []

        # 真实的信息增量
        if metrics.paragraph_count == 0:
            rating, basis = "差", "没有正文段落"
        elif metrics.concrete_density >= 3.0:
            rating, basis = "好", f"每百字约 {metrics.concrete_density:.1f} 个具体实体（数字/术语/书名号）"
        elif metrics.concrete_density >= 1.5:
            rating, basis = "一般", f"每百字约 {metrics.concrete_density:.1f} 个具体实体，偏少"
        else:
            rating, basis = "差", f"每百字仅约 {metrics.concrete_density:.1f} 个具体实体，多为概括性表述"
        dims.append(DimensionVerdict("information_gain", "信息增量", rating, basis))

        # 连贯叙述
        if metrics.paragraph_count < 4:
            rating, basis = "一般", "段落太少，暂无法判断节奏"
        elif metrics.paragraph_cv >= 0.40:
            rating, basis = "好", f"段落长度变异系数 {metrics.paragraph_cv:.2f}，长短交替自然"
        elif metrics.paragraph_cv >= 0.18:
            rating, basis = "一般", f"段落长度变异系数 {metrics.paragraph_cv:.2f}，节奏尚可"
        else:
            rating, basis = "差", f"段落长度变异系数仅 {metrics.paragraph_cv:.2f}，过于整齐"
        dims.append(DimensionVerdict("coherence", "叙述连贯", rating, basis))

        # 复杂科学知识的解释
        if metrics.unexplained_abbr_count == 0:
            rating, basis = "好", "英文缩写首次出现均给出了中文全称"
        elif metrics.unexplained_abbr_count <= 2:
            rating, basis = "一般", f"{metrics.unexplained_abbr_count} 处缩写未给全称"
        else:
            rating, basis = "差", f"{metrics.unexplained_abbr_count} 处缩写未给全称，解释不足"
        dims.append(DimensionVerdict("explanation", "概念解释", rating, basis))

        # 中文科普编辑习惯
        if metrics.translation_marker_count == 0:
            rating, basis = "好", "未检出翻译腔信号"
        elif metrics.translation_marker_count <= 2:
            rating, basis = "一般", f"{metrics.translation_marker_count} 处翻译腔信号"
        else:
            rating, basis = "差", f"{metrics.translation_marker_count} 处翻译腔信号"
        dims.append(DimensionVerdict("editing_habit", "编辑习惯", rating, basis))

        # 有价值的具体细节
        if metrics.empty_paragraph_ratio == 0:
            rating, basis = "好", "没有空信息段落"
        elif metrics.empty_paragraph_ratio <= 0.15:
            rating, basis = "一般", f"{metrics.empty_paragraph_ratio:.0%} 的段落不承载信息"
        else:
            rating, basis = "差", f"{metrics.empty_paragraph_ratio:.0%} 的段落不承载信息"
        dims.append(DimensionVerdict("concrete_detail", "具体细节", rating, basis))

        # 模板化程度——按命中的模板类问题数算
        template_types = {
            "空洞开头", "机械连接", "排比堆砌", "节奏单调", "无信息过渡",
            "问答式标题", "翻译腔",
        }
        template_hits = [i for i in issues if i.type in template_types]
        if not template_hits:
            rating, basis = "好", "未检出模板化表达"
        elif len(template_hits) <= 2:
            rating, basis = "一般", f"{len(template_hits)} 处模板化表达"
        else:
            rating, basis = "差", f"{len(template_hits)} 处模板化表达（{'、'.join(sorted({i.type for i in template_hits}))}）"
        dims.append(DimensionVerdict("template_presence", "模板化程度", rating, basis))
        return dims

    # ------------------------------------------------------------------ #
    def model_audit(self, markdown: str, report: LanguageReport) -> LanguageReport:
        """模型层：语义连贯性与解释准确性。

        无 Key 时**不执行**，并把状态标为【未运行】——不假装做了语义审查。
        """
        if not self.model_ready:
            report.model_note = "未配置模型 API Key，语义层审查未运行（【未运行】）"
            report.status = STATUS_NOT_RUN
            return report

        from ..llm.prompts import LANGUAGE_AUDIT_USER, LANGUAGE_AUDIT_SYSTEM  # 延迟导入

        try:
            reply = self.client.think(
                [
                    {"role": "system", "content": LANGUAGE_AUDIT_SYSTEM},
                    {
                        "role": "user",
                        "content": LANGUAGE_AUDIT_USER.format(markdown=markdown[:12000]),
                    },
                ],
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            report.model_note = f"语义层审查失败：{exc}"
            report.status = STATUS_NOT_RUN
            return report

        report.model_note = str(reply)[:2000]
        report.status = STATUS_VERIFIED
        return report
