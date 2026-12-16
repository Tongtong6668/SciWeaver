"""doocs/md 官方渲染管线的适配层测试。

这些用例分两类：

* **纯离线**：不碰 Node、不碰网络，验证主题映射、保真校验逻辑、路径工具。
* **需要官方管线**：标记 ``slow``，跑真实的 Node 渲染，验证产物结构。

跑离线用例：``pytest tests/test_doocs.py -m "not slow"``
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from sciweaver.rendering import doocs

#: 一篇带表格、引用、脚注、列表的中文稿
SAMPLE = """# 石棉：致癌物与日常风险

> **要点**：危害识别不等于暴露风险。

## 它是什么

石棉是**六类**纤维状硅酸盐矿物的统称。

- 温石棉（Chrysotile）
- 青石棉（Crocidolite）

## 定性

| 机构 | 定性 |
| :--- | :--- |
| IARC | 1 类致癌物 |

## 机制

关键在于纤维能否进入体内[^note]。

[^note]: 潜伏期长达 20～40 年。

1. 纤维太小
2. 纤维太长

## 参考文献

1. Mossman BT. Asbestos-Related Diseases. *N Engl J Med*. 1989.
"""


# --------------------------------------------------------------------------- #
# 纯离线用例
# --------------------------------------------------------------------------- #


def test_theme_mapping_covers_all_official_themes():
    """官方三套主题都要有中文名与顺序。"""
    assert set(doocs.DOOCS_THEMES) == set(doocs.DOOCS_THEME_ORDER)
    assert len(doocs.DOOCS_THEME_ORDER) == 3
    for label in doocs.DOOCS_THEMES.values():
        assert label and label.strip()


def test_sciweaver_theme_bridge_maps_all_local_themes():
    """SciWeaver 的三套自研主题都要映射到官方主题。"""
    from sciweaver.rendering.themes import THEME_ORDER

    for key in THEME_ORDER:
        assert doocs.bridge_sciweaver_theme(key) in doocs.DOOCS_THEME_ORDER


def test_availability_report_has_stable_shape():
    """可用性报告的字段是固定的，doctor 依赖它。"""
    report = doocs.availability_report()
    for field in ("node", "doocs_root", "doocs_exists", "bridge_exists", "available", "note"):
        assert field in report
    assert isinstance(report["available"], bool)
    assert report["note"]


def test_file_url_conversion_for_windows_paths():
    """Windows 路径必须转成 file:// URL，否则 Node 会报 URL scheme 错误。"""
    url = doocs._file_url(Path("E:/SciWeaver/.vendor/x.mjs"))
    assert url.startswith("file:///")
    assert ":" not in url.split("file://")[1].split("/")[0]


def test_han_normalization_ignores_punctuation_and_digits():
    """汉字归一化应当剔除数字与标点。"""
    assert doocs._han("潜伏期 20～40 年。") == "潜伏期年"
    assert doocs._han("abc 123") == ""


def test_comparable_prefers_han_sequence():
    """有汉字时用汉字序列；纯英文时退回去空白全文。"""
    assert doocs._comparable("中文 123") == "中文"
    assert doocs._comparable("N Engl J Med.") == "NEnglJMed."


def test_split_fragments_keeps_latin_lines_whole():
    """含拉丁字母的行不应被切碎（切了必然匹配不上）。"""
    line = "Mossman BT, Gee JB. Asbestos-Related Diseases. N Engl J Med. 1989;320:910-919."
    assert doocs._split_fragments(line) == [line]


def test_split_fragments_splits_long_chinese_sentences():
    """长中文句应被切分成可逐段比对的片段。"""
    line = "一旦沉积在肺泡，巨噬细胞会试图吞噬却无法分解，释放活性氧，引发慢性炎症与间质化。"
    fragments = doocs._split_fragments(line)
    assert len(fragments) > 1
    assert all(len(f) <= 40 for f in fragments)


def test_fidelity_passes_when_all_text_present():
    """正文齐全时校验通过。"""
    html = "<html><body><p>石棉是六类纤维状硅酸盐矿物的统称。</p></body></html>"
    ok, missing = doocs.verify_oocs_fidelity("石棉是六类纤维状硅酸盐矿物的统称。\n", html)
    assert ok, missing
    assert missing == ""


