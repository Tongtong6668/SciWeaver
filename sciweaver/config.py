"""全局配置。

设计约束：

* 所有敏感信息（API Key）只从环境变量 / ``.env`` 读取，**绝不写入代码或前端**；
* 配置对象是不可变 dataclass，便于测试注入；
* 路径统一由本模块解析，业务模块不自行拼路径。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = PROJECT_ROOT / "docs"
DATA_DIR = Path(os.getenv("SCIWEAVER_DATA_DIR") or (PROJECT_ROOT / "data"))


def _load_dotenv_once() -> None:
    """加载项目根目录的 ``.env``（若存在）。系统环境变量优先级更高。"""
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=False)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "y"}


@dataclass(frozen=True)
class LLMConfig:
    """OpenAI 兼容大模型服务配置。

    变量名与 HelloAgents 框架保持一致（``LLM_MODEL_ID`` / ``LLM_API_KEY`` /
    ``LLM_BASE_URL``），这样同一份 ``.env`` 可以同时驱动本项目与框架示例。
    """

    model_id: str = ""
    api_key: str = ""
    base_url: str = ""
    timeout: int = 120
    temperature: float = 0.3
    max_tokens: int = 4096
    provider: str = "openai"

    @property
    def configured(self) -> bool:
        """三项齐备才认为模型服务可用。"""
        return bool(self.model_id and self.api_key and self.base_url)

    def masked_key(self) -> str:
        """给 UI 用的脱敏展示，绝不返回明文。"""
        if not self.api_key:
            return "未配置"
        if len(self.api_key) <= 8:
            return "*" * len(self.api_key)
        return f"{self.api_key[:4]}…{self.api_key[-4:]}"

    def public_dict(self) -> dict[str, Any]:
        """可安全落库 / 传给前端的表示。"""
        return {
            "model_id": self.model_id,
            "base_url": self.base_url,
            "provider": self.provider,
            "temperature": self.temperature,
            "configured": self.configured,
            "masked_key": self.masked_key(),
        }


@dataclass(frozen=True)
class ToolConfig:
    """文献检索工具配置。"""

    pubmed_api_key: str = ""
    pubmed_tool: str = ""
    europepmc_tool: str = ""
    iarc_tool: str = ""
    openalex_mailto: str = ""
    request_timeout: int = 30
    max_retries: int = 3
    user_agent: str = "SciWeaver/0.1 (+local research assistant)"

    @property
    def any_configured(self) -> bool:
        return bool(self.pubmed_api_key or self.pubmed_tool or self.europepmc_tool)


@dataclass(frozen=True)
class Settings:
    """应用级配置聚合。"""

    root: Path
    data_dir: Path
    db_path: Path
    export_dir: Path
    upload_dir: Path
    log_dir: Path
    llm: LLMConfig
    tools: ToolConfig
    demo_mode: bool = False
    max_research_rounds: int = 3
    max_reflection_rounds: int = 2

    @property
    def llm_ready(self) -> bool:
        return self.llm.configured

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.export_dir, self.upload_dir, self.log_dir):
            path.mkdir(parents=True, exist_ok=True)


def build_settings() -> Settings:
    """从环境变量装配配置。"""
    _load_dotenv_once()

    llm = LLMConfig(
        model_id=_env("LLM_MODEL_ID"),
        api_key=_env("LLM_API_KEY"),
        base_url=_env("LLM_BASE_URL"),
        timeout=_env_int("LLM_TIMEOUT", 120),
        temperature=_env_float("LLM_TEMPERATURE", 0.3),
        max_tokens=_env_int("LLM_MAX_TOKENS", 4096),
        provider=_env("LLM_PROVIDER", "openai"),
    )

    tools = ToolConfig(
        pubmed_api_key=_env("PUBMED_API_KEY"),
        pubmed_tool=_env("PUBMED_TOOL"),
        europepmc_tool=_env("EUROPEPMC_TOOL"),
        iarc_tool=_env("IARC_TOOL"),
        openalex_mailto=_env("OPENALEX_MAILTO"),
        request_timeout=_env_int("TOOL_REQUEST_TIMEOUT", 30),
        max_retries=_env_int("TOOL_MAX_RETRIES", 3),
        user_agent=_env("TOOL_USER_AGENT", "SciWeaver/0.1 (+local research assistant)"),
    )

    demo_default = not llm.configured
    demo_mode = _env_bool("SCIWEAVER_DEMO_MODE", demo_default)

    data_dir = DATA_DIR
    return Settings(
        root=PROJECT_ROOT,
        data_dir=data_dir,
        db_path=Path(_env("SCIWEAVER_DB_PATH") or (data_dir / "sciweaver.db")),
        export_dir=Path(_env("SCIWEAVER_EXPORT_DIR") or (data_dir / "exports")),
        upload_dir=Path(_env("SCIWEAVER_UPLOAD_DIR") or (data_dir / "uploads")),
        log_dir=Path(_env("SCIWEAVER_LOG_DIR") or (data_dir / "logs")),
        llm=llm,
        tools=tools,
        demo_mode=demo_mode,
        max_research_rounds=_env_int("SCIWEAVER_MAX_RESEARCH_ROUNDS", 3),
        max_reflection_rounds=_env_int("SCIWEAVER_MAX_REFLECTION_ROUNDS", 2),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内单例。测试中可用 :func:`reset_settings` 强制重建。"""
    settings = build_settings()
    settings.ensure_dirs()
    return settings


def reset_settings() -> Settings:
    """清空缓存后重建配置（测试用）。"""
    get_settings.cache_clear()
    return get_settings()


def with_llm_override(settings: Settings, **kwargs: Any) -> Settings:
    """派生一份覆盖过 LLM 字段的配置（测试与运行时切换用）。"""
    return replace(settings, llm=replace(settings.llm, **kwargs))
