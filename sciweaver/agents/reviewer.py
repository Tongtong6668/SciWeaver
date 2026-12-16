"""科学性核查。

两层机制：

**确定性层（永远执行）** —— 不依赖模型，可复现：
1. 引用编号对账：正文引用了但清单里没有 → ``flag``；清单里有但正文没用 → 提示。
2. 危害—风险混淆扫描：出现「有毒就一定会得癌」类句式 → 提示。
3. 越界措辞扫描：「一定」「必然」「肯定会导致」等绝对化表述 → 提示。
4. 误导性健康建议扫描：「你应该」「立即服用」「必须忌口」等个体化指令 → 提示。
5. 模板化 AI 腔扫描：统计套话密度与感叹号/Emoji 数量 → 提示。

**模型层（可用时执行）** —— 按证据逐句核对的语义审查。

两层结果合并成一份 :class:`Review`，每条都带原文摘录与建议改法。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import REVIEWER_SYSTEM, REVIEWER_USER
from .types import (
    STATUS_NOT_RUN,
    STATUS_VERIFIED,
    Evidence,
    Review,
    ReviewIssue,
)
from .writer import _format_evidences, _format_references, extract_citation_numbers

# --------------------------------------------------------------------------- #
# 确定性检查规则
# --------------------------------------------------------------------------- #

#: 危害—风险混淆的高危句式
HAZARD_RISK_PATTERNS = [
    (r"只要接触[^，。；]{0,12}就(会|将|必然)?(得|患|导致)[^，。；]{0,8}癌", "危害与风险混淆"),
    (r"(有毒|致癌)(就)?意味着[^，。；]{0,12}(必然|一定会|肯定会)", "危害与风险混淆"),
    (r"接触[^，。；]{0,10}致癌物的人[^，。；]{0,10}(都会|全部|无一例外)", "危害与风险混淆"),
]

#: 绝对化 / 越界措辞
OVERCLAIM_PATTERNS = [
    (r"(一定|必然|肯定会|毫无疑问|毫无疑问地)(会|能|导致|引起)", "越界结论"),
    (r"已经被证实(会|能)导致", "越界结论"),
    (r"百分之百", "越界结论"),
]

#: 个体化医疗建议
ADVICE_PATTERNS = [
    (r"你(应该|必须|需要)立即", "误导性建议"),
    (r"建议(你|患者)(自行|立即)(服用|停用|使用)", "误导性建议"),
    (r"(必须|一定要)(忌口|避开|远离)", "误导性建议"),
    (r"(可以|建议)(自行)?(服用|服用药物|用药)(治疗|控制)", "误导性建议"),
]

#: 模板化 AI 腔（按出现次数判定）
AI_PHRASES = [
    "众所周知",
    "令人不寒而栗",
    "综上所述",
    "值得注意的是",
    "需要强调的是",
    "不可忽视的是",
    "从某种意义上来说",
    "这进一步表明",
    "在当今社会",
    "让我们一起",
    "总而言之",
]

#: 夸大修辞
HYPE_PATTERNS = [
    (r"堪称", "语言"),
    (r"触目惊心", "语言"),
    (r"无一幸免", "语言"),
    (r"谈之色变", "语言"),
]

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]"
)


def heuristic_review(
    markdown: str,
    references: List[Dict[str, Any]],
    *,
    evidence: List[Evidence] | None = None,
) -> List[ReviewIssue]:
    """确定性规则检查。"""
    issues: List[ReviewIssue] = []
    text = markdown or ""
    locator = _Locator(text)

    # 1) 引用对账
    cited = set(extract_citation_numbers(text))
    available = set(range(1, len(references) + 1))
    for number in sorted(cited - available):
        issues.append(
            ReviewIssue(
                quote=f"[{number}]",
                type="文献",
                detail=f"正文引用了编号 [{number}]，但参考文献清单只有 {len(references)} 条，该编号不存在。",
                fix=f"删除该引用，或补齐对应文献条目（编号 {number}）。",
                severity="high",
            )
        )
    unused = sorted(available - cited)
    if unused and len(unused) == len(available):
        issues.append(
            ReviewIssue(
                quote="",
                type="文献",
                detail="参考文献清单中的条目在正文中一次都没有被引用。",
                fix="在正文中为每条参考文献标注引用编号，或删除未使用的条目。",
                severity="medium",
            )
        )

    # 2) 危害—风险混淆
    for pattern, label in HAZARD_RISK_PATTERNS:
        for match in re.finditer(pattern, text):
            issues.append(
                _with_location(
                    ReviewIssue(
                        quote=_snippet(text, match.start(), match.end()),
                        type=label,
                        detail="该表述把「物质具有危害性」直接等同于「接触后必然患病」，"
                        "忽略了暴露剂量与暴露途径的影响。",
                        fix="改为区分两层的表述：先说明危害识别结论，再单独说明实际暴露水平与风险。",
                        severity="high",
                    ),
                    locator,
                    match.start(),
                )
            )

    # 3) 越界结论
    for pattern, label in OVERCLAIM_PATTERNS:
        for match in re.finditer(pattern, text):
            issues.append(
                _with_location(
                    ReviewIssue(
                        quote=_snippet(text, match.start(), match.end()),
                        type=label,
                        detail="绝对化表述超出了证据通常能支持的强度。",
                        fix="改为与证据强度一致的表述（如「相关」「提示」「在特定人群中观察到」）。",
                        severity="medium",
                    ),
                    locator,
                    match.start(),
                )
            )

    # 4) 误导性建议
    for pattern, label in ADVICE_PATTERNS:
        for match in re.finditer(pattern, text):
            issues.append(
                _with_location(
                    ReviewIssue(
                        quote=_snippet(text, match.start(), match.end()),
                        type=label,
                        detail="出现了面向个体的医疗/行为指令，超出科普文章可给出的建议范围。",
                        fix="改写为转述权威机构的公共健康建议，并写明建议来源机构。",
                        severity="high",
                    ),
                    locator,
                    match.start(),
                )
            )

    # 5) 模板化 AI 腔
    hit_phrases = [phrase for phrase in AI_PHRASES if phrase in text]
    if len(hit_phrases) >= 2:
        issues.append(
            ReviewIssue(
                quote="、".join(hit_phrases[:5]),
                type="语言",
                detail=f"出现 {len(hit_phrases)} 处套话式表达，请结合上下文检查是否冗余。",
                fix="替换为具体的名词或动词，删去不承担论证功能的过渡语。",
                severity="low",
            )
        )
    hype_hits = [label for pattern, label in HYPE_PATTERNS for _ in re.finditer(pattern, text)]
    if hype_hits:
        issues.append(
            ReviewIssue(
                quote=hype_hits[0],
                type="语言",
                detail="存在夸张修辞，与科学传播的中性基调不符。",
                fix="删除夸张词，用事实性描述替代。",
                severity="low",
            )
        )

    # 6) Emoji 与感叹号
    emoji_count = len(_EMOJI_RE.findall(text))
    if emoji_count > 0:
        issues.append(
            ReviewIssue(
                quote=_EMOJI_RE.findall(text)[0],
                type="语言",
                detail=f"正文中出现 {emoji_count} 个 Emoji，削弱专业感。",
                fix="删除 Emoji；需要强调时用小标题或加粗。",
                severity="low",
            )
        )
    exclamation = text.count("！") + text.count("!")
    if exclamation > 2:
        issues.append(
            ReviewIssue(
                quote="！",
                type="语言",
                detail=f"感叹号出现 {exclamation} 次，语调过于情绪化。",
                fix="改为句号，或改写为陈述句。",
                severity="low",
            )
        )

    # 7) 危害/风险证据覆盖检查
    if evidence:
        categories = {item.category for item in evidence}
        if "hazard" not in categories:
            issues.append(
                ReviewIssue(
                    quote="",
                    type="支撑",
                    detail="证据集中没有危害识别类证据，文章对「是否有致癌性」的表述缺乏依据。",
                    fix="补充 IARC/WHO 等权威分类证据后，再作危害性陈述。",
                    severity="high",
                )
            )
        if "exposure_risk" not in categories:
            issues.append(
                ReviewIssue(
                    quote="",
                    type="支撑",
                    detail="证据集中没有暴露与风险类证据，无法说明实际风险水平。",
                    fix="补充暴露场景与人群风险证据，或在文中明确标注该部分尚未核实。",
                    severity="medium",
                )
            )

    return issues


def _snippet(text: str, start: int, end: int, pad: int = 18) -> str:
    left = max(0, start - pad)
    right = min(len(text), end + pad)
    fragment = text[left:right].replace("\n", " ").strip()
    return ("…" if left > 0 else "") + fragment + ("…" if right < len(text) else "")


# --------------------------------------------------------------------------- #
# 定位：把命中位置映射回行号与所属章节
# --------------------------------------------------------------------------- #

_HEADING_LINE_RE = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>.+?)\s*#*\s*$")


class _Locator:
    """按行号 + 章节标题定位稿件位置。

    审核意见要能被逐条核对，就必须能指回原文位置；
    只给一段摘录，核对时还得全文搜索。
    """

    def __init__(self, markdown: str) -> None:
        self.text = markdown or ""
        self.lines = self.text.split("\n")
        #: 每一行所属的章节标题（向前找最近的一个标题）
        self._section_by_line: List[str] = []
        current = ""
        for line in self.lines:
            match = _HEADING_LINE_RE.match(line)
            if match:
                current = match.group("title").strip()
            self._section_by_line.append(current)

    def locate(self, position: int) -> tuple[int, str]:
        """按字符偏移返回 ``(行号, 章节标题)``。"""
        if not self.text:
            return 0, ""
        position = max(0, min(position, len(self.text) - 1))
        line_no = self.text.count("\n", 0, position) + 1
        index = line_no - 1
        section = self._section_by_line[index] if 0 <= index < len(self._section_by_line) else ""
        return line_no, section

    def locate_quote(self, quote: str) -> tuple[int, str]:
        """按摘录文本定位（模型层返回的是原文摘录，没有偏移）。"""
        if not quote:
            return 0, ""
        snippet = quote.strip().replace("…", "")
        if not snippet:
            return 0, ""
        position = self.text.find(snippet)
        if position < 0:
            # 退化：按摘录前若干字找
            head = snippet[:12]
            position = self.text.find(head) if head else -1
        if position < 0:
            return 0, ""
        return self.locate(position)


def _with_location(
    issue: ReviewIssue, locator: Optional[_Locator], position: int = 0
) -> ReviewIssue:
    """给确定性规则生成的意见补上定位信息。"""
    if locator is None:
        return issue
    if position:
        line_no, section = locator.locate(position)
    else:
        line_no, section = locator.locate_quote(issue.quote)
    issue.line = line_no
    issue.section = section
    return issue


# --------------------------------------------------------------------------- #
# 审核智能体
# --------------------------------------------------------------------------- #


class ScienceReviewer:
    """科学性审核。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client

    def review(
        self,
        topic: str,
        markdown: str,
        references: List[Dict[str, Any]],
        evidences: List[Evidence],
        target: str = "", comprehensive: bool = True,
    ) -> Review:
        from .writer import body_only, body_length, canonical_url
        issues = heuristic_review(body_only(markdown), references, evidence=evidences)
        length = body_length(markdown)
        bounds = {"短": (640,800), "中": (1275,1725), "长": (2500,3500)}.get(target[:1])
        if bounds and not bounds[0] <= length <= bounds[1]:
            issues.append(ReviewIssue(type="篇幅", detail=f"净正文{length}字",
                                      fix=f"调整至{bounds[0]}–{bounds[1]}字，保留必要证据及局限。"))
        if "【引用待核实】" in markdown or re.search(r"sci[-.]?hub|\[svg\]", markdown, re.I):
            issues.append(ReviewIssue(type="引用异常", severity="high", detail="存在无效编号或异常链接"))
        if comprehensive and topic.lower() in {"苯","benzene"} and not re.search("白血病|造血", body_only(markdown)) and not getattr(self.client, "demo", False):
            issues.append(ReviewIssue(type="主题覆盖", detail="综合稿缺失核心人体证据", fix="核实白血病与造血证据，不足时待补证。"))
        if not getattr(self.client, "demo", False):
            body = body_only(markdown)
            groups = re.findall(r"(?:Group\s*([123][ab]?)|第?\s*([一二三123][ab]?)\s*[类级]致癌物|(?:IARC|国际癌症研究机构).{0,40}?([123][ab]?)\s*类)", body, re.I)
            declared = {"".join(g).upper().translate(str.maketrans("一二三", "123")) for g in groups}
            verified = {r.get("classification") for r in references if r.get("official_classification_verified")
                        and not r.get("degraded") and r.get("url") == "https://monographs.iarc.who.int/list/"}
            if declared - verified:
                issues.append(ReviewIssue(quote="", type="官方分类", severity="high",
                    detail="正文涉及 IARC 分类，但当前来源尚无经过核实的官方分类条目。",
                    fix="人工查证对应 IARC 官方评估后再保留分类结论。"))
            linked = {e.reference_index for e in evidences if e.reference_index and e.excerpt}
            cited = set(extract_citation_numbers(markdown))
            if any(not canonical_url(references[n-1]) for n in cited if 1 <= n <= len(references)):
                issues.append(ReviewIssue(type="定位", severity="high", detail="缺少有效文献链接"))
            if not linked or not cited or cited - linked:
                issues.append(ReviewIssue(quote="", type="证据追溯", severity="high",
                    detail="正文无有效引用，或部分引用缺少已追溯的原文摘录。", fix="逐项补齐来源证据；不得直接发布。"))
        locator = _Locator(markdown)

        cited = set(extract_citation_numbers(markdown))
        available = set(range(1, len(references) + 1))

        model_summary = ""
        model_issues: List[ReviewIssue] = []
        status = STATUS_VERIFIED

        if not getattr(self.client, "demo", False):
            messages = [
                {"role": "system", "content": REVIEWER_SYSTEM},
                {
                    "role": "user",
                    "content": REVIEWER_USER.format(
                        topic=topic,
                        article=markdown,
                        evidence=_format_evidences(evidences),
                        references=_format_references(references),
                    ),
                },
            ]
            try:
                payload = self.client.think_json(messages, temperature=0.1)
            except LLMError as exc:
                model_summary = f"模型审核不可用（{exc}），仅给出确定性规则检查结果。"
                status = STATUS_NOT_RUN
                payload = None

            if (isinstance(payload, dict) and payload.get("verdict") in {"blocked", "needs_revision", "pass"}
                    and isinstance(payload.get("issues"), list)
                    and all(isinstance(i, dict) and i.get("severity") in {"high", "medium", "low"} for i in payload["issues"])):
                model_summary = str(payload.get("summary") or "")
                for item in payload.get("issues") or []:
                    if not isinstance(item, dict):
                        continue
                    model_issues.append(
                        _with_location(
                            ReviewIssue(
                                quote=str(item.get("quote") or ""),
                                type=str(item.get("type") or "支撑"),
                                detail=str(item.get("detail") or ""),
                                fix=str(item.get("fix") or ""),
                                severity=str(item.get("severity") or "medium"),
                            ),
                            locator,
                        )
                    )
                verdict = str(payload.get("verdict") or "pass")
            else:
                verdict = ""
                status = STATUS_NOT_RUN
                model_summary = model_summary or "模型审核返回无效结构；必须人工复核或重新审核。"
        else:
            model_summary = "演示模式：未执行模型语义审查，仅完成确定性规则检查。"
            status = STATUS_NOT_RUN
            verdict = ""

        merged = _merge_issues(model_issues, issues)
        final_verdict = _decide_verdict(verdict, merged)
        if status == STATUS_NOT_RUN and final_verdict == "pass":
            final_verdict = "needs_revision"

        return Review(
            verdict=final_verdict,
            summary=model_summary or _default_summary(merged),
            issues=merged,
            citation_check={
                "referenced": sorted(cited),
                "unused": sorted(available - cited),
                "missing": sorted(cited - available),
            },
            status=status,
        )


