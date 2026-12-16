"""排版引擎测试。

覆盖：Markdown 解析、三套主题、确定性、正文保真、样式属性合法性。
"""

from __future__ import annotations

import re

import pytest

from sciweaver.rendering.engine import (
    extract_plain_text,
    render_html_document,
    render_markdown_fragment,
    render_preview_document,
    verify_fidelity,
)
from sciweaver.rendering.markdown_parser import (
    BlockQuote,
    CodeBlock,
    FootnoteDefinition,
    Heading,
    HtmlBlock,
    ListBlock,
    Paragraph,
    Table,
    parse_markdown,
)
from sciweaver.rendering.themes import THEMES, get_theme, theme_options

SAMPLE = """# 石棉：危害是什么，风险有多大

石棉是一类**天然纤维状矿物**，历史上广泛用于保温与防火材料。

## 权威机构怎么定性

国际癌症研究机构（IARC）将石棉列为 1 类致癌物（已知对人类致癌）。

> 这个结论说的是"物质本身"，不等于"接触一点就会得癌"。

## 真实世界里暴露有多大

-  asbestos 是石棉的英文名
- 石棉矿工、建材工厂工人的暴露水平远高于普通人群

| 场景 | 暴露水平 | 说明 |
|---|---|---|
| 职业开采 | 高 | 长期、大剂量吸入纤维 |
| 老旧建材 | 低到中 | 正常使用下纤维释放量很低 |

## 我们还不知道什么

部分流行病学问题仍缺乏长期随访数据。

---

参考文献

1. WHO. Asbestos. 2020.
"""


# --------------------------------------------------------------------------- #
# 解析
# --------------------------------------------------------------------------- #


def test_parse_blocks_types():
    blocks = parse_markdown(SAMPLE)
    kinds = [type(b).__name__ for b in blocks]
    assert "Heading" in kinds
    assert "Paragraph" in kinds
    assert "BlockQuote" in kinds
    assert "ListBlock" in kinds
    assert "Table" in kinds
    assert "ThematicBreak" in kinds


def test_heading_levels():
    blocks = parse_markdown(SAMPLE)
    levels = [b.level for b in blocks if isinstance(b, Heading)]
    assert levels[0] == 1
    assert 2 in levels


def test_table_parsed():
    blocks = parse_markdown(SAMPLE)
    table = next(b for b in blocks if isinstance(b, Table))
    assert len(table.header) == 3
    assert len(table.rows) == 2
    assert table.aligns == ["left", "left", "left"]


def test_list_items():
    blocks = parse_markdown(SAMPLE)
    lst = next(b for b in blocks if isinstance(b, ListBlock))
    assert lst.ordered is False
    assert len(lst.items) == 2


def test_ordered_list():
    blocks = parse_markdown("1. 第一\n2. 第二\n")
    lst = next(b for b in blocks if isinstance(b, ListBlock))
    assert lst.ordered is True
    assert lst.start == 1
    assert len(lst.items) == 2


def test_fenced_code_block():
    blocks = parse_markdown("```python\nprint('x')\n```")
    code = next(b for b in blocks if isinstance(b, CodeBlock))
    assert code.lang == "python"
    assert "print('x')" in code.code


def test_nested_list():
    blocks = parse_markdown("- 一级\n  - 二级\n- 另一个\n")
    lst = next(b for b in blocks if isinstance(b, ListBlock))
    assert len(lst.items) == 2


def test_cjk_line_join_no_space():
    """中文之间换行不应插入空格。"""
    blocks = parse_markdown("第一行中文\n第二行中文\n")
    para = next(b for b in blocks if isinstance(b, Paragraph))
    text = "".join(n.text for n in para.children if hasattr(n, "text"))
    assert text == "第一行中文第二行中文"


def test_inline_styles():
    blocks = parse_markdown("**粗** *斜* `code` ~~删~~")
    para = next(b for b in blocks if isinstance(b, Paragraph))
    kinds = [type(n).__name__ for n in para.children]
    assert "Strong" in kinds
    assert "Emphasis" in kinds
    assert "InlineCode" in kinds
    assert "Strikethrough" in kinds


def test_cjk_italic_is_parsed():
    """中文字符不应阻止斜体解析（\\w 在 Python 中匹配 Unicode）。"""
    blocks = parse_markdown("这是*斜体*文字")
    para = next(b for b in blocks if isinstance(b, Paragraph))
    kinds = [type(n).__name__ for n in para.children]
    assert "Emphasis" in kinds


# --------------------------------------------------------------------------- #
# 保真
# --------------------------------------------------------------------------- #


def test_fidelity_sample():
    blocks = parse_markdown(SAMPLE)
    assert verify_fidelity(SAMPLE, blocks) is True


@pytest.mark.parametrize(
    "markdown",
    [
        "# 标题\n\n正文内容。\n",
        "- a\n- b\n",
        "> 引用\n",
        "| a | b |\n|---|---|\n| 1 | 2 |\n",
        "```\ncode()\n```\n",
        "带**粗体**与*斜体*的句子。\n",
        "链接 [文字](https://a.b) 与图片 ![说明](https://a.b/c.png)\n",
    ],
)
def test_fidelity_variants(markdown):
    assert verify_fidelity(markdown, parse_markdown(markdown)) is True


