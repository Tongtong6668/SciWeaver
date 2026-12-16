"""大模型访问层。

**唯一允许出现 ``openai`` / ``hello_agents`` 的模块。** 其余业务代码只依赖
:class:`LLMClient` 协议，因此更换模型服务时无需改动其他模块。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Protocol, Sequence, runtime_checkable

from ..config import LLMConfig, Settings, get_settings

Message = dict[str, Any]


class LLMError(RuntimeError):
    """模型调用失败。"""


@runtime_checkable
class LLMClient(Protocol):
    """大模型客户端协议。"""

    #: 是否处于演示模式（产出为明确标记的占位内容，非真实模型输出）
    demo: bool

    def think(
        self, messages: Sequence[Message], *, temperature: float | None = None
    ) -> str:
        """返回模型文本输出。"""

    def think_json(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        default: Any = None,
    ) -> Any:
        """要求模型返回 JSON 并解析；失败时返回 ``default``。"""


# --------------------------------------------------------------------------- #
# 真实客户端：基于 HelloAgents 的 HelloAgentsLLM（OpenAI 兼容）
# --------------------------------------------------------------------------- #


class HelloAgentsClient:
    """对 ``hello_agents.HelloAgentsLLM`` 的薄封装。

    框架侧负责：适配器自动选择（OpenAI / Anthropic / Gemini）、Function Calling、
    流式输出。本类只负责：重试、超时、结构化输出解析。
    """

    demo = False

    def __init__(self, config: LLMConfig | None = None, *, retries: int = 3) -> None:
        self.config = config or get_settings().llm
        if not self.config.configured:
            raise LLMError(
                "模型服务未配置：需要同时提供 LLM_MODEL_ID、LLM_API_KEY、LLM_BASE_URL。"
            )
        self.retries = max(1, retries)
        self._llm = self._build()

    def _build(self):
        try:
            from hello_agents import HelloAgentsLLM
        except ImportError as exc:  # pragma: no cover - 依赖缺失时的兜底
            raise LLMError(
                "未安装 hello-agents 包。请执行：pip install -r requirements.txt"
            ) from exc

        return HelloAgentsLLM(
            model=self.config.model_id,
            api_key=self.config.api_key,
            base_url=self.config.base_url,
            temperature=self.config.temperature,
            max_tokens=self.config.max_tokens,
            timeout=self.config.timeout,
        )

    @property
    def raw_llm(self):
        """暴露底层的 ``HelloAgentsLLM``，供需要原生类型的场景（如框架 ReActAgent）使用。"""
        return self._llm

    def think(
        self, messages: Sequence[Message], *, temperature: float | None = None
    ) -> str:
        payload = [dict(m) for m in messages]
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                text = self._llm.think(payload, temperature=temperature)
                if text is None or not str(text).strip():
                    raise LLMError("模型返回空响应")
                return str(text).strip()
            except Exception as exc:  # noqa: BLE001 - 需要统一转换为 LLMError
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(1.5 * (2**attempt))
        raise LLMError(f"模型调用失败（已重试 {self.retries} 次）：{last_error}")

    def think_json(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        default: Any = None,
    ) -> Any:
        raw = self.think(messages, temperature=temperature)
        return parse_json_loose(raw, default=default)


# --------------------------------------------------------------------------- #
# 演示客户端：无 Key 时使用，产出明确标记的占位内容
# --------------------------------------------------------------------------- #

DEMO_BANNER = "【演示数据】本内容由演示模式生成，未调用真实模型或真实检索接口。"


class DemoClient:
    """演示模式客户端。

    重要约束：**绝不冒充真实结果**。所有产出都带 ``【演示数据】`` 标记，
    并且不返回任何看起来像真实文献的条目（文献条目在演示模式下一律为空）。
    """

    demo = True

    def __init__(self, config: LLMConfig | None = None) -> None:
        self.config = config or get_settings().llm
        #: 演示原因（如"未配置 API Key"）——供 UI 如实标注执行方式
        self.last_error = ""

    def think(
        self, messages: Sequence[Message], *, temperature: float | None = None
    ) -> str:
        hint = ""
        for message in messages:
            content = str(message.get("content", ""))
            match = re.search(r"【演示占位：(.{0,40}?)】", content)
            if match:
                hint = match.group(1)
                break
        if not hint:
            hint = "模型输出占位"
        return f"{DEMO_BANNER}\n\n（未配置 LLM_API_KEY，此处为 {hint} 的占位文本。）"

    def think_json(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        default: Any = None,
    ) -> Any:
        return default if default is not None else {}


# --------------------------------------------------------------------------- #
# JSON 解析
# --------------------------------------------------------------------------- #

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def parse_json_loose(raw: str, default: Any = None) -> Any:
    """从模型输出中宽松提取 JSON。

    依次尝试：直接解析 → 去围栏 → 截取首个平衡的 ``{}`` / ``[]``。
    """
    if raw is None:
        return default
    text = str(raw).strip()
    if not text:
        return default

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fence = _FENCE_RE.search(text)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            text = fence.group(1).strip()

    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escape = False
        for idx in range(start, len(text)):
            ch = text[idx]
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    candidate = text[start : idx + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break
    return default


# --------------------------------------------------------------------------- #
# 工厂
# --------------------------------------------------------------------------- #


def build_client(settings: Settings | None = None) -> LLMClient:
    """按配置构造客户端。

    有完整 Key 且未强制演示模式 → 真实客户端；
    否则 → 演示客户端（产出带明确标记）。
    """
    settings = settings or get_settings()
    if settings.llm.configured and not settings.demo_mode:
        return HelloAgentsClient(settings.llm)
    return DemoClient(settings.llm)
