"""工具层测试（离线，不访问外网）。"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from sciweaver.tools.base import ToolResult, format_records_for_llm
from sciweaver.tools.registry import ToolBox


class FakeTool:
    """测试用假工具。"""

    def __init__(self, name: str = "fake_search", ok: bool = True) -> None:
        self.name = name
        self.source = "Fake"
        self.description = "假工具，用于测试"
        self.ok = ok
        self.calls: list[str] = []

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        self.calls.append(query)
        if not self.ok:
            return ToolResult.failure(self.source, "模拟失败")
        return ToolResult(
            ok=True,
            content=f"[1] {query} 的结果",
            records=[{"title": f"{query} 的标题", "doi": "10.1/x", "source": self.source}],
            source=self.source,
        )


def test_toolbox_register_and_run():
    toolbox = ToolBox([FakeTool()])
    assert toolbox.names() == ["fake_search"]
    result = toolbox.run("fake_search", "石棉")
    assert result.ok is True
    assert len(result.records) == 1
    assert "石棉" in result.content


def test_toolbox_unknown_tool_returns_failure():
    toolbox = ToolBox([FakeTool()])
    result = toolbox.run("missing", "x")
    assert result.ok is False
    assert "未注册" in result.error


def test_toolbox_captures_results():
    toolbox = ToolBox([FakeTool()])
    toolbox.run("fake_search", "a")
    toolbox.run("fake_search", "b")
    assert len(toolbox.capture) == 2


def test_tool_exception_is_contained():
    class Boom:
        name = "boom"
        source = "Boom"
        description = "会抛异常的工具"

        def run(self, query: str, **kwargs: Any) -> ToolResult:
            raise RuntimeError("内部错误")

    toolbox = ToolBox([Boom()])
    result = toolbox.run("boom", "x")
    assert result.ok is False
    assert "内部错误" in result.error


def test_framework_registry_adapter():
    """把项目工具适配成 HelloAgents Tool，并验证 ToolRegistry 能识别。"""
    toolbox = ToolBox([FakeTool()])
    registry = toolbox.build_framework_registry()

    names = registry.list_tools()
    assert "fake_search" in names

    response = registry.execute_tool("fake_search", "石棉")
    assert _status_of(response) == "success"
    assert response.data["record_count"] == 1
    assert len(toolbox.capture) == 1


def test_framework_registry_error_response():
    toolbox = ToolBox([FakeTool(ok=False)])
    registry = toolbox.build_framework_registry()
    response = registry.execute_tool("fake_search", "石棉")
    assert _status_of(response) == "error"


def _status_of(response) -> str:
    """ToolResponse.status 是枚举，取其 value 便于断言。"""
    status = getattr(response, "status", "")
    return str(getattr(status, "value", status))


def test_format_records_for_llm():
    records = [{"title": "T", "journal": "J", "year": "2020", "abstract": "A" * 900}]
    text = format_records_for_llm(records)
    assert "[1]" in text
    assert "…" in text
    assert format_records_for_llm([]) == "（无记录）"


def test_default_toolbox_builds():
    from sciweaver.tools.registry import build_default_toolbox

    toolbox = build_default_toolbox(include_unreachable=False)
    names = toolbox.names()
    assert "europe_pmc_search" in names
    assert "openalex_search" in names
    assert "crossref_lookup" in names
    assert "who_gho_lookup" in names
