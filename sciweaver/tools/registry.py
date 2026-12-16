"""工具注册表。

两套接口并存：

* :class:`ToolBox` —— 项目内部使用的轻量注册表（不依赖框架，可单测）。
* :meth:`ToolBox.build_framework_registry` —— 把同一批工具适配成
  HelloAgents 的 ``Tool`` / ``ToolRegistry``，供 ``ReActAgent`` 等智能体直接调用。

同一份工具定义服务两条链路，避免"框架里能用的工具"和"项目自己调的工具"两套实现。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from .base import HTTPClient, ResearchTool, ToolResult


class ToolBox:
    """项目内部工具箱。"""

    def __init__(self, tools: Optional[Iterable[ResearchTool]] = None) -> None:
        self._tools: Dict[str, ResearchTool] = {}
        #: 所有执行过的工具结果都会追加到这里，便于智能体回收证据
        self.capture: List[ToolResult] = []
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: ResearchTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ResearchTool]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return list(self._tools.keys())

    def describe(self) -> str:
        return "\n".join(f"- {t.name}（{t.source}）：{t.description}" for t in self._tools.values())

    def run(self, name: str, query: str, **kwargs: Any) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult.failure("toolbox", f"未注册的工具：{name}")
        try:
            result = tool.run(query, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 工具层不允许抛出
            result = ToolResult.failure(getattr(tool, "source", name), f"工具执行异常：{exc}")
        self.capture.append(result)
        return result

    def run_all(self, query: str, **kwargs: Any) -> List[ToolResult]:
        """依次执行全部工具（用于一次性抓取多源证据）。"""
        return [self.run(name, query, **kwargs) for name in self._tools]

    # ------------------------------------------------------------------ #
    # 框架适配
    # ------------------------------------------------------------------ #
    def build_framework_registry(self):
        """构造 HelloAgents ``ToolRegistry``。

        框架侧 ``Tool`` 协议要求：

        * ``__init__(name, description)``
        * ``run(parameters: dict) -> ToolResponse``
        * ``get_parameters() -> list[ToolParameter]``
        """
        from hello_agents.tools.base import Tool, ToolParameter, ToolResponse
        from hello_agents.tools.registry import ToolRegistry

        toolbox = self

        class _ResearchToolAdapter(Tool):
            def __init__(self, research_tool: ResearchTool) -> None:
                super().__init__(
                    name=research_tool.name,
                    description=research_tool.description,
                )
                self.research_tool = research_tool

            def run(self, parameters: Dict[str, Any]):
                query = _extract_query(parameters)
                result = toolbox.run(self.research_tool.name, query)
                if not result.ok:
                    return ToolResponse.error(
                        code="TOOL_FAILED",
                        message=f"{result.source} 检索失败：{result.error}",
                        context={"tool_name": self.name, "query": query},
                    )
                return ToolResponse.success(
                    text=result.content,
                    data={
                        "source": result.source,
                        "record_count": len(result.records),
                        "records": result.records[:20],
                        "is_demo": result.is_demo,
                    },
                    context={"tool_name": self.name, "query": query},
                )

            def get_parameters(self):
                return [
                    ToolParameter(
                        name="query",
                        type="string",
                        description="检索关键词或检索式",
                        required=True,
                    )
                ]

        registry = ToolRegistry()
        for research_tool in self._tools.values():
            registry.register_tool(_ResearchToolAdapter(research_tool))
        return registry


# --------------------------------------------------------------------------- #
# 参数提取
# --------------------------------------------------------------------------- #


def _extract_query(parameters: Any) -> str:
    """从框架传入的参数中取出查询串。

    框架在不同调用路径下传入的形态不同：

    * ``ToolRegistry.execute_tool(name, "文本")`` → 直接传字符串；
    * 原生 Function Calling → 传参数字典，或其 JSON 字符串。

    三种形态都要兼容。
    """
    if parameters is None:
        return ""
    if isinstance(parameters, dict):
        return str(parameters.get("query") or parameters.get("input") or "").strip()
    if isinstance(parameters, (bytes, bytearray)):
        parameters = parameters.decode("utf-8", errors="ignore")
    text = str(parameters).strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                return str(payload.get("query") or payload.get("input") or "").strip()
        except json.JSONDecodeError:
            pass
    return text


# --------------------------------------------------------------------------- #
# 默认工具箱
# --------------------------------------------------------------------------- #


def build_default_toolbox(
    *,
    timeout: int = 30,
    retries: int = 3,
    user_agent: str = "SciWeaver/0.1 (+local research assistant)",
    pubmed_api_key: str = "",
    openalex_mailto: str = "",
    include_unreachable: bool = True,
) -> ToolBox:
    """构造默认工具箱。

    ``include_unreachable`` 为 ``True`` 时会把本机网络可能不可达的
    PubMed / IARC 也注册进来——它们会如实报错，并被编排层用于降级提示。
    """
    from .literature import (
        CrossrefTool,
        EuropePMCTool,
        IarcTool,
        OpenAlexTool,
        PubMedTool,
        WhoGhoTool,
    )

    client = HTTPClient(timeout=timeout, retries=retries, user_agent=user_agent)
    epmc = EuropePMCTool(client)

    tools: List[ResearchTool] = [
        epmc,
        OpenAlexTool(client, mailto=openalex_mailto),
        CrossrefTool(client),
        WhoGhoTool(client),
    ]
    if include_unreachable:
        tools.extend([PubMedTool(client, api_key=pubmed_api_key), IarcTool(client, epmc=epmc)])

    return ToolBox(tools)
