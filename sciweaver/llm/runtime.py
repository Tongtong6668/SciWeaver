"""一次用户任务共享模型路由和用量限制；不将付费请求绑定到 Streamlit rerun。"""
from __future__ import annotations
import os
from .client import DemoClient, LLMError, build_client
from .factory import ModelFactory, BudgetGuard
from ..knowledge.model_store import ModelConfig, TASK_WRITING


def forced_demo() -> bool:
    return os.getenv("SCIWEAVER_DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on", "y"}


class TaskModels:
    def __init__(self, settings, store=None, *, client=None, agent="writer"):
        self.settings, self.store, self.injected, self.agent = settings, store, client, agent
        self.factory = ModelFactory(store) if store is not None else None
        self.configured = bool(self.factory and self.factory.resolve_config())
        self.demo = bool(client.demo) if client is not None else (
            forced_demo() or (not self.configured and (settings.demo_mode or not settings.llm.configured)))
        self.clients = {}
        self.run_id = ""
        self.guard = None
        self.reset()

    def reset(self, run_id="", cancel_check=None):
        self.run_id = run_id
        self.clients.clear()
        configs = self.store.list_model_configs(only_active=True) if self.configured else []
        # Use the smallest configured positive budget across the job's enabled models.
        budget = min((c.task_budget_usd for c in configs if c.task_budget_usd > 0), default=1.0)
        self.guard = BudgetGuard(task_budget_usd=budget, max_requests=60,
                                 already_spent_today=self.factory.daily_spend() if self.factory else 0,
                                 cancel_check=cancel_check)

    def for_task(self, task):
        if self.injected is not None:
            return self.injected
        if self.demo:
            return DemoClient(self.settings.llm)
        if task not in self.clients:
            if self.configured:
                config = self.factory.resolve_config(task)
                self.clients[task] = self.factory.build_client(config, agent=self.agent,
                    draft_id=self.run_id, stage=task, guard=self.guard)
            else:
                # Legacy environment configuration remains supported. When a store is
                # available, route it through the same measured client.
                if self.factory:
                    from .openai_compat import OpenAICompatClient
                    llm = self.settings.llm
                    config = ModelConfig(id="env", model_id=llm.model_id, base_url=llm.base_url,
                                         provider=llm.provider, max_tokens=llm.max_tokens,
                                         timeout=llm.timeout)
                    client = OpenAICompatClient(model_id=llm.model_id, api_key=llm.api_key,
                        base_url=llm.base_url, max_tokens=llm.max_tokens, timeout=llm.timeout)
                    self.factory._attach_usage_recorder(client, config, agent=self.agent,
                        draft_id=self.run_id, stage=task, guard=self.guard)
                    self.clients[task] = client
                else:
                    self.clients[task] = build_client(self.settings)
        return self.clients[task]

    def label(self, task=TASK_WRITING):
        if self.demo:
            return "演示模式"
        if self.configured:
            return self.factory.resolve_config(task).model_id
        return self.settings.llm.model_id
