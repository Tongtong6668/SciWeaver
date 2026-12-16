"""R2.1 专项回归：后台任务持久化 + 费用统计。

全部使用**临时数据库 + 假流水线/假模型**，不发任何真实 HTTP 请求，
不消耗 DeepSeek API，也不污染 data/sciweaver.db。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from sciweaver.agents.types import (
    ArticlePackage,
    EvidenceBundle,
    Outline,
    ResearchPlan,
    ResearchStep,
    Review,
    STATUS_VERIFIED,
)
from sciweaver.config import build_settings, get_settings
from sciweaver.knowledge.model_store import TASK_WRITING
from sciweaver.knowledge.store import Store
from sciweaver.pipeline.task_manager import (
    TaskBusyError,
    TaskManager,
    get_task_manager,
    package_from_payload,
    package_to_payload,
    reset_task_managers,
)
from sciweaver.pipeline.task_state import (
    DRAFT_STATUS_PENDING,
    DRAFT_STATUS_REVISE,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    TaskCancelled,
)

# --------------------------------------------------------------------------- #
# 测试夹具
# --------------------------------------------------------------------------- #


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "r21.db")
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _reset_managers():
    """每个用例前后清空进程内单例，避免互相串扰。"""
    reset_task_managers()
    yield
    reset_task_managers()


def _wait_for(predicate, timeout: float = 15.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def _wait_finished(db_path: Path, run_id: str, timeout: float = 15.0) -> Dict[str, Any]:
    probe = Store(db_path)
    try:
        ok = _wait_for(
            lambda: (probe.get_run(run_id) or {}).get("status")
            not in (STATUS_QUEUED, STATUS_RUNNING),
            timeout,
        )
        assert ok, f"任务 {run_id} 在 {timeout}s 内没有结束：{probe.get_run(run_id)}"
        return probe.get_run(run_id) or {}
    finally:
        probe.close()


# --------------------------------------------------------------------------- #
# 假流水线：可控地在某阶段抛错 / 阻塞，用于验证持久化与取消
# --------------------------------------------------------------------------- #


class FakePipeline:
    """替代 ArticlePipeline 的假实现（不联网、不调模型）。"""

    stages = ("plan", "research", "evidence", "outline", "write", "review", "reflect")
    fail_at = ""
    delay = 0.0
    executed: List[str] = []
    review_verdict = "pass"

    def __init__(self, settings, store) -> None:
        self.settings = settings
        self.store = store

    @classmethod
    def reset(cls, *, delay: float = 0.0, fail_at: str = "", verdict: str = "pass") -> None:
        cls.delay = delay
        cls.fail_at = fail_at
        cls.executed = []
        cls.review_verdict = verdict

    def run(
        self,
        topic: str,
        *,
        on_step=None,
        on_checkpoint=None,
        should_cancel=None,
        run_id: str = "",
        research_rounds=None,
        reflection_rounds=None,
        style_text: str = "",
    ) -> ArticlePackage:
        cls = type(self)
        package = ArticlePackage(topic=topic, run_id=run_id, demo=False)
        for stage in cls.stages:
            if should_cancel is not None and should_cancel():
                raise TaskCancelled("用户已取消任务")
            cls.executed.append(stage)
            if on_step is not None:
                on_step(stage, f"{stage} 进行中")
            if cls.delay:
                time.sleep(cls.delay)
            if stage == "plan":
                package.plan = ResearchPlan(
                    topic=topic, steps=[ResearchStep(step="检索权威证据", source="IARC")]
                )
            elif stage == "research":
                package.evidence = EvidenceBundle(topic=topic, records=[{"title": "study"}])
            elif stage == "evidence":
                package.evidence_items = [{"claim": "危害证据"}]
                package.references = [{"title": "study", "year": "2020"}]
            elif stage == "outline":
                package.outline = Outline(title=topic, sections=[{"heading": "开篇"}])
            elif stage == "write":
                package.markdown = f"# {topic}\n\n这是一段测试正文。"
            elif stage == "review":
                package.review = Review(
                    verdict=cls.review_verdict, summary="测试结论", status=STATUS_VERIFIED
                )
            elif stage == "reflect":
                package.status = (
                    STATUS_VERIFIED if cls.review_verdict == "pass" else "未运行"
                )
            if on_checkpoint is not None:
                on_checkpoint(stage, package)
            if cls.fail_at == stage:
                raise RuntimeError(f"在 {stage} 阶段模拟失败")
        return package


@pytest.fixture()
def fake_pipeline(monkeypatch):
    FakePipeline.reset()
    monkeypatch.setattr(
        "sciweaver.pipeline.orchestrator.ArticlePipeline", FakePipeline
    )
    return FakePipeline


# --------------------------------------------------------------------------- #
# 一、费用统计不再重复累计
# --------------------------------------------------------------------------- #


def test_usage_summary_counts_each_record_once(store):
    """一条 0.002006 的费用，总费用必须就是 0.002006，而不是 0.006018。"""
    store.add_usage(
        model_id="deepseek-flash",
        config_id="cfg1",
        agent="writer",
        draft_id="run_x",
        stage="evidence_extract",
        input_tokens=100,
        output_tokens=50,
        estimated_usd=0.002006,
    )
    summary = store.usage_summary()
    assert summary["estimated_usd"] == pytest.approx(0.002006, abs=1e-9)
    assert summary["estimated_usd"] != pytest.approx(0.006018, abs=1e-6)
    # 三个分组各自独立累计，数值都等于这笔记录
    assert summary["by_model"]["deepseek-flash"]["usd"] == pytest.approx(0.002006)
    assert summary["by_task"]["evidence_extract"]["usd"] == pytest.approx(0.002006)
    assert summary["by_draft"]["run_x"]["usd"] == pytest.approx(0.002006)


def test_usage_summary_groups_match_total(store):
    """多条不同模型/任务：总费用 == 各分组之和 == 逐条之和。"""
    rows = [
        ("deepseek-flash", "run_a", "writing", 0.001),
        ("deepseek-flash", "run_a", "review", 0.002),
        ("deepseek-v4-pro", "run_a", "fact_review", 0.003),
        ("deepseek-v4-pro", "run_b", "writing", 0.004),
    ]
    for model_id, draft_id, stage, cost in rows:
        store.add_usage(
            model_id=model_id,
            config_id="cfg",
            agent="writer",
            draft_id=draft_id,
            stage=stage,
            input_tokens=10,
            output_tokens=5,
            estimated_usd=cost,
        )
    summary = store.usage_summary()
    expected = pytest.approx(sum(c for *_, c in rows), abs=1e-9)
    assert summary["estimated_usd"] == expected
    assert sum(v["usd"] for v in summary["by_model"].values()) == expected
    assert sum(v["usd"] for v in summary["by_task"].values()) == expected
    assert sum(v["usd"] for v in summary["by_draft"].values()) == expected
    assert summary["requests"] == len(rows)


def test_usage_summary_unknown_price_not_counted_as_zero(store):
    """未知价格（None）不能被当成 0 混进已知费用里。"""
    store.add_usage(
        model_id="m1", config_id="c", agent="writer", draft_id="r1",
        stage="s", input_tokens=1, output_tokens=1, estimated_usd=0.001,
    )
    store.add_usage(
        model_id="m2", config_id="c", agent="writer", draft_id="r1",
        stage="s", input_tokens=1, output_tokens=1, estimated_usd=None,
    )
    summary = store.usage_summary()
    assert summary["estimated_usd"] == pytest.approx(0.001)
    assert summary["cost_unknown"] is True
    # 请求数仍然把未知价格那条算进去
    assert summary["requests"] == 2


def test_daily_spend_uses_fixed_summary(store):
    """每日预算守卫读到的应是修复后的真实预估汇总。"""
    from sciweaver.llm.factory import ModelFactory

    store.add_usage(
        model_id="deepseek-flash", config_id="c", agent="writer", draft_id="r",
        stage="s", input_tokens=10, output_tokens=10, estimated_usd=0.002006,
    )
    assert ModelFactory(store).daily_spend() == pytest.approx(0.002006)


def test_usage_for_run_and_successful_usage(store):
    store.add_usage(
        model_id="deepseek-flash", config_id="cfg_ok", agent="writer",
        draft_id="run_1", stage="writing", input_tokens=10, output_tokens=20,
        estimated_usd=0.001, success=True,
    )
    store.add_usage(
        model_id="deepseek-flash", config_id="cfg_ok", agent="writer",
        draft_id="run_1", stage="writing", input_tokens=0, output_tokens=0,
        estimated_usd=None, success=False, error="rate_limit",
    )
    usage = store.usage_for_run("run_1")
    assert usage["requests"] == 2
    assert usage["input_tokens"] == 10 and usage["output_tokens"] == 20
    assert usage["estimated_usd"] == pytest.approx(0.001)
    assert usage["failed"] == 1
    assert store.has_successful_usage("cfg_ok") is True
    assert store.has_successful_usage("cfg_missing") is False


# --------------------------------------------------------------------------- #
# 二、后台任务与页面解耦
# --------------------------------------------------------------------------- #


def test_submit_runs_in_background_and_auto_saves_draft(store, fake_pipeline, tmp_path):
    FakePipeline.reset()
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    run = _wait_finished(tmp_path / "r21.db", run_id)
    assert run["status"] == STATUS_DONE
    assert run["stage"] == "done"
    assert "plan 进行中" in (run["log_text"] or "")

    # 中间成果已落库（可还原）
    package = package_from_payload(run["payload"])
    assert package is not None and "苯" in package.markdown
    assert package.plan is not None and package.outline is not None

    # 最终稿件自动进入历史稿件，状态是待人工审核而不是已发布
    draft_id = run["draft_id"]
    assert draft_id == run_id
    draft = store.get_draft(draft_id)
    assert draft is not None
    assert draft.status == DRAFT_STATUS_PENDING
    assert "苯" in draft.content_md
    assert "已发布" not in draft.status


def test_task_survives_page_switch(store, fake_pipeline, tmp_path):
    """页面上下文消失后任务仍继续执行——管理器不依赖任何 UI 对象。"""
    FakePipeline.reset(delay=0.05)
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    # 模拟"切到别的页面"：不再访问 manager 的 UI 状态，只等后台线程
    time.sleep(0.2)
    still_running = manager.get_run(run_id)
    assert still_running is not None

    run = _wait_finished(tmp_path / "r21.db", run_id)
    assert run["status"] == STATUS_DONE
    assert FakePipeline.executed == list(FakePipeline.stages)


def test_duplicate_submit_rejected_while_running(store, fake_pipeline, tmp_path):
    """连续点开始 / 刷新后重提：只允许一个活跃任务。"""
    FakePipeline.reset(delay=0.15)
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    with pytest.raises(TaskBusyError):
        manager.submit("苯", reflection_rounds=0)

    run = _wait_finished(tmp_path / "r21.db", run_id)
    assert run["status"] == STATUS_DONE
    # 只跑了一次流水线（未产生重复模型调用）
    assert FakePipeline.executed.count("write") == 1

    # 跑完后可以再提交
    FakePipeline.reset()
    second = manager.submit("石棉", reflection_rounds=0)
    _wait_finished(tmp_path / "r21.db", second)


def test_checkpoints_persist_intermediate_results(store, fake_pipeline, tmp_path):
    """至少"写正文之前"的阶段就要能看到中间成果，而不是等全流程结束。"""
    FakePipeline.reset(delay=0.08)
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    probe = Store(tmp_path / "r21.db")
    try:
        got_plan = _wait_for(
            lambda: bool(
                ((probe.get_run(run_id) or {}).get("payload") or {})
                .get("package", {})
                .get("plan")
            ),
            timeout=10,
        )
        assert got_plan, "阶段检查点未把研究计划写入数据库"
    finally:
        probe.close()
    _wait_finished(tmp_path / "r21.db", run_id)


def test_failed_task_keeps_partial_draft(store, fake_pipeline, tmp_path):
    """流程失败时，已经写出的正文要保留成"待修改"稿件。"""
    FakePipeline.reset(fail_at="review")
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    run = _wait_finished(tmp_path / "r21.db", run_id)
    assert run["status"] == STATUS_FAILED
    assert "模拟失败" in (run["log_text"] or "")

    draft = store.get_draft(run["draft_id"])
    assert draft is not None
    assert draft.status == DRAFT_STATUS_REVISE
    assert "正文" in draft.content_md


def test_cancel_stops_further_model_calls(store, fake_pipeline, tmp_path):
    """取消后不再继续后续阶段，已完成的成果与用量保留。"""
    FakePipeline.reset(delay=0.15)
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)

    assert _wait_for(lambda: bool(FakePipeline.executed), timeout=5)
    assert manager.cancel(run_id) is True

    run = _wait_finished(tmp_path / "r21.db", run_id)
    assert run["status"] == STATUS_CANCELLED
    # 取消发生在安全点，后续阶段没有执行
    assert len(FakePipeline.executed) < len(FakePipeline.stages)
    assert "reflect" not in FakePipeline.executed


def test_orphan_run_marked_interrupted_on_restart(tmp_path):
    """程序重启后，数据库里仍标 running 但没有执行器的记录要被标成中断。"""
    db = tmp_path / "r21.db"
    s = Store(db)
    orphan = s.start_run("writer", "苯", status=STATUS_RUNNING)
    s.close()

    # 新建管理器 == 进程重启（内存里没有任何执行器）
    manager = TaskManager(db, build_settings())
    run = manager.get_run(orphan)
    assert run is not None
    assert run["status"] == STATUS_INTERRUPTED
    assert run["finished_at"]
    assert "中断" in (run["log_text"] or "")


def test_orphan_recovery_does_not_touch_alive_task(store, fake_pipeline, tmp_path):
    """正在跑的任务不能被误标成中断。"""
    FakePipeline.reset(delay=0.1)
    manager = TaskManager(tmp_path / "r21.db", build_settings())
    run_id = manager.submit("苯", reflection_rounds=0)
    # 活跃任务的 id 在执行器里，不会被 mark_orphaned_runs 覆盖
    run = manager.get_run(run_id)
    assert run["status"] in (STATUS_QUEUED, STATUS_RUNNING, STATUS_DONE)
    _wait_finished(tmp_path / "r21.db", run_id)


def test_payload_roundtrip_keeps_structure(tmp_path):
    pkg = ArticlePackage(
        topic="苯",
        plan=ResearchPlan(topic="苯", steps=[ResearchStep(step="检索", source="IARC")]),
        evidence=EvidenceBundle(topic="苯", records=[{"title": "study"}]),
        outline=Outline(title="苯", sections=[{"heading": "开篇"}]),
        markdown="# 苯\n\n正文",
        references=[{"title": "study"}],
        review=Review(verdict="pass", summary="ok", issues=[]),
        status=STATUS_VERIFIED,
        run_id="run_abc",
    )
    payload = package_to_payload(pkg)
    restored = package_from_payload(payload)
    assert restored is not None
    assert restored.topic == "苯"
    assert restored.markdown == "# 苯\n\n正文"
    assert restored.plan is not None and restored.plan.steps[0].step == "检索"
    assert restored.evidence is not None and restored.evidence.count == 1
    assert restored.outline is not None and restored.outline.title == "苯"
    assert restored.review is not None and restored.review.verdict == "pass"
    assert restored.references == [{"title": "study"}]


def test_manager_singleton_per_db(tmp_path):
    a = get_task_manager(tmp_path / "a.db")
    b = get_task_manager(tmp_path / "a.db")
    c = get_task_manager(tmp_path / "b.db")
    assert a is b
    assert a is not c
