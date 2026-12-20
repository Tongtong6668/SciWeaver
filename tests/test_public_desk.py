from io import BytesIO
from zipfile import ZipFile

from docx import Document
import pytest

from sciweaver.ui.public_proof import _import, _scan, _word, _outputs, ReviewContext


def test_desk_gate():
    for ctx in (ReviewContext(ethics="缺失或不匹配"),
                ReviewContext(submission="发现重复投稿或发表线索"),
                ReviewContext(similarity=21, limit=20)):
        r = _scan("共同第一作者 2 mg/kg/d", ctx, [], [])
        assert r.paused and all(f.item not in ("共同署名", "组合单位") for f in r.findings)
    assert not _scan("标题", ReviewContext(similarity=20, limit=20), [], []).paused


def test_desk_docx():
    d = Document()
    d.add_paragraph("题名")
    d.add_paragraph().add_run("P=0.03").italic = False
    d.add_table(rows=1, cols=1).cell(0, 0).text = "剂量 2 mg/kg/d"
    buffer = BytesIO()
    d.save(buffer)
    text, flags = _import("稿件.docx", buffer.getvalue())
    assert text.splitlines() == ["题名", "P=0.03", "剂量 2 mg/kg/d"]
    report = _scan(text, ReviewContext(), flags, ["同一分析集样本量矛盾"])
    assert any(f.item == "Word 正斜体" and f.line == 2 for f in report.findings)
    assert any(f.grade == "A" and "样本量" in f.item for f in report.findings)
    i = next(i for i, f in enumerate(report.findings) if f.item == "组合单位")
    revised, notes, log = _outputs(text.splitlines(), report.findings, {i:"采纳"}, len(report.findings))
    assert revised[-1] == "剂量 2 mg/(kg·d)" and "采纳" in log[i]
    assert _outputs(text.splitlines(), report.findings, {}, len(report.findings))[0] == text.splitlines()
    if hasattr(d, "add_comment"):
        annotated = Document(BytesIO(_word(text.splitlines(), notes)))
        assert len(annotated.comments) == 2 and annotated.paragraphs[-1].text.endswith("mg/kg/d")
        assert Document(BytesIO(_word(revised, {}))).paragraphs[-1].text == revised[-1]


def test_desk_plain():
    for data in (b"", b"x"*30001, b"\x00", b"\xff"):
        with pytest.raises(ValueError):
            _import("test.txt", data)
    text, flags = _import("test.txt", "共纳入12人\n共纳入15人\n2 mg/kg/d 与 3 mg/kg/d".encode())
    r = _scan(text, ReviewContext(), flags, [])
    assert any(f.item == "样本量" and f.grade == "C" for f in r.findings)
    assert _outputs(text.splitlines(), r.findings, dict.fromkeys(range(len(r.findings)), "采纳"),
                    len(r.findings))[0] == text.splitlines()


def test_desk_skip_external_entities():
    b = BytesIO()
    with ZipFile(b, "w") as z:
        z.writestr("word/document.xml", '<!DOCTYPE document><document xmlns="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><body/></document>')
    with pytest.raises(ValueError):
        _import("test.docx", b.getvalue())
