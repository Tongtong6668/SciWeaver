"""OpenAI 兼容直连客户端（阶段 A）。

对应 V0.4 任务书第三、五节。

**为什么不用 ``HelloAgentsLLM``**

框架的 ``HelloAgentsLLM._call_kwargs`` 只把 ``temperature`` 与
``max_tokens`` 传给适配器，``extra_body`` 之类的参数会在中途被丢掉——
而 DeepSeek 的思考模式正是靠 ``extra_body={"thinking": {...}}`` 传参的。
``HelloAgentsLLM.__init__`` 也只在 kwargs 里出现
``messages/tools/stream/model/tool_choice`` 时才保存它们。

所以这里直接用**官方 OpenAI SDK**（项目已依赖 ``openai==1.109.1``），
自己实现薄薄一层：

* 支持 ``extra_body``（thinking 模式）、``reasoning_effort``；
* 采集 token 用量（含缓存命中与推理 token）；
* **不把推理内容混进正文**——``reasoning_content`` 单独返回；
* 错误按 HTTP 状态码精确分类，便于 UI 给出可执行的提示；
* 认证失败 / 余额不足 / 参数错误**不重试**，超时与限流才有限重试。

不安装任何第三方 SDK。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .client import LLMError, Message, parse_json_loose
from .endpoints import validate_endpoint


# --------------------------------------------------------------------------- #
# 错误分类
# --------------------------------------------------------------------------- #

#: 错误类别 → 中文提示与"是否可重试"
ERROR_HINTS: Dict[str, Tuple[str, bool]] = {
    "auth": ("401 身份验证失败：API Key 无效或已失效，请检查密钥是否填错、是否已过期", False),
    "payment": ("402 余额不足：账户额度已用尽，请充值后重试", False),
    "permission": ("403 权限限制：该 API Key 无权访问此模型或接口", False),
    "rate_limit": ("429 频率或额度限制：请稍后重试，或降低并发与请求频率", True),
    "timeout": ("网络超时：请求未在超时时间内完成，可增大超时时间或重试", True),
    "tls": ("TLS 证书错误：连接不安全。不会关闭证书校验，请检查网络代理或证书链", False),
    "model_not_found": ("模型名称错误：该模型 ID 在此服务商不可用，请核对模型列表", False),
    "bad_request": ("请求参数不被支持：请检查模型参数（思考模式下 temperature 无效、tool_choice 不能为 required）", False),
    "parse": ("返回结构解析失败：模型未按预期返回 JSON，可重试或降低任务复杂度", False),
    "network": ("网络连接失败：无法连接到该 Base URL，请检查地址与网络", True),
    "unknown": ("模型调用失败：未知错误", False),
}


#: HTTP 状态码 → 错误类别
_STATUS_CODE_KEYS: Dict[int, str] = {
    400: "bad_request",
    401: "auth",
    402: "payment",
    403: "permission",
    404: "model_not_found",
    422: "bad_request",
    429: "rate_limit",
}


def classify_error(exc: BaseException) -> str:
    """把异常归类到 :data:`ERROR_HINTS` 的键。"""
    if getattr(exc, "error_kind", None) in ERROR_HINTS:
        return exc.error_kind
    name = type(exc).__name__.lower()
    text = str(exc).lower()

    # 1) 先看 HTTP 状态码——OpenAI SDK 的 APIStatusError 带 status_code
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if isinstance(status, int) and status in _STATUS_CODE_KEYS:
        return _STATUS_CODE_KEYS[status]

    # 2) 再从消息文本里找状态码（SDK 消息形如 "Error code: 401 - ..."）
    import re as _re

    match = _re.search(r"(?:error code|status code)[:\s]*(\d{3})", text)
    if match:
        code = int(match.group(1))
        if code in _STATUS_CODE_KEYS:
            return _STATUS_CODE_KEYS[code]

    if "timeout" in name or "timed out" in text or "timeout" in text:
        return "timeout"
    if "ssl" in name or "certificate" in text or "sslerror" in text:
        return "tls"
    if "modelnotfound" in name or "does not exist" in text:
        return "model_not_found"
    if "connection" in name or "network" in name:
        if "refused" in text:
            return "network"
        return "network"
    return "unknown"


def error_message(exc: BaseException) -> str:
    """错误的中文说明。"""
    kind = classify_error(exc)
    hint, _retryable = ERROR_HINTS.get(kind, ERROR_HINTS["unknown"])
    return f"{hint}（原始错误：{type(exc).__name__}）"


def is_retryable(exc: BaseException) -> bool:
    """该错误是否值得重试。"""
    kind = classify_error(exc)
    _hint, retryable = ERROR_HINTS.get(kind, ERROR_HINTS["unknown"])
    return retryable


# --------------------------------------------------------------------------- #
# 用量
# --------------------------------------------------------------------------- #


@dataclass
class LLMUsage:
    """一次请求的 token 用量与耗时。"""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0
    model_id: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "latency_ms": self.latency_ms,
            "model_id": self.model_id,
        }


@dataclass
class LLMResult:
    """模型返回结果。

    ``reasoning_content`` 与 ``content`` **严格分开**——推理内容不进正文。
    """

    content: str
    reasoning_content: str = ""
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #


class OpenAICompatClient:
    """OpenAI 兼容接口的直连客户端。"""

    demo = False

    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        base_url: str,
        max_tokens: int = 8192,
        timeout: int = 120,
        max_retries: int = 3,
        thinking_enabled: bool = False,
        reasoning_effort: str = "",
        temperature: Optional[float] = None,
    ) -> None:
        if not (model_id and api_key and base_url):
            raise LLMError("模型服务未配置：需要模型 ID、API Key 与 Base URL")
        self.model_id = model_id
        self.api_key = api_key
        try:
            self.base_url = validate_endpoint(base_url)
        except ValueError as exc:
            raise LLMError(str(exc)) from None
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.thinking_enabled = thinking_enabled
        self.reasoning_effort = reasoning_effort
        self.temperature = temperature
        self._client: Any = None
        #: 最近一次请求的用量（供上层记账）
        self.last_usage: Optional[LLMUsage] = None
        # Hooks execute once per actual request, including retries and failed requests.
        self.before_request = None
        self.after_request = None

    # -- 内部 ---------------------------------------------------------- #

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:  # pragma: no cover
                raise LLMError("未安装 openai 包，请执行 pip install -r requirements.txt") from exc
            self._client = OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout,
                max_retries=0,  # 重试由本类控制，便于区分错误类型
            )
        return self._client

    def _request_kwargs(self, *, temperature: Optional[float], json_mode: bool) -> Dict[str, Any]:
        """组装请求参数——按服务商能力差异处理。

        官方核实（2026-12-14）：

        * DeepSeek 思考模式下 ``temperature`` **无效**，且
          ``tool_choice="required"`` 返回 400；
        * ``reasoning_effort`` 取 ``low`` / ``high`` / ``max``。
        """
        kwargs: Dict[str, Any] = {
            "model": self.model_id,
            "max_tokens": self.max_tokens,
        }
        if self.thinking_enabled:
            # 思考模式：走 extra_body，不传 temperature
            extra: Dict[str, Any] = {"thinking": {"type": "enabled"}}
            if self.reasoning_effort:
                extra["reasoning_effort"] = self.reasoning_effort
            kwargs["extra_body"] = extra
        else:
            from urllib.parse import urlsplit
            if urlsplit(self.base_url).hostname == "api.deepseek.com":
                kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
            value = self.temperature if temperature is None else temperature
            if value is not None:
                kwargs["temperature"] = value
            if self.reasoning_effort and "extra_body" not in kwargs:
                kwargs["reasoning_effort"] = self.reasoning_effort
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return kwargs

    def _call(
        self,
        messages: Sequence[Message],
        *,
        temperature: Optional[float],
        json_mode: bool,
    ) -> LLMResult:
        self.last_usage = None
        payload = [dict(m) for m in messages]
        kwargs = self._request_kwargs(temperature=temperature, json_mode=json_mode)

        last_error: Optional[BaseException] = None
        for attempt in range(self.max_retries):
            if self.before_request:
                self.before_request()
            started = time.time()
            try:
                response = self._get_client().chat.completions.create(
                    messages=payload, **kwargs
                )
                latency = int((time.time() - started) * 1000)
                result = self._to_result(response, latency)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if self.after_request:
                    self.after_request(None, classify_error(exc), int((time.time() - started) * 1000))
                if attempt < self.max_retries - 1 and is_retryable(exc):
                    # 尊重 Retry-After（若服务端给出）
                    delay = self._retry_delay(exc, attempt)
                    time.sleep(delay)
                    continue
                break
            else:
                if self.after_request:
                    self.after_request(result.usage if getattr(response, "usage", None) is not None else None,
                                       "length" if result.finish_reason == "length" else "", latency)
                if result.finish_reason == "length":
                    error = LLMError("模型输出达到长度限制，拒绝将截断内容作为完整结果")
                    error.error_kind = "length"
                    raise error
                return result
        assert last_error is not None
        error = LLMError(error_message(last_error))
        error.error_kind = classify_error(last_error)
        raise error from None

    @staticmethod
    def _retry_delay(exc: BaseException, attempt: int) -> float:
        """退避时间；服务端给了 Retry-After 就用它。"""
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None) or {}
        raw = headers.get("retry-after") if hasattr(headers, "get") else None
        if raw:
            try:
                return min(30.0, float(raw))
            except (TypeError, ValueError):
                pass
        return min(20.0, 2.0 * (2**attempt))

    def _to_result(self, response: Any, latency_ms: int) -> LLMResult:
        choice = response.choices[0]
        message = choice.message
        content = message.content or ""
        reasoning = getattr(message, "reasoning_content", "") or ""

        usage_info: Dict[str, Any] = {}
        raw_usage = getattr(response, "usage", None)
        if raw_usage is not None:
            usage_info = {
                "input_tokens": getattr(raw_usage, "prompt_tokens", 0) or 0,
                "output_tokens": getattr(raw_usage, "completion_tokens", 0) or 0,
                "cached_input_tokens": getattr(
                    raw_usage, "prompt_cache_hit_tokens", 0
                )
                or 0,
                "reasoning_tokens": 0,
            }
            details = getattr(raw_usage, "completion_tokens_details", None)
            if details is not None:
                usage_info["reasoning_tokens"] = (
                    getattr(details, "reasoning_tokens", 0) or 0
                )

        usage = LLMUsage(
            input_tokens=int(usage_info.get("input_tokens", 0)),
            output_tokens=int(usage_info.get("output_tokens", 0)),
            cached_input_tokens=int(usage_info.get("cached_input_tokens", 0)),
            reasoning_tokens=int(usage_info.get("reasoning_tokens", 0)),
            latency_ms=latency_ms,
            model_id=getattr(response, "model", "") or self.model_id,
        )
        self.last_usage = usage
        return LLMResult(
            content=content,
            reasoning_content=reasoning,
            usage=usage,
            finish_reason=getattr(choice, "finish_reason", "") or "",
        )

    # -- 对外接口 ------------------------------------------------------ #

    def think(
        self, messages: Sequence[Message], *, temperature: Optional[float] = None
    ) -> str:
        """返回模型文本输出。"""
        result = self._call(messages, temperature=temperature, json_mode=False)
        if not result.content.strip():
            raise LLMError("模型返回空响应")
        return result.content.strip()

    def think_json(
        self,
        messages: Sequence[Message],
        *,
        temperature: Optional[float] = None,
        default: Any = None,
    ) -> Any:
        """要求模型返回 JSON 并解析；失败时返回 ``default``。"""
        result = self._call(messages, temperature=temperature, json_mode=False)
        return parse_json_loose(result.content, default=default)

    def think_result(
        self, messages: Sequence[Message], *, temperature: Optional[float] = None
    ) -> LLMResult:
        """拿到完整结果（含推理内容与用量）。"""
        return self._call(messages, temperature=temperature, json_mode=False)
