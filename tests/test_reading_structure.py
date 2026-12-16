"""Offline outline, writer and renderer contract."""
import pytest
from bs4 import BeautifulSoup

from sciweaver.agents.semantic_layout import (
    ROLE_POINT_LIST, ROLE_REFERENCE, ROLE_RISK_WARNING, SemanticLayoutAgent,
)
from sciweaver.agents.types import Evidence, Outline
from sciweaver.agents.writer import ArticleWriter, OutlineWriter, compact_citations
from sciweaver.llm.prompts import REFLECTION_SYSTEM
from sciweaver.rendering.doocs import render_brand_theme


class ReadingModel:
    demo = False

    def __init__(self, mode):
        self.mode = mode

    def think_json(self, messages, **kwargs):
        self.planner = messages[0]["content"]
        return {"title": "测试", "sections": [
            {"heading": "接触来源", "presentation": self.mode,
             "points": ["甲地。样本取自甲地。", "乙地。样本取自乙地。"]},
            {"heading": "分子机制", "points": ["起因", "后果"]},
            {"heading": "预防措施", "points": ["动作一", "动作二"]},
        ]}

    def think(self, messages, **kwargs):
        self.writer, self.brief = [m["content"] for m in messages]
        return self.brief.split("## 接触来源\n")[1].split("## 分子机制")[0].split("\n\n",1)[1]


def test_outline_controls_writer_and_preserves_qualifications():
    ev = [Evidence("E1","测试")]
    for mode, marker in (("编号列表","2. 乙地"), ("项目符号","- 乙地")):
        model = ReadingModel(mode)
        outline = OutlineWriter(model).build("测试", ev)
        out = ArticleWriter(model).write("测试", outline, ev, [])
        assert marker in out
        assert "presentation" in model.planner
        assert "## 分子机制\n（展示方式：连续叙述）" in model.brief
        assert "## 预防措施\n（展示方式：项目符号）" in model.brief
        for prompt in (model.writer, REFLECTION_SYSTEM):
            assert "禁止无必要的自我削弱表达" in prompt and "非禁词" in prompt
            assert "不得隐瞒反证" in prompt and "把相关写成因果" in prompt
            assert "回应开头" in prompt and "1–3" in prompt
    assert "编号列表" not in Outline(sections=[{"heading":"接触来源","points":["唯一"]}]).to_markdown()


def test_nested_list_and_reminder():
    text = ("## 来源\n\n1. **粮食**。这里有一项说明[1]。\n"
            "   - 子项的说明。\n2. 第二项。避免混淆。\n\n"
            "> **提醒** 注意范围。\n\n## 参考文献\n\n1. 书目")
    plan = SemanticLayoutAgent().plan(text)
    block = next(b for b in plan.blocks if b.role == ROLE_POINT_LIST)
    assert block.list_info == dict(ordered=True,start=1,count=2,depth=2)
    assert "1. 粮食" in block.text and "子项" in block.text and "2. 第二项" in block.text
    assert plan.blocks[-1].role == ROLE_REFERENCE
    assert any(b.role == ROLE_RISK_WARNING for b in plan.blocks)
    assert "子项缩进" in plan.rhythm and not plan.text_edits


@pytest.mark.slow
def test_numbered_items_and_evidence_ids_survive_doocs():
    labels = ["粮食","花生油","生牛乳","职业环境"]
    body = "## 来源\n\n" + "\n".join(
        f"{i}. **{label}**。这是第{i}项的独立解释[{ref}]。"
        for i,(label,ref) in enumerate(zip(labels,[3,1,4,2]),1))
    refs = [{"title": "测试文献"+str(i)} for i in range(1,5)]
    md, mapped, _ = compact_citations(body, refs, [])
    assert [r["title"] for r in mapped] == ["测试文献3","测试文献1","测试文献4","测试文献2"]
    result = render_brand_theme(md,"weitu",verify=True)
    assert result.ok and not result.fallback
    lists = BeautifulSoup(result.html,"html.parser").find_all("ol")
    assert len(lists)==2
    items = lists[0].find_all("li",recursive=False)
    assert len(items)==4
    for i,item in enumerate(items,1):
        assert item.get_text(strip=True).startswith(f"{i}.{labels[i-1]}")
        assert f"第{i}项的独立解释[{i}]" in item.get_text(strip=True)
