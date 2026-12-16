"""导入与配置测试。"""

from __future__ import annotations

import io

from sciweaver.config import LLMConfig, build_settings
from sciweaver.ingest import ingest_file, ingest_text


def test_ingest_text():
    result = ingest_text("# 标题\n\n正文")
    assert result.ok is True
    assert result.markdown.startswith("# 标题")
    assert result.stats["char_count"] > 0


def test_ingest_empty_text():
    result = ingest_text("   ")
    assert result.ok is False


def test_ingest_markdown_file():
    result = ingest_file("a.md", "# 标题".encode("utf-8"))
    assert result.ok is True
    assert result.source_type == "markdown"


def test_ingest_txt_file_gbk():
    payload = "中文标题".encode("gbk")
    result = ingest_file("a.txt", payload)
    assert result.ok is True
    assert "中文标题" in result.markdown


def test_ingest_unsupported_type():
    result = ingest_file("a.pdf", b"%PDF-1.4")
    assert result.ok is False
    assert "不支持" in result.note


def test_ingest_empty_file():
    result = ingest_file("a.md", b"   ")
    assert result.ok is False


def test_ingest_docx():
    docx = (
        b"PK\x03\x04"
    )  # 非法 docx，仅验证异常被捕获而非抛出
    result = ingest_file("a.docx", docx)
    assert result.ok is False
    assert "导入失败" in result.note


# --------------------------------------------------------------------------- #
# Word 导入：表格必须留在原位置
# --------------------------------------------------------------------------- #


def _build_mixed_docx() -> bytes:
    """构造「段落—表格—段落—表格—段落」交错的 docx。"""
    from docx import Document

    doc = Document()
    doc.add_heading("文章标题", level=0)
    doc.add_paragraph("第一段。")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "列A"
    table.rows[0].cells[1].text = "列B"
    table.rows[1].cells[0].text = "值1"
    table.rows[1].cells[1].text = "值2"
    doc.add_paragraph("第二段。")
    table2 = doc.add_table(rows=2, cols=2)
    table2.rows[0].cells[0].text = "列C"
    table2.rows[0].cells[1].text = "列D"
    table2.rows[1].cells[0].text = "值3"
    table2.rows[1].cells[1].text = "值4"
    doc.add_paragraph("第三段。")

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def test_docx_tables_keep_original_position():
    result = ingest_file("mixed.docx", _build_mixed_docx())
    assert result.ok is True
    md = result.markdown

    # 段落与表格必须交替出现，表格不能被统一挪到文末
    pos_p1 = md.index("第一段")
    pos_t1 = md.index("列A")
    pos_p2 = md.index("第二段")
    pos_t2 = md.index("列C")
    pos_p3 = md.index("第三段")
    assert pos_p1 < pos_t1 < pos_p2 < pos_t2 < pos_p3

    assert "2 个表格" in result.note


def test_docx_title_style_demotes_headings():
    result = ingest_file("mixed.docx", _build_mixed_docx())
    lines = result.markdown.splitlines()
    title_line = next(line for line in lines if line.startswith("# 文章标题"))
    assert title_line == "# 文章标题"
    # 没有 Heading 段时，标题层级不受影响
    assert "## " not in result.markdown


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #


def test_llm_config_not_configured():
    cfg = LLMConfig()
    assert cfg.configured is False
    assert cfg.masked_key() == "未配置"


def test_llm_config_masked_key():
    cfg = LLMConfig(model_id="m", api_key="sk-1234567890abcdef", base_url="http://x")
    assert cfg.configured is True
    assert "1234" not in cfg.masked_key()
    assert cfg.masked_key().endswith("cdef")


def test_public_dict_has_no_secret():
    cfg = LLMConfig(model_id="m", api_key="sk-secret-value-1234", base_url="http://x")
    payload = cfg.public_dict()
    assert "secret" not in str(payload)
    assert payload["configured"] is True


def test_build_settings_defaults():
    settings = build_settings()
    assert settings.max_research_rounds >= 1
    assert settings.max_reflection_rounds >= 0
    assert settings.db_path.name.endswith(".db")
