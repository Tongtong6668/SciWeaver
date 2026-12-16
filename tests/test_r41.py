"""Offline regressions for query transport, bounded extraction and restart."""
import threading
from types import SimpleNamespace
import pytest

from sciweaver.agents.types import ArticlePackage, EvidenceBundle, ResearchPlan, ResearchStep
from sciweaver.agents.writer import EvidenceOrganizer
from sciweaver.knowledge.store import Store
from sciweaver.llm.client import LLMError
from sciweaver.llm.openai_compat import OpenAICompatClient
from sciweaver.llm.runtime import TaskModels
from sciweaver.pipeline.research import DeepResearcher
from sciweaver.pipeline.task_manager import TaskManager, package_to_payload
from sciweaver.tools.base import ToolResult
from sciweaver.tools.registry import build_default_toolbox


def records(n):
    return EvidenceBundle("石棉", [dict(title=f"Asbestos workers {i}", pmid=str(100+i),
                                     abstract=f"Observation {i}.") for i in range(n)])


class Extract:
    demo = False

    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at

    def think_json(self, messages, **kwargs):
        import re
        ids = re.findall(r"abstract: Observation (\d+)\.", messages[-1]["content"])
        self.calls.append(ids)
        if len(self.calls) == self.fail_at:
            raise LLMError("controlled interruption")
        if len(ids) > 2:
            exc = LLMError("truncated")
            exc.error_kind = "length"
            raise exc
        return {"claims":[dict(claim="观察"+i,excerpt=f"Observation {i}.",reference_index=k)
                          for k,i in enumerate(ids,1)]}


def test_bisection_with_checkpoint_and_global_ids():
    cache = {}
    first = Extract(3)
    with pytest.raises(LLMError, match="interruption"):
        EvidenceOrganizer(first).organize("石棉", records(7), cache=cache)
    second = Extract()
    items = EvidenceOrganizer(second).organize("石棉", records(7), cache=cache)
    assert second.calls[0] == ["2","3"]
    assert [e.reference_index for e in items] == list(range(1,8))
    assert [e.eid for e in items] == ["E"+str(i) for i in range(1,8)]
    assert max(map(len, first.calls+second.calls)) <= 4


def test_length_charged_but_failed():
    client = OpenAICompatClient(model_id="deepseek-flash",api_key="dummy",base_url="https://api.deepseek.com")
    results = []
    def create(**kwargs):
        assert kwargs["extra_body"]["thinking"]["type"] == "disabled"
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason="length",
                               message=SimpleNamespace(content="partial"))],
                               usage=SimpleNamespace(prompt_tokens=23,completion_tokens=8192))
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client.after_request = lambda usage, error, ms: results.append((usage.output_tokens,error))
    with pytest.raises(LLMError) as err:
        client.think_json([])
    assert err.value.error_kind == "length" and results == [(8192,"length")]


def test_concurrent_sources_and_failover(monkeypatch):
    tools = build_default_toolbox()
    calls, logs = [], []
    barrier = threading.Barrier(2,timeout=3)
    main = threading.get_ident()
    def run(name, query, **kw):
        calls.append((name,query))
        assert 0 < kw["deadline"] <= 20
        if name in ("pubmed_search","europe_pmc_search") and sum(n==name for n,_ in calls)==1:
            barrier.wait()
        return ToolResult(ok=name!="europe_pmc_search", error="timeout" if name=="europe_pmc_search" else "")
    monkeypatch.setattr(tools,"run",run)
    phrase = "urinary AFB1-lysine adduct cohort study hepatocellular carcinoma hepatitis B virus synergy dose-response meta-analysis"
    plan = ResearchPlan("黄曲霉毒素",[ResearchStep("人群",query=phrase)])
    def log(index,msg):
        assert threading.get_ident()==main
        logs.append(msg)
    DeepResearcher(Extract(),tools).research(plan.topic, plan, rounds=3, on_round=log)
    assert len(calls)==len(set(calls))
    assert sum(n=="europe_pmc_search" for n,_ in calls)==2
    assert any("hepatocellular carcinoma" in q and "meta-analysis" in q for _,q in calls)
    assert any("换库补查" in m for m in logs)


