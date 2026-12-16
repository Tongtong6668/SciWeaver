"""模型连接测试。

对应 V0.4 任务书第五节。

用**一次最小请求**验证：API Key 是否有效、Base URL 是否正确、模型 ID 是否
可用、账户是否有额度、模型能否正常返回正文，并回报实际耗时与 token 用量。

连接测试会产生少量模型用量，具体以服务商账单为准。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .openai_compat import (
    ERROR_HINTS,
    LLMUsage,
    OpenAICompatClient,
    classify_error,
    error_message,
)

#: 连接测试用的最小提示
_TEST_PROMPT = "回复两个字：正常"


@dataclass
class ConnectionTestResult:
    """连接测试结果。"""

    ok: bool
    message: str = ""
    #: 错误类别键（失败时）
    error_kind: str = ""
    #: 实际耗时（毫秒）
    latency_ms: int = 0
    #: 模型返回的正文（截断）
    reply: str = ""
    usage: Optional[LLMUsage] = None
    #: 服务商返回的实际模型名
    served_model: str = ""
    #: 是否可以重试
    retryable: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "error_kind": self.error_kind,
            "latency_ms": self.latency_ms,
            "reply": self.reply,
            "usage": self.usage.as_dict() if self.usage else None,
            "served_model": self.served_model,
            "retryable": self.retryable,
        }


def probe_connection(
    *,
    model_id: str,
    api_key: str,
    base_url: str,
    timeout: int = 60,
    max_retries: int = 1,
    thinking_enabled: bool = False,
    reasoning_effort: str = "",
) -> ConnectionTestResult:
    """发起一次最小请求，验证模型服务是否可用。

    只做一次尝试（``max_retries=1``）——连接测试不该反复重试烧钱。

    函数名不叫 ``test_connection``：以 ``test_`` 开头的模块级函数会被
    pytest 当成测试用例收集。
    """
    if not (model_id and api_key and base_url):
        missing = []
        if not model_id:
            missing.append("模型 ID")
        if not api_key:
            missing.append("API Key")
        if not base_url:
            missing.append("Base URL")
        return ConnectionTestResult(
            ok=False,
            message=f"配置不完整，缺少：{'、'.join(missing)}",
            error_kind="bad_request",
        )

    started = time.time()
    try:
        client = OpenAICompatClient(
            model_id=model_id,
            api_key=api_key,
            base_url=base_url,
            max_tokens=64,
            timeout=timeout,
            max_retries=max_retries,
            thinking_enabled=thinking_enabled,
            reasoning_effort=reasoning_effort,
            temperature=0.0,
        )
        result = client.think_result([{"role": "user", "content": _TEST_PROMPT}])
    except Exception as exc:  # noqa: BLE001
        elapsed = int((time.time() - started) * 1000)
        kind = classify_error(exc)
        _hint, retryable = ERROR_HINTS.get(kind, ERROR_HINTS["unknown"])
        return ConnectionTestResult(
            ok=False,
            message=error_message(exc),
            error_kind=kind,
            latency_ms=elapsed,
            retryable=retryable,
        )

    elapsed = int((time.time() - started) * 1000)
    reply = (result.content or "").strip()
    if not reply:
        return ConnectionTestResult(
            ok=False,
            message="模型返回了空正文",
            error_kind="parse",
            latency_ms=elapsed,
            usage=result.usage,
        )

    usage = result.usage
    detail = f"{usage.input_tokens} 输入 / {usage.output_tokens} 输出 token" if usage else "未返回用量"
    return ConnectionTestResult(
        ok=True,
        message=f"连接成功 · {detail} · 耗时 {elapsed} ms",
        latency_ms=elapsed,
        reply=reply[:120],
        usage=usage,
        served_model=result.usage.model_id if usage else "",
    )


def list_models(
    *,
    api_key: str,
    base_url: str,
    timeout: int = 30,
) -> List[str]:
    """获取服务商可用模型列表。

    服务商不支持该接口时返回空列表——由用户手动填写模型 ID。
    """
    if not (api_key and base_url):
        return []
    try:
        from openai import OpenAI
    except ImportError:  # pragma: no cover
        return []
    try:
        from .endpoints import validate_endpoint
        client = OpenAI(
            api_key=api_key,
            base_url=validate_endpoint(base_url),
            timeout=timeout,
            max_retries=0,
        )
        response = client.models.list()
    except Exception:
        return []
    models: List[str] = []
    try:
        for item in response.data:
            model_id = getattr(item, "id", "") or ""
            if model_id:
                models.append(model_id)
    except Exception:
        return []
    return sorted(models)
