"""文献与权威数据检索工具。

每个工具的端点均为公开官方接口。工具在网络不可达时返回明确错误，
**绝不返回伪造记录**。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .base import HTTPClient, ToolResult

# --------------------------------------------------------------------------- #
# Europe PMC（生物医学文献全文检索）—— 实测可达
# --------------------------------------------------------------------------- #

EPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


class EuropePMCTool:
    """Europe PMC 文献检索（覆盖 PubMed 与 PMC 记录）。"""

    name = "europe_pmc_search"
    source = "Europe PMC"
    description = (
        "检索生物医学文献数据库 Europe PMC（收录 PubMed/PMC 记录）。"
        "输入形如 'asbestos mesothelioma' 的检索式，返回标题、作者、期刊、年份、DOI、PMID 与摘要。"
        "适合查找流行病学研究、系统综述与机制研究。"
    )

    def __init__(self, client: HTTPClient, *, page_size: int = 8, result_type: str = "core") -> None:
        self.client = client
        self.page_size = page_size
        #: ``core`` 带摘要（证据整理需要），``lite`` 轻量得多（探可用性时用）
        self.result_type = result_type

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        query = (query or "").strip()
        if not query:
            return ToolResult.failure(self.source, "检索式为空")
        params = {
            "query": query,
            "format": "json",
            "pageSize": self.page_size,
            "resultType": kwargs.get("result_type") or self.result_type,
        }
        try:
            payload = self.client.get_json(
                EPMC_SEARCH_URL, params=params, deadline=kwargs.get("deadline")
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"请求失败：{exc}")

        results = (payload.get("resultList") or {}).get("result") or []
        records: List[Dict[str, Any]] = []
        for item in results:
            journal_info = item.get("journalInfo") or {}
            journal = (journal_info.get("journal") or {}).get("title") or ""
            year = journal_info.get("yearOfPublication") or item.get("pubYear") or ""
            doi = item.get("doi") or ""
            pmid = item.get("pmid") or ""
            pmcid = item.get("pmcid") or ""
            url = (f"https://doi.org/{doi}" if doi else "") or (
                f"https://europepmc.org/article/MED/{pmid}" if pmid else ""
            )
            if not url and pmcid:
                url = f"https://europepmc.org/article/PMC/{pmcid}"
            records.append(
                {
                    "title": item.get("title") or "",
                    "authors": item.get("authorString") or "",
                    "journal": journal,
                    "year": str(year),
                    "doi": doi,
                    "pmid": pmid,
                    "pmcid": pmcid,
                    "is_open_access": item.get("isOpenAccess") == "Y",
                    "license": item.get("license") or "",
                    "url": url,
                    "pub_type": "; ".join(
                        (item.get("pubTypeList") or {}).get("pubType") or []
                    ),
                    "abstract": _clean(item.get("abstractText") or ""),
                    "source": self.source,
                }
            )
        content = (
            "\n".join(
                f"[{i}] {r['title']} | {r['authors']} | {r['journal']} {r['year']} "
                f"| DOI:{r['doi']} PMID:{r['pmid']}\n摘要: {r['abstract'][:400]}"
                for i, r in enumerate(records, start=1)
            )
            or "（无匹配记录）"
        )
        return ToolResult(
            ok=True,
            content=content,
            records=records,
            source=self.source,
            http_status=200,
        )


# --------------------------------------------------------------------------- #
# OpenAlex（开放学术元数据，含撤稿标记）—— 实测可达
# --------------------------------------------------------------------------- #

OPENALEX_WORKS_URL = "https://api.openalex.org/works"


class OpenAlexTool:
    """OpenAlex 文献检索。特色字段：``is_retracted``（撤稿标记）、被引数。"""

    name = "openalex_search"
    source = "OpenAlex"
    description = (
        "检索 OpenAlex 开放学术数据库。返回标题、作者、期刊、年份、DOI、摘要与被引数，"
        "并标记是否属于撤稿论文（is_retracted）。适合补充综述性证据与高被引文献。"
    )

    def __init__(
        self,
        client: HTTPClient,
        *,
        per_page: int = 8,
        mailto: str = "",
    ) -> None:
        self.client = client
        self.per_page = per_page
        #: OpenAlex 匿名请求共享出口 IP 的每日额度，加上 mailto 可进入 polite pool
        self.mailto = mailto

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        query = (query or "").strip()
        if not query:
            return ToolResult.failure(self.source, "检索式为空")
        params: Dict[str, Any] = {
            "search": query,
            "per-page": self.per_page,
            "select": (
                "id,doi,title,publication_year,type,is_retracted,cited_by_count,"
                "authorships,primary_location,abstract_inverted_index"
            ),
        }
        if self.mailto:
            params["mailto"] = self.mailto
        try:
            payload = self.client.get_json(
                OPENALEX_WORKS_URL, params=params, deadline=kwargs.get("deadline")
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"请求失败：{exc}")

        records: List[Dict[str, Any]] = []
        for item in payload.get("results") or []:
            location = item.get("primary_location") or {}
            journal = ((location.get("source") or {}) or {}).get("display_name") or ""
            authors = "; ".join(
                (
                    ((a.get("author") or {}).get("display_name") or "")
                    for a in (item.get("authorships") or [])[:8]
                )
            )
            doi = (item.get("doi") or "").replace("https://doi.org/", "")
            records.append(
                {
                    "title": item.get("title") or "",
                    "authors": authors,
                    "journal": journal,
                    "year": str(item.get("publication_year") or ""),
                    "doi": doi,
                    "url": item.get("doi") or item.get("id") or "",
                    "cited_by": item.get("cited_by_count"),
                    "is_retracted": bool(item.get("is_retracted")),
                    "doc_type": item.get("type") or "",
                    "abstract": _inverted_to_text(item.get("abstract_inverted_index")),
                    "source": self.source,
                }
            )
        content = (
            "\n".join(
                f"[{i}] {r['title']} | {r['authors']} | {r['journal']} {r['year']} "
                f"| DOI:{r['doi']} | 被引:{r['cited_by']}"
                f"{' | 已撤稿' if r['is_retracted'] else ''}\n摘要: {r['abstract'][:400]}"
                for i, r in enumerate(records, start=1)
            )
            or "（无匹配记录）"
        )
        return ToolResult(ok=True, content=content, records=records, source=self.source)


# --------------------------------------------------------------------------- #
# Crossref（DOI 元数据核验）—— 实测可达
# --------------------------------------------------------------------------- #


class CrossrefTool:
    """Crossref DOI 检索与**参考文献真实性核验**。

    用于「核查参考文献」环节：给定标题或 DOI，返回是否存在该文献。
    """

    name = "crossref_lookup"
    source = "Crossref"
    description = (
        "按标题或 DOI 查询 Crossref DOI 元数据。用于核验参考文献是否真实存在"
        "（返回 DOI、作者、期刊、年份、文献类型），也用于补全缺失的出版信息。"
    )

    def __init__(self, client: HTTPClient, *, rows: int = 5) -> None:
        self.client = client
        self.rows = rows

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        query = (query or "").strip()
        if not query:
            return ToolResult.failure(self.source, "查询串为空")

        if query.lower().startswith("10."):
            params: Dict[str, Any] = {}
            url = f"https://api.crossref.org/works/{query}"
        else:
            params = {
                "query.bibliographic": query,
                "rows": self.rows,
                "select": "DOI,title,author,issued,container-title,type,URL",
            }
            url = "https://api.crossref.org/works"

        try:
            payload = self.client.get_json(
                url, params=params, deadline=kwargs.get("deadline")
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"请求失败：{exc}")

        items = payload.get("message") if isinstance(payload, dict) else None
        if isinstance(items, dict) and "items" in items:
            items = items["items"]
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            items = []

        records: List[Dict[str, Any]] = []
        for item in items:
            title = (item.get("title") or [""])[0] if item.get("title") else ""
            authors = "; ".join(
                " ".join(filter(None, [a.get("given"), a.get("family")])).strip()
                for a in (item.get("author") or [])[:8]
            )
            issued = item.get("issued") or {}
            parts = (issued.get("date-parts") or [[""]])[0]
            # Crossref 的 date-parts 可能是 [null]，直接 str() 会得到字符串 "None"
            year = str(parts[0]) if parts and parts[0] else ""
            journal = (item.get("container-title") or [""])[0] if item.get("container-title") else ""
            records.append(
                {
                    "title": title,
                    "authors": authors,
                    "journal": journal,
                    "year": year,
                    "doi": item.get("DOI") or "",
                    "url": item.get("URL") or "",
                    "doc_type": item.get("type") or "",
                    "source": self.source,
                }
            )
        content = (
            "\n".join(
                f"[{i}] {r['title']} | {r['authors']} | {r['journal']} {r['year']} "
                f"| DOI:{r['doi']} | 类型:{r['doc_type']}"
                for i, r in enumerate(records, start=1)
            )
            or "（未找到匹配的 DOI 记录）"
        )
        return ToolResult(ok=True, content=content, records=records, source=self.source)


# --------------------------------------------------------------------------- #
# WHO GHO（全球卫生观察站）—— 实测可达
# --------------------------------------------------------------------------- #

GHO_API = "https://ghoapi.azureedge.net/api"

#: 与职业致癌物归因负担相关的指标（危害→风险的定量桥梁）
GHO_OCCUPATIONAL_INDICATORS = {
    "OCC_9": "职业致癌物归因死亡数",
    "OCC_10": "职业致癌物归因 DALY（千人年）",
    "OCC_11": "职业致癌物归因死亡率（每 10 万人）",
    "OCC_12": "职业致癌物归因 DALY 率（每 10 万人）",
}


class WhoGhoTool:
    """WHO 全球卫生观察站（OData）数据。

    用途：提供「危害识别」之外的**暴露与风险**量级证据，例如职业致癌物
    归因死亡数与 DALY，使文章能够区分"物质有多毒"和"实际造成了多少疾病负担"。
    """

    name = "who_gho_lookup"
    source = "WHO GHO"
    description = (
        "查询 WHO 全球卫生观察站（GHO）指标数据，重点为职业致癌物归因负担"
        "（OCC_9 死亡数 / OCC_10 DALY / OCC_11 死亡率 / OCC_12 DALY 率），"
        "按 WHO 区域与年份给出。用于说明实际暴露造成的疾病负担量级。"
    )

    def __init__(self, client: HTTPClient) -> None:
        self.client = client
        self._region_cache: Optional[Dict[str, str]] = None

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        indicator = (query or "").strip().upper()
        if indicator not in GHO_OCCUPATIONAL_INDICATORS:
            indicator = "OCC_11"
        label = GHO_OCCUPATIONAL_INDICATORS[indicator]

        try:
            payload = self.client.get_json(
                f"{GHO_API}/{indicator}",
                params={"$orderby": "TimeDim desc"},
                deadline=kwargs.get("deadline"),
            )
            values = payload.get("value") or []
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"请求失败：{exc}")

        # 该指标不含 Dim1 维度，按最新年份取数
        years = [int(row.get("TimeDim") or 0) for row in values if row.get("TimeDim")]
        latest = max(years) if years else None
        rows = [row for row in values if int(row.get("TimeDim") or 0) == latest]

        region_names = self._region_names()
        records: List[Dict[str, Any]] = []
        for row in rows:
            region = row.get("SpatialDim") or ""
            records.append(
                {
                    "title": f"{label}（{region_names.get(region, region)}，{row.get('TimeDim')}）",
                    "classification": label,
                    "region": region_names.get(region, region),
                    "year": str(row.get("TimeDim") or ""),
                    "numeric_value": row.get("NumericValue"),
                    "low_value": row.get("Low"),
                    "high_value": row.get("High"),
                    "url": "https://www.who.int/data/gho",
                    "source": self.source,
                }
            )
        content = (
            "\n".join(
                f"[{i}] {r['title']} | 数值:{r['numeric_value']}"
                for i, r in enumerate(records, start=1)
            )
            or f"（{label} 暂无数据）"
        )
        return ToolResult(ok=True, content=content, records=records, source=self.source)

    def _region_names(self) -> Dict[str, str]:
        """WHO 区域代码 → 名称。拉取失败时退化为代码本身。

        GHO 的区域取值形如 ``WHO_LMI_AFR``，维度字典里的键是 ``AFR``，
        两者通过剥掉 ``WHO_LMI_`` 前缀对应。
        """
        if self._region_cache is not None:
            return self._region_cache
        try:
            payload = self.client.get_json(
                f"{GHO_API}/Dimension/REGION/DimensionValues", deadline=15.0
            )
        except Exception:  # noqa: BLE001
            self._region_cache = {}
            return self._region_cache
        mapping: Dict[str, str] = {}
        for row in payload.get("value") or []:
            code = row.get("Code") or row.get("DimensionValue")
            title = row.get("Title") or code
            if not code:
                continue
            mapping[code] = title
            mapping[f"WHO_LMI_{code}"] = title
        self._region_cache = mapping
        return mapping


# --------------------------------------------------------------------------- #
# PubMed E-utilities —— 官方接口，本机网络不可达
# --------------------------------------------------------------------------- #

EUTILS_SEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EUTILS_SUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"


class PubMedTool:
    """PubMed E-utilities 检索。

    接口按 NCBI 官方文档实现（esearch + esummary）。若运行环境无法访问
    ``eutils.ncbi.nlm.nih.gov``（部分国内网络会受限），工具会返回明确错误，
    由编排层自动降级到 Europe PMC / OpenAlex。
    """

    name = "pubmed_search"
    source = "PubMed"
    description = (
        "检索 PubMed 数据库（NCBI E-utilities）。返回标题、作者、期刊、年份、PMID。"
        "若本机网络无法访问 NCBI，将返回失败并提示改用 Europe PMC。"
    )

    def __init__(self, client: HTTPClient, *, api_key: str = "", retmax: int = 8) -> None:
        self.client = client
        self.api_key = api_key
        self.retmax = retmax

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        query = (query or "").strip()
        if not query:
            return ToolResult.failure(self.source, "检索式为空")
        params: Dict[str, Any] = {
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": self.retmax,
        }
        import time
        end = time.monotonic() + (kwargs.get("deadline") or 50)
        if self.api_key:
            params["api_key"] = self.api_key
        try:
            payload = self.client.get_json(
                EUTILS_SEARCH, params=params, deadline=kwargs.get("deadline")
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(
                self.source,
                f"无法访问 NCBI E-utilities（{exc}）。请改用 Europe PMC 或 OpenAlex 工具。",
            )

        ids = ((payload.get("esearchresult") or {}).get("idlist")) or []
        if not ids:
            return ToolResult(ok=True, content="（无匹配记录）", records=[], source=self.source)

        summary_params: Dict[str, Any] = {"db": "pubmed", "retmode": "json", "id": ",".join(ids)}
        if self.api_key:
            summary_params["api_key"] = self.api_key
        try:
            summary = self.client.get_json(EUTILS_SUMMARY, params=summary_params, deadline=min(12, end-time.monotonic()))
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure(self.source, f"esummary 请求失败：{exc}")

        import xml.etree.ElementTree as ET
        abstracts = {}
        detail = "ESummary/EFetch PMID=" + ",".join(ids)
        try:
            xml = self.client.get_text(EUTILS_SEARCH.replace("esearch", "efetch"),
                                       params={**summary_params, "retmode": "xml"}, deadline=min(12, end-time.monotonic()))
            for article in ET.fromstring(xml).findall(".//MedlineCitation"):
                abstracts[article.findtext("PMID")] = " ".join(
                    "".join(node.itertext()) for node in article.findall("./Article/Abstract/AbstractText"))
        except Exception as exc:
            detail += " 摘要降级 " + type(exc).__name__
        result = summary.get("result") or {}
        records: List[Dict[str, Any]] = []
        for pmid in ids:
            item = result.get(pmid) or {}
            authors = "; ".join(a.get("name", "") for a in (item.get("authors") or []))
            records.append(
                {
                    "title": item.get("title") or "",
                    "abstract": abstracts.get(pmid, ""),
                    "pmcid": next((x.get("value") for x in item.get("articleids", []) if x.get("idtype") == "pmc"), ""),
                    "pub_type": "; ".join(item.get("pubtype") or []),
                    "authors": authors,
                    "journal": item.get("fulljournalname") or item.get("source") or "",
                    "year": str(item.get("pubdate") or "")[:4],
                    "pmid": pmid,
                    "doi": "; ".join(
                        a.get("value", "") for a in (item.get("articleids") or []) if a.get("idtype") == "doi"
                    ),
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    "source": self.source,
                }
            )
        content = "\n".join(
            f"[{i}] {r['title']} | {r['authors']} | {r['journal']} {r['year']} | PMID:{r['pmid']}"
            for i, r in enumerate(records, start=1)
        )
        return ToolResult(ok=True, content=content, records=records, source=self.source, detail=detail)


# --------------------------------------------------------------------------- #
# IARC —— 官网本机不可达，改走 Europe PMC 中的 IARC 出版物
# --------------------------------------------------------------------------- #

IARC_LIST_URL = "https://monographs.iarc.who.int/list/"


class IarcTool:
    """IARC 致癌性分类检索。

    优先尝试抓取 IARC Monographs 官方列表页（``monographs.iarc.who.int``）。
    若该域名在当前网络不可达，则降级为在 Europe PMC 中检索 IARC 相关出版物，
    并在返回内容中**明确标注**降级路径，避免把替代来源说成官方分类结论。
    """

    name = "iarc_classification"
    source = "IARC"
    description = (
        "查询 IARC（国际癌症研究机构）对某物质的致癌性分类与证据等级。"
        "首选 IARC Monographs 官方列表；官方站点不可达时改用 Europe PMC "
        "检索 IARC 出版物并明确标注降级。"
    )

    def __init__(self, client: HTTPClient, epmc: Optional[EuropePMCTool] = None) -> None:
        self.client = client
        # 降级检索只判断「有没有 IARC 相关出版物」，不需要摘要 → 用 lite 且少取几条，
        # EBI 的 lite 查询通常 2~7 秒，core 要 10~13 秒，差一个量级
        self.epmc = epmc or EuropePMCTool(client, page_size=5, result_type="lite")
        # 官方站点常被墙，用短超时少重试，避免一次调用拖垮整轮检索
        self._probe_client = HTTPClient(timeout=8, retries=1, user_agent=client.user_agent)

    def run(self, query: str, **kwargs: Any) -> ToolResult:
        agent = (query or "").strip()
        if not agent:
            return ToolResult.failure(self.source, "物质名称为空")

        # IARC 官方列表页是英文的：中文名匹配不到，必须用英文名（可多个）
        names: List[str] = []
        for candidate in list(kwargs.get("english_names") or []) + [agent]:
            candidate = (candidate or "").strip()
            if candidate and candidate not in names:
                names.append(candidate)
        primary = names[0] if names else agent

        official_error = "未匹配官方分类行"
        # 1) 官方列表页（短时限：官方站点常被墙，不值得为它等太久）
        try:
            html = self._probe_client.get_text(IARC_LIST_URL, deadline=5.0)
            for name in names:
                row = _official_row(html, name)
                if row:
                    return ToolResult(ok=True, source=self.source, content=row["official_excerpt"], records=[row])
                hit = _match_iarc_entry(html, name)
                if hit:
                    return ToolResult(
                        ok=True,
                        content=hit,
                        records=[{"title": hit, "source": self.source, "url": IARC_LIST_URL}],
                        source=self.source,
                    )
        except Exception as exc:  # noqa: BLE001
            official_error = f"IARC 官网不可达（{type(exc).__name__}）"

        # 2) 降级：Europe PMC 检索 IARC 出版物。
        candidate = f"{primary} AND IARC"
        fallback = self.epmc.run(candidate, deadline=10, result_type="lite")
        detail = f"{official_error} / Europe PMC lite query={candidate} "
        detail += f"命中{len(fallback.records)}" if fallback.ok else "失败"
        relevant = [r for r in fallback.records if _looks_like_iarc(r)] if fallback.ok else []
        if relevant:
            content = (
                "【降级说明】IARC 官方分类未核实，以下为 Europe PMC 中检索到的 "
                "IARC 相关出版物，不等同于 IARC 官方分类结论，需人工到 IARC Monographs 核实。\n"
                + "\n".join(
                    f"[{i}] {r.get('title', '')} | {r.get('journal', '')} {r.get('year', '')} "
                    f"| DOI:{r.get('doi', '')}"
                    for i, r in enumerate(relevant[:8], start=1)
                )
            )
            records = [
                {**r, "source": f"{self.source}(降级:Europe PMC)", "degraded": True}
                for r in relevant[:8]
            ]
            return ToolResult(
                ok=True,
                content=content,
                detail=detail,
                records=records,
                source=f"{self.source}(降级)",
            )

        return ToolResult.failure(
            self.source,
            detail + " IARC 官方未核实。"
            "该物质的 IARC 分类状态目前为【未运行】，请人工核实。",
        )


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _inverted_to_text(inverted: Optional[Dict[str, List[int]]]) -> str:
    """OpenAlex 用倒排索引存摘要，这里还原成正文。"""
    if not inverted:
        return ""
    positions: List[tuple[int, str]] = []
    for word, idxs in inverted.items():
        for idx in idxs:
            positions.append((idx, word))
    positions.sort(key=lambda x: x[0])
    return " ".join(word for _, word in positions)


def _looks_like_iarc(record: Dict[str, Any]) -> bool:
    """判断一条记录是否与 IARC 有关。

    检索式本身往往已经带了 IARC，EPMC 返回的标题不一定带 "IARC" 字样
    （例如 "IARC Monographs" 出版、期刊名不含 IARC 的文章），因此除了
    字面匹配，也认「IARC 专著」与 WHO 癌症机构出处的痕迹。
    """
    blob = " ".join(
        str(record.get(key) or "")
        for key in ("title", "journal", "abstract", "pub_type", "source")
    ).lower()
    if "iarc" in blob:
        return True
    if "monograph" in blob and ("iarc" in blob or "who" in blob):
        return True
    return False


def _official_row(html, name):
    """仅接受官方列表明确列名与精确物质名。动态页面、歧义行一律待核。"""
    from bs4 import BeautifulSoup
    rows = []
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        headers = []
        for tr in table.find_all("tr"):
            if tr.find_all("th"):
                headers = [th.get_text(" ", strip=True).lower() for th in tr.find_all("th")]
                continue
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cells) != len(headers):
                continue
            fields = dict(zip(headers, cells))
            group = fields.get("group", "").upper()
            if fields.get("agent", "").casefold() == name.casefold() and group in ("1","2A","2B","3"):
                rows.append(dict(title="IARC Monographs: " + name, source="IARC",
                                 url=IARC_LIST_URL, official_classification_verified=True,
                                 classification=group, official_excerpt=" | ".join(cells),
                                 pub_type="官方分类表，仅支持该物质分组"))
    return rows[0] if len(rows) == 1 else None


def _match_iarc_entry(html: str, agent: str) -> str:
    """在 IARC 列表页 HTML 中查找该物质所在的条目行。"""
    if not html:
        return ""
    text = re.sub(r"<[^>]+>", "\n", html)
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    needle = agent.lower()
    for idx, line in enumerate(lines):
        if needle == line.lower():
            window = " | ".join(lines[idx : idx + 4])
            return f"IARC 列表条目：{window}"
    return ""
