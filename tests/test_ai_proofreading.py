"""No network or real user data. Exercise the actual SDK adapter, routing, metering and UI."""
import json
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest

from sciweaver.agents.ai_proofreader import (
    FOCI, LIMIT, SecondRead, _validate, current_target, review, split_batches,
)
from sciweaver.agents.proofreader import ProofreadingAgent, ReviewContext
from sciweaver.config import get_settings
from sciweaver.knowledge.model_store import TASK_PROOFREADING, TASK_LABELS
from sciweaver.knowledge.store import Store
from sciweaver.llm.openai_compat import OpenAICompatClient
from sciweaver.llm.runtime import TaskModels


TEXT = "不发送的行\n同一组共纳入78例。\n同一组共纳入89例。"
GOOD = dict(line=2, quote="共纳入78例", grade="C", item="样本量", reason="两行人数不同。", action="请核对分析集。")
LOCAL = ProofreadingAgent().run(TEXT)
APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("SCIWEAVER_DB_PATH", str(tmp_path / "fixture.db"))
    monkeypatch.setenv("SCIWEAVER_DEMO_MODE", "false")
    monkeypatch.setattr("sciweaver.llm.factory.load_secret", lambda i: "fictional-test-only")
    monkeypatch.setattr("sciweaver.llm.secrets.has_secret", lambda i: True)
    get_settings.cache_clear()
    store = Store(get_settings().db_path)
    store.add_model_config(name="write", model_id="writer-only", base_url="https://writing.invalid", is_default=True)
    cid = store.add_model_config(name="edit", model_id="deepseek-flash", provider="deepseek",
                                  base_url="https://api.deepseek.com", has_key=True, max_retries=3)
    store.set_route(TASK_PROOFREADING, cid)
    calls, responses = [], []
    def create(**kwargs):
        calls.append(kwargs)
        data = responses.pop(0)
        if isinstance(data, Exception):
            raise data
        msg = Obj(content=json.dumps(data, ensure_ascii=False))
        return Obj(choices=[Obj(message=msg, finish_reason="stop")], model=kwargs["model"],
                   usage=Obj(prompt_tokens=12, completion_tokens=34))
    monkeypatch.setattr(OpenAICompatClient, "_get_client", lambda self: Obj(chat=Obj(completions=Obj(create=create))))
    models = TaskModels(get_settings(), store, agent="proofreader")
    target = current_target(models)
    assert target and target.model == "deepseek-flash"
    yield Obj(store=store, models=models, job=SecondRead(target, next(iter(FOCI)), 2, 3, 1),
              calls=calls, replies=responses, cid=cid)
    get_settings.cache_clear()


def test_selection():
    t = "首行\n\n" + "甲" * (LIMIT + 9) + "\n末行"
    groups = split_batches(t, 3, 3)
    assert [n for g in groups for n, _ in g] == [3, 3]
    assert "".join(s for g in groups for _, s in g) == "甲" * (LIMIT + 9)
    for a, b in [(0, 3), (2, 2), (3, 2), (1, 5)]:
        with pytest.raises(ValueError):
            split_batches(t, a, b)
    with pytest.raises(ValueError):
        split_batches("a" * (LIMIT*12+1), 1, 1)


@pytest.mark.parametrize("bad", [{"grade":"A"}, {"line":True}, {"quote":"共纳入79例"},
                                {"line":3}, {"line":"2"}, {"reason":""}, {"action":[]}, {"item":"a\nb"}])
def test_invalid_issue(bad):
    group = split_batches(TEXT, 2, 3)[0]
    item = {**GOOD, **bad}
    with pytest.raises(ValueError):
        _validate({"issues":[item]}, group)
    valid, invalid = _validate({"issues":[item, GOOD, GOOD]}, group)
    assert len(valid) == 1 and invalid == 1


def test_protections(case, monkeypatch):
    on_hold = ProofreadingAgent().run(TEXT, ReviewContext(ethics="缺失或不匹配"))
    for confirmed, report in [(False,LOCAL),(True,on_hold)]:
        with pytest.raises(ValueError):
            review(case.models, report, TEXT, case.job, confirmed=confirmed)
    monkeypatch.setenv("SCIWEAVER_DEMO_MODE", "true")
    assert current_target(TaskModels(get_settings(), case.store)) is None
    case.store.set_route(TASK_PROOFREADING, "")
    with pytest.raises(ValueError):
        review(case.models, LOCAL, TEXT, case.job, confirmed=True)
    assert not case.calls


