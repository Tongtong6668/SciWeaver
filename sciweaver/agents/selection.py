"""可解释的候选合并、相关性与问题覆盖。原始检索记录只读。"""
import re
from .terminology import translate_term


def merge_records(records):
    merged = []
    for raw in records:
        r = dict(raw)
        r["doi"] = re.sub(r"^(?:https?://(?:dx\.)?doi.org/|doi:\s*)", "",
                          str(r.get("doi") or "").strip(), flags=re.I).lower()
        ids = ("doi", "pmid", "pmcid")
        def same(other):
            shared = [k for k in ids if r.get(k) and other.get(k)]
            if shared:
                return all(str(r[k]).lower() == str(other[k]).lower() for k in shared)
            return (r.get("year") and str(r["year"]) == str(other.get("year"))
                    and r.get("title") and r["title"].strip(". ").casefold()
                    == (other.get("title") or "").strip(". ").casefold())
        matches = [v for v in merged if same(v)]
        target = matches[0] if matches else None
        if target is None:
            target = {}
            merged.append(target)
        for other in matches[1:]:
            if any(target.get(k) and other.get(k) and target[k] != other[k] for k in ids):
                continue
            merged.remove(other)
            for key, value in other.items():
                if key == "source":
                    target[key] = " / ".join(filter(None, [target.get(key), value]))
                elif not target.get(key) or (key == "abstract" and len(value or "") > len(target[key])):
                    target[key] = value
        for key, value in r.items():
            if key == "source":
                target[key] = " / ".join(dict.fromkeys(filter(None, [target.get(key), value])))
            elif not target.get(key) or (key in ("authors", "abstract") and len(value or "") > len(target[key])):
                target[key] = value
    return merged


def questions(base):
    human, mechanism = {
        "benzene": ("acute myeloid leukemia", "hematotoxicity"),
        "asbestos": ("mesothelioma", "pulmonary fibrosis"),
    }.get(base.lower(), ("human carcinogenicity", "mechanism"))
    return [
        ("人体致癌证据", human, r"leuk[ae]+mia|myeloid|造血|白血病" if base.lower() == "benzene" else human),
        ("机制与靶器官", mechanism, mechanism + r"|mechanis|hematopoie|genotox"),
        ("职业暴露来源与途径", "occupational exposure", r"occupational|workers|inhalation"),
        ("普通人群实际风险", "environmental exposure", r"general population|ambient|environmental exposure"),
        ("防护与干预", "exposure prevention", r"prevention|protective measures|exposure control"),
    ]


def select(bundle, limit):
    base = next((r["search_term"] for r in bundle.records if r.get("search_term")), None) or translate_term(bundle.topic).english or bundle.topic
    candidates = []
    for r in merge_records(bundle.records):
        title = r.get("title") or ""
        if not title.strip() or r.get("is_retracted") or r.get("is_demo"):
            continue
        content = r.get("official_excerpt") or (r.get("fulltext_excerpt") if r.get("fulltext_locator") else "") or r.get("abstract") or ""
        if not content and not bundle.demo and r.get("source"):
            continue
        term = r"(?<![a-z])" + re.escape(r.get("search_term") or base) + r"(?![a-z])"
        direct = re.search(term, title, re.I)
        if not direct and (r.get("source") or r.get("search_term") or len(title.split()) > 2):
            if len(re.findall(term, content, re.I)) < 2:
                continue
        if re.search(r"retracted|retraction|erratum|correction:|industry funding|relationships? to industry",
                     title + " " + str(r.get("pub_type")), re.I):
            continue
        if re.search(r"mixtures?|co-exposure|toluene.*xylene", title, re.I) and not re.search(
                r"independent|adjusted for|separately", content, re.I):
            continue
        text = title + " " + content
        score = (5 if direct else 0) - (0 if content else 30)
        score += 3 * bool(re.search("cohort|meta-analysis|systematic review|workers|case.control", text, re.I))
        score -= 2 * bool(re.search("mice|in vitro|rat model|confounding", title, re.I))
        score -= 6 * bool(re.search("preprint", str(r.get("doi")) + str(r.get("pub_type")) + str(r.get("doc_type")), re.I))
        score -= 2 * bool(r.get("degraded"))
        if r.get("official_classification_verified") and not r.get("degraded"):
            score += 20
        facets = {label for label, _, pattern in questions(base) if re.search(pattern, text, re.I)}
        if base.lower() == "benzene":
            score += 6 * bool(re.search(r"leuk[ae]+mia|hematotoxic|hematopoie|myeloid", text, re.I))
            score -= 4 * bool(re.search("lung cancer|skin cancer", title, re.I))
        candidates.append((score, facets, r))
    selected, covered = [], set()
    while candidates and len(selected) < limit:
        best = max(candidates, key=lambda item: item[0] + 3 * len(item[1] - covered))
        candidates.remove(best)
        covered.update(best[1])
        selected.append(best[2])
    return selected
