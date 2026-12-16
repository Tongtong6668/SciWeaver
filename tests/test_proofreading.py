from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from streamlit.testing.v1 import AppTest

from sciweaver.agents.proofreader import ProofreadingAgent, ReviewContext
from sciweaver.ingest import ingest_file


def check(text, **options):
    return ProofreadingAgent().run(text, ReviewContext(**options))


@pytest.mark.parametrize("options", [
    {"ethics": "缺失或不匹配"},
    {"submission": "发现重复投稿或发表线索"},
    {"similarity": 20.1, "limit": 20},
])
def test_pause(options):
    report = check("关键词：甲\n5mg/kg/d", **options)
    assert report.paused and any(f.grade == "A" for f in report.findings)
    assert not any(f.grade == "B" for f in report.findings)
    assert "未执行后续扫描" in report.export()


def test_unknown_not_pass_and_equal_not_over():
    report = check("关键词：甲；乙；丙", similarity=20, limit=20)
    assert not report.paused
    assert {f.item for f in report.findings} == {"伦理适用性", "投稿声明", "摘要结构", "参考文献时效"}
    assert "未作超限判断" in check("甲").export()
    with pytest.raises(ValueError):
        check("甲", similarity=101)


def test_abstract_and_references():
    body = "【摘要】目的：比较。方法：抽样。结果：共纳入50例。结论：有差异。\n关键词：甲；乙；丙\n"
    refs = "参考文献\n[1] A. 2022. doi:10.1234/2020\n[2] B. 2021. 1mg/kg/d"
    report = check(body + refs, year=2026)
    assert not any(f.item in {"摘要结构", "摘要结果", "参考文献时效", "组合单位"} for f in report.findings)
    report = check(body.replace("共纳入50例", "有差异") + refs.replace("2022", "待刊"), year=2026)
    assert any(f.grade == "A" and f.item == "摘要结果" for f in report.findings)
    assert "年份待核 1" in report.export()


def test_author_review():
    text = "共同第一作者\n回顾性研究共纳入120例。采用t检验。\n共纳入100例，P<0.05，导致变化。\n食管和食道，并发症及合并症"
    report = check(text, ai_policy=True)
    assert not report.paused
    assert [f.line for f in report.findings if f.item == "样本量"] == [2, 3]
    assert {"因果措辞", "统计量", "AIGC 披露", "术语混用"} <= {f.item for f in report.findings if f.grade == "C"}
    assert any(f.grade == "A" and f.item == "共同署名" for f in report.findings)
    assert not any(f.item == "统计量" for f in check(text + "\nt=2.20").findings)


def test_word_table():
    doc = Document()
    doc.add_paragraph("关键词：甲，乙")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "5mg/kg/d"
    buf = BytesIO()
    doc.save(buf)
    source = ingest_file("fixture.docx", buf.getvalue())
    report = check(source.markdown)
    assert {"关键词", "组合单位", "单位间距"} <= {f.item for f in report.findings}
    assert "mg/(kg·d)" in report.export()
    assert "5mg/kg/d" in source.markdown


def test_proofreading_page(tmp_path, monkeypatch):
    from sciweaver.config import get_settings
    monkeypatch.setenv("SCIWEAVER_DB_PATH", str(tmp_path / "editor.db"))
    get_settings.cache_clear()
    try:
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
        app.radio(key="nav").set_value("医学期刊编校").run()
        app.text_area(key="proof_text").set_value("关键词：甲\n5mg/kg/d")
        app.button(key="proof_run").click().run()
        assert not app.exception and app.get("download_button")
        assert "mg/(kg·d)" in " ".join(m.value for m in app.markdown)
        app.selectbox[0].select("缺失或不匹配").run()
        assert not app.get("download_button")
        app.button(key="proof_run").click().run()
        assert not app.exception and "已暂停" in app.error[0].value
    finally:
        get_settings.cache_clear()



def test_explicit_word_style_only():
    doc = Document()
    doc.add_paragraph().add_run("P=0.02").italic = False
    doc.add_paragraph().add_run("P=0.03").italic = True
    doc.add_paragraph("P=0.04")
    doc.add_paragraph("参考文献")
    doc.add_paragraph().add_run("P=0.05").italic = False
    buf = BytesIO()
    doc.save(buf)
    raw = buf.getvalue()
    result = ProofreadingAgent().run(ingest_file("test.docx", raw).markdown, word=raw)
    assert [f.excerpt for f in result.findings if f.item == "Word 正斜体"] == ["P=0.02"]
    assert "Word 正文第 1 段" in result.export()


def test_caption_and_units():
    report = check("图1 误差棒表示变化\n基金项目：示例\n5 μg/kg/min\n无共同第一作者")
    assert {"图注", "基金项目", "组合单位"} <= {f.item for f in report.findings}
    assert not any(f.item == "共同署名" for f in report.findings)


@pytest.mark.parametrize("raised", [True, False])
def test_word_superscript(raised):
    doc = Document()
    line = doc.add_paragraph("×10")
    line.add_run("9").font.superscript = raised
    line.add_run("/L")
    buf = BytesIO()
    doc.save(buf)
    result = ProofreadingAgent().run("×109/L", word=buf.getvalue())
    assert any(f.item == "指数上标" for f in result.findings) == (not raised)
