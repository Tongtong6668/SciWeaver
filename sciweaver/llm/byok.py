"""面向公开入口的单次任务模型客户端，仅使用访客本次提供的凭据。"""

from __future__ import annotations

import json
import re
from threading import Lock
from types import MappingProxyType
from typing import Any, Sequence

import requests

from .client import LLMError, Message, parse_json_loose

PROVIDERS = MappingProxyType({
    "OpenAI": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "DeepSeek": ("https://api.deepseek.com", "deepseek-flash"),
    "通义千问": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
})
MAX_REQUESTS = 60
_MAX_RESPONSE_BYTES = 1024 * 1024


class _VisitorClient:
    demo = False

    def __init__(self, provider: str, model: str, key: str) -> None:
        if not isinstance(provider, str) or provider not in PROVIDERS:
            raise LLMError("请选择支持的模型服务商。")
        _, default_model = PROVIDERS[provider]
        if not isinstance(model, str):
            raise LLMError("请检查模型 ID。")
        self.model_id = model.strip() or default_model
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", self.model_id):
            raise LLMError("请检查模型 ID。")
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,512}", key):
            raise LLMError("请输入自己的 API Key，并去除空格和换行。")
        self._key = key
        self._provider = provider
        self._lock = Lock()
        self._count = 0
        self.first_request_failed = False

    @property
    def base_url(self) -> str:
        return PROVIDERS[self._provider][0]

    @property
    def request_count(self) -> int:
        return self._count

    def close(self) -> None:
        """任务结束时解除对凭据的引用。"""
        with self._lock:
            self._key = ""

    def think(
        self, messages: Sequence[Message], *, temperature: float | None = None
    ) -> str:
        return self._request(messages, temperature=temperature)

    def test_connection(self) -> None:
        """只发固定探测消息，不接收用户正文，不暴露模型回复。"""
        self._request([{"role": "user", "content": "Reply only OK."}], probe=True)

    def _request(self, messages, *, temperature=None, probe=False) -> str:
        with self._lock:
            if not self._key:
                raise LLMError("本次任务已结束，请重新提供 API Key。")
            if self._count >= MAX_REQUESTS:
                raise LLMError("本次任务已达到模型请求次数上限。")
            self._count += 1
            key = self._key

        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": list(messages),
            "max_tokens": 16 if probe else 4096,
        }
        if self._provider == "DeepSeek":
            payload["thinking"] = {"type": "disabled"}
        if temperature is not None:
            payload["temperature"] = temperature

        # 不读取代理、.netrc 或其他宿主机设置。每次只向选定服务商发送一次。
        error = "模型调用失败，请检查模型 ID、API Key 和网络连接。"
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.post(
                    self.base_url + "/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json=payload,
                    allow_redirects=False,
                    timeout=(5, 15) if probe else (10, 120),
                    stream=True,
                ) as response:
                    if response.status_code == 200:
                        data = bytearray()
                        for chunk in response.iter_content(16384):
                            if len(data) + len(chunk) > _MAX_RESPONSE_BYTES:
                                raise ValueError
                            data.extend(chunk)
                        content = json.loads(data)["choices"][0]["message"]["content"]
                        if isinstance(content, str) and content.strip() and key not in content:
                            return content.strip()
                        error = "模型返回了无效内容，请检查模型设置。"
                    elif probe and response.status_code in (400, 404, 422):
                        error = "模型或请求参数不受支持，请检查模型 ID 和接口兼容性。"
                    elif probe and response.status_code == 402:
                        error = "服务商提示余额不足，请检查账户余额。"
                    elif probe and response.status_code >= 500:
                        error = "服务商暂时不可用，请稍后再试。"
                    elif response.status_code in (401, 403):
                        error = "模型服务拒绝访问，请检查 API Key 和模型权限。"
                    elif response.status_code == 429:
                        error = "模型服务请求受限，请检查额度或稍后再试。"
        except requests.Timeout:
            error = "连接超时，请稍后再试。"
        except Exception:
            # 请求异常可能附带鉴权头、原文或服务商响应，不传递异常链。
            pass
        if self._count == 1:
            self.first_request_failed = True
        raise LLMError(error)

    def think_json(
        self,
        messages: Sequence[Message],
        *,
        temperature: float | None = None,
        default: Any = None,
    ) -> Any:
        raw = self.think(messages, temperature=temperature)
        try:
            return parse_json_loose(raw, default=default)
        except (RecursionError, ValueError):
            return default


def make_client(provider: str, model: str, key: str) -> _VisitorClient:
    """为一个任务创建独立客户端。模型 ID 留空时使用所选服务商的默认值。"""
    return _VisitorClient(provider, model, key)