def test_fidelity_detects_missing_content():
    """人为删掉正文后校验必须失败。"""
    markdown = "第一段内容。\n\n第二段内容。\n"
    blocks = parse_markdown(markdown)
    blocks = blocks[:1]  # 模拟解析丢内容
    assert verify_fidelity(markdown, blocks) is False


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #


def test_all_themes_render():
    for key in THEMES:
        html = render_markdown_fragment(SAMPLE, get_theme(key))
        assert html
        assert "<h1" in html and "<p" in html


def test_render_is_deterministic():
    first = render_markdown_fragment(SAMPLE, get_theme("academic"))
    second = render_markdown_fragment(SAMPLE, get_theme("academic"))
    assert first == second


def test_style_attributes_well_formed():
    """style 属性内不得出现双引号（会把属性提前闭合）。"""
    for key in THEMES:
        html = render_markdown_fragment(SAMPLE, get_theme(key))
        opens = html.count('style="')
        closed = len(re.findall(r'style="[^"]*"', html))
        assert opens == closed, f"主题 {key} 存在未闭合的 style 属性"


def test_no_gradient_or_shadow():
    """明确排除渐变与阴影。"""
    for key in THEMES:
        html = render_markdown_fragment(SAMPLE, get_theme(key)).lower()
        assert "gradient" not in html
        assert "box-shadow" not in html
        assert "text-shadow" not in html


def test_theme_options_order():
    assert [t.key for t in theme_options()] == ["academic", "minimal", "modern"]


def test_unknown_theme_falls_back():
    assert get_theme("does-not-exist").key == "academic"


def test_extract_plain_text_contains_content():
    text = extract_plain_text(parse_markdown(SAMPLE))
    assert "石棉" in text
    assert "1 类致癌物" in text


def test_html_document_structure():
    html = render_html_document(SAMPLE, get_theme("minimal"), title="测试")
    assert html.startswith("<!DOCTYPE html>")
    assert "<meta charset=\"utf-8\"" in html
    assert "</html>" in html


def test_preview_document():
    html = render_preview_document(SAMPLE, get_theme("modern"))
    assert "max-width:375px" in html


# --------------------------------------------------------------------------- #
# URL 安全
# --------------------------------------------------------------------------- #


def test_javascript_url_is_dropped():
    """危险协议不得进入 href。"""
    html = render_markdown_fragment("[点我](javascript:alert(1))", get_theme("academic"))
    assert "javascript:" not in html
    assert "点我" in html


def test_safe_url_is_kept():
    html = render_markdown_fragment("[官网](https://example.com/a)", get_theme("academic"))
    assert 'href="https://example.com/a"' in html


def test_data_url_image_is_dropped():
    html = render_markdown_fragment("![x](data:text/html;base64,PHNjcmlwdD4=)", get_theme("academic"))
    assert "data:text/html" not in html


# --------------------------------------------------------------------------- #
# 脚注 / 任务列表 / HTML 块
# --------------------------------------------------------------------------- #


def test_footnote_reference_and_definition():
    md = "正文中的断言[^1]。\n\n[^1]: IARC 的分类结论。"
    blocks = parse_markdown(md)
    assert isinstance(blocks[1], FootnoteDefinition)
    assert blocks[1].label == "1"
    assert verify_fidelity(md, blocks) is True

    html = render_markdown_fragment(md, get_theme("academic"))
    assert "<sup" in html
    assert "IARC 的分类结论" in html


def test_footnote_marker_is_not_body_text():
    """脚注编号是标记，不应算作正文（否则保真校验会误判）。"""
    md = "断言[^1]。\n\n[^1]: 说明。"
    blocks = parse_markdown(md)
    assert "[^1]" not in extract_plain_text(blocks)


def test_task_list_checked_state():
    md = "- [x] 已完成\n- [ ] 未完成\n- 普通条目"
    blocks = parse_markdown(md)
    assert isinstance(blocks[0], ListBlock)
    states = [item.checked for item in blocks[0].items]
    assert states == [True, False, None]

    html = render_markdown_fragment(md, get_theme("academic"))
    assert "已完成" in html and "未完成" in html
    assert verify_fidelity(md, blocks) is True


def test_task_list_uses_no_emoji_symbols():
    """复选框必须用 CSS 画，不能引入 ☐/☑ 这类会被判为 Emoji 的字符。"""
    html = render_markdown_fragment("- [x] 事项", get_theme("academic"))
    assert "☐" not in html and "☑" not in html
    assert "display:inline-block" in html


def test_html_block_strips_tags_keeps_text():
    md = '<div align="center">居中的说明文字</div>'
    blocks = parse_markdown(md)
    assert isinstance(blocks[0], HtmlBlock)
    html = render_markdown_fragment(md, get_theme("academic"))
    assert "居中的说明文字" in html
    assert "<div" not in html
    assert verify_fidelity(md, blocks) is True


def test_html_block_image_is_preserved():
    md = '<img src="https://example.org/a.png" alt="图1" />'
    blocks = parse_markdown(md)
    html = render_markdown_fragment(md, get_theme("academic"))
    assert 'src="https://example.org/a.png"' in html
    assert verify_fidelity(md, blocks) is True


def test_html_block_script_is_stripped():
    """HTML 块里的脚本不得进入产物。"""
    md = '<div onclick="evil()">文字</div>'
    html = render_markdown_fragment(md, get_theme("academic"))
    assert "onclick" not in html
    assert "evil" not in html
