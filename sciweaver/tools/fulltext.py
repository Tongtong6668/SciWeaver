"""开放获取文献的正文获取与提取。

只用**合法开放**的官方接口：

* Europe PMC 全文 XML（``/rest/{PMCID}/fullTextXML``）——仅对 PMC 开放获取文献有效
* Europe PMC 检索结果的 ``isOpenAccess`` / ``license`` 字段判断可访问性

**不做**的事：不下载无权访问的论文、不绕过知网及其他数据库权限、不把元数据当正文。

提取时保留**章节定位信息**（章节标题 + 段落序号），
让证据卡片能指回原文位置，而不是只留一段无出处的文字。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

from .base import HTTPClient, ToolResult

#: Europe PMC 全文 XML 端点模板
EPMC_FULLTEXT_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"

#: 全文正文单篇上限（字符）。超长只取前若干字符，避免占满内存。
MAX_FULLTEXT_CHARS = 60000


@dataclass
class FullTextSection:
    """全文的一个章节。"""

    title: str
    text: str
    index: int = 0

    @property
    def locator(self) -> str:
        """人类可读的定位标签。"""
        return f"{self.title} · 第 {self.index} 段"


@dataclass
class FullTextDocument:
    """一篇开放获取文献的正文。"""

    pmcid: str = ""
    title: str = ""
    license: str = ""
    sections: List[FullTextSection] = field(default_factory=list)
    ok: bool = False
    error: str = ""

    @property
    def text(self) -> str:
        return "\n\n".join(s.text for s in self.sections if s.text)

    @property
    def char_count(self) -> int:
        return len(self.text)

    def find_paragraphs(self, keyword: str, *, limit: int = 5) -> List[FullTextSection]:
        """按关键词定位段落。

        返回带定位信息的段落，用于证据卡片的"原文支持片段"。
        """
        if not keyword:
            return []
        needle = keyword.strip().lower()
        hits: List[FullTextSection] = []
        for section in self.sections:
            if needle in section.text.lower():
                hits.append(section)
                if len(hits) >= limit:
                    break
        return hits

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pmcid": self.pmcid,
            "title": self.title,
            "license": self.license,
            "ok": self.ok,
            "error": self.error,
            "char_count": self.char_count,
            "sections": [
                {"title": s.title, "index": s.index, "locator": s.locator, "text": s.text}
                for s in self.sections
            ],
        }


def _strip_tags(fragment: str) -> str:
    """把 XML 片段拍成纯文本，保留段落边界。"""
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = (
        text.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&#x2019;", "'")
        .replace("&#x2018;", "'")
        .replace("&#x201C;", '"')
        .replace("&#x201D;", '"')
    )
    return re.sub(r"[ \t]+", " ", text).strip()


def _paragraphs(node: ET.Element) -> List[str]:
    """抽取一个节点下的所有段落文本。"""
    out: List[str] = []
    for para in node.iter("p"):
        text = _strip_tags("".join(para.itertext()))
        if text:
            out.append(text)
    return out


def _walk_sections(node: ET.Element) -> List[FullTextSection]:
    """递归收集章节段落。

    结构：``body > sec > body > p``，且 ``sec`` 可再嵌套 ``sec``（方法、结果小节）。

    这里用**深度优先遍历**而不是 ``findall``——因为子 ``sec`` 位于父 ``sec``
    的 ``body`` 之下（不是 ``sec`` 的直接子元素），用 ``findall("sec")`` 会漏掉；
    而用 ``iter("p")`` 又会把子章节段落重复计入父章节。

    段落编号按**所属标题**分别计数，定位标签才准确。
    """
    sections: List[FullTextSection] = []
    counters: Dict[str, int] = {}

    def walk(container: ET.Element, title: str) -> None:
        for child in list(container):
            if child.tag == "sec":
                title_node = child.find("title")
                sub_title = (
                    _strip_tags("".join(title_node.itertext()))
                    if title_node is not None
                    else title
                )
                body = child.find("body")
                walk(body if body is not None else child, sub_title)
            elif child.tag == "p":
                text = _strip_tags("".join(child.itertext()))
                if not text:
                    continue
                index = counters.get(title, 0) + 1
                counters[title] = index
                sections.append(FullTextSection(title=title, text=text, index=index))

    walk(node, "")
    return sections


class FullTextTool:
    """Europe PMC 开放获取全文获取。"""

    name = "fulltext_fetch"
    source = "Europe PMC 全文"
    description = (
        "按 PMCID 获取开放获取文献的正文（Europe PMC 官方全文 XML 接口）。"
        "只对开放获取（isOpenAccess=Y）的文献有效；非开放获取会明确报错。"
        "返回按章节切分的段落列表，带章节标题定位信息。"
    )

    def __init__(self, client: HTTPClient) -> None:
        self.client = client

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        """``query`` 传 PMCID（如 ``PMC6083519``）。"""
        pmcid = (query or "").strip().upper()
        if not pmcid:
            return ToolResult.failure(self.source, "未提供 PMCID")
        if not pmcid.startswith("PMC"):
            pmcid = f"PMC{pmcid}"

        url = EPMC_FULLTEXT_URL.format(pmcid=pmcid)
        try:
            body = self.client.get_text(url, deadline=kwargs.get("deadline", 90.0))
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"全文获取失败：{exc}")

        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            return ToolResult.failure(self.source, f"全文 XML 解析失败：{exc}")

        doc = parse_fulltext_xml(body, pmcid=pmcid)
        if not doc.ok:
            return ToolResult.failure(self.source, doc.error or "全文为空")
        return ToolResult(
            ok=True,
            content=doc.text[:4000] or "（正文为空）",
            records=[
                {
                    "pmcid": doc.pmcid,
                    "title": doc.title,
                    "license": doc.license,
                    "char_count": doc.char_count,
                    "section_count": len(doc.sections),
                    "sections": [
                        {"title": s.title, "index": s.index, "locator": s.locator, "text": s.text}
                        for s in doc.sections
                    ],
                    "source": self.source,
                }
            ],
            source=self.source,
            http_status=200,
        )


def parse_fulltext_xml(body: str, *, pmcid: str = "") -> FullTextDocument:
    """把 Europe PMC 全文 XML 解析成带章节定位的段落列表。"""
    doc = FullTextDocument(pmcid=pmcid)
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        doc.error = f"XML 解析失败：{exc}"
        return doc

    article_title = root.find(".//article-title")
    if article_title is not None:
        doc.title = _strip_tags("".join(article_title.itertext()))

    license_node = root.find(".//license")
    if license_node is not None:
        lic = _strip_tags("".join(license_node.itertext()))
        # 只取许可标识部分（前 200 字符足够）
        doc.license = lic[:200]

    # 正文在 <body> 下；front（元数据）不作为正文
    body_node = root.find(".//body")
    sections = _walk_sections(body_node) if body_node is not None else []
    if not sections:
        # 退而求其次：整篇拍平（有些文章结构特殊），但只取 body 部分
        if body_node is not None:
            text = _strip_tags("".join(body_node.itertext()))
            paragraphs = [p for p in re.split(r"\n{2,}", text) if p.strip()]
            sections = [
                FullTextSection(title=doc.title or "正文", text=p[:2000], index=i)
                for i, p in enumerate(paragraphs, start=1)
            ]

    if not sections:
        doc.error = "未解析出正文段落"
        return doc

    total = 0
    kept: List[FullTextSection] = []
    for section in sections:
        if total >= MAX_FULLTEXT_CHARS:
            break
        text = section.text[:MAX_FULLTEXT_CHARS - total]
        kept.append(FullTextSection(title=section.title, text=text, index=section.index))
        total += len(text)
    doc.sections = kept
    doc.ok = True
    return doc


def check_open_access(client: HTTPClient, pmcid: str, *, deadline: Optional[float] = None) -> Dict[str, Any]:
    """查某篇文献是否开放获取，以及许可类型。

    判定依据是 Europe PMC 检索结果的官方字段，不用推测。
    """
    pmcid = (pmcid or "").strip().upper()
    if not pmcid:
        return {"ok": False, "error": "未提供 PMCID", "is_open_access": False}

    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    try:
        payload = client.get_json(
            url,
            params={"query": f"PMCID:{pmcid}", "format": "json", "resultType": "core", "pageSize": 1},
            deadline=deadline,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"查询失败：{exc}", "is_open_access": False}

    results = (payload.get("resultList") or {}).get("result") or []
    if not results:
        return {"ok": False, "error": "未找到该文献记录", "is_open_access": False}

    item = results[0]
    is_oa = item.get("isOpenAccess") == "Y"
    return {
        "ok": True,
        "pmcid": item.get("pmcid", pmcid),
        "title": item.get("title", ""),
        "is_open_access": is_oa,
        "in_epmc": item.get("inEPMC") == "Y",
        "in_pmc": item.get("inPMC") == "Y",
        "has_pdf": item.get("hasPDF") == "Y",
        "license": item.get("license", "") or "",
        "doi": item.get("doi", "") or "",
        "pmid": item.get("pmid", "") or "",
        "note": "" if is_oa else "该文献非开放获取，正文不可合法获取",
    }
