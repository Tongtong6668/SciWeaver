"""LLM 访问层。

对外只暴露 :class:`LLMClient` 协议与工厂函数，屏蔽底层实现。
"""

from __future__ import annotations

from .client import (
    DEMO_BANNER,
    DemoClient,
    HelloAgentsClient,
    LLMClient,
    LLMError,
    build_client,
    parse_json_loose,
)

__all__ = [
    "LLMClient",
    "LLMError",
    "HelloAgentsClient",
    "DemoClient",
    "build_client",
    "parse_json_loose",
    "DEMO_BANNER",
]