def test_resume_survives_new_manager_without_research(tmp_path,monkeypatch):
    db = tmp_path/"offline.sqlite"
    store = Store(db)
    rid = store.start_run("writer","石棉")
    old = ArticlePackage("石棉",plan=ResearchPlan("石棉"),evidence=records(6),run_id=rid,
                         parameters=dict(topic="石棉",options={"length":"短"},reflection_rounds=0))
    store.update_run(rid,status="failed",payload=package_to_payload(old))
    store.add_usage(draft_id=rid,model_id="fake",estimated_usd=0.01)
    original = store.get_run(rid)
    monkeypatch.setattr(DeepResearcher,"research",lambda *a,**kw: pytest.fail("重复检索"))
    monkeypatch.setattr(TaskModels,"__init__",_fake_models)
    model = Extract(3)
    guards = []
    def routed(self,task):
        guards.append((self.guard.prior_task_usd,self.guard.requests))
        if task != "evidence_extract":
            raise LLMError("stop after extraction")
        return model
    monkeypatch.setattr(TaskModels,"for_task",routed)
    def resume(parent):
        manager = TaskManager(db)
        child = manager.resume(parent)
        manager._futures[child].result(timeout=10)
        manager.shutdown()
        return store.get_run(child)
    failed = resume(rid)
    assert failed["status"]=="failed" and len(failed["payload"]["package"]["evidence_batches"])==2
    assert store.get_run(rid)==original
    assert [row["id"] for row in store.resumable_runs()]==[failed["id"]]
    model = Extract()
    finished = resume(failed["id"])
    assert model.calls[0]==["2","3"]
    assert len(finished["payload"]["package"]["evidence_items"])==6
    assert guards[0]==(0.01,1)
    assert finished["payload"]["package"]["parameters"]["options"]=={"length":"短"}
    store.close()


def _fake_models(self,settings,store=None,**kw):
    self.settings, self.store, self.configured, self.demo = settings, store, False, False
    from sciweaver.llm.factory import ModelFactory
    self.clients, self.factory = {}, ModelFactory(store) if store else None
    self.injected = None


def test_resume_button_completes_saved_outline(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from sciweaver.agents.types import Evidence, Outline
    from sciweaver.config import get_settings
    from sciweaver.pipeline.task_manager import get_task_manager, reset_task_managers
    from sciweaver.knowledge.model_store import TASK_WRITING, TASK_FACT_REVIEW, TASK_POLISH

    db = tmp_path/"resume.db"
    monkeypatch.setenv("SCIWEAVER_DB_PATH",str(db))
    get_settings.cache_clear()
    reset_task_managers()
    store = Store(db)
    rid = store.start_run("writer","石棉")
    original = ArticlePackage("石棉",plan=ResearchPlan("石棉"),evidence=records(1),run_id=rid,
                              parameters=dict(topic="石棉",reflection_rounds=0,options={"style":"不使用"}),
                              outline=Outline("已有大纲"),references=[{"title":"Asbestos","pmid":"100"}],
                              evidence_items=[Evidence("E1","观察",category="hazard",reference_index=1,
                                                       excerpt="Observation 0.").to_dict()])
    store.update_run(rid,status="failed",payload=package_to_payload(original))
    calls = []

    class Fake:
        demo = False

        def think(self,messages,**kw):
            return "# 离线验证\\n\\n危害和暴露风险[1]。"

        def think_json(self,*args,**kw):
            return {"verdict":"needs_revision","issues":[]}

    def route(self,task):
        calls.append(task)
        return Fake()

    monkeypatch.setattr(TaskModels,"__init__",_fake_models)
    monkeypatch.setattr(TaskModels,"for_task",route)
    try:
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=30).run()
        assert not app.exception
        app.button(key="resume_research").click().run()
        assert not app.exception
        child = store.latest_run("writer")["id"]
        get_task_manager(db)._futures[child].result(timeout=15)
        assert store.get_run(child)["status"]=="needs_revision"
        assert store.get_run(rid)["status"]=="failed"
        assert calls == [TASK_WRITING,TASK_FACT_REVIEW,TASK_POLISH]
        assert not store.resumable_runs()
    finally:
        reset_task_managers()
        store.close()
        get_settings.cache_clear()
