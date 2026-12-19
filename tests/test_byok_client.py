"""公开访客模型调用测试。拦截所有网络请求，只使用虚构凭据和文本。"""

from __future__ import annotations

import json
import traceback
from io import BytesIO

import pytest
import requests

from sciweaver.llm import LLMClient, LLMError
from sciweaver.llm import byok

_MESSAGES = [{"role": "user", "content": "虚构文本"}]


def _response(content="模拟输出", status=200):
    response = requests.Response()
    response.status_code = status
    response.raw = BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
    return response


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    sent = []

    def intercept(session, request, **kwargs):
        assert not session.trust_env
        assert kwargs["allow_redirects"] is False
        assert not kwargs["proxies"]
        assert kwargs["verify"] is True
        assert kwargs["timeout"] == (10, 120)
        sent.append(request)
        return _response()

    monkeypatch.setattr(requests.Session, "send", intercept)
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.invalid")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.invalid")
    monkeypatch.setenv("LLM_API_KEY", "dummy-host-credential")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-host-credential")
    return sent


@pytest.mark.parametrize("provider", ["OpenAI", "DeepSeek", "通义千问"])
def test_selected_endpoint_and_default_model(provider, calls):
    client = byok.make_client(provider, "", "dummy-visitor")
    assert isinstance(client, LLMClient)
    assert client.demo is False
    assert client.think(_MESSAGES, temperature=0.2) == "模拟输出"
    assert client.request_count == len(calls) == 1
    request = calls[0]
    url, model = byok.PROVIDERS[provider]
    assert request.method == "POST"
    assert request.url == url + "/chat/completions"
    assert request.url.startswith("https://")
    assert request.headers["Authorization"] == "Bearer dummy-visitor"
    assert b"dummy-" not in request.body
    payload = json.loads(request.body)
    assert payload["model"] == model
    assert payload["messages"] == _MESSAGES
    assert payload["temperature"] == 0.2


@pytest.mark.parametrize("provider,model,key", [
    ("https://other.invalid", "test-model", "dummy-visitor"),
    ("OpenAI", "https://other.invalid", "dummy-visitor"),
    ("OpenAI", "test-model", ""),
    ("OpenAI", "test-model", " "),
    ("OpenAI", "test-model", "dummy-visitor\r\nX-Other: test"),
])
def test_invalid_configuration_never_uses_host_credentials(provider, model, key, calls):
    with pytest.raises(LLMError) as caught:
        byok.make_client(provider, model, key)
    assert "dummy-" not in str(caught.value)
    assert not calls


def test_clients_have_private_credentials_and_lifetimes(calls):
    first = byok.make_client("OpenAI", "test-model", "dummy-first")
    second = byok.make_client("OpenAI", "test-model", "dummy-second")
    first.think(_MESSAGES)
    second.think(_MESSAGES)
    first.close()
    with pytest.raises(LLMError):
        first.think(_MESSAGES)
    second.think(_MESSAGES)
    assert [r.headers["Authorization"] for r in calls] == [
        "Bearer dummy-first", "Bearer dummy-second", "Bearer dummy-second",
    ]
    assert json.loads(calls[0].body)["model"] == "test-model"
    assert first.request_count == 1
    assert second.request_count == 2
    assert "dummy-" not in repr(second)


def test_json_uses_shared_parser_and_default(monkeypatch):
    client = byok.make_client("DeepSeek", "", "dummy-visitor")
    outputs = iter(['```json\n{"ok":true}\n```', "无结构输出"])
    monkeypatch.setattr(requests.Session, "send", lambda *a, **kw: _response(next(outputs)))
    assert client.think_json(_MESSAGES, temperature=0) == {"ok": True}
    assert client.think_json(_MESSAGES, default=[]) == []
    assert client.request_count == 2


@pytest.mark.parametrize("status", [200, 301, 307, 401, 403, 429, 500, None])
def test_failure_never_redirects_retries_or_echoes_private_data(status, monkeypatch):
    sent = []

    def reject(session, request, **kwargs):
        sent.append((request.url, kwargs["allow_redirects"]))
        if status is None:
            raise requests.RequestException("dummy-visitor 虚构文本")
        response = _response("dummy-visitor 虚构文本", status)
        response.headers["Location"] = "https://redirect.invalid"
        return response

    monkeypatch.setattr(requests.Session, "send", reject)
    client = byok.make_client("OpenAI", "", "dummy-visitor")
    with pytest.raises(LLMError) as caught:
        client.think_json(_MESSAGES, default={})
    assert sent == [("https://api.openai.com/v1/chat/completions", False)]
    assert client.request_count == 1
    details = "".join(traceback.format_exception(caught.value))
    assert "dummy-visitor" not in details
    assert "虚构文本" not in details
    assert caught.value.__context__ is None


def test_failed_requests_also_count_against_limit(monkeypatch):
    monkeypatch.setattr(byok, "MAX_REQUESTS", 2)
    sent = []

    def fail(session, request, **kwargs):
        sent.append(request)
        return _response(status=503)

    monkeypatch.setattr(requests.Session, "send", fail)
    client = byok.make_client("通义千问", "", "dummy-visitor")
    for _ in range(2):
        with pytest.raises(LLMError):
            client.think(_MESSAGES)
    with pytest.raises(LLMError, match="上限"):
        client.think(_MESSAGES)
    assert len(sent) == client.request_count == 2
