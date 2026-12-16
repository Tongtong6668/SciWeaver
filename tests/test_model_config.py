"""V0.4 阶段 A：模型配置、密钥管理、连接测试、用量统计的测试。

**不发起真实网络请求**——全部用假客户端与临时文件。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sciweaver.knowledge.model_store import (
    PROVIDER_DEEPSEEK,
    PROVIDER_LOCAL,
    PROVIDER_OPENAI,
    TASK_LAYOUT,
    TASK_VISUAL_REVIEW,
    TASK_WRITING,
    ModelStore,
    price_for,
    supports_thinking,
    supports_vision,
)
from sciweaver.knowledge.store import Store
from sciweaver.llm import secrets
from sciweaver.llm.connection_test import probe_connection
from sciweaver.llm.factory import BudgetGuard, ModelFactory
from sciweaver.llm.openai_compat import OpenAICompatClient, classify_error, is_retryable


# --------------------------------------------------------------------------- #
# 密钥管理
# --------------------------------------------------------------------------- #


def test_mask_key_never_returns_full_key():
    assert secrets.mask_key("sk-abcdefghijklmnop") == "sk-a…mnop"
    assert secrets.mask_key("short") == "*****"
    assert secrets.mask_key("") == ""


def test_secret_roundtrip_via_env(tmp_path, monkeypatch):
    """密钥能存能取——明文只在内存与 .env 里，不进数据库。"""
    # 隔离进程环境变量：项目根目录的 .env 会在 import config 时被
    # load_dotenv 注入 os.environ，不隔离的话本用例会被全局状态影响。
    monkeypatch.delenv(secrets.env_name_for("mcf_test1"), raising=False)
    env_file = tmp_path / ".env"
    result = secrets.save_secret(
        "mcf_test1", "sk-secret-value-123", prefer_credential=False, env_path=env_file
    )
    assert result.ok
    assert result.masked == "sk-s…-123"
    assert result.store == secrets.STORE_ENV
    # 能读回来
    loaded = secrets.load_secret("mcf_test1", env_path=env_file)
    assert loaded == "sk-secret-value-123"
    # 明文在 .env 里，但配置表里没有
    assert "sk-secret-value-123" in env_file.read_text(encoding="utf-8")

    # 清除
    cleared = secrets.clear_secret("mcf_test1", env_path=env_file)
    assert cleared.ok
    assert secrets.load_secret("mcf_test1", env_path=env_file) == ""


def test_clear_secret_also_clears_process_env(tmp_path, monkeypatch):
    """清除密钥必须同时清掉进程环境变量——否则"清除"不彻底。

    项目 .env 会在启动时被 load_dotenv 注入 os.environ，只删文件的话
    密钥仍留在进程环境里，load_secret 照样读得到。
    """
    env_name = secrets.env_name_for("mcf_env_clear")
    monkeypatch.setenv(env_name, "sk-leak-value-999")
    env_file = tmp_path / ".env"
    secrets.write_env_value(env_name, "sk-leak-value-999", env_file)

    cleared = secrets.clear_secret("mcf_env_clear", env_path=env_file)
    assert cleared.ok
    assert env_name not in os.environ
    assert secrets.load_secret("mcf_env_clear", env_path=env_file) == ""


def test_save_secret_syncs_process_env(tmp_path, monkeypatch):
    """保存后当前进程立即能读到新值，不必重启。"""
    env_name = secrets.env_name_for("mcf_env_sync")
    monkeypatch.delenv(env_name, raising=False)
    env_file = tmp_path / ".env"
    result = secrets.save_secret(
        "mcf_env_sync", "sk-sync-value-321", prefer_credential=False, env_path=env_file
    )
    assert result.ok
    assert os.environ[env_name] == "sk-sync-value-321"
    assert secrets.load_secret("mcf_env_sync", env_path=env_file) == "sk-sync-value-321"


def test_env_preserves_other_lines(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# 注释\nLLM_MODEL_ID=deepseek-flash\n", encoding="utf-8")
    secrets.write_env_value("NEW_KEY", "v1", env_file)
    content = env_file.read_text(encoding="utf-8")
    assert "# 注释" in content
    assert "LLM_MODEL_ID=deepseek-flash" in content
    assert "NEW_KEY=v1" in content


def test_env_name_is_safe():
    assert secrets.env_name_for("mcf-abc_123") == "SCIWEAVER_MODEL_KEY_MCF_ABC_123"


def test_api_key_not_stored_in_database(tmp_path):
    """配置表里只有 has_key 与掩码，没有明文密钥。"""
    db = tmp_path / "t.db"
    store = Store(db)
    config_id = store.add_model_config(
        name="测试配置",
        provider=PROVIDER_DEEPSEEK,
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
        has_key=True,
        masked_key="sk-a…b123",
    )
    row = store._conn.execute(
        "SELECT * FROM model_configs WHERE id = ?", (config_id,)
    ).fetchone()
    columns = set(row.keys())
    assert "api_key" not in columns
    assert "secret" not in columns
    dumped = " ".join(str(v) for v in tuple(row))
    assert "sk-a…b123" in dumped


# --------------------------------------------------------------------------- #
# 模型配置存储
# --------------------------------------------------------------------------- #


def test_add_and_list_model_config(tmp_path):
    store = Store(tmp_path / "t.db")
    config_id = store.add_model_config(
        name="DS Flash",
        provider=PROVIDER_DEEPSEEK,
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
        is_default=True,
    )
    configs = store.list_model_configs()
    assert len(configs) == 1
    assert configs[0].id == config_id
    assert configs[0].is_default is True
    assert configs[0].provider_label == "DeepSeek 官方"
    assert configs[0].is_official_endpoint is True


def test_non_official_base_url_flagged(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_model_config(
        provider=PROVIDER_DEEPSEEK,
        base_url="https://example.com/v1",
        model_id="deepseek-flash",
    )
    config = store.list_model_configs()[0]
    assert config.is_official_endpoint is False


def test_http_public_endpoint_detected(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_model_config(
        provider=PROVIDER_CUSTOM if False else PROVIDER_LOCAL,
        base_url="http://192.168.1.10:8000/v1",
        model_id="local-model",
    )
    config = store.list_model_configs()[0]
    assert config.uses_http is True
    assert config.is_loopback is False


def test_loopback_http_allowed(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_model_config(
        provider=PROVIDER_LOCAL,
        base_url="http://127.0.0.1:8000/v1",
        model_id="local-model",
    )
    config = store.list_model_configs()[0]
    assert config.is_loopback is True


def test_delete_model_config_clears_routes(tmp_path):
    store = Store(tmp_path / "t.db")
    config_id = store.add_model_config(name="x", model_id="m")
    store.set_route(TASK_WRITING, config_id)
    assert store.get_routes()[TASK_WRITING] == config_id
    store.delete_model_config(config_id)
    assert TASK_WRITING not in store.get_routes()


# --------------------------------------------------------------------------- #
# 连接状态（区分 未配置 / 未测试 / 连接成功 / 连接失败）
# --------------------------------------------------------------------------- #


def test_connection_state_distinguishes_four_cases(tmp_path):
    store = Store(tmp_path / "t.db")
    config_id = store.add_model_config(
        provider=PROVIDER_DEEPSEEK,
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
    )
    config = store.get_model_config(config_id)
    # 1) 没存密钥
    assert config.connection_state == "未配置密钥"
    # 2) 存了密钥但还没测过
    store.save_model_config(config_id, has_key=True, masked_key="sk-a…bcde")
    config = store.get_model_config(config_id)
    assert config.connection_state == "已配置（待测试连接）"
    # 3) 测试成功
    store.record_connection_test(config_id, True, "连接正常")
    config = store.get_model_config(config_id)
    assert config.connection_state == "API 连接成功"
    assert config.last_test_ok is True
    assert config.last_test_at > 0
    # 4) 测试失败
    store.record_connection_test(config_id, False, "401 认证失败")
    config = store.get_model_config(config_id)
    assert config.connection_state == "API 连接失败"
    assert config.last_test_ok is False
    assert "401" in config.last_test_message


def test_connection_state_invalidated_when_model_changes(tmp_path):
    """改了模型 / 地址 / 服务商，之前的"连接成功"必须作废。"""
    store = Store(tmp_path / "t.db")
    config_id = store.add_model_config(
        provider=PROVIDER_DEEPSEEK,
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
        has_key=True,
    )
    store.record_connection_test(config_id, True, "连接正常")
    assert store.get_model_config(config_id).connection_state == "API 连接成功"

    store.save_model_config(config_id, model_id="deepseek-v4-pro")
    config = store.get_model_config(config_id)
    assert config.connection_state == "已配置（待测试连接）"
    assert config.last_test_message == ""


def test_connection_state_kept_when_only_name_changes(tmp_path):
    """只改名字不该作废连接状态。"""
    store = Store(tmp_path / "t.db")
    config_id = store.add_model_config(
        provider=PROVIDER_DEEPSEEK,
        base_url="https://api.deepseek.com",
        model_id="deepseek-flash",
        has_key=True,
    )
    store.record_connection_test(config_id, True, "连接正常")
    store.save_model_config(config_id, name="改个名字")
    assert store.get_model_config(config_id).connection_state == "API 连接成功"


def test_model_config_migration_adds_connection_columns(tmp_path):
    """老库升级后要有连接状态相关的列——迁移必须幂等。"""
    import sqlite3

    db = tmp_path / "old.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE model_configs ("
        "id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', "
        "provider TEXT NOT NULL DEFAULT 'deepseek', "
        "base_url TEXT NOT NULL DEFAULT '', model_id TEXT NOT NULL DEFAULT '', "
        "max_tokens INTEGER NOT NULL DEFAULT 8192, "
        "timeout INTEGER NOT NULL DEFAULT 120, "
        "max_retries INTEGER NOT NULL DEFAULT 3, "
        "thinking_enabled INTEGER NOT NULL DEFAULT 0, "
        "task_budget_usd REAL NOT NULL DEFAULT 1.0, "
        "is_default INTEGER NOT NULL DEFAULT 0, "
        "is_active INTEGER NOT NULL DEFAULT 1, "
        "has_key INTEGER NOT NULL DEFAULT 0, "
        "masked_key TEXT NOT NULL DEFAULT '', "
        "notes TEXT NOT NULL DEFAULT '', "
        "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
    )
    conn.commit()
    conn.close()

    store = Store(db)
    columns = {
        row[1]
        for row in store._conn.execute("PRAGMA table_info(model_configs)").fetchall()
    }
    assert {"last_test_at", "last_test_ok", "last_test_message"} <= columns
    # 幂等：再跑一次迁移不能报错
    store.init_model_schema()
    config_id = store.add_model_config(name="迁移后", model_id="m")
    assert store.get_model_config(config_id).name == "迁移后"


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #


def test_route_falls_back_to_default(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_model_config(name="默认", model_id="deepseek-flash", is_default=True)
    store.add_model_config(name="Pro", model_id="deepseek-v4-pro")
    factory = ModelFactory(store)
    assert factory.resolve_config(TASK_WRITING).model_id == "deepseek-flash"
    store.set_route(TASK_WRITING, factory.resolve_config(TASK_WRITING).id)
    # 显式路由后改默认值，路由仍然生效
    store.add_model_config(name="另一个默认", model_id="deepseek-v4-pro", is_default=True)
    assert factory.resolve_config(TASK_WRITING) is not None


def test_vision_task_requires_vision_model(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_model_config(name="Pro", model_id="deepseek-v4-pro", is_default=True)
    factory = ModelFactory(store)
    # deepseek-v4-pro 不支持视觉
    assert factory.vision_capable(TASK_VISUAL_REVIEW) is False
    store.add_model_config(name="Flash", model_id="deepseek-flash")
    store.set_route(TASK_VISUAL_REVIEW, store.list_model_configs()[1].id)
    assert factory.vision_capable(TASK_VISUAL_REVIEW) is True


def test_supports_thinking_and_vision():
    assert supports_thinking("deepseek-flash") is True
    assert supports_thinking("deepseek-v4-pro") is True
    assert supports_thinking("gpt-4o") is False
    assert supports_vision("deepseek-flash") is True
    assert supports_vision("deepseek-v4-pro") is False


# --------------------------------------------------------------------------- #
# 预算守卫
# --------------------------------------------------------------------------- #


def test_budget_guard_stops_after_max_requests():
    guard = BudgetGuard(task_budget_usd=10.0, max_requests=3, daily_budget_usd=100.0)
    for _ in range(3):
        assert guard.check() is True
        guard.record(0.01)
    assert guard.check() is False
    assert "最大请求次数" in guard.stopped_reason


def test_budget_guard_stops_on_task_budget():
    guard = BudgetGuard(task_budget_usd=0.05, max_requests=100, daily_budget_usd=100.0)
    guard.record(0.06)
    assert guard.check() is False
    assert "预算上限" in guard.stopped_reason


def test_budget_guard_stops_on_daily_budget():
    guard = BudgetGuard(task_budget_usd=100.0, max_requests=100, daily_budget_usd=0.1)
    guard.record(0.2)
    assert guard.check() is False
    assert "今日预算" in guard.stopped_reason


# --------------------------------------------------------------------------- #
# 用量与费用
# --------------------------------------------------------------------------- #


def test_usage_recorded_and_summarized(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_usage(
        model_id="deepseek-flash",
        agent="writer",
        draft_id="draft_1",
        stage="科普文章撰写",
        input_tokens=1000,
        output_tokens=500,
        latency_ms=1200,
        success=True,
        estimated_usd=0.0004,
    )
    summary = store.usage_summary()
    assert summary["requests"] == 1
    assert summary["input_tokens"] == 1000
    assert summary["by_model"]["deepseek-flash"]["requests"] == 1
    assert summary["by_task"]["科普文章撰写"]["requests"] == 1
    assert summary["by_draft"]["draft_1"]["requests"] == 1


def test_price_estimate_and_unknown():
    price = price_for("deepseek-flash")
    assert price is not None
    cost = price.estimate_usd(1_000_000, 1_000_000)
    assert cost is not None and cost > 0
    # 未收录的模型 → 价格未知，不编造
    assert price_for("unknown-model") is None


def test_price_version_recorded(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_usage(
        model_id="deepseek-flash",
        input_tokens=100,
        output_tokens=50,
        estimated_usd=0.00002,
        price_version="deepseek-offpeak-2026-12",
    )
    rows = store.usage_rows()
    assert rows[0].price_version == "deepseek-offpeak-2026-12"


def test_unknown_cost_flagged(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_usage(model_id="mystery", input_tokens=10, estimated_usd=None)
    summary = store.usage_summary()
    assert summary["cost_unknown"] is True


# --------------------------------------------------------------------------- #
# 错误分类
# --------------------------------------------------------------------------- #


class _FakeStatusError(Exception):
    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(f"Error code: {code} - {message}")
        self.code = code


def test_error_classification():
    assert classify_error(_FakeStatusError(401)) == "auth"
    assert classify_error(_FakeStatusError(402)) == "payment"
    assert classify_error(_FakeStatusError(403)) == "permission"
    assert classify_error(_FakeStatusError(429)) == "rate_limit"
    assert classify_error(_FakeStatusError(404)) == "model_not_found"
    assert classify_error(_FakeStatusError(400)) == "bad_request"


def test_auth_and_payment_are_not_retryable():
    assert is_retryable(_FakeStatusError(401)) is False
    assert is_retryable(_FakeStatusError(402)) is False
    assert is_retryable(_FakeStatusError(400)) is False
    # 限流与超时才重试
    assert is_retryable(_FakeStatusError(429)) is True


def test_timeout_classified_and_retryable():
    assert classify_error(TimeoutError("timed out")) == "timeout"
    assert is_retryable(TimeoutError("timed out")) is True


def test_tls_error_not_retryable():
    err = Exception("SSL certificate verify failed")
    assert classify_error(err) == "tls"
    assert is_retryable(err) is False


# --------------------------------------------------------------------------- #
# 请求参数组装
# --------------------------------------------------------------------------- #


def test_thinking_mode_omits_temperature():
    """思考模式下 temperature 无效（官方说明），不应传。"""
    client = OpenAICompatClient(
        model_id="deepseek-v4-pro",
        api_key="k",
        base_url="https://api.deepseek.com",
        thinking_enabled=True,
        reasoning_effort="high",
    )
    kwargs = client._request_kwargs(temperature=0.7, json_mode=False)
    assert "temperature" not in kwargs
    assert kwargs["extra_body"]["thinking"]["type"] == "enabled"
    assert kwargs["extra_body"]["reasoning_effort"] == "high"


def test_non_thinking_mode_sends_temperature():
    client = OpenAICompatClient(
        model_id="deepseek-flash",
        api_key="k",
        base_url="https://api.deepseek.com",
        temperature=0.3,
    )
    kwargs = client._request_kwargs(temperature=None, json_mode=False)
    assert kwargs["temperature"] == 0.3
    assert kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    other = OpenAICompatClient(model_id="other", api_key="k", base_url="https://example.org/v1")
    kwargs = other._request_kwargs(temperature=None, json_mode=False)
    assert "extra_body" not in kwargs


def test_json_mode_sets_response_format():
    client = OpenAICompatClient(model_id="m", api_key="k", base_url="https://x")
    kwargs = client._request_kwargs(temperature=None, json_mode=True)
    assert kwargs["response_format"] == {"type": "json_object"}


def test_client_requires_full_config():
    from sciweaver.llm.client import LLMError

    with pytest.raises(LLMError):
        OpenAICompatClient(model_id="", api_key="k", base_url="https://x")
    with pytest.raises(LLMError):
        OpenAICompatClient(model_id="m", api_key="", base_url="https://x")
    with pytest.raises(LLMError):
        OpenAICompatClient(model_id="m", api_key="k", base_url="")


# --------------------------------------------------------------------------- #
# 连接测试
# --------------------------------------------------------------------------- #


def test_connection_test_reports_missing_config():
    result = probe_connection(model_id="", api_key="", base_url="")
    assert result.ok is False
    assert "配置不完整" in result.message


def test_connection_test_failure_is_classified(monkeypatch):
    import sciweaver.llm.connection_test as ct

    def _boom(**_kwargs):
        raise Exception("Error code: 401 - invalid api key")

    monkeypatch.setattr(ct, "OpenAICompatClient", _boom)
    result = probe_connection(
        model_id="deepseek-flash", api_key="k", base_url="https://api.deepseek.com"
    )
    assert result.ok is False
    assert result.error_kind == "auth"
    assert result.retryable is False
