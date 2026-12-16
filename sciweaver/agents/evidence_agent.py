"""ReAct 证据搜集智能体。

两种后端，同一套工具：

``react``
    按 Hello-Agents 教程第四章第一节的文本协议实现：
    ``Thought / Action / Observation``，动作形如 ``tool[query]`` 或 ``Finish[答案]``。
    自己实现的原因是要精确回收每一步的 Observation（证据），而不仅是最终答案。

``framework``
    直接调用 HelloAgents 1.0.1 的 ``ReActAgent``（基于 Function Calling，
    内置 ``Thought`` / ``Finish`` 工具），工具同样是本项目的 ToolBox。
    证据通过 :attr:`ToolBox.capture` 回收。

**演示模式下的行为**：模型是占位，但**检索是真的**——直接按研究计划逐条调用
真实工具接口。因此演示模式拿到的文献是真实检索结果，只有写作环节是占位文本。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from ..llm.client import LLMClient, LLMError
from ..tools.base import ToolResult
from ..tools.registry import ToolBox
from .terminology import TermTranslation, build_search_queries, translate_term
from .types import STATUS_NOT_RUN, STATUS_VERIFIED, EvidenceBundle, ResearchPlan

#: 演示模式下逐条检索使用的核心文献源
DEFAULT_CORE_TOOLS = ["europe_pmc_search", "openalex_search", "crossref_lookup"]
#: 演示模式下每轮只调用一次的全局性工具（与具体检索式无关）
ONCE_TOOLS = ["who_gho_lookup", "iarc_classification"]

REACT_PROMPT = """你是一个有能力调用外部工具的科研检索助手。

可用工具：
{tools}

请严格按照以下格式回应：

Thought: 你的思考过程，说明下一步要检索什么、为什么。
Action: 你的行动，必须是以下格式之一：
- `tool_name[检索式]`：调用一个可用工具。
- `Finish[结论]`：当你认为证据已经足够时结束。

要求：
1. 每次只调用一个工具。
2. 检索式要具体（如 "asbestos mesothelioma incidence"），不要只写物质名。
3. 优先检索权威分类与系统综述，再补充人群流行病学证据。
4. 收集到能区分"危害识别"与"实际暴露风险"的证据后即可结束。

现在请开始。

