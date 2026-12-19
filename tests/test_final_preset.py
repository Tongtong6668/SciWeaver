"""发表定稿的复制、署名和链接边界。稿件均为虚构。"""
from io import BytesIO

import pytest
from bs4 import BeautifulSoup
from PIL import Image

from sciweaver.rendering import publication
from sciweaver.rendering.preview import editor_preview


SAMPLE = """示例题名
作者甲1)，作者乙2)
1) 示例单位甲
2) 示例单位乙
摘要：综述甲、乙两种评估工具，涉及12项指标。
关键词：甲；乙
引用格式：作者甲, 作者乙. 示例题名[J]. 示例期刊, 2026, 1(1): 1-3.
Jia A, Yi B. Sample title[J]. Example Journal, 2026, 1(1): 1-3.
"""


def styles(node):
    """包含祖先节点的继承样式，允许更换标签。"""
    values = {}
    for tag in [*reversed(list(node.parents)), node]:
        for item in tag.get("style", "").split(";"):
            key, _, value = item.partition(":")
            values[key.strip()] = value.strip()
    return values


@pytest.mark.parametrize("prefix", ["论文推介｜", "论文推荐｜"])
def test_copy_final_article_without_duplicate_headline(prefix):
    paper = publication.render("# " + prefix + SAMPLE)
    assert paper.title == "示例题名"
    preview = editor_preview(paper.document("论文推荐｜示例题名"), publication=True)
    view = BeautifulSoup(preview, "html.parser")
    assert view.body.get_text().count("论文推荐｜") == 1
    body = view.select_one(".sw-phone > div > section:last-child")
    assert "论文推荐｜" not in body.text and "论文推介｜" not in body.text
    title = styles(body.find(string="示例题名").parent)
    assert title["font-size"] == "21px" and title["color"].upper() == "#B52B35"
    for selector, size in [(".authors", "15px"), (".units", "14px"), (".abstract", "17px"),
                           (".keywords", "17px"), (".english", "16px")]:
        assert styles(body.select_one(selector))["font-size"] == size
    abstract = body.select_one(".abstract")
    assert styles(abstract)["line-height"] == "1.95"
    assert abstract.get_text(strip=True) == "摘要：综述甲、乙两种评估工具，涉及12项指标。"
    assert styles(body.select_one(".english"))["line-height"] == "1.85"


def test_explicit_credits_replace_source_once_and_allow_blank_roles():
    blank = "统筹｜\n三审｜\n复审｜"
    assert publication.has_credits(blank)
    credits = blank + "\n初审｜示例甲\n排版｜示例乙"
    paper = publication.render(SAMPLE + blank + "\n初审｜原署名", credits=credits)
    body = BeautifulSoup(paper.body, "html.parser")
    assert "原署名" not in body.text
    assert body.select_one(".credits").get_text(strip=True) == credits.replace("\n", "")
    assert all(body.text.count(line) == 1 for line in credits.splitlines())


def test_qr_link_is_article_specific_and_rejects_unsafe_schemes():
    stream = BytesIO()
    Image.new("RGB", (8, 8), "white").save(stream, format="PNG")
    qr = stream.getvalue()
    url = "https://example.org/article?id=7&lang=zh"
    body = BeautifulSoup(publication.render(SAMPLE, qr=qr, url=url).body, "html.parser")
    assert body.select_one("[href]")["href"] == url
    assert styles(body.select_one("[src]"))["width"] == "166px"
    for invalid in ("javascript:alert(1)", "file:///example", "//example.org/article"):
        with pytest.raises(ValueError):
            publication.render(SAMPLE, qr=qr, url=invalid)


def test_medical_notation_and_complete_citations():
    sample = SAMPLE.replace("12项指标", "CD8+、rS＝0.091、P<0.05、CO<sub>2</sub>")
    article = BeautifulSoup(publication.render(sample).body, "html.parser")
    assert article.select_one(".abstract sup").text == "+"
    assert [s.text for s in article.select(".abstract sub")] == ["S", "2"]
    assert article.select_one(".abstract").text.endswith("CD8+、rS＝0.091、P<0.05、CO2。")
    assert [b.text for b in article.select(".english b")] == ["Jia A, Yi B.", "2026, 1(1): 1-3."]


def test_shortcut_example_and_local_defaults(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    from streamlit.testing.v1 import AppTest
    from sciweaver.ui import publication as ui

    monkeypatch.setattr(ui, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(sys, "argv", ["app.py", "--publication-final"])
    (tmp_path / "publication_credits.txt").write_text("初审｜甲\n排版｜乙", encoding="utf-8")
    assert ui.default_credits("统筹｜旧值\n编辑｜旧名") == "统筹｜\n三审｜\n复审｜\n初审｜甲\n排版｜乙"
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=45).run()
    assert not app.exception and app.selectbox(key="layout_style").value == publication.KEY
    app.button(key="layout_sample").click().run()
    assert app.text_area[0].value == publication.SAMPLE
    field = next(w for w in app.text_area if w.key.startswith("pub_credits_"))
    assert field.value == "统筹｜\n三审｜\n复审｜\n初审｜甲\n排版｜乙"
    next(w for w in app.text_input if w.key.startswith("pub_url_")).set_value("https://example.org/one").run()
    app.text_area[0].set_value(SAMPLE).run()
    assert not app.exception and not next(w for w in app.text_input if w.key.startswith("pub_url_")).value
