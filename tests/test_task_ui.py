"""R2.1 界面端到端：后台任务与页面导航 / 刷新解耦。

用 AppTest 驱动真实 app.py，但流水线换成**本地假实现**（不联网、不调模型），
数据库指向临时文件，不污染真实业务库。
"""

from __future__ import annotations

import time
from threading import Event
from pathlib import Path

import pytest

pytest.importorskip("streamlit.testing.v1")

from streamlit.testing.v1 import AppTest  # noqa: E402

from sciweaver.agents.types import (  # noqa: E402
    ArticlePackage,
    EvidenceBundle,
    Outline,
    ResearchPlan,
    Review,
    ResearchStep,
    STATUS_VERIFIED,
)
from sciweaver.config import get_settings  # noqa: E402
from sciweaver.pipeline.task_manager import reset_task_managers  # noqa: E402
from sciweaver.pipeline.task_state import TaskCancelled  # noqa: E402

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


class SlowFakePipeline:
    """每阶段 sleep 一点，让任务在测试里"还在跑"时能被观察到。"""

    delay = 0.05
    stages = ("plan", "research", "evidence", "outline", "write", "review")

    def __init__(self, settings, store) -> None:
        self.settings = settings
        self.store = store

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
        options=None,
    ) -> ArticlePackage:
        pkg = ArticlePackage(topic=topic, run_id=run_id, demo=False)
        for stage in self.stages:
            if should_cancel is not None and should_cancel():
                raise TaskCancelled("用户已取消任务")
            if on_step is not None:
                on_step(stage, f"{stage} 进行中")
            time.sleep(self.delay)
            if stage == "plan":
                pkg.plan = ResearchPlan(topic=topic, steps=[ResearchStep(step="检索")])
            elif stage == "research":
                pkg.evidence = EvidenceBundle(topic=topic, records=[{"title": "study"}])
            elif stage == "evidence":
                pkg.evidence_items = [{"claim": "c"}]
                pkg.references = [{"title": "study"}]
            elif stage == "outline":
                pkg.outline = Outline(title=topic, sections=[{"heading": "开篇"}])
            elif stage == "write":
                pkg.markdown = f"# {topic}\n\nR21 界面测试正文。"
            elif stage == "review":
                pkg.review = Review(verdict="pass", summary="ok", status=STATUS_VERIFIED)
            if on_checkpoint is not None:
                on_checkpoint(stage, pkg)
        pkg.status = STATUS_VERIFIED
        return pkg


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    db = tmp_path / "ui.db"
    monkeypatch.setenv("SCIWEAVER_DB_PATH", str(db))
    monkeypatch.setenv("SCIWEAVER_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    monkeypatch.setattr(
        "sciweaver.pipeline.orchestrator.ArticlePipeline", SlowFakePipeline
    )
    reset_task_managers()
    yield db
    reset_task_managers()
    get_settings.cache_clear()


def _run_app(timeout: int = 30) -> AppTest:
    app = AppTest.from_file(APP_PATH, default_timeout=timeout)
    app.run()
    assert not app.exception, app.exception
    return app


def _submit(app: AppTest, topic: str = "苯") -> None:
    app.text_input[0].set_value(topic).run()
    buttons = [b for b in app.button if "开始研究" in str(b.label)]
    assert buttons, "创作页应有「开始研究并创作」按钮"
    buttons[0].click().run()
    assert not app.exception, app.exception


def _wait_status(db: Path, timeout: float = 15.0) -> str:
    from sciweaver.knowledge.store import Store

    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        s = Store(db)
        try:
            run = s.latest_run("writer") or {}
            last = run.get("status", "")
        finally:
            s.close()
        if last and last not in ("queued", "running"):
            return last
        time.sleep(0.05)
    return last


def test_task_survives_page_switch(isolated):
    """提交后切到别的页面再回来，任务仍在跑并最终产出稿件。"""
    app = _run_app()
    _submit(app, "苯")

    # 切到别的页面（模拟用户点导航）
    app.radio(key="nav").set_value("历史稿件").run()
    assert not app.exception
    assert "历史稿件" in " ".join(m.value for m in app.markdown)

    # 再切回创作页
    app.radio(key="nav").set_value("科普文章创作").run()
    assert not app.exception
    assert "苯" in " ".join(m.value for m in app.markdown) or "苯" in " ".join(
        m.value for m in app.markdown
    )

    assert _wait_status(isolated) == "done"

    app.run()
    assert not app.exception
    joined = "\n".join(m.value for m in app.markdown)
    assert "R21 界面测试正文" in joined, "返回创作页后应恢复任务结果"


def test_completed_task_reappears_after_rerun(isolated):
    """刷新（重跑脚本）后仍能找到已完成任务，不会回到「尚未开始」。"""
    app = _run_app()
    _submit(app, "苯")
    assert _wait_status(isolated) == "done"

    fresh = _run_app()  # 等价于刷新浏览器
    joined = "\n".join(m.value for m in fresh.markdown)
    assert "R21 界面测试正文" in joined
    assert "尚未开始" not in joined


def test_draft_auto_saved_to_history(isolated):
    """完成后自动写进历史稿件，状态为待人工审核。"""
    from sciweaver.knowledge.store import Store

    app = _run_app()
    _submit(app, "苯")
    assert _wait_status(isolated) == "done"

    s = Store(isolated)
    try:
        drafts = s.list_drafts(agent="writer", limit=10)
    finally:
        s.close()
    assert drafts, "应自动保存稿件到历史"
    assert drafts[0].status == "待人工审核"
    assert "R21 界面测试正文" in drafts[0].content_md

    app.radio(key="nav").set_value("历史稿件").run()
    assert "待人工审核" in " ".join(e.label for e in app.expander)


def test_start_button_disabled_while_task_running(isolated, monkeypatch):
    """任务运行中不允许重复提交。"""
    # 页面切换有时比整个模拟任务还慢。只在此测试中固定任务的运行窗口。
    started, release = Event(), Event()
    original = SlowFakePipeline.run

    def gated_run(self, *args, **kwargs):
        started.set()
        if not release.wait(timeout=60):
            raise TimeoutError("测试未释放模拟任务")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(SlowFakePipeline, "run", gated_run)
    try:
        app = _run_app()
        _submit(app, "苯")
        assert started.wait(timeout=10)

        app.radio(key="nav").set_value("微信公众号排版").run()
        app.radio(key="nav").set_value("科普文章创作").run()
        buttons = [b for b in app.button if "开始研究" in str(b.label)]
        assert not app.exception
        assert buttons and buttons[0].disabled is True
    finally:
        release.set()

    assert _wait_status(isolated) == "done"
    app.run()
    assert not app.exception
    assert not next(b for b in app.button if "开始研究" in str(b.label)).disabled
    assert app.button(key="writer_proof") and app.button(key="writer_layout")
    app.button(key="writer_proof").click().run()
    assert not app.exception
    assert "R21 界面测试正文" in app.text_area(key="proof_text").value
