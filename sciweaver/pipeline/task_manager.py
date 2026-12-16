"""轻量后台任务管理器——把科普创作从 Streamlit 页面生命周期里解耦。

设计要点（对应 R2.1 任务书第二节）：

* 只用标准库 ``concurrent.futures.ThreadPoolExecutor``，不引入 Celery/Redis；
* 后台线程**不碰任何 Streamlit API**，只写 SQLite；
* 后台任务用自己的 :class:`Store` 连接（每个线程一个 sqlite3 连接），
  不与网页线程共用同一连接，避免事务冲突；
* 状态、阶段、日志、中间成果都在每个阶段结束后落库，
  页面只负责读库展示；
* 默认单并发（``max_workers=1``），已有活跃任务时拒绝重复提交；
* 取消是**协作式**的：置取消标志 → 下一个安全检查点/下一次模型请求前停止；
* 程序重启后，数据库里仍标着 running/queued 却没有执行器的记录会被标成
  ``interrupted``，不会永久显示"运行中"；
* 中断任务**不自动重试**，不未经用户确认重复扣费。
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..agents.types import (
    ArticlePackage,
    EvidenceBundle,
    Outline,
    ResearchPlan,
    ResearchStep,
    Review,
    ReviewIssue,
    STATUS_VERIFIED,
)
from ..config import Settings, get_settings
from ..knowledge.store import Store
from .task_state import (
    ACTIVE_STATUSES,
    DRAFT_STATUS_PENDING,
    DRAFT_STATUS_REVISE,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_NEEDS_REVISION,
    STATUS_QUEUED,
    STATUS_RUNNING,
    TaskCancelled,
    status_label,
)

#: 同时只跑一个创作任务——控制内存占用与 API 消耗
MAX_CONCURRENT_TASKS = 1

#: 中间成果落库的检查点（与任务书第三节的阶段一致）
CHECKPOINT_STAGES = (
    "plan",
    "research",
    "evidence",
    "outline",
    "write",
    "review",
    "reflect",
)


class TaskBusyError(RuntimeError):
    """已有活跃任务时再提交会被拒绝，避免重复扣费。"""


# --------------------------------------------------------------------------- #
# package <-> JSON 互转（页面刷新后还能还原结果）
# --------------------------------------------------------------------------- #


def package_to_payload(package: ArticlePackage) -> Dict[str, Any]:
    """把运行中的成果压成可入库的 JSON。"""
    data = package.to_dict()
    data["markdown"] = package.markdown
    return {
        "package": data,
        "evidence_records": list(package.evidence.records) if package.evidence else [],
        "saved_at": time.time(),
    }


def package_from_payload(payload: Optional[Dict[str, Any]]) -> Optional[ArticlePackage]:
    """把入库的 JSON 还原成 ArticlePackage（用于刷新后展示）。"""
    if not payload:
        return None
    data = payload.get("package") or {}
    if not data:
        return None

    plan = None
    raw_plan = data.get("plan")
    if raw_plan:
        steps = [
            ResearchStep(
                step=s.get("step", ""),
                source=s.get("source", ""),
                evidence_type=s.get("evidence_type", ""),
                purpose=s.get("purpose", ""),
                query=s.get("query", ""),
            )
            for s in (raw_plan.get("steps") or [])
            if isinstance(s, dict)
        ]
        plan = ResearchPlan(
            topic=raw_plan.get("topic", ""),
            steps=steps,
            status=raw_plan.get("status") or STATUS_VERIFIED,
            note=raw_plan.get("note", ""),
        )

    bundle = None
    raw_ev = data.get("evidence")
    if raw_ev:
        bundle = EvidenceBundle(
            topic=raw_ev.get("topic", ""),
            records=list(payload.get("evidence_records") or []),
            tool_summaries=list(raw_ev.get("tool_summaries") or []),
            failures=list(raw_ev.get("failures") or []),
            status=raw_ev.get("status") or STATUS_VERIFIED,
            demo=bool(raw_ev.get("demo")),
        )

    outline = None
    raw_outline = data.get("outline")
    if raw_outline:
        outline = Outline(
            title=raw_outline.get("title", ""),
            subtitle=raw_outline.get("subtitle", ""),
            sections=list(raw_outline.get("sections") or []),
            missing=list(raw_outline.get("missing") or []),
            status=raw_outline.get("status") or STATUS_VERIFIED,
        )

    review = None
    raw_review = data.get("review")
    if raw_review:
        issues = [
            ReviewIssue(
                quote=i.get("quote", ""),
                type=i.get("type", ""),
                detail=i.get("detail", ""),
                fix=i.get("fix", ""),
                severity=i.get("severity", "medium"),
                line=int(i.get("line") or 0),
                section=i.get("section", ""),
            )
            for i in (raw_review.get("issues") or [])
            if isinstance(i, dict)
        ]
        review = Review(
            verdict=raw_review.get("verdict", "pass"),
            summary=raw_review.get("summary", ""),
            issues=issues,
            citation_check=dict(raw_review.get("citation_check") or {}),
            status=raw_review.get("status") or STATUS_VERIFIED,
        )

    return ArticlePackage(
        topic=data.get("topic", ""),
        plan=plan,
        evidence=bundle,
        outline=outline,
        markdown=data.get("markdown", "") or "",
        references=list(data.get("references") or []),
        review=review,
        parameters=data.get("parameters") or {},
        reflection_rounds=list(data.get("reflection_rounds") or []),
        language_report=dict(data.get("language_report") or {}),
        evidence_batches=dict(data.get("evidence_batches") or {}),
        evidence_items=list(data.get("evidence_items") or []),
        status=data.get("status") or "",
        demo=bool(data.get("demo")),
        log=list(data.get("log") or []),
        run_id=data.get("run_id", ""),
    )


# --------------------------------------------------------------------------- #
# 草稿自动保存
# --------------------------------------------------------------------------- #


def _draft_title(package: ArticlePackage) -> str:
    if package.outline and package.outline.title:
        return package.outline.title
    return package.topic or "（无标题）"


def save_package_draft(
    store: Store, run_id: str, package: ArticlePackage, *, draft_status: str
) -> str:
    """把已有正文存成历史稿件。draft_id 复用 run_id，重复调用是幂等覆盖。"""
    if not (package.markdown or "").strip():
        return ""
    meta = {
        "run_id": run_id,
        "demo": package.demo,
        "package_status": package.status,
        "references": package.references,
        "review": package.review.to_dict() if package.review else {},
        "plan": package.plan.to_dict() if package.plan else {},
        "outline": package.outline.to_dict() if package.outline else {},
        "evidence": package.evidence.to_dict() if package.evidence else {},
        "evidence_items": package.evidence_items,
        "language_report": package.language_report,
        "reflection_rounds": package.reflection_rounds,
    }
    return store.save_draft(
        draft_id=run_id,
        content_md=package.markdown,
        title=_draft_title(package),
        topic=package.topic,
        agent="writer",
        status=draft_status,
        meta=meta,
    )


# --------------------------------------------------------------------------- #
# 管理器
# --------------------------------------------------------------------------- #


class TaskManager:
    """进程内单例：提交任务、查状态、取消、孤儿恢复。"""

    def __init__(self, db_path: Path | str, settings: Optional[Settings] = None) -> None:
        self.db_path = str(db_path)
        self.settings = settings or get_settings()
        self._executor = ThreadPoolExecutor(
            max_workers=MAX_CONCURRENT_TASKS, thread_name_prefix="sciweaver-task"
        )
        self._lock = threading.RLock()
        self._futures: Dict[str, Future] = {}
        self._cancels: Dict[str, threading.Event] = {}
        self._recover_orphans()

    # -- 进程重启后的孤儿任务 ------------------------------------------- #

    def _recover_orphans(self) -> None:
        """把没有执行器却仍标着活跃的旧记录标成运行中断。"""
        store = None
        try:
            store = Store(self.db_path)
            store.mark_orphaned_runs(set(self._futures.keys()))
        except Exception:  # noqa: BLE001 - 恢复失败不应阻止应用启动
            pass
        finally:
            if store is not None:
                store.close()

    # -- 提交 ------------------------------------------------------------ #

    def active_ids(self) -> List[str]:
        with self._lock:
            return [rid for rid, fut in self._futures.items() if not fut.done()]

    def has_active_task(self) -> bool:
        if self.active_ids():
            return True
        store = None
        try:
            store = Store(self.db_path)
            return bool(store.active_runs("writer"))
        except Exception:  # noqa: BLE001
            return False
        finally:
            if store is not None:
                store.close()

    def submit(
        self,
        topic: str,
        *,
        research_rounds: Optional[int] = None,
        reflection_rounds: Optional[int] = None,
        style_text: str = "",
        options: Optional[Dict[str, str]] = None,
    ) -> str:
        """提交一个科普创作任务，返回 run_id。已有活跃任务时抛 TaskBusyError。"""
        topic = (topic or "").strip()
        if not topic:
            raise ValueError("选题不能为空")

        with self._lock:
            # 单线程执行器可能仍在关闭连接。以数据库活跃状态判重。
            store = Store(self.db_path)
            try:
                # 数据库里也查一遍：防止多会话/多实例重复提交
                if store.active_runs("writer"):
                    raise TaskBusyError("已有创作任务在执行，请等待完成或先取消")
                run_id = store.start_run("writer", topic, status=STATUS_QUEUED)
                params = dict(topic=topic, research_rounds=research_rounds or self.settings.max_research_rounds,
                              reflection_rounds=self.settings.max_reflection_rounds if reflection_rounds is None else reflection_rounds,
                              style_text=style_text, options=options or {})
                store.update_run(run_id, stage="queued", message="等待执行", payload={"parameters": params})
            finally:
                store.close()

            event = threading.Event()
            self._cancels[run_id] = event
            future = self._executor.submit(
                self._run_task,
                run_id,
                params,
                event,
            )
            self._futures[run_id] = future
            return run_id

    def resume(self, parent_id: str) -> str:
        with self._lock:
            store = Store(self.db_path)
            try:
                if not any(row["id"] == parent_id for row in store.resumable_runs()):
                    raise ValueError("无可用研究检查点，或已有后继任务")
                run = store.get_run(parent_id)
                package = package_from_payload(run["payload"])
                if not package or not package.plan or not package.evidence or not package.evidence.records:
                    raise ValueError("研究检查点不完整")
                params = dict(package.parameters)
                usage = store.usage_for_run(parent_id)
                params["prior_requests"] = params.get("prior_requests", 0) + usage["requests"]
                params["prior_cost"] = params.get("prior_cost", 0) + usage["estimated_usd"]
                params["resume_from"] = parent_id
                package.parameters = params
                package.log = []
                run_id = store.enqueue_resume(parent_id, run["topic"], package_to_payload(package))
            finally:
                store.close()
            event = self._cancels[run_id] = threading.Event()
            self._futures[run_id] = self._executor.submit(self._run_task, run_id, params, event)
            return run_id

    # -- 取消 ------------------------------------------------------------ #

    def cancel(self, run_id: str) -> bool:
        """协作式取消：置标志，任务在下一个检查点停止后续模型调用。"""
        with self._lock:
            event = self._cancels.get(run_id)
            if event is not None:
                event.set()
        store = Store(self.db_path)
        try:
            return store.request_cancel(run_id)
        finally:
            store.close()

    # -- 查询 ------------------------------------------------------------ #

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        store = Store(self.db_path)
        try:
            return store.get_run(run_id)
        finally:
            store.close()

    def latest_run(self) -> Optional[Dict[str, Any]]:
        store = Store(self.db_path)
        try:
            return store.latest_run("writer")
        finally:
            store.close()

    def current_run(self) -> Optional[Dict[str, Any]]:
        """优先返回活跃任务，否则返回最近一次任务。"""
        store = Store(self.db_path)
        try:
            active = store.active_runs("writer")
            if active:
                return active[0]
            return store.latest_run("writer")
        finally:
            store.close()

    # -- 执行 ------------------------------------------------------------ #

    def _run_task(self, run_id: str, params: Dict[str, Any], cancel_event: threading.Event) -> None:
        """后台线程入口。这里**不能**调用任何 Streamlit API。"""
        # 每个后台线程用独立的 SQLite 连接
        store = Store(self.db_path)
        try:
            store.update_run(
                run_id, status=STATUS_RUNNING, stage="starting", message="任务已开始"
            )

            from .orchestrator import ArticlePipeline

            last: Dict[str, Optional[ArticlePackage]] = {"package": None}

            def should_cancel() -> bool:
                if cancel_event.is_set():
                    return True
                try:
                    if store.cancel_requested(run_id):
                        cancel_event.set()
                        return True
                except Exception:  # noqa: BLE001
                    return False
                return False

            def on_step(name: str, message: str, _payload: Optional[Dict[str, Any]] = None) -> None:
                store.update_run(
                    run_id,
                    stage=name,
                    message=message,
                    log_append=f"[{name}] {message}",
                )

            def on_checkpoint(stage: str, package: ArticlePackage) -> None:
                """阶段完成即落库：中间成果 + 已有正文。"""
                package.parameters = params
                last["package"] = package
                draft_id = ""
                try:
                    # 有正文就同步写进历史稿件（幂等覆盖，draft_id == run_id）
                    draft_id = save_package_draft(
                        store, run_id, package, draft_status=DRAFT_STATUS_PENDING
                    )
                except Exception:  # noqa: BLE001 - 保存失败不该打断流水线
                    draft_id = ""
                store.update_run(
                    run_id,
                    stage=stage,
                    payload=package_to_payload(package),
                    draft_id=draft_id or None,
                )

            pipeline = ArticlePipeline(self.settings, store)
            resume_args = {}
            if params.get("resume_from"):
                restored = package_from_payload(store.get_run(run_id)["payload"])
                if restored is None:
                    raise ValueError("续跑检查点不可读，已停止，未重新检索")
                resume_args["resume"] = restored
            package = pipeline.run(
                params["topic"],
                run_id=run_id,
                on_step=on_step,
                on_checkpoint=on_checkpoint,
                should_cancel=should_cancel,
                research_rounds=params.get("research_rounds"),
                reflection_rounds=params.get("reflection_rounds"),
                style_text=params.get("style_text") or "",
                **({"options": params["options"]} if params.get("options") else {}),
                **resume_args,
            )
            package.parameters = params
            self._finish_success(store, run_id, package)

        except TaskCancelled:
            self._finish_cancelled(store, run_id, last)
        except Exception as exc:  # noqa: BLE001
            if cancel_event.is_set():
                self._finish_cancelled(store, run_id, last)
            else:
                self._finish_failed(store, run_id, last, exc)
        finally:
            try:
                store.close()
            except Exception:  # noqa: BLE001
                pass

    # -- 收尾 ------------------------------------------------------------ #

    def _finish_success(self, store: Store, run_id: str, package: ArticlePackage) -> None:
        verified = package.status == STATUS_VERIFIED
        final_status = STATUS_DONE if (verified or package.demo) else STATUS_NEEDS_REVISION
        draft_status = DRAFT_STATUS_PENDING if final_status == STATUS_DONE else DRAFT_STATUS_REVISE
        draft_id = save_package_draft(store, run_id, package, draft_status=draft_status)
        store.update_run(
            run_id,
            stage="done",
            message=status_label(final_status),
            payload=package_to_payload(package),
            draft_id=draft_id or None,
        )
        run = store.get_run(run_id) or {}
        stats = dict(run.get("stats") or {})
        stats.update(
            {
                "elapsed": round(max(0.0, time.time() - float(run.get("started_at") or 0)), 2),
                "records": package.evidence.count if package.evidence else 0,
                "references": len(package.references),
                "verdict": package.review.verdict if package.review else "",
                "demo": package.demo,
                "draft_id": draft_id,
            }
        )
        store.update_run(run_id, stats=stats)
        # 流水线自己带的 log 为空时，保留 on_step 已经追加进去的日志
        latest = store.get_run(run_id) or {}
        log_text = "\n".join(package.log or []) or str(latest.get("log_text") or "")
        store.finish_run(
            run_id,
            status=final_status,
            stats=stats,
            log_text=log_text,
        )

    def _finish_cancelled(
        self, store: Store, run_id: str, last: Dict[str, Optional[ArticlePackage]]
    ) -> None:
        package = last.get("package")
        draft_id = ""
        if package is not None:
            draft_id = save_package_draft(
                store, run_id, package, draft_status=DRAFT_STATUS_REVISE
            )
        else:
            run = store.get_run(run_id) or {}
            draft_id = run.get("draft_id") or ""
        store.update_run(
            run_id,
            status=STATUS_CANCELLED,
            stage="cancelled",
            message="用户已取消任务，已保留已完成的部分",
            draft_id=draft_id or None,
            log_append="[cancelled] 用户取消任务；保留已有成果与真实用量",
        )
        run = store.get_run(run_id) or {}
        stats = dict(run.get("stats") or {})
        stats.update(
            {
                "elapsed": round(max(0.0, time.time() - float(run.get("started_at") or 0)), 2),
                "cancelled": True,
            }
        )
        store.finish_run(
            run_id,
            status=STATUS_CANCELLED,
            stats=stats,
            log_text=run.get("log_text") or "",
        )

    def _finish_failed(
        self,
        store: Store,
        run_id: str,
        last: Dict[str, Optional[ArticlePackage]],
        exc: Exception,
    ) -> None:
        package = last.get("package")
        draft_id = ""
        if package is not None:
            # 有正文就存成需要修改的稿件（不冒充完成）
            draft_id = save_package_draft(
                store, run_id, package, draft_status=DRAFT_STATUS_REVISE
            )
        else:
            run = store.get_run(run_id) or {}
            draft_id = run.get("draft_id") or ""
        store.update_run(
            run_id,
            status=STATUS_FAILED,
            stage="error",
            message=f"执行失败：{exc}",
            draft_id=draft_id or None,
            log_append=f"[error] {exc}",
        )
        run = store.get_run(run_id) or {}
        stats = dict(run.get("stats") or {})
        stats.update(
            {
                "elapsed": round(max(0.0, time.time() - float(run.get("started_at") or 0)), 2),
                "error": str(exc),
            }
        )
        store.finish_run(
            run_id,
            status=STATUS_FAILED,
            stats=stats,
            log_text=run.get("log_text") or "",
        )

    def shutdown(self) -> None:
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:  # pragma: no cover - 老版本 Python
            self._executor.shutdown(wait=False)


# --------------------------------------------------------------------------- #
# 进程内单例
# --------------------------------------------------------------------------- #

_MANAGERS: Dict[str, TaskManager] = {}
_MANAGERS_LOCK = threading.Lock()


def get_task_manager(db_path: Path | str, settings: Optional[Settings] = None) -> TaskManager:
    """按数据库路径取进程内单例。Streamlit 每次 rerun 都会调用它。"""
    key = str(Path(db_path).resolve())
    with _MANAGERS_LOCK:
        manager = _MANAGERS.get(key)
        if manager is None:
            manager = TaskManager(key, settings or get_settings())
            _MANAGERS[key] = manager
        return manager


def peek_task_manager(db_path: Path | str) -> Optional[TaskManager]:
    """只查不建——避免在无关页面意外触发孤儿恢复。"""
    key = str(Path(db_path).resolve())
    with _MANAGERS_LOCK:
        return _MANAGERS.get(key)


def reset_task_managers() -> None:
    """关闭并清空所有管理器（测试用）。"""
    with _MANAGERS_LOCK:
        for manager in _MANAGERS.values():
            manager.shutdown()
        _MANAGERS.clear()
