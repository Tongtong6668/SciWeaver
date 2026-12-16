"""交接修复回归：只用本地数据库、假模型，不发付费请求。"""
from types import SimpleNamespace as NS
import pytest
from sciweaver.agents.types import EvidenceBundle, Evidence, Outline, ReviewIssue
from sciweaver.agents.writer import EvidenceOrganizer, ArticleWriter, reference_corpus, build_references, extract_citation_numbers
from sciweaver.agents.reviewer import ScienceReviewer, _decide_verdict
from sciweaver.llm.client import LLMError
from sciweaver.llm.endpoints import validate_endpoint
from sciweaver.llm.factory import BudgetGuard, ModelFactory
from sciweaver.llm.openai_compat import classify_error
from sciweaver.llm.runtime import TaskModels
from sciweaver.knowledge.store import Store
from sciweaver.knowledge.model_store import TASK_WRITING, TASK_FACT_REVIEW
from sciweaver.config import build_settings

class FakeModel:
    demo = False
    def __init__(self, payload): self.payload = payload
    def think_json(self, *args, **kwargs): return self.payload
    def think(self, *args, **kwargs): raise LLMError('controlled failure')

@pytest.mark.parametrize('url', ['http://localhost.evil.example', 'http://127.0.0.1.evil.example', 'https://user:pass@example.com', 'https://example.com/?key=x', 'file:///tmp/a'])
def test_unsafe_endpoint(url):
    with pytest.raises(ValueError): validate_endpoint(url)

def test_loopback_and_https():
    assert validate_endpoint('http://localhost:11434/v1') == 'http://localhost:11434/v1'
    assert validate_endpoint('https://api.deepseek.com/') == 'https://api.deepseek.com'

def configured_store(tmp_path):
    store = Store(tmp_path/'db.sqlite')
    a = store.add_model_config(name='writer', provider='deepseek', base_url='https://api.deepseek.com', model_id='deepseek-flash', is_default=True)
    b = store.add_model_config(name='review', provider='deepseek', base_url='https://api.deepseek.com', model_id='deepseek-v4-pro')
    store.set_route(TASK_FACT_REVIEW, b)
    return store,a,b

def test_task_routing_shared_budget(tmp_path, monkeypatch):
    store,a,b = configured_store(tmp_path)
    monkeypatch.setattr('sciweaver.llm.factory.load_secret', lambda _: 'fake-secret')
    monkeypatch.delenv('SCIWEAVER_DEMO_MODE', raising=False)
    models = TaskModels(build_settings(), store)
    writer = models.for_task(TASK_WRITING); reviewer = models.for_task(TASK_FACT_REVIEW)
    assert not models.demo
    assert writer.model_id == 'deepseek-flash' and reviewer.model_id == 'deepseek-v4-pro'
    models.guard.max_requests=1
    writer.before_request()
    with pytest.raises(LLMError, match='最大请求次数'): reviewer.before_request()

def test_retry_count_and_no_leak(tmp_path, monkeypatch):
    store,a,_ = configured_store(tmp_path)
    monkeypatch.setattr('sciweaver.llm.factory.load_secret', lambda _: 'fake-secret')
    monkeypatch.setattr('sciweaver.llm.openai_compat.time.sleep', lambda _: None)
    guard=BudgetGuard(max_requests=1)
    client=ModelFactory(store).build_client(store.get_model_config(a),guard=guard)
    calls=[]
    class Limit(Exception): status_code=429
    def create(**kw): calls.append(kw); raise Limit('fake-secret')
    client._client=NS(chat=NS(completions=NS(create=create)))
    with pytest.raises(LLMError, match='最大请求次数'): client.think([{'role':'user','content':'hello'}])
    assert len(calls)==guard.requests==1
    assert len(store.usage_rows())==1 and not store.usage_rows()[0].success
    assert 'fake-secret' not in str(store.usage_rows())

def test_auth_error_category(tmp_path, monkeypatch):
    store,a,_=configured_store(tmp_path)
    monkeypatch.setattr('sciweaver.llm.factory.load_secret', lambda _: 'fake-secret')
    client=ModelFactory(store).build_client(store.get_model_config(a))
    class Auth(Exception): status_code=401
    def create(**kw): raise Auth('fake-secret')
    client._client=NS(chat=NS(completions=NS(create=create)))
    with pytest.raises(LLMError) as exc: client.think([])
    assert classify_error(exc.value)=='auth' and 'fake-secret' not in str(exc.value)

def test_missing_key_does_not_demo(tmp_path, monkeypatch):
    store,a,_=configured_store(tmp_path)
    monkeypatch.setattr('sciweaver.llm.factory.load_secret', lambda _: '')
    with pytest.raises(LLMError, match='API Key'): ModelFactory(store).build_client(store.get_model_config(a))

def test_evidence_and_reference_alignment():
    corpus=reference_corpus(EvidenceBundle(topic='苯',records=[{'title':'metadata only'}, {'title':'source','abstract':'Observed association in workers.','doi':'10.1/example'}, {'title':'duplicate','doi':'10.1/example'}, {'title':'withdrawn','abstract':'withdrawn','is_retracted':True}]))
    assert [r['title'] for r in corpus.records]==['source','metadata only']
    data={'claims':[{'claim':'观察到关联','excerpt':'Observed association in workers.','reference_index':1,'category':'exposure_risk'},{'claim':'编造','excerpt':'invented','reference_index':1},{'claim':'元数据','excerpt':'metadata only','reference_index':2}]}
    items=EvidenceOrganizer(FakeModel(data)).organize('苯',corpus)
    assert len(items)==1 and items[0].reference_index==1
    assert build_references(corpus)[0]['title']=='source'

