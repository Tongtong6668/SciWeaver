"""Plan-and-Solve：研究计划生成。

对应 Hello-Agents 教程第四章第二节的做法：Planner 先产出结构化计划，
Executor 再逐步执行。这里把"计划"独立成可持久化、可人工修改的中间产物。

* 真实模型模式：要求模型输出 JSON 计划。
* 演示模式或解析失败：回退到内置的通用检索计划（**明确标注为模板**，
  不冒充模型规划结果）。
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..llm.client import LLMClient, LLMError
from ..llm.prompts import PLANNER_SYSTEM, PLANNER_USER
from .types import STATUS_NOT_RUN, STATUS_VERIFIED, ResearchPlan, ResearchStep

#: 兜底计划（模板，非模型输出）
FALLBACK_STEPS = [
    {
        "step": "检索权威机构的致癌性分类与证据等级",
        "source": "IARC / WHO",
        "evidence_type": "分类结论",
        "purpose": "确认该物质是否被列入权威致癌物清单及其分组，需核实",
    },
    {
        "step": "检索该物质的化学、毒理与作用机制综述",
        "source": "学术综述",
        "evidence_type": "机制",
        "purpose": "说明该物质如何造成损伤，为科普解释提供依据",
    },
    {
        "step": "检索人群流行病学证据（队列、病例对照）",
        "source": "PubMed / Europe PMC",
        "evidence_type": "人群证据",
        "purpose": "判断暴露与疾病关联的强度与一致性",
    },
    {
        "step": "检索主要暴露场景、暴露途径与剂量-反应关系",
        "source": "学术综述 / 权威技术报告",
        "evidence_type": "暴露数据",
        "purpose": "区分危害识别与实际暴露风险的关键证据",
    },
    {
        "step": "检索公众健康建议与风险沟通口径",
        "source": "WHO / 疾控机构",
        "evidence_type": "分类结论",
        "purpose": "获得权威机构对公众的表述方式，避免生成误导性健康建议",
    },
]


class ResearchPlanner:
    """研究计划生成器。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client

    def plan(self, topic: str, *, min_steps: int = 3, max_steps: int = 6) -> ResearchPlan:
        topic = (topic or "").strip()
        if not topic:
            return ResearchPlan(topic=topic, steps=[], status=STATUS_NOT_RUN, note="选题为空")

        if getattr(self.client, "demo", False):
            return ResearchPlan(
                topic=topic,
                steps=[ResearchStep(**s) for s in FALLBACK_STEPS],
                status=STATUS_NOT_RUN,
                note="演示模式：使用内置模板计划，非模型规划结果",
            )

        messages = [
            {"role": "system", "content": PLANNER_SYSTEM},
            {
                "role": "user",
                "content": PLANNER_USER.format(
                    topic=topic, min_steps=min_steps, max_steps=max_steps
                ),
            },
        ]
        try:
            payload = self.client.think_json(messages, temperature=0.2)
        except LLMError as exc:
            return ResearchPlan(
                topic=topic,
                steps=[ResearchStep(**s) for s in FALLBACK_STEPS],
                status=STATUS_NOT_RUN,
                note=f"计划生成失败，回退模板：{exc}",
            )

        steps = _normalize_plan(payload)
        if not steps:
            return ResearchPlan(
                topic=topic,
                steps=[ResearchStep(**s) for s in FALLBACK_STEPS],
                status=STATUS_NOT_RUN,
                note="模型输出无法解析为计划，回退模板",
            )

        return ResearchPlan(topic=topic, steps=steps, status=STATUS_VERIFIED)


def _normalize_plan(payload: Any) -> List[ResearchStep]:
    """把模型输出规整为 :class:`ResearchStep` 列表。"""
    if isinstance(payload, dict):
        payload = payload.get("steps") or payload.get("plan") or []
    if not isinstance(payload, list):
        return []

    steps: List[ResearchStep] = []
    for item in payload:
        if isinstance(item, str):
            steps.append(ResearchStep(step=item.strip()))
            continue
        if not isinstance(item, dict):
            continue
        text = str(item.get("step") or item.get("description") or item.get("title") or "").strip()
        if not text:
            continue
        steps.append(
            ResearchStep(
                step=text,
                source=str(item.get("source") or "").strip(),
                evidence_type=str(item.get("evidence_type") or "").strip(),
                query=str(item.get("query") or "").strip(),
                purpose=str(item.get("purpose") or "").strip(),
            )
        )
    return steps
