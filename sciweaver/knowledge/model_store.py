"""模型配置、路由与用量统计的存储层。

对应 V0.4 任务书第二、六、七节。

**表结构约束**：只加三张必要的表，不重复扩展。

* ``model_configs``  —— 模型与服务商配置（**不含密钥**，密钥走
  :mod:`sciweaver.llm.secrets`）
* ``model_routes``   —— 各任务 → 用哪个模型配置
* ``model_usage``    —— 每次请求的 token 用量与耗时

**密钥不入库**：``model_configs`` 里没有任何密钥字段，只有
``has_key`` 标记与密钥掩码。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------- #
# 服务商
# --------------------------------------------------------------------------- #

PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_OPENAI = "openai"
PROVIDER_QWEN = "qwen"
PROVIDER_LOCAL = "local"
PROVIDER_CUSTOM = "custom"

PROVIDERS: Dict[str, str] = {
    PROVIDER_DEEPSEEK: "DeepSeek 官方",
    PROVIDER_OPENAI: "OpenAI 官方",
    PROVIDER_QWEN: "通义千问",
    PROVIDER_LOCAL: "本地 OpenAI 兼容服务",
    PROVIDER_CUSTOM: "自定义 OpenAI Compatible API",
}

#: 各服务商的官方 Base URL（用户可改）
PROVIDER_BASE_URLS: Dict[str, str] = {
    PROVIDER_DEEPSEEK: "https://api.deepseek.com",
    PROVIDER_OPENAI: "https://api.openai.com/v1",
    PROVIDER_QWEN: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    PROVIDER_LOCAL: "http://127.0.0.1:8000/v1",
    PROVIDER_CUSTOM: "",
}

#: 官方地址名单——用于判断"非官方地址需提示用户确认"
OFFICIAL_BASE_URLS: Dict[str, str] = {
    PROVIDER_DEEPSEEK: "https://api.deepseek.com",
    PROVIDER_OPENAI: "https://api.openai.com/v1",
    PROVIDER_QWEN: "https://dashscope.aliyuncs.com/compatible-mode/v1",
}

#: 支持思考模式的模型（按模型 ID 前缀匹配）
THINKING_CAPABLE_PREFIXES = ("deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash")

#: 支持图片输入的模型（视觉审核任务的硬约束）
VISION_CAPABLE_PREFIXES = ("deepseek-flash",)


def supports_thinking(model_id: str) -> bool:
    """模型是否支持思考模式。"""
    model = (model_id or "").strip().lower()
    return any(model.startswith(prefix) for prefix in THINKING_CAPABLE_PREFIXES)


def supports_vision(model_id: str) -> bool:
    """模型是否支持图片输入。"""
    model = (model_id or "").strip().lower()
    return any(model.startswith(prefix) for prefix in VISION_CAPABLE_PREFIXES)


# --------------------------------------------------------------------------- #
# 任务路由
# --------------------------------------------------------------------------- #

TASK_RESEARCH_PLAN = "research_plan"
TASK_EVIDENCE = "evidence_extract"
TASK_OUTLINE = "outline"
TASK_WRITING = "writing"
TASK_FACT_REVIEW = "fact_review"
TASK_POLISH = "polish"
TASK_LAYOUT = "layout"
TASK_VISUAL_REVIEW = "visual_review"
TASK_EDIT_FEEDBACK = "edit_feedback"
TASK_PROOFREADING = "proofreading"

TASK_LABELS: Dict[str, str] = {
    TASK_RESEARCH_PLAN: "研究规划",
    TASK_EVIDENCE: "证据提取",
    TASK_OUTLINE: "科普大纲生成",
    TASK_WRITING: "科普文章撰写",
    TASK_FACT_REVIEW: "科学事实审核",
    TASK_POLISH: "自然中文润色",
    TASK_LAYOUT: "公众号语义排版",
    TASK_VISUAL_REVIEW: "视觉截图审核",
    TASK_EDIT_FEEDBACK: "人工修改反馈归纳",
    TASK_PROOFREADING: "医学期刊编校",
}

#: 默认推荐路由（童哥任务书第六节）
DEFAULT_ROUTE_SUGGESTION: Dict[str, str] = {
    TASK_RESEARCH_PLAN: "deepseek-flash",
    TASK_EVIDENCE: "deepseek-flash",
    TASK_OUTLINE: "deepseek-flash",
    TASK_WRITING: "deepseek-v4-pro",
    TASK_FACT_REVIEW: "deepseek-v4-pro",
    TASK_POLISH: "deepseek-v4-pro",
    TASK_LAYOUT: "deepseek-flash",
    TASK_VISUAL_REVIEW: "deepseek-flash",
    TASK_EDIT_FEEDBACK: "deepseek-flash",
    TASK_PROOFREADING: "deepseek-v4-pro",
}


# --------------------------------------------------------------------------- #
# 预算
# --------------------------------------------------------------------------- #

#: 单次任务的预算上限（美元）——防止无限循环消耗 API
DEFAULT_TASK_BUDGET_USD = 1.0
#: 应用级每日预算上限（美元）
DEFAULT_DAILY_BUDGET_USD = 5.0
#: 单次任务的最大模型请求次数
DEFAULT_MAX_REQUESTS = 60


# --------------------------------------------------------------------------- #
# 价格表
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ModelPrice:
    """一个模型的官方价格（美元 / 每百万 token）。

    价格会变，因此记录**版本与更新时间**；拿不到准确价格时返回 ``None``，
    **不编造费用**。
    """

    input_usd_per_m: Optional[float]
    output_usd_per_m: Optional[float]
    cached_input_usd_per_m: Optional[float] = None
    #: 价格版本标识
    version: str = ""
    #: 价格更新时间（ISO 日期）
    updated_at: str = ""

    def estimate_usd(
        self,
        input_tokens: int,
        output_tokens: int,
        cached_input_tokens: int = 0,
    ) -> Optional[float]:
        """估算费用。价格未知返回 ``None``（显示"未知"，不编造）。"""
        if self.input_usd_per_m is None or self.output_usd_per_m is None:
            return None
        total = 0.0
        billable_input = max(0, input_tokens - max(0, cached_input_tokens))
        total += billable_input / 1_000_000 * self.input_usd_per_m
        if cached_input_tokens and self.cached_input_usd_per_m is not None:
            total += cached_input_tokens / 1_000_000 * self.cached_input_usd_per_m
        total += output_tokens / 1_000_000 * self.output_usd_per_m
        return round(total, 8)


#: 官方价格表（来源：DeepSeek 官方 Models & Pricing 页，2026-12-14 核实）
#: 峰谷价格：峰时为闲时的 2 倍，这里记**闲时价**并在说明里注明。
PRICE_TABLE: Dict[str, ModelPrice] = {
    "deepseek-flash": ModelPrice(
        input_usd_per_m=0.15,
        output_usd_per_m=0.60,
        cached_input_usd_per_m=0.003,
        version="deepseek-offpeak-2026-12",
        updated_at="2026-12-14",
    ),
    "deepseek-v4-pro": ModelPrice(
        input_usd_per_m=0.66,
        output_usd_per_m=1.98,
        cached_input_usd_per_m=0.022,
        version="deepseek-offpeak-2026-12",
        updated_at="2026-12-14",
    ),
}


def price_for(model_id: str) -> Optional[ModelPrice]:
    """查模型价格；未知模型返回 ``None``。"""
    return PRICE_TABLE.get((model_id or "").strip().lower())


# --------------------------------------------------------------------------- #
# 数据类
# --------------------------------------------------------------------------- #


@dataclass
class ModelConfig:
    """一个模型服务配置（**不含密钥**）。"""

    id: str
    name: str = ""
    provider: str = PROVIDER_DEEPSEEK
    base_url: str = ""
    model_id: str = ""
    max_tokens: int = 8192
    timeout: int = 120
    max_retries: int = 3
    thinking_enabled: bool = False
    task_budget_usd: float = DEFAULT_TASK_BUDGET_USD
    is_default: bool = False
    is_active: bool = True
    #: 密钥是否已保存（只有标记，没有明文）
    has_key: bool = False
    #: 密钥掩码
    masked_key: str = ""
    notes: str = ""
    #: 最近一次连接测试时间（0 = 从未测试）
    last_test_at: float = 0.0
    #: 最近一次连接测试是否成功
    last_test_ok: bool = False
    #: 最近一次连接测试的说明（失败原因等）
    last_test_message: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def connection_state(self) -> str:
        """连接状态标签——明确区分四种情形，不做静默回退。"""
        if not self.has_key:
            return "未配置密钥"
        if not self.base_url or not self.model_id:
            return "配置不完整"
        if not self.last_test_at:
            return "已配置（待测试连接）"
        return "API 连接成功" if self.last_test_ok else "API 连接失败"

    @property
    def provider_label(self) -> str:
        return PROVIDERS.get(self.provider, self.provider)

    @property
    def is_official_endpoint(self) -> bool:
        """Base URL 是否为该服务商的官方地址。"""
        official = OFFICIAL_BASE_URLS.get(self.provider)
        if not official:
            return False
        return (self.base_url or "").rstrip("/") == official.rstrip("/")

    @property
    def uses_http(self) -> bool:
        return (self.base_url or "").lower().startswith("http://")

    @property
    def is_loopback(self) -> bool:
        from ..llm.endpoints import is_loopback_http
        return is_loopback_http(self.base_url or "")

    def public_dict(self) -> Dict[str, Any]:
        """可安全展示 / 落库的表示（无密钥）。"""
        return {
            "id": self.id,
            "name": self.name,
            "provider": self.provider,
            "provider_label": self.provider_label,
            "base_url": self.base_url,
            "model_id": self.model_id,
            "max_tokens": self.max_tokens,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "thinking_enabled": self.thinking_enabled,
            "task_budget_usd": self.task_budget_usd,
            "is_default": self.is_default,
            "is_active": self.is_active,
            "has_key": self.has_key,
            "masked_key": self.masked_key,
            "notes": self.notes,
            "connection_state": self.connection_state,
            "last_test_at": self.last_test_at,
            "last_test_ok": self.last_test_ok,
            "last_test_message": self.last_test_message,
            "is_official_endpoint": self.is_official_endpoint,
            "uses_http": self.uses_http,
            "is_loopback": self.is_loopback,
            "supports_thinking": supports_thinking(self.model_id),
            "supports_vision": supports_vision(self.model_id),
        }


@dataclass
class UsageRecord:
    """一次模型请求的用量记录。"""

    id: str
    model_id: str = ""
    config_id: str = ""
    agent: str = ""
    draft_id: str = ""
    stage: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0
    success: bool = True
    estimated_usd: Optional[float] = None
    price_version: str = ""
    error: str = ""
    created_at: float = 0.0


# --------------------------------------------------------------------------- #
# 存储
# --------------------------------------------------------------------------- #

MODEL_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_configs (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL DEFAULT '',
    provider         TEXT NOT NULL DEFAULT 'deepseek',
    base_url         TEXT NOT NULL DEFAULT '',
    model_id         TEXT NOT NULL DEFAULT '',
    max_tokens       INTEGER NOT NULL DEFAULT 8192,
    timeout          INTEGER NOT NULL DEFAULT 120,
    max_retries      INTEGER NOT NULL DEFAULT 3,
    thinking_enabled INTEGER NOT NULL DEFAULT 0,
    task_budget_usd  REAL NOT NULL DEFAULT 1.0,
    is_default       INTEGER NOT NULL DEFAULT 0,
    is_active        INTEGER NOT NULL DEFAULT 1,
    -- 密钥不入库：只记"是否已保存"与掩码
    has_key          INTEGER NOT NULL DEFAULT 0,
    masked_key       TEXT NOT NULL DEFAULT '',
    notes            TEXT NOT NULL DEFAULT '',
    -- 最近一次连接测试的结果（区分"已配置未测试"/"连接成功"/"连接失败"）
    last_test_at     REAL NOT NULL DEFAULT 0,
    last_test_ok     INTEGER NOT NULL DEFAULT 0,
    last_test_message TEXT NOT NULL DEFAULT '',
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS model_routes (
    task       TEXT PRIMARY KEY,
    config_id  TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS model_usage (
    id                   TEXT PRIMARY KEY,
    model_id             TEXT NOT NULL DEFAULT '',
    config_id            TEXT NOT NULL DEFAULT '',
    agent                TEXT NOT NULL DEFAULT '',
    draft_id             TEXT NOT NULL DEFAULT '',
    stage                TEXT NOT NULL DEFAULT '',
    input_tokens         INTEGER NOT NULL DEFAULT 0,
    output_tokens        INTEGER NOT NULL DEFAULT 0,
    cached_input_tokens  INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens     INTEGER NOT NULL DEFAULT 0,
    latency_ms           INTEGER NOT NULL DEFAULT 0,
    success              INTEGER NOT NULL DEFAULT 1,
    estimated_usd        REAL,
    price_version        TEXT NOT NULL DEFAULT '',
    error                TEXT NOT NULL DEFAULT '',
    created_at           REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_model_usage_created ON model_usage (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_model_usage_draft ON model_usage (draft_id);
"""


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class ModelStore:
    """模型配置 / 路由 / 用量的数据访问器。

    以 mixin 形式挂在 :class:`~sciweaver.knowledge.store.Store` 上，
    复用同一个 SQLite 连接。
    """

    def init_model_schema(self) -> None:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.executescript(MODEL_SCHEMA)
            self._migrate_model_configs(conn)

    @staticmethod
    def _migrate_model_configs(conn) -> None:
        """给已存在的 model_configs 表补齐新增列（幂等）。

        SQLite 的 ``CREATE TABLE IF NOT EXISTS`` 不会给旧表加列，
        所以升级必须显式 ``ALTER TABLE``。
        """
        existing = {
            row[1] for row in conn.execute("PRAGMA table_info(model_configs)").fetchall()
        }
        additions = [
            ("last_test_at", "REAL NOT NULL DEFAULT 0"),
            ("last_test_ok", "INTEGER NOT NULL DEFAULT 0"),
            ("last_test_message", "TEXT NOT NULL DEFAULT ''"),
        ]
        for column, ddl in additions:
            if column not in existing:
                conn.execute(f"ALTER TABLE model_configs ADD COLUMN {column} {ddl}")

    # ------------------------------------------------------------------ #
    # 配置
    # ------------------------------------------------------------------ #

    def add_model_config(self, **fields: Any) -> str:
        ident = str(fields.get("id") or _new_id("mcf"))
        now = _now()
        with self.transaction() as conn:  # type: ignore[attr-defined]
            if fields.get("is_default"):
                conn.execute("UPDATE model_configs SET is_default = 0")
            conn.execute(
                """
                INSERT INTO model_configs (
                    id, name, provider, base_url, model_id, max_tokens,
                    timeout, max_retries, thinking_enabled, task_budget_usd,
                    is_default, is_active, has_key, masked_key, notes,
                    last_test_at, last_test_ok, last_test_message,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    str(fields.get("name", "")),
                    str(fields.get("provider", PROVIDER_DEEPSEEK)),
                    str(fields.get("base_url", "")),
                    str(fields.get("model_id", "")),
                    int(fields.get("max_tokens", 8192) or 8192),
                    int(fields.get("timeout", 120) or 120),
                    int(fields.get("max_retries", 3) or 3),
                    1 if fields.get("thinking_enabled") else 0,
                    float(fields.get("task_budget_usd", DEFAULT_TASK_BUDGET_USD) or 0),
                    1 if fields.get("is_default") else 0,
                    1 if fields.get("is_active", True) else 0,
                    1 if fields.get("has_key") else 0,
                    str(fields.get("masked_key", "")),
                    str(fields.get("notes", "")),
                    float(fields.get("last_test_at", 0) or 0),
                    1 if fields.get("last_test_ok") else 0,
                    str(fields.get("last_test_message", "")),
                    now,
                    now,
                ),
            )
        return ident

    def update_model_config(self, config_id: str, **fields: Any) -> bool:
        allowed = {
            "name", "provider", "base_url", "model_id", "max_tokens",
            "timeout", "max_retries", "thinking_enabled", "task_budget_usd",
            "is_default", "is_active", "has_key", "masked_key", "notes",
            "last_test_at", "last_test_ok", "last_test_message",
        }
        updates: List[str] = []
        params: List[Any] = []
        for key in allowed:
            if key not in fields:
                continue
            value = fields[key]
            if key in ("max_tokens", "timeout", "max_retries"):
                value = int(value or 0)
            elif key == "task_budget_usd":
                value = float(value or 0)
            elif key == "last_test_at":
                value = float(value or 0)
            elif key in (
                "thinking_enabled", "is_default", "is_active", "has_key",
                "last_test_ok",
            ):
                value = 1 if value else 0
            updates.append(f"{key} = ?")
            params.append(value)
        if not updates:
            return False
        params.extend([_now(), config_id])
        with self.transaction() as conn:  # type: ignore[attr-defined]
            if fields.get("is_default") and conn.execute("SELECT 1 FROM model_configs WHERE id = ?", (config_id,)).fetchone():
                conn.execute("UPDATE model_configs SET is_default = 0 WHERE id <> ?", (config_id,))
            cur = conn.execute(
                f"UPDATE model_configs SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def save_model_config(self, config_id: str, **fields: Any) -> bool:
        """保存配置；地址 / 模型 / 服务商变了就把连接测试状态作废。

        否则会出现"改了模型但仍显示连接成功"的假状态。
        """
        current = self.get_model_config(config_id)
        if current is not None:
            changed = any(
                key in fields and fields[key] != getattr(current, key, None)
                for key in ("base_url", "model_id", "provider")
            )
            if changed:
                fields.setdefault("last_test_at", 0)
                fields.setdefault("last_test_ok", 0)
                fields.setdefault("last_test_message", "")
        return self.update_model_config(config_id, **fields)

    def record_connection_test(self, config_id: str, ok: bool, message: str) -> bool:
        """记录一次连接测试的结果（成功 / 失败 + 说明 + 时间）。"""
        return self.update_model_config(
            config_id,
            last_test_at=_now(),
            last_test_ok=1 if ok else 0,
            last_test_message=(message or "")[:500],
        )

    def delete_model_config(self, config_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM model_configs WHERE id = ?", (config_id,))
            if cur.rowcount:
                conn.execute("DELETE FROM model_routes WHERE config_id = ?", (config_id,))
            return cur.rowcount > 0

    def list_model_configs(self, *, only_active: bool = False) -> List[ModelConfig]:
        sql = "SELECT * FROM model_configs"
        if only_active:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY is_default DESC, created_at"
        rows = self._conn.execute(sql).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_config(row) for row in rows]

    def get_model_config(self, config_id: str) -> Optional[ModelConfig]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM model_configs WHERE id = ?", (config_id,)
        ).fetchone()
        return self._row_to_config(row) if row else None

    def get_default_model_config(self) -> Optional[ModelConfig]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM model_configs WHERE is_active = 1 "
            "ORDER BY is_default DESC, created_at LIMIT 1"
        ).fetchone()
        return self._row_to_config(row) if row else None

    @staticmethod
    def _row_to_config(row: sqlite3.Row) -> ModelConfig:
        return ModelConfig(
            id=row["id"],
            name=row["name"],
            provider=row["provider"],
            base_url=row["base_url"],
            model_id=row["model_id"],
            max_tokens=row["max_tokens"],
            timeout=row["timeout"],
            max_retries=row["max_retries"],
            thinking_enabled=bool(row["thinking_enabled"]),
            task_budget_usd=row["task_budget_usd"],
            is_default=bool(row["is_default"]),
            is_active=bool(row["is_active"]),
            has_key=bool(row["has_key"]),
            masked_key=row["masked_key"],
            notes=row["notes"],
            last_test_at=row["last_test_at"] or 0.0,
            last_test_ok=bool(row["last_test_ok"]),
            last_test_message=row["last_test_message"] or "",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # 路由
    # ------------------------------------------------------------------ #

    def set_route(self, task: str, config_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "INSERT INTO model_routes (task, config_id, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(task) DO UPDATE SET config_id=excluded.config_id, "
                "updated_at=excluded.updated_at",
                (task, config_id, _now()),
            )
        return True

    def get_routes(self) -> Dict[str, str]:
        rows = self._conn.execute("SELECT task, config_id FROM model_routes").fetchall()  # type: ignore[attr-defined]
        return {row["task"]: row["config_id"] for row in rows}

    def route_for(self, task: str, *, fallback_id: str = "") -> str:
        """某任务用的配置 ID；没单独配就用默认模型。"""
        routes = self.get_routes()
        if routes.get(task):
            return routes[task]
        return fallback_id

    # ------------------------------------------------------------------ #
    # 用量
    # ------------------------------------------------------------------ #

    def add_usage(self, **fields: Any) -> str:
        ident = str(fields.get("id") or _new_id("mus"))
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO model_usage (
                    id, model_id, config_id, agent, draft_id, stage,
                    input_tokens, output_tokens, cached_input_tokens,
                    reasoning_tokens, latency_ms, success, estimated_usd,
                    price_version, error, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    str(fields.get("model_id", "")),
                    str(fields.get("config_id", "")),
                    str(fields.get("agent", "")),
                    str(fields.get("draft_id", "")),
                    str(fields.get("stage", "")),
                    int(fields.get("input_tokens", 0) or 0),
                    int(fields.get("output_tokens", 0) or 0),
                    int(fields.get("cached_input_tokens", 0) or 0),
                    int(fields.get("reasoning_tokens", 0) or 0),
                    int(fields.get("latency_ms", 0) or 0),
                    1 if fields.get("success", True) else 0,
                    fields.get("estimated_usd"),
                    str(fields.get("price_version", "")),
                    str(fields.get("error", "")),
                    float(fields.get("created_at", 0) or _now()),
                ),
            )
        return ident

    def usage_rows(self, *, since: float = 0.0, limit: int = 500) -> List[UsageRecord]:
        sql = "SELECT * FROM model_usage"
        params: List[Any] = []
        if since:
            sql += " WHERE created_at >= ?"
            params.append(since)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_usage(row) for row in rows]

    @staticmethod
    def _row_to_usage(row: sqlite3.Row) -> UsageRecord:
        return UsageRecord(
            id=row["id"],
            model_id=row["model_id"],
            config_id=row["config_id"],
            agent=row["agent"],
            draft_id=row["draft_id"],
            stage=row["stage"],
            input_tokens=row["input_tokens"],
            output_tokens=row["output_tokens"],
            cached_input_tokens=row["cached_input_tokens"],
            reasoning_tokens=row["reasoning_tokens"],
            latency_ms=row["latency_ms"],
            success=bool(row["success"]),
            estimated_usd=row["estimated_usd"],
            price_version=row["price_version"],
            error=row["error"],
            created_at=row["created_at"],
        )

    def usage_summary(self, *, since: float = 0.0) -> Dict[str, Any]:
        """用量汇总——按模型、按任务、按稿件。

        **总费用与各维度分组各自独立累计**：每条请求的 ``estimated_usd``
        只在总费用里加一次，再分别加到它所属的三个分组里。
        早先版本把 ``total_usd += record.estimated_usd`` 写在了三个维度的
        内层循环里，同一笔请求被重复计入 3 次（0.002006 被算成 0.006018），
        每日预算守卫也因此虚高。回归测试见
        ``tests/test_task_persistence.py::test_usage_summary_counts_each_record_once``。
        """
        rows = self.usage_rows(since=since, limit=100000)
        by_model: Dict[str, Dict[str, Any]] = {}
        by_task: Dict[str, Dict[str, Any]] = {}
        by_draft: Dict[str, Dict[str, Any]] = {}
        total_usd = 0.0
        unknown_cost = False
        for record in rows:
            if record.estimated_usd is None:
                unknown_cost = True
            else:
                total_usd += record.estimated_usd
            for bucket, key in ((by_model, record.model_id), (by_task, record.stage), (by_draft, record.draft_id)):
                entry = bucket.setdefault(
                    key or "（未标注）",
                    {"input_tokens": 0, "output_tokens": 0, "requests": 0, "usd": 0.0},
                )
                entry["input_tokens"] += record.input_tokens
                entry["output_tokens"] += record.output_tokens
                entry["requests"] += 1
                if record.estimated_usd is not None:
                    entry["usd"] += record.estimated_usd
        return {
            "requests": len(rows),
            "input_tokens": sum(r.input_tokens for r in rows),
            "output_tokens": sum(r.output_tokens for r in rows),
            "estimated_usd": round(total_usd, 6),
            "cost_unknown": unknown_cost,
            "by_model": by_model,
            "by_task": by_task,
            "by_draft": by_draft,
        }

    # ------------------------------------------------------------------ #
    # 单次任务用量 / 是否收到过真实响应
    # ------------------------------------------------------------------ #
    def usage_for_run(self, run_id: str) -> Dict[str, Any]:
        """某一次任务（run_id 存在 model_usage.draft_id 里）的用量汇总。

        任务进度面板用它显示「模型调用次数 / 已耗 Token / 预估费用」。
        """
        empty = {
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_usd": 0.0,
            "cost_unknown": False,
            "failed": 0,
        }
        if not run_id:
            return empty
        rows = self._conn.execute(
            "SELECT input_tokens, output_tokens, estimated_usd, success "
            "FROM model_usage WHERE draft_id = ?",
            (run_id,),
        ).fetchall()
        if not rows:
            return empty
        costs = [r["estimated_usd"] for r in rows]
        return {
            "requests": len(rows),
            "input_tokens": sum(r["input_tokens"] or 0 for r in rows),
            "output_tokens": sum(r["output_tokens"] or 0 for r in rows),
            "estimated_usd": round(sum(c for c in costs if c is not None), 6),
            "cost_unknown": any(c is None for c in costs),
            "failed": sum(1 for r in rows if not r["success"]),
        }

    def has_successful_usage(self, config_id: str = "") -> bool:
        """该配置是否已经真正收到过一次模型响应（有 token 返回的成功请求）。"""
        if not config_id:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM model_usage WHERE config_id = ? AND success = 1 "
            "AND (input_tokens + output_tokens) > 0 LIMIT 1",
            (config_id,),
        ).fetchone()
        return row is not None
