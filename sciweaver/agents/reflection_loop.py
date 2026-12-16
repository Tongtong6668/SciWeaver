"""Reflection 反思改稿循环。

沿用 Hello-Agents 教程第四章第三节的结构：

    初始执行 → 反思 → 判定收敛 → 优化 → （循环）

轨迹（每一轮的稿件与意见）写入内存结构，必要时落库，可完整复盘。
收敛判据（满足任一即停）：

1. 审核结论为 ``pass``；
2. 本轮没有 ``high`` / ``medium`` 严重度问题；
3. 达到最大轮数。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import REFLECTION_SYSTEM, REFLECTION_USER
from .types import STATUS_NOT_RUN, STATUS_VERIFIED, Evidence, Review, ReviewIssue
from .writer import _format_evidences, _format_references, attach_references


class ReflectionLoop:
    """反思—改稿循环。"""

    def __init__(self, client: LLMClient, *, review_client: LLMClient | None = None) -> None:
        self.client = client
        self.review_client = review_client or client

    def run(
        self,
        topic: str,
        article: str,
        review: Review,
        references: List[Dict[str, Any]],
        evidences: List[Evidence],
        *,
        max_rounds: int = 2,
        on_revision=None, target="", brief="", comprehensive=True,
    ) -> tuple[str, Review, List[Dict[str, Any]]]:
        """执行反思循环。

        返回 ``(最终稿件, 最终审核, 轨迹)``。
        """
        trace: List[Dict[str, Any]] = []
        current_article = article
        current_review = review

        for round_index in range(1, max(0, max_rounds) + 1):
            actionable = [
                issue for issue in current_review.issues if issue.severity in {"high", "medium"}
            ]
            if not actionable:
                trace.append(
                    {
                        "round": round_index,
                        "action": "stop",
                        "reason": "无高/中严重度问题，达到收敛条件",
                        "status": STATUS_VERIFIED,
                    }
                )
                break

            if getattr(self.client, "demo", False):
                trace.append(
                    {
                        "round": round_index,
                        "action": "skipped",
                        "reason": "演示模式未配置模型，未执行改写；下方为审核意见清单",
                        "issues": [issue.to_dict() for issue in actionable],
                        "status": STATUS_NOT_RUN,
                    }
                )
                break

            issue_text = _format_issues(actionable)
            messages = [
                {"role": "system", "content": REFLECTION_SYSTEM + "\n" + brief},
                {
                    "role": "user",
                    "content": REFLECTION_USER.format(
                        article=current_article, issues=issue_text
                    ) + "\n原始证据：\n" + _format_evidences(evidences) + "\n参考文献：\n" + _format_references(references),
                },
            ]
            try:
                revised = self.client.think(messages, temperature=0.5)
            except LLMError as exc:
                trace.append(
                    {
                        "round": round_index,
                        "action": "failed",
                        "reason": str(exc),
                        "status": STATUS_NOT_RUN,
                    }
                )
                break

            if not revised.strip():
                trace.append(
                    {
                        "round": round_index,
                        "action": "failed",
                        "reason": "模型返回空内容，保留原稿",
                        "status": STATUS_NOT_RUN,
                    }
                )
                break

            from .writer import compact_citations
            revised, new_refs, new_items = compact_citations(revised, references, evidences)
            if on_revision:
                on_revision(round_index, revised)
            from .reviewer import ScienceReviewer

            new_review = ScienceReviewer(self.review_client).review(
                topic, revised, new_refs, new_items, target=target, comprehensive=comprehensive
            )
            trace.append(
                {
                    "round": round_index,
                    "action": "revised",
                    "reason": f"依据 {len(actionable)} 条意见改写并重新审核",
                    "issues_before": len(current_review.issues),
                    "issues_after": len(new_review.issues),
                    "verdict_after": new_review.verdict,
                    "status": STATUS_VERIFIED,
                }
            )
            if new_review.status != STATUS_VERIFIED:
                trace[-1]["action"] = "rejected"
                trace[-1]["status"] = STATUS_NOT_RUN
                trace[-1]["reason"] = "修改后未通过有效模型复核；保留上一版本"
                break
            references[:] = new_refs
            evidences[:] = new_items
            current_article = revised
            current_review = new_review

            if new_review.verdict == "pass":
                break

        return current_article, current_review, trace


def _format_issues(issues: List[ReviewIssue]) -> str:
    lines: List[str] = []
    for idx, issue in enumerate(issues, start=1):
        lines.append(f"{idx}. [{issue.type}｜{issue.severity}]")
        if issue.quote:
            lines.append(f"   原文：{issue.quote}")
        if issue.detail:
            lines.append(f"   问题：{issue.detail}")
        if issue.fix:
            lines.append(f"   改法：{issue.fix}")
    return "\n".join(lines)