def test_metadata_cannot_become_evidence():
    bundle=EvidenceBundle(topic='苯',records=[{'title':'paper'}])
    with pytest.raises(LLMError): EvidenceOrganizer(FakeModel({'claims':[{'claim':'x','excerpt':'paper','reference_index':1}]})).organize('苯',bundle)

def test_citations_exclude_bibliography():
    assert extract_citation_numbers('# 文章\n风险[1, 3–4]。\n## 参考文献\n[9]')==[1,3,4]

def test_empty_review_is_not_pass():
    review=ScienceReviewer(FakeModel({})).review('苯','正文[1]',[{'title':'source'}],[Evidence('E1','claim',reference_index=1,excerpt='source text')])
    assert review.verdict!='pass' and review.status=='未运行'

def test_verdict_cannot_override_issue():
    issue=ReviewIssue(quote='x',type='文献',detail='x',fix='x',severity='medium')
    assert _decide_verdict('pass',[issue])=='needs_revision'
    assert _decide_verdict('blocked',[])=='blocked'

def test_real_writer_failure_is_not_demo():
    with pytest.raises(LLMError, match='controlled failure'):
        ArticleWriter(FakeModel({})).write('苯',Outline(title='苯'),[],[])

def test_pipeline_uses_configured_tasks_and_actual_evidence(tmp_path, monkeypatch):
    from sciweaver.pipeline.orchestrator import ArticlePipeline
    from sciweaver.pipeline.research import DeepResearcher
    from sciweaver.knowledge.model_store import TASK_RESEARCH_PLAN, TASK_EVIDENCE, TASK_OUTLINE, TASK_POLISH
    store,a,b=configured_store(tmp_path)
    monkeypatch.delenv('SCIWEAVER_DEMO_MODE', raising=False)
    calls=[]
    class StageModel:
        demo=False
        def __init__(self,stage): self.stage=stage
        def think_json(self,*args,**kwargs):
            if self.stage==TASK_RESEARCH_PLAN: return [{'step':'研究','source':'source'}]
            if self.stage==TASK_EVIDENCE: return {'claims':[{'claim':'危害证据','excerpt':'Observed association in workers.','reference_index':1,'category':'hazard'},{'claim':'暴露研究','excerpt':'Exposure varied.','reference_index':1,'category':'exposure_risk'}]}
            if self.stage==TASK_OUTLINE: return {'title':'苯','sections':[{'heading':'证据','purpose':'介绍','points':['研究结果']}]}
            if self.stage==TASK_FACT_REVIEW: return {'verdict':'pass','summary':'模型测试','issues':[]}
            raise AssertionError(self.stage)
        def think(self,messages,**kw):
            if self.stage==TASK_WRITING: return '# 苯\n\n危害与暴露风险需要区分。研究观察到关联[1]。'
            if self.stage==TASK_POLISH: return '语言审查测试'
            raise AssertionError(self.stage)
    def fake_build(self,config,**kw):
        calls.append((kw['stage'],config.model_id))
        return StageModel(kw['stage'])
    monkeypatch.setattr(ModelFactory,'build_client',fake_build)
    monkeypatch.setattr(DeepResearcher,'research',lambda *args,**kw: EvidenceBundle(topic='苯',records=[{'title':'study','abstract':'Observed association in workers. Exposure varied.','url':'https://example.com/study'}]))
    result=ArticlePipeline(build_settings(),store).run('苯',reflection_rounds=0)
    assert not result.demo and result.markdown and len(result.evidence_items)==2
    assert result.references[0]['title']=='study'
    assert (TASK_WRITING,'deepseek-flash') in calls and (TASK_FACT_REVIEW,'deepseek-v4-pro') in calls
    assert result.language_report

def test_unverified_iarc_classification_flagged():
    review=ScienceReviewer(FakeModel({'verdict':'pass','issues':[]})).review('苯','IARC 将其列为1类致癌物[1]。',[{'title':'source'}],[Evidence('E1','claim',category='hazard',reference_index=1,excerpt='source text'),Evidence('E2','claim',category='exposure_risk',reference_index=1,excerpt='source text')])
    assert review.verdict!='pass' and any(x.type=='官方分类' for x in review.issues)

def test_recall_only_editorial_features(tmp_path):
    from sciweaver.agents.editorial_style import recall_style
    store=Store(tmp_path/'test.sqlite')
    store.add_exemplar(title='优质',topic='苯',rating=5,style={'opening':'具体问题切入'},content_md='RAW_ARTICLE_MARKER')
    store.add_exemplar(title='低分',topic='苯',rating=1,style={'opening':'LOW_RATING_MARKER'})
    style=recall_style(store,'苯')
    assert '具体问题切入' in style and 'RAW_ARTICLE_MARKER' not in style and 'LOW_RATING_MARKER' not in style
