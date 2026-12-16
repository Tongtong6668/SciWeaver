"""模型客户端工厂与任务路由。

对应 V0.4 任务书第二、六、十节。

**职责**

* 从 :class:`~sciweaver.knowledge.model_store.ModelStore` 读配置；
* 从 :mod:`sciweaver.llm.secrets` 取密钥（**明文只在内存里**，不进日志）；
* 按**任务路由**挑模型，为每个任务造客户端；
* 记录用量到 ``model_usage`` 表；
* 严格执行预算与请求次数上限——达到上限就停，保留已有成果。

**真实模式与演示模式严格区分**：没有可用模型时返回演示客户端，
但调用方能通过 ``client.demo`` 判断，绝不静默把演示结果当真实结果。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..knowledge.model_store import (
    TASK_LABELS,
    TASK_VISUAL_REVIEW,
    ModelConfig,
    ModelStore,
    supports_vision,
)
from .client import DemoClient, LLMClient, LLMError, Message
from .openai_compat import OpenAICompatClient
from .secrets import load_secret

#: 应用级每日预算（美元）
DAILY_BUDGET_USD = 5.0
#: 单次任务预算（美元）
TASK_BUDGET_USD = 1.0
#: 单次任务最大请求次数
MAX_REQUESTS_PER_TASK = 60


@dataclass
class RouteContext:
    """一次任务执行的路由上下文。"""

    #: 任务键（如 ``writing``）
    task: str = ""
    #: 稿件 ID
    draft_id: str = ""
    #: 智能体名
    agent: str = ""
    #: 执行阶段
    stage: str = ""
    #: 本次任务已花费（美元）
    spent_usd: float = 0.0
    #: 本次任务已发起的请求次数
    requests: int = 0
    #: 已达上限时的说明
    stopped_reason: str = ""


class BudgetGuard:
    """预算与请求次数守卫。

    达到上限**停止发起后续请求**，但保留已有成果——不抛异常打断已有工作。
    """

    def __init__(
        self,
        *,
        task_budget_usd: float = TASK_BUDGET_USD,
        max_requests: int = MAX_REQUESTS_PER_TASK,
        daily_budget_usd: float = DAILY_BUDGET_USD,
        already_spent_today: float = 0.0,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.task_budget_usd = task_budget_usd
        self.max_requests = max_requests
        self.daily_budget_usd = daily_budget_usd
        self.already_spent_today = already_spent_today
        #: 协作式取消检查：返回 True 表示用户已请求取消
        self.cancel_check = cancel_check
        self.prior_task_usd = 0.0
        self.spent_usd = 0.0
        self.requests = 0
        self.stopped_reason = ""

    @property
    def exhausted(self) -> bool:
        return bool(self.stopped_reason)

    def check(self) -> bool:
        """还能不能发请求。不能则记录原因。"""
        if self.stopped_reason:
            return False
        # 取消优先于预算判断：用户取消后不再发起任何新请求
        if self.cancel_check is not None:
            try:
                cancelled = bool(self.cancel_check())
            except Exception:  # noqa: BLE001 - 取消检查失败按未取消处理
                cancelled = False
            if cancelled:
                self.stopped_reason = "用户已取消任务，停止后续模型调用"
                return False
        if self.max_requests and self.requests >= self.max_requests:
            self.stopped_reason = f"已达单任务最大请求次数（{self.max_requests} 次），停止后续调用"
            return False
        if self.task_budget_usd and self.prior_task_usd + self.spent_usd >= self.task_budget_usd:
            self.stopped_reason = (
                f"已达单任务预算上限（${self.task_budget_usd:.4f}），停止后续调用"
            )
            return False
        if self.daily_budget_usd and (self.already_spent_today + self.spent_usd) >= self.daily_budget_usd:
            self.stopped_reason = (
                f"已达今日预算上限（${self.daily_budget_usd:.4f}），停止后续调用"
            )
            return False
        return True

    def record(self, estimated_usd: Optional[float], *, requests: int = 1) -> None:
        self.requests += requests
        if estimated_usd:
            self.spent_usd += estimated_usd


class ModelFactory:
    """按配置与路由造模型客户端。"""

    def __init__(self, store: ModelStore) -> None:
        self.store = store

    # ------------------------------------------------------------------ #

    def resolve_config(self, task: str = "") -> Optional[ModelConfig]:
        """某任务该用哪个配置。

        优先：任务专属路由 → 默认模型 → 第一个启用的配置。
        """
        configs = self.store.list_model_configs(only_active=True)
        if not configs:
            return None
        if task:
            routes = self.store.get_routes()
            config_id = routes.get(task, "")
            if config_id:
                for config in configs:
                    if config.id == config_id:
                        return config
        for config in configs:
            if config.is_default:
                return config
        return configs[0]

    def build_client(
        self,
        config: ModelConfig,
        *,
        agent: str = "",
        draft_id: str = "",
        stage: str = "",
        guard: Optional[BudgetGuard] = None,
        record_usage: bool = True,
    ) -> LLMClient:
        """按配置造客户端。

        已配置模型但缺少密钥时明确报错，不回退演示模式。
        """
        api_key = load_secret(config.id)
        if not api_key:
            raise LLMError(f"模型配置「{config.name or config.model_id}」未设置 API Key；请先保存密钥")

        client = OpenAICompatClient(
            model_id=config.model_id,
            api_key=api_key,
            base_url=config.base_url,
            max_tokens=config.max_tokens,
            timeout=config.timeout,
            max_retries=config.max_retries,
            thinking_enabled=config.thinking_enabled,
        )
        if record_usage:
            self._attach_usage_recorder(
                client, config, agent=agent, draft_id=draft_id, stage=stage, guard=guard
            )
        return client

    def client_for_task(
        self,
        task: str,
        *,
        agent: str = "",
        draft_id: str = "",
        stage: str = "",
        guard: Optional[BudgetGuard] = None,
    ) -> LLMClient:
        """按任务路由造客户端。"""
        config = self.resolve_config(task)
        if config is None:
            demo = DemoClient()
            demo.last_error = "未配置任何模型，当前为演示模式"
            return demo
        return self.build_client(
            config, agent=agent, draft_id=draft_id, stage=stage, guard=guard
        )

    # ------------------------------------------------------------------ #

    def _attach_usage_recorder(
        self,
        client: OpenAICompatClient,
        config: ModelConfig,
        *,
        agent: str,
        draft_id: str,
        stage: str,
        guard: Optional[BudgetGuard],
    ) -> None:
        """给客户端挂上用量记账。"""
        from ..knowledge.model_store import price_for

        def before() -> None:
            if guard is not None:
                if not guard.check():
                    raise LLMError(guard.stopped_reason)
                guard.record(None)  # count even failed requests/retries

        def after(usage, error: str, latency: int) -> None:
            # Custom gateways can charge different prices even for an identical model ID.
            price = price_for(config.model_id) if config.is_official_endpoint and config.provider == "deepseek" else None
            estimated = (price.estimate_usd(usage.input_tokens, usage.output_tokens,
                                             usage.cached_input_tokens)
                         if price and usage else None)
            if guard is not None:
                guard.record(estimated, requests=0)
            self.store.add_usage(
                model_id=usage.model_id if usage else config.model_id,
                config_id=config.id, agent=agent, draft_id=draft_id, stage=stage,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                cached_input_tokens=usage.cached_input_tokens if usage else 0,
                reasoning_tokens=usage.reasoning_tokens if usage else 0,
                latency_ms=latency, success=not error, error=error,
                estimated_usd=estimated, price_version=price.version if price else "",
            )

        client.before_request = before
        client.after_request = after

    # ------------------------------------------------------------------ #

    def vision_capable(self, task: str) -> bool:
        """该任务路由到的模型是否支持图片输入。

        不支持时**不提供**视觉审核入口——只做文本语义排版，
        绝不声称已完成 AI 视觉审核。
        """
        config = self.resolve_config(task)
        if config is None:
            return False
        return supports_vision(config.model_id)

    def daily_spend(self) -> float:
        """今日已花费用（美元）。"""
        since = time.time() - 86400
        summary = self.store.usage_summary(since=since)
        return float(summary.get("estimated_usd") or 0.0)
