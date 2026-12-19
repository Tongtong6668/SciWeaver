"""发表定稿与排版失败的离线回归。测试文本是虚构的。"""
from io import BytesIO
from pathlib import Path
import re

from bs4 import BeautifulSoup
from PIL import Image
import pytest

from sciweaver.rendering import doocs, publication
from sciweaver.rendering.preview import preview_rendered_html

TEXT = """# 一份测试论文
作者甲1)，作者乙<sup>2)</sup>
1). 单位甲　2). 单位乙

**摘要：** 目的：测试。方法：甲组与乙组。
结果：仅有 3 人，P<0.05。结论：待核。
关键词：甲；乙
引用格式：作者甲，作者乙. 测试引用[J]. 2026,1(2):1-3.
A. Sample text[J]. 2026,1(2):1-3.
"""


def parse(html):
    return BeautifulSoup(html, "html.parser")


def test_publication_roles_and_text():
    paper = publication.render(TEXT)
    doc = parse(paper.body)
    assert paper.title == "一份测试论文"
    assert "text-align:center" in doc.p["style"] and publication.RED in doc.p["style"]
    assert [s.text for s in doc.select("sup")] == ["1)", "2)"]
    assert "1). 单位甲" in doc.get_text()
    assert [s.text for s in doc.select("strong") if publication.RED in s["style"]] == [
        "摘要：", "关键词：", "引用格式："
    ]
    assert [s.text for s in doc.select("strong") if publication.INK in s["style"]] == [
        "目的：", "方法：", "结果：", "结论："
    ]
    clean = re.sub(r"# |\*\*|</?sup>|\s", "", TEXT)
    assert re.sub(r"\s", "", doc.get_text()) == clean
    assert "line-height:1.95" in doc.section["style"] and "font-size:17px" in doc.section["style"]
    assert "手机扫码阅读" not in doc.get_text()
    assert "请输入作者" not in paper.document()
    assert "请输入作者" in paper.document("论文推荐｜标题", editor=True)
    assert paper.body in preview_rendered_html(paper.document("论文推荐｜标题", "署名"))
    assert "论文推荐｜标题" not in paper.document()
    assert "论文推荐｜标题" in paper.document("论文推荐｜标题", "署名")


def test_credits_and_qr():
    buf = BytesIO()
    Image.new("RGB", (8, 8), "white").save(buf, format="PNG")
    credits = "\n".join(role + "｜甲" for role in publication.ROLES)
    article = publication.render(TEXT, credits=credits, qr=buf.getvalue())
    doc = parse(article.body)
    assert len(doc.select("img")) == 1
    assert doc.img["src"].startswith("data:image/png;base64,")
    assert "width:166px" in doc.img["style"]
    assert len([tag for tag in doc.select("section") if "border-top:" in tag["style"]]) == 3
    assert doc.get_text().endswith("手机扫码阅读")
    for line in credits.splitlines():
        entry = doc.find("p", string=line)
        assert "text-align:center" in entry.find_parent(class_="closing")["style"]
        assert "text-align:left" in entry["style"] and "font-size:15px" in entry["style"]
    assert publication.has_credits(TEXT + credits)
    assert publication.render(TEXT + credits, credits=credits).body.count("复审｜甲") == 1


def test_safety_and_no_invented_fields():
    for data in [b"<svg></svg>", b"x" * 2100000]:
        with pytest.raises(ValueError):
            publication.render(TEXT, qr=data)
    article = publication.render("摘要：含有 <script>1</script> 和 3 < 5", credits="<img src=x>")
    parsed = parse(article.document("<iframe>", "X & Y"))
    assert not parsed.select("script,iframe,img")
    assert "3 < 5" in parsed.get_text() and "X & Y" in parsed.get_text()
    assert not article.title and "引用格式" not in parsed.get_text()


def test_brand_preview_survives_missing_node(monkeypatch):
    monkeypatch.setattr(doocs, "node_executable", lambda: None)
    result = doocs.render_brand_theme("# 标题\n\n离线预览，原文 37。")
    assert result.ok and result.fallback and "node" in result.error
    assert "原文 37" in preview_rendered_html(result.html)


def test_publication_selector_without_node(monkeypatch):
    from streamlit.testing.v1 import AppTest
    path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(path), default_timeout=45).run()
    app.radio(key="nav").set_value("微信公众号排版").run()
    picker = app.selectbox(key="layout_style")
    assert "发表定稿" in picker.options and len(picker.options) == 5
    assert picker.value == "weitu"
    monkeypatch.setattr(doocs, "render_brand_theme", lambda *args, **kw: pytest.fail("应使用本地定稿版式"))
    picker.select(publication.KEY).run()
    app.text_area[0].set_value(TEXT).run()
    assert not app.exception and app.get("iframe")
    assert len(app.get("download_button")) == 3
    assert not app.get("color_picker")
    assert app.text_area[0].value == TEXT
