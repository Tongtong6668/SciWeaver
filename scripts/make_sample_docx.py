"""生成一个用于测试 Word 导入的 .docx（段落与表格交错）。

不是 pytest fixture，而是独立脚本，方便手工验证：
    python scripts/make_sample_docx.py data/sample_导入测试.docx
"""

from __future__ import annotations

import sys
from pathlib import Path


def build() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading("石棉：危害与风险", level=0)
    doc.add_paragraph("石棉是一组天然存在的纤维状硅酸盐矿物。")

    doc.add_heading("一、它是什么", level=1)
    doc.add_paragraph("石棉包括温石棉、蓝石棉和铁石棉三类。")

    doc.add_heading("表 1 三类石棉的基本性质", level=2)
    table = doc.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    data = [
        ["种类", "主要用途", "纤维长度"],
        ["温石棉", "绝缘、建材", "短"],
        ["蓝石棉", "绝缘", "长"],
    ]
    for row_idx, row in enumerate(data):
        for col_idx, text in enumerate(row):
            table.rows[row_idx].cells[col_idx].text = text

    doc.add_heading("二、权威机构怎么定性", level=1)
    para = doc.add_paragraph()
    para.add_run("国际癌症研究机构（IARC）").bold = True
    para.add_run("将所有形式的石棉列为 1 类致癌物。")

    doc.add_paragraph("风险取决于暴露剂量与途径。", style="List Bullet")
    doc.add_paragraph("石棉肺主要见于高浓度职业暴露。", style="List Bullet")

    doc.add_heading("表 2 主要健康效应", level=2)
    table2 = doc.add_table(rows=3, cols=2)
    table2.style = "Table Grid"
    for row_idx, row in enumerate(
        [["健康效应", "潜伏期"], ["石棉肺", "10-30 年"], ["间皮瘤", "20-40 年"]]
    ):
        for col_idx, text in enumerate(row):
            table2.rows[row_idx].cells[col_idx].text = text

    doc.add_paragraph("本文参考资料见 IARC Monographs Volume 100C。")

    import io

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def main() -> int:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "data/sample_导入测试.docx")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(build())
    print(f"已生成 {target}（{target.stat().st_size} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
