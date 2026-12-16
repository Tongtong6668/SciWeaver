"""R4 offline integration with fake transport and model."""
from sciweaver.agents.editorial_style import install_pdf_styles, writing_hint, layout_hint
from sciweaver.agents.selection import merge_records
from sciweaver.agents.semantic_layout import SemanticLayoutAgent
from sciweaver.agents.types import Evidence, EvidenceBundle, ResearchPlan, ResearchStep
from sciweaver.agents.writer import body_length, compact_citations, reference_corpus
from sciweaver.knowledge.store import Store
from sciweaver.pipeline.orchestrator import ArticlePipeline
from sciweaver.pipeline.research import DeepResearcher
from sciweaver.tools.base import HTTPClient
from sciweaver.tools.registry import build_default_toolbox


def transport(monkeypatch):
    calls = []

    def json(self, url, params=None, **kw):
        calls.append((url, params or {}))
        if "esearch" in url:
            return {"esearchresult":{"idlist":["17"]}}
        if "esummary" in url:
            return {"result":{"17":{"title":"Asbestos workers.","articleids":[{"idtype":"doi","value":"10.1234/x"}]}}}
        if "crossref" in url:
            return {"message":{"DOI":"10.1234/x","title":["Asbestos workers."]}}
        if "openalex" in url:
            return {"results":[{"title":"Asbestos workers.","doi":"10.1234/x"}]}
        if "europepmc" in url:
            return {"resultList":{"result":[{"title":"Asbestos workers.","pmid":"17"}]}}
        return {"value":[{"TimeDim":2004,"SpatialDim":"Global","NumericValue":1}]}

    def xml(self, url, params=None, **kw):
        calls.append((url, params or {}))
        if "efetch" in url:
            return "<set><MedlineCitation><PMID>17</PMID><Article><Abstract><AbstractText>Asbestos workers in cohort.</AbstractText></Abstract></Article></MedlineCitation></set>"
        return "<table><tr><th>Agent</th><th>Group</th></tr><tr><td>Asbestos</td><td>3</td></tr></table>"

    monkeypatch.setattr(HTTPClient, "get_json", json)
    monkeypatch.setattr(HTTPClient, "get_text", xml)
    return calls


class Model:
    demo = False

    def __init__(self):
        self.messages = []
        self.reviews = 0

    def think_json(self, messages, **kw):
        self.messages.append(str(messages))
        system = messages[0]["content"]
        if "检索规划" in system:
            return [{"step":"疾病负担","query":"special cohort"}]
        if "证据整理员" in system:
            return {"claims":[dict(claim="测试", category=cat, reference_index=2,
                                   excerpt="Asbestos workers in cohort.") for cat in ("hazard","exposure_risk")]}
        if "事实核查员" in system:
            self.reviews += 1
            return {"verdict":"pass","issues":[]}
        return {"title":"测试","sections":[{"heading":"观察"}]}

    def think(self, messages, **kw):
        self.messages.append(str(messages))
        return "# 测试\n\n危害与实际暴露风险[2]。" if not self.reviews else "# 修改\n\n危害与实际暴露风险[1]。"


def test_real_adapters_and_round_queries(monkeypatch):
    calls = transport(monkeypatch)
    tools = build_default_toolbox()
    plan = ResearchPlan("石棉", [ResearchStep("疾病负担", query="special cohort")])
    bundle = DeepResearcher(Model(),tools).research("石棉",plan,rounds=3)
    logs = "\n".join(bundle.tool_summaries)
    assert all(n in logs for n in tools.names()) and not bundle.failures
    assert "special cohort" in logs and "leukemia" not in logs
    queries = [(url,p.get("query") or p.get("term")) for url,p in calls if "term" in p or "query" in p]
    assert len(queries)==len(set(queries)) and all(q in logs for _,q in queries)
    assert any("efetch" in url for url,_ in calls)
    assert any(r.get("official_classification_verified") for r in bundle.records)
    assert len(reference_corpus(bundle).records)==2
    other = DeepResearcher(Model(),tools).research("苯",rounds=1)
    log = str(other.tool_summaries)
    assert "leukemia" in log and "hematotoxicity" in log and "who_gho" not in log
    assert "官方分类未核实" in log


def test_pipeline_and_visual_preferences(tmp_path,monkeypatch):
    transport(monkeypatch)
    store = Store(tmp_path/"fake.db")
    install_pdf_styles(store)
    install_pdf_styles(store)
    assert len(store.list_exemplars()) == len(store.list_layout_cases()) == 2
    model = Model()
    hint = writing_hint(store.list_exemplars()[0])
    result = ArticlePipeline(store=store,client=model).run(
        "石棉", research_rounds=1, reflection_rounds=1, style_text="篇幅要求：短（800 字内）"+hint,
        options={"length":"短（800 字内）","depth":"标准"})
    assert any(hint in m and "800" in m and "健康科普的中文作者" in m for m in model.messages)
    assert model.reviews == 2 and result.review.verdict == "needs_revision"
    assert len(store.list_versions(result.run_id)) == 2
    assert result.references[0]["pmid"] == "17" and result.evidence_items[0]["reference_index"] == 1
    assert len(result.references)==1 and "https://doi.org/10.1234/x" in result.markdown
    case = store.list_layout_cases()[0]
    store.update_layout_case(case.id, liked_reason="保留转场")
    visual = layout_hint(store.get_layout_case(case.id))
    agent = SemanticLayoutAgent(model)
    plan = agent.plan("# 测试\n\n> 引文\n\n- 列表\n\n## 参考文献\n\n1. 来源",reference=visual)
    assert "保留转场" in plan.rhythm and "保留转场" in model.messages[-1]
    assert "保留转场" not in agent.plan("正文").rhythm
    store.close()


def test_identity_and_bibliography():
    records = [dict(title="A", doi="https://doi.org/10.1000/X"),dict(title="B",pmid="2",abstract="text"),
               dict(title="C",pmid="2",doi="10.1000/x"),dict(title="A",doi="10.1000/y")]
    merged = merge_records(records)
    assert len(merged)==2 and merged[0]["abstract"]=="text"
    md,refs,ev = compact_citations("**文字**[3,1]与[3]。", [dict(title=t) for t in "abc"],
                                    [Evidence("E1","测试",reference_index=3)])
    assert "[1,2]与[1]" in md and [x["title"] for x in refs]==["c","a"] and ev[0].reference_index==1
    assert body_length(md)==4
    assert "引用待核实" in compact_citations("文[9]",refs,ev)[0]
    assert body_length("# 标题\n\n正文\n## 证据附录\n\n附录")==2