def test_calls_and_metering(case):
    case.replies.append({"issues":[GOOD]})
    review(case.models, LOCAL, TEXT, case.job, confirmed=True)
    review(case.models, LOCAL, TEXT, case.job, confirmed=True)
    assert len(case.calls) == 1
    assert case.job.status == "已完成" and len(case.job.findings) == 1
    assert case.job.requests == 1
    assert "不发送的行" not in str(case.calls)
    assert "第 2 行" in case.job.export() and "请核对分析集" in case.job.export()
    usage = case.store.usage_for_run(case.job.run_id)
    assert usage["requests"] == 1 and usage["input_tokens"] == 12 and usage["output_tokens"] == 34
    assert not case.store.list_drafts() and not case.store.list_runs()


def test_resume(case):
    text = "开头\n" + "甲" * LIMIT + "\n第三行"
    case.job.total = 2
    case.replies.extend([{"issues":[]}, TimeoutError("private text"), {"issues":[]}])
    review(case.models, LOCAL, text, case.job, confirmed=True)
    assert len(case.calls) == 2 and case.job.status == "部分完成"
    assert "private" not in case.job.export()
    with pytest.raises(ValueError):
        review(case.models, LOCAL, text+"改变", case.job, confirmed=True)
    review(case.models, LOCAL, text, case.job, confirmed=True)
    assert case.job.status == "已完成" and case.job.requests == 3 and len(case.calls) == 3
    assert "甲甲甲" not in str(case.calls[-1])


def test_budget(case, monkeypatch):
    monkeypatch.setattr(case.models.factory, "daily_spend", lambda: 100.0)
    review(case.models, LOCAL, TEXT, case.job, confirmed=True)
    assert not case.calls and "预算" in case.job.error


def test_invalid_response(case):
    case.replies.append({"issues":[{**GOOD, "line":1}]})
    review(case.models, LOCAL, TEXT, case.job, confirmed=True)
    assert case.job.error and not case.job.completed and not case.job.findings


def test_ui_confirmation_and_staleness(case):
    from streamlit.testing.v1 import AppTest
    case.replies.append({"issues":[GOOD]})
    app = AppTest.from_file(APP, default_timeout=40).run()
    app.radio(key="nav").set_value("医学期刊编校").run()
    app.text_area(key="proof_text").set_value(TEXT)
    app.button(key="proof_run").click().run()
    assert not app.exception and app.get("download_button")
    start = lambda: next(b for b in app.button if b.label == "开始 AI 复核")
    assert start().disabled and not case.calls
    app.selectbox(key="proof_scope").select("指定行").run()
    next(w for w in app.number_input if w.label=="起始行").set_value(2).run()
    next(w for w in app.checkbox if w.key.startswith("proof_consent_")).check().run()
    assert not start().disabled and not case.calls
    start().click().run()
    assert not app.exception and len(case.calls) == 1 and "不发送的行" not in str(case.calls)
    app.selectbox(key="proof_origin").select("AI").run()
    assert not app.exception and len(case.calls) == 1
    assert any("请核对分析集" in t.value for t in app.text)
    app.text_area(key="proof_text").set_value("新版稿件").run()
    assert not app.get("download_button") and len(case.calls) == 1
    app.button(key="proof_run").click().run()
    assert start().disabled
    app.button(key="proof_clear").click().run()
    assert not app.exception and not app.text_area(key="proof_text").value and not app.get("download_button")


def test_task_route_ui(case):
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(APP, default_timeout=40).run()
    app.radio(key="nav").set_value("模型与 API 设置").run()
    assert not app.exception
    assert app.selectbox(key="route_proofreading").label == TASK_LABELS[TASK_PROOFREADING]
    assert not case.calls


def test_three_agent_titles_and_auxiliary_pages(case):
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(APP, default_timeout=40).run()
    for title, n in [("科普文章创作", 1), ("微信公众号排版", 2), ("医学期刊编校", 3),
                     ("历史稿件", 0), ("知识库与风格库", 0), ("模型与 API 设置", 0)]:
        app.radio(key="nav").set_value(title).run()
        assert not app.exception
        headers = [m.value for m in app.markdown if 'class="sw-page-head"' in m.value]
        assert len(headers) == 1 and title in headers[0]
        if n:
            assert f'class="sw-agent">智能体 {n}</span><span>{title}</span>' in headers[0]
            index = list(app.radio(key="nav").options).index(title) + 1
            assert any(f'label:nth-of-type({index})' + ' {--sw-agent-label: "智能体 ' + str(n) + '";}' in m.value
                       for m in app.markdown)
        else:
            assert 'class="sw-agent"' not in headers[0]
    assert not case.calls