选题：{question}
{term_hint}已执行步骤：
{history}
"""


class EvidenceAgent:
    """ReAct 证据搜集。"""

    def __init__(
        self,
        client: LLMClient,
        toolbox: ToolBox,
        *,
        backend: str = "react",
    ) -> None:
        self.client = client
        self.toolbox = toolbox
        self.backend = backend if backend in {"react", "framework"} else "react"

    # ------------------------------------------------------------------ #
    def collect(
        self,
        topic: str,
        plan: Optional[ResearchPlan] = None,
        *,
        max_steps: int = 6,
        tools_to_use: Optional[List[str]] = None,
        translation: Optional[TermTranslation] = None,
    ) -> EvidenceBundle:
        """执行检索，返回证据集合。"""
        # 先把中文物质名翻成英文检索词——英文库里用中文名检索只会静默返回 0 条
        translation = translation or translate_term(topic, self.client)
        if getattr(self.client, "demo", False):
            return self._collect_direct(
                topic, plan, tools_to_use=tools_to_use, translation=translation
            )
        if self.backend == "framework":
            return self._collect_framework(
                topic, plan, max_steps=max_steps, translation=translation
            )
        return self._collect_react(
            topic, plan, max_steps=max_steps, translation=translation
        )

    # ------------------------------------------------------------------ #
    # 后端 A：教程式文本协议
    # ------------------------------------------------------------------ #
    def _collect_react(
        self,
        topic: str,
        plan: Optional[ResearchPlan],
        *,
        max_steps: int,
        translation: Optional[TermTranslation] = None,
    ) -> EvidenceBundle:
        history: List[str] = []
        records: List[Dict[str, Any]] = []
        summaries: List[str] = []
        failures: List[str] = []

        tool_names = self.toolbox.names()
        allowed = set(tool_names)
        for _ in range(max(1, max_steps)):
            prompt = REACT_PROMPT.format(
                tools=self.toolbox.describe(),
                question=topic + ("\n研究计划：" + _plan_hint(plan) if plan else ""),
                term_hint=_term_hint(translation),
                history="\n".join(history) if history else "（尚未执行）",
            )
            try:
                response = self.client.think([{"role": "user", "content": prompt}], temperature=0.1)
            except LLMError as exc:
                failures.append(f"模型调用失败：{exc}")
                break

            thought, action = _parse_output(response)
            if thought:
                history.append(f"Thought: {thought}")
            if not action:
                failures.append("模型输出无法解析出 Action，流程终止")
                break

            if action.startswith("Finish"):
                break

            tool_name, tool_input = _parse_action(action)
            if not tool_name or not tool_input:
                history.append(f"Observation: Action 格式无效（{action}）")
                continue
            if allowed and tool_name not in allowed:
                history.append(f"Observation: 未注册的工具 {tool_name}")
                continue

            result = self.toolbox.run(tool_name, tool_input)
            records.extend(result.records)
            summaries.append(result.summary())
            if not result.ok:
                failures.append(f"{tool_name}: {result.error}")
                history.append(f"Observation: 检索失败 —— {result.error}")
            else:
                history.append(f"Observation: {result.content[:1200]}")

        bundle = EvidenceBundle(
            topic=topic,
            records=_dedupe(records),
            tool_summaries=summaries,
            failures=failures,
            status=STATUS_VERIFIED if records else STATUS_NOT_RUN,
        )
        return bundle

    # ------------------------------------------------------------------ #
    # 后端 B：HelloAgents ReActAgent
    # ------------------------------------------------------------------ #
    def _collect_framework(
        self,
        topic: str,
        plan: Optional[ResearchPlan],
        *,
        max_steps: int,
        translation: Optional[TermTranslation] = None,
    ) -> EvidenceBundle:
        raw_llm = getattr(self.client, "raw_llm", None)
        if raw_llm is None:
            return self._collect_react(
                topic, plan, max_steps=max_steps, translation=translation
            )

        try:
            from hello_agents import ReActAgent
        except ImportError:
            return self._collect_react(
                topic, plan, max_steps=max_steps, translation=translation
            )

        self.toolbox.capture.clear()
        registry = self.toolbox.build_framework_registry()
        agent = ReActAgent(
            name="sciweaver-evidence",
            llm=raw_llm,
            tool_registry=registry,
            max_steps=max(1, max_steps),
        )
        question = topic if plan is None else f"{topic}\n检索目标：{_plan_hint(plan)}"
        question = f"{question}\n{_term_hint(translation)}"
        try:
            agent.run(question)
        except Exception as exc:  # noqa: BLE001
            return EvidenceBundle(
                topic=topic,
                status=STATUS_NOT_RUN,
                failures=[f"框架 ReAct 执行异常：{exc}"],
            )

        results: List[ToolResult] = list(self.toolbox.capture)
        records: List[Dict[str, Any]] = []
        summaries: List[str] = []
        failures: List[str] = []
        for result in results:
            records.extend(result.records)
            summaries.append(result.summary())
            if not result.ok:
                failures.append(f"{result.source}: {result.error}")

        return EvidenceBundle(
            topic=topic,
            records=_dedupe(records),
            tool_summaries=summaries,
            failures=failures,
            status=STATUS_VERIFIED if records else STATUS_NOT_RUN,
        )

    # ------------------------------------------------------------------ #
    # 演示模式：模型占位，检索照常真实执行
    # ------------------------------------------------------------------ #
    def _collect_direct(
        self,
        topic: str,
        plan: Optional[ResearchPlan],
        *,
        tools_to_use: Optional[List[str]] = None,
        translation: Optional[TermTranslation] = None,
    ) -> EvidenceBundle:
        """演示模式：模型占位，检索照常真实执行。

        调用预算被刻意压到很低——演示模式的价值是让人看到真实检索结果，
        不是刷接口。逐条检索用三个核心源，WHO 负担数据与 IARC 各调用一次。
        """
        translation = translation or translate_term(topic, self.client)
        queries = _plan_queries(topic, plan, translation)
        available = set(self.toolbox.names())
        core = [n for n in (tools_to_use or DEFAULT_CORE_TOOLS) if n in available]
        if not core:
            # 自定义工具箱（如测试替身）没有核心源时，退回全部可用工具
            core = list(self.toolbox.names())
        per_query = core
        once = [n for n in ONCE_TOOLS if n in available and n not in per_query]

        records: List[Dict[str, Any]] = []
        summaries: List[str] = []
        failures: List[str] = []

        # 翻译不到英文检索词时，如实记一条失败（而不是悄悄用中文名检索英文库）
        if not translation.ok and translation.status == STATUS_NOT_RUN:
            failures.append(f"术语翻译：{translation.note}")

        # 并行执行：检索是 IO 密集型，串行会让一轮检索耗时叠加
        jobs: List[tuple[str, str, Dict[str, Any]]] = []
        for query_index, query in enumerate(queries):
            for name in per_query:
                # OpenAlex 匿名池按出口 IP 限流，429 很常见；只让它承担首个检索式，
                # 其余检索交给 EPMC / Crossref，避免把配额耗在重复请求上
                if name == "openalex_search" and query_index >= 1:
                    continue
                if name in self.toolbox.names():
                    jobs.append((name, query, {}))
        for name in once:
            if name == "who_gho_lookup" and not (plan and re.search("疾病负担|归因死亡|burden", _plan_hint(plan), re.I)):
                continue
            # IARC 官方列表页是英文的，中文名匹配不到 → 传英文名过去
            kwargs: Dict[str, Any] = {}
            if name == "iarc_classification":
                kwargs["english_names"] = translation.all_names
            jobs.append((name, "OCC_11" if name == "who_gho_lookup" else translation.english or topic, kwargs))

        if jobs:
            # 并发度压到 4：公开接口（尤其 EBI）对同源并发很敏感，
            # 打太满会把本来能成功的请求挤成超时/503
            with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
                futures = {
                    pool.submit(self.toolbox.run, name, query, **kwargs): (name, query)
                    for name, query, kwargs in jobs
                }
                for future in as_completed(futures):
                    name, query = futures[future]
                    try:
                        result = future.result()
                    except Exception as exc:  # noqa: BLE001
                        failures.append(f"{name} ← 「{query}」：工具异常 {exc}")
                        continue
                    records.extend(result.records)
                    summaries.append(f"{name} ← 「{query}」：{result.summary()}")
                    if not result.ok:
                        failures.append(f"{name} ← 「{query}」：{result.error}")

        return EvidenceBundle(
            topic=topic,
            records=_dedupe(records),
            tool_summaries=summaries,
            failures=failures,
            status=STATUS_VERIFIED if records else STATUS_NOT_RUN,
            demo=True,
        )


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #

_THOUGHT_RE = re.compile(r"Thought:\s*(.*?)(?=\nAction:|$)", re.S)
_ACTION_RE = re.compile(r"Action:\s*(.*?)$", re.S)
_ACTION_CALL_RE = re.compile(r"^([A-Za-z0-9_]+)\[(.*)\]$", re.S)


def _parse_output(text: str) -> Tuple[Optional[str], Optional[str]]:
    text = text or ""
    thought_match = _THOUGHT_RE.search(text)
    action_match = _ACTION_RE.search(text)
    thought = thought_match.group(1).strip() if thought_match else None
    action = action_match.group(1).strip() if action_match else None
    if action:
        action = action.split("\n")[0].strip().strip("`").strip()
    return thought, action


def _parse_action(action: str) -> Tuple[Optional[str], str]:
    match = _ACTION_CALL_RE.match(action or "")
    if not match:
        return None, ""
    return match.group(1), match.group(2).strip()


def _plan_hint(plan: ResearchPlan) -> str:
    return "；".join(step.step for step in plan.steps[:5])


def _term_hint(translation: Optional[TermTranslation]) -> str:
    """给模型看的检索词提示（把英文名与同义词直接告诉它）。"""
    if translation is None or not translation.ok:
        return ""
    names = translation.all_names
    hint = f"英文检索词（检索式请使用英文）：{', '.join(names)}\n"
    if translation.note:
        hint += f"术语来源：{translation.note}\n"
    return hint


def _plan_queries(
    topic: str,
    plan: Optional[ResearchPlan],
    translation: Optional[TermTranslation] = None,
) -> List[str]:
    """由选题与计划生成若干检索式。

    检索式主干用**英文**物质名（中文名在英文库里静默返回 0 条），
    再叠加计划里的证据类型作为限定词。
    """
    translation = translation or translate_term(topic)
    keywords: List[str] = []
    if plan:
        for step in plan.steps[:4]:
            keyword = (step.evidence_type or "").strip()
            if keyword:
                keywords.append(keyword)

    queries = build_search_queries(topic, translation, extra_keywords=keywords, limit=6)
    if not queries:
        # 翻译失败时退回原始选题，并让上层知道这次检索很可能打不中
        queries = [(topic or "").strip()]
    return queries[:3]


def _dedupe(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按 DOI / PMID / 标题去重。"""
    seen = set()
    unique: List[Dict[str, Any]] = []
    for record in records:
        key = (
            record.get("doi")
            or record.get("pmid")
            or (record.get("title") or "")[:80].lower()
            or id(record)
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(record)
    return unique
