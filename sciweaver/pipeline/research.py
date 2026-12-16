"""按研究问题调度工具，保留每次实际查询和原始结果。"""
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from ..agents.selection import questions, select
from ..tools.fulltext import FullTextTool
from typing import Callable, Optional

from ..agents.evidence_agent import EvidenceAgent
from ..agents.terminology import translate_term
from ..agents.types import STATUS_NOT_RUN, STATUS_VERIFIED, EvidenceBundle, ResearchPlan
from ..tools.registry import ToolBox


def plan_terms(phrase):
    """保留专业词与化学名，长关键词清单分组，避免默认要求所有词同时命中。"""
    terms = re.findall(r"[A-Za-z0-9]+(?:[-.,/][A-Za-z0-9]+)*", phrase)
    terms = [w for w in terms if w.upper() not in {"AND", "OR", "NOT"}]
    if not terms:
        return "", ""
    if len(terms) <= 6 and not re.search(r"\bOR\b", phrase):
        return " ".join(terms), re.escape(" ".join(terms))
    groups = re.split(r"\bOR\b", phrase)
    if len(groups) == 1:
        # 维持常见医学多词概念完整；缩写、化学名与余词仍保留。
        concepts = re.findall(
            r"hepatocellular carcinoma|liver cancer|dose response|dietary exposure|"
            r"risk assessment|margin of exposure|systematic review|cohort study|"
            r"hepatitis [BC] virus|food storage|food monitoring|DNA adduct|"
            r"IARC Monographs|occupational exposure|case control|meta analysis|\S+",
            " ".join(terms), re.I)
        groups, chunk = [], []
        for concept in concepts:
            if " " in concept or len(chunk) == 3:
                if chunk:
                    groups.append(" ".join(chunk))
                chunk = []
            if " " in concept:
                groups.append(concept)
            else:
                chunk.append(concept)
        if chunk:
            groups.append(" ".join(chunk))
    else:
        groups = [" ".join(re.findall(r"[a-zA-Z0-9]+(?:[-.,/][a-zA-Z0-9]+)*", g)) for g in groups]
    groups = [g for g in groups if g]
    return " OR ".join(f"({g})" for g in groups), "|".join(map(re.escape, groups))