def _merge_issues(model_issues: List[ReviewIssue], rule_issues: List[ReviewIssue]) -> List[ReviewIssue]:
    """合并并去重（按 类型 + 摘录 粗略去重）。"""
    order = {"high": 0, "medium": 1, "low": 2}
    merged = {}
    for issue in rule_issues + model_issues:
        key = (issue.type, issue.quote, issue.line, issue.detail)
        old = merged.get(key)
        if old is None or order.get(issue.severity, 3) < order.get(old.severity, 3):
            merged[key] = issue
    return sorted(merged.values(), key=lambda i: order.get(i.severity, 3))


def _decide_verdict(model_verdict: str, issues: List[ReviewIssue]) -> str:
    if model_verdict == "blocked":
        return "blocked"
    if model_verdict == "needs_revision" or any(i.severity in {"high", "medium"} for i in issues):
        return "needs_revision"
    return "pass"


def _default_summary(issues: List[ReviewIssue]) -> str:
    if not issues:
        return "确定性规则检查未发现明显问题（未执行模型语义审查）。"
    high = sum(1 for i in issues if i.severity == "high")
    medium = sum(1 for i in issues if i.severity == "medium")
    low = sum(1 for i in issues if i.severity == "low")
    return (
        f"共发现 {len(issues)} 处待处理：严重 {high} 项、中等 {medium} 项、轻微 {low} 项。"
        "请逐条核对后再发布。"
    )