def test_fidelity_fails_when_paragraph_dropped():
    """正文丢失时校验必须失败。"""
    html = "<html><body><p>完全不相干的内容。</p></body></html>"
    ok, missing = doocs.verify_oocs_fidelity("石棉是六类纤维状硅酸盐矿物的统称。\n", html)
    assert not ok
    assert "石棉" in missing


def test_fidelity_tolerates_footnote_marker_insertion():
    """脚注上标插在句中不应误判为丢内容。"""
    html = "<html><body><p>这个过程<strong>潜伏期长达 20～40 年</strong><sup>[1]</sup>。</p></body></html>"
    ok, missing = doocs.verify_oocs_fidelity("这个过程潜伏期长达 20～40 年。\n", html)
    assert ok, missing


def test_extract_body_strips_wrapper():
    """从完整 HTML 文档里取出 body 内容。"""
    html = "<html><head><title>t</title></head><body><p>内容</p></body></html>"
    assert doocs._extract_body(html) == "<p>内容</p>"


def test_html_to_text_drops_script_and_style():
    """script/style 内容不能混进纯文本。"""
    html = "<style>p{color:red}</style><script>var x=1</script><p>正文</p>"
    text = doocs._html_to_text(html)
    assert "正文" in text
    assert "var x" not in text
    assert "color:red" not in text


def test_render_markdown_rejects_unknown_theme():
    """未知主题直接报错，不静默降级。"""
    result = doocs.render_markdown("# 标题", theme="不存在的主题")
    assert not result.ok
    assert "未知主题" in result.error


# --------------------------------------------------------------------------- #
# 需要官方管线的用例（标记 slow）
# --------------------------------------------------------------------------- #


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_official_renderer_produces_expected_structure():
    """官方管线应产出：style 块、标题、表格、引用块、脚注上标。"""
    result = doocs.render_markdown(SAMPLE, "default")
    assert result.ok, result.error
    html = result.html
    assert "<style>" in html
    assert 'class="h1"' in html
    assert "<table" in html
    assert "<blockquote" in html
    assert "<sup" in html


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_official_renderer_passes_fidelity_check():
    """官方渲染产物必须通过保真校验。"""
    result = doocs.render_markdown(SAMPLE, "grace")
    assert result.ok, result.error
    ok, missing = doocs.verify_oocs_fidelity(SAMPLE, result.html)
    assert ok, missing


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_all_three_official_themes_render():
    """三套官方主题都要能渲染成功。"""
    for theme in doocs.DOOCS_THEME_ORDER:
        result = doocs.render_markdown(SAMPLE, theme)
        assert result.ok, f"{theme}: {result.error}"
        assert len(result.html) > 500


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_render_with_fallback_uses_official_when_available():
    """官方可用时不回退。"""
    result = doocs.render_with_fallback(SAMPLE, "simple")
    assert result.ok
    assert not result.fallback


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_preview_document_wraps_output():
    """预览文档应套上 375px 手机容器。"""
    html = doocs.preview_document(SAMPLE, "default")
    assert "375px" in html
    assert "<!DOCTYPE html>" in html


@pytest.mark.slow
@pytest.mark.skipif(not doocs.is_available(), reason="doocs/md 官方管线不可用")
def test_clipboard_html_has_no_html_wrapper():
    """富文本片段不应带 <html>/<body> 外壳。"""
    html = doocs.to_clipboard_html(SAMPLE, "default")
    assert "<html" not in html.lower()
    assert "<body" not in html.lower()


def test_publish_to_web_editor_writes_readable_file(tmp_path: Path, monkeypatch):
    """稿件托管服务应能写出可读文件。"""
    server = doocs._DraftServer(tmp_path, port=8799)
    url = server.publish("probe.md", "# 标题\n\n正文")
    assert url is not None
    assert url.endswith("probe.md")
    assert (tmp_path / "probe.md").read_text(encoding="utf-8").startswith("# 标题")


def test_web_editor_url_falls_back_to_base(monkeypatch):
    """发布失败时回退到官方编辑器首页，不让排版页崩掉。"""
    monkeypatch.setattr(doocs, "publish_to_web_editor", lambda *args, **kwargs: None)
    url = doocs.web_editor_url(SAMPLE)
    assert url.startswith(doocs.WEB_EDITOR_BASE)
    assert url == doocs.WEB_EDITOR_BASE