class DeepResearcher:
    """多轮检索器。"""

    def __init__(self, client, toolbox: ToolBox, *, evidence_agent: Optional[EvidenceAgent] = None) -> None:
        self.client = client
        self.toolbox = toolbox
        self.agent = evidence_agent or EvidenceAgent(client, toolbox)

    def research(
        self,
        topic: str,
        plan: Optional[ResearchPlan] = None,
        *,
        rounds: int = 3,
        min_new: int = 3,
        on_round: Optional[Callable[[int, str], None]] = None,
        depth: str = "",
    ) -> EvidenceBundle:
        translation = translate_term(topic, self.client)
        base = translation.english or topic
        bundle = EvidenceBundle(topic, demo=bool(getattr(self.client, "demo", False)))
        if not translation.ok:
            bundle.failures.append(translation.note)
        seen = set()
        steps = plan.steps if plan else []
        agenda = questions(base)
        for step in steps:
            phrase, pattern = plan_terms(step.query or (step.step if step.step.isascii() else ""))
            if phrase:
                agenda.append((step.purpose or step.step, phrase, pattern))
            elif "剂量" in step.purpose + step.step:
                agenda.append(("剂量与风险", "dose response", r"dose.response"))

        unique = {}
        for row in agenda:
            unique.setdefault(row[1].lower(), row)
        agenda = list(unique.values())

        failures = Counter()
        medical = ("pubmed_search", "europe_pmc_search")

        def fetch(name, query, purpose, tool=None, **kwargs):
            kwargs["deadline"] = {"pubmed_search": 20, "iarc_classification": 15,
                                  "europe_pmc_search": 16}.get(name, 12)
            start = time.monotonic()
            result = (tool.run(query, **kwargs) if tool else self.agent.toolbox.run(name, query, **kwargs))
            hits = result.records if result.ok else []
            state = "失败" if not result.ok else "成功" if hits else "无结果"
            if any(r.get("degraded") for r in hits):
                state = "降级"
            if name == "iarc_classification":
                state += "（官方分类表精确匹配）" if any(r.get("official_classification_verified") for r in hits) else "（官方分类未核实）"
            field = {"pubmed_search": "term", "openalex_search": "search", "crossref_lookup": "doi",
                     "who_gho_lookup": "indicator", "iarc_classification": "列表匹配", "fulltext_fetch": "PMCID"}.get(name, "query")
            detail = re.sub(r"(?i)(api_key|mailto)=[^&\s]+", r"\1=***", result.error or result.detail)
            adapter = tool or self.toolbox.get(name)
            settings = {key: getattr(adapter, key) for key in ("retmax", "page_size", "result_type")
                        if hasattr(adapter, key)}
            message = (f"{name} · {purpose} · 实际 {field}={query} {dict(settings, **kwargs)} · {state} "
                       f"{len(hits)} 条 {time.monotonic()-start:.2f}s {detail}")
            return result.ok, message, [dict(r, search_term=base) for r in hits]

        def report(name, response):
            ok, message, records = response
            bundle.tool_summaries.append(message)
            if not ok:
                bundle.failures.append(message)
            failures[name] = 0 if ok else failures[name] + 1
            if on_round:
                on_round(index, message)
            return records

        def dispatch(jobs):
            # 只有主线程回调和落库；并发完成顺序不能影响候选编号。
            pending = {}
            collected = {}
            with ThreadPoolExecutor(max_workers=4) as pool:
                while jobs or pending:
                    busy = {job[1] for job in pending.values()}
                    for job in jobs[:]:
                        if len(pending) == 4:
                            break
                        order, name, query, label, kwargs = job
                        if name in busy:
                            continue
                        jobs.remove(job)
                        if failures[name] >= 2:
                            if on_round:
                                on_round(index, f"{name} 连续失败，暂停该源：{label}")
                            if name in medical and not kwargs.get("switched"):
                                jobs.append(alternate(job))
                            continue
                        key = name, " ".join(query.lower().split())
                        if key in seen:
                            continue
                        seen.add(key)
                        busy.add(name)
                        args = {k:v for k,v in kwargs.items() if k not in {"switched", "terms"}}
                        pending[pool.submit(fetch, name, query, label, **args)] = job
                    if not pending:
                        continue
                    for future in wait(pending, return_when=FIRST_COMPLETED).done:
                        job = pending.pop(future)
                        order, name, _, _, kwargs = job
                        collected[order] = report(name, future.result())
                        if failures[name] and name in medical and not kwargs.get("switched"):
                            jobs.append(alternate(job))
            for order in sorted(collected):
                bundle.records.extend(collected[order])

        def alternate(job):
            order, name, _, label, options = job
            target = medical[1] if name == medical[0] else medical[0]
            word = options["terms"]
            return order, target, expression(target, word), label + "（换库补查）", {"switched": True}

        def expression(name, word):
            if name == medical[0]:
                return f'"{base}"[Title/Abstract] AND ({word})'
            return f'TITLE_ABS:"{base}" AND TITLE_ABS:({word})'


        for index in range(1, max(1, rounds)+1):
            before = len(seen)
            corpus = select(bundle, 40)
            text = " ".join((r.get("abstract") or r.get("fulltext_excerpt") or "") for r in corpus)
            gaps = [(label, word) for label, word, match in agenda if not re.search(match, text, re.I)]
            if on_round:
                on_round(index, "计划：" + " / ".join(f"{l}={w}" for l,w in gaps))
            jobs = []
            def enqueue(name, query, label, **kwargs):
                jobs.append((len(jobs), name, query, label, kwargs))
            if index == 1:
                enqueue("iarc_classification", base, "身份与官方分类", english_names=[base])
            for label, word in gaps:
                # 保持问题的原始位置，否则上游缺口消失会导致下一轮仍选同一个库。
                pos = next(i for i, entry in enumerate(agenda) if entry[1] == word)
                pubmed = (pos + index) % 2 == 1
                if index > 2:
                    word = f"({word}) AND " + {3:"review", 4:"cohort"}.get(index, "assessment")
                name = "pubmed_search" if pubmed else "europe_pmc_search"
                enqueue(name, expression(name, word), label, terms=word)
            if index == 1:
                if any(re.search("疾病负担|归因死亡|burden", s.step+s.purpose, re.I) for s in steps):
                    enqueue("who_gho_lookup", "OCC_11", "职业致癌物疾病负担（非物质特异）")
                if not depth.startswith("速览"):
                    enqueue("openalex_search", base+" carcinogenicity review", "补充综述")
            dispatch(jobs)
            if len(seen) == before or bundle.demo:
                break
        top = select(bundle, 5)
        doi = next((r["doi"] for r in top if re.fullmatch(r"10\.\d{4,9}/\S+", r.get("doi") or "")), "")
        if doi:
            dispatch([(0, "crossref_lookup", doi, "核对 DOI 元数据", {})])
        epmc = self.toolbox.get("europe_pmc_search")
        if depth.startswith("深入") and getattr(epmc, "client", None):
            for r in top:
                if r.get("pmcid") and r.get("is_open_access"):
                    docs = report("fulltext_fetch", fetch("fulltext_fetch", r["pmcid"], "开放全文定位", FullTextTool(epmc.client)))
                    for section in (docs[0]["sections"] if docs else []):
                        if base.lower() in section["text"].lower():
                            bundle.records.append(dict(r, fulltext_excerpt=section["text"], fulltext_locator=section["locator"]))
                            break
                    break
        bundle.status = STATUS_VERIFIED if bundle.records else STATUS_NOT_RUN
        return bundle
