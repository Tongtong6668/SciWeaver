"""中文物质名 → 英文检索词的术语层。

**为什么必须存在**：Europe PMC / PubMed / OpenAlex / Crossref 全是英文库，
IARC 官方列表页也是英文。用中文名直接检索的结果是「0 命中」，而且不会报错——
工具会返回「无匹配记录」，看上去像「这个物质没有文献」，实际是**检索词错了**。
这类静默失败比报错更危险，所以这里把翻译做成显式的一层：

* 命中内置词典 → 状态【已运行】，附来源与同义词；
* 模型可用（真实模式）→ 交给模型翻译，状态【已运行】，标注来源为模型；
* 都没有 → 状态【未运行】，并明确写「英文库可能检索不到」，绝不假装翻译成功。

内置词典覆盖 WHO/IARC 1 类致癌物与常见职业致癌物，以及它们的常见中文别名。
词典之外的名字靠模型补齐，模型也不可用时如实标【未运行】。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..agents.types import STATUS_NOT_RUN, STATUS_VERIFIED

# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #


@dataclass
class TermInfo:
    """一个物质的英文信息。"""

    english: str
    synonyms: List[str] = field(default_factory=list)
    cas: str = ""
    note: str = ""


@dataclass
class TermTranslation:
    """翻译结果（含执行状态标注）。"""

    original: str
    english: str = ""
    synonyms: List[str] = field(default_factory=list)
    cas: str = ""
    source: str = "none"  # dictionary / model / none
    status: str = STATUS_NOT_RUN
    note: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.english)

    @property
    def all_names(self) -> List[str]:
        """英文主名 + 同义词（去重、保持顺序）。"""
        names: List[str] = []
        for name in [self.english, *self.synonyms]:
            name = (name or "").strip()
            if name and name not in names:
                names.append(name)
        return names

    def to_dict(self) -> Dict[str, Any]:
        return {
            "original": self.original,
            "english": self.english,
            "synonyms": list(self.synonyms),
            "cas": self.cas,
            "source": self.source,
            "status": self.status,
            "note": self.note,
        }


# --------------------------------------------------------------------------- #
# 内置词典
# --------------------------------------------------------------------------- #

#: 中文名（含常见别名）→ 英文信息
CARCINOGEN_TERMS: Dict[str, TermInfo] = {}


def _add(chinese: str, english: str, synonyms: List[str], cas: str = "", note: str = "") -> None:
    CARCINOGEN_TERMS[chinese] = TermInfo(
        english=english, synonyms=list(synonyms), cas=cas, note=note
    )


# —— IARC 1 类 / 常见职业致癌物 ——
_add("石棉", "asbestos", ["chrysotile", "amosite", "crocidolite", "asbestos fibers"], "1332-21-8")
_add("石棉粉尘", "asbestos", ["asbestos dust"], "1332-21-8")
_add("温石棉", "chrysotile", ["chrysotile asbestos"], "")
_add("蓝石棉", "crocidolite", ["blue asbestos"], "")
_add("苯", "benzene", ["benzol"], "71-43-2")
_add("甲醛", "formaldehyde", ["methanal"], "50-00-0")
_add("酒精", "ethanol", ["alcohol", "alcoholic beverages", "ethanol in alcoholic beverages"], "64-17-5")
_add("乙醇", "ethanol", ["alcohol", "alcoholic beverages"], "64-17-5")
_add("烟草", "tobacco", ["tobacco smoking", "cigarette smoking", "tobacco smoke"], "")
_add("吸烟", "cigarette smoking", ["tobacco smoking", "smoking"], "")
_add("香烟", "cigarette", ["cigarette smoking"], "")
_add("槟榔", "areca nut", ["betel nut", "betel quid", "areca catechu"], "")
_add("黄曲霉毒素", "aflatoxin", ["aflatoxin B1", "aflatoxins"], "")
_add("黄曲霉素", "aflatoxin", ["aflatoxin B1"], "")
_add("苯并芘", "benzo[a]pyrene", ["benz[a]pyrene", "BaP"], "50-32-8")
_add("多环芳烃", "polycyclic aromatic hydrocarbons", ["PAHs", "PAH"], "")
_add("亚硝胺", "nitrosamine", ["N-nitroso compounds", "nitrosamines"], "")
_add("亚硝酸盐", "nitrite", ["nitrites", "nitrates and nitrites"], "")
_add("镉", "cadmium", ["cadmium compounds", "cadmium sulfide"], "7440-43-9")
_add("铬", "chromium", ["chromium compounds", "hexavalent chromium", "chromium VI"], "7440-47-3")
_add("六价铬", "hexavalent chromium", ["chromium(VI)", "Cr(VI)"], "")
_add("镍", "nickel", ["nickel compounds", "nickel sulfide"], "7440-02-0")
_add("砷", "arsenic", ["arsenic trioxide", "inorganic arsenic", "arsenical pesticides"], "7440-38-2")
_add("无机砷", "inorganic arsenic", ["arsenic"], "")
_add("铍", "beryllium", ["beryllium compounds", "beryllium oxide"], "7440-41-7")
_add("锑", "antimony", ["antimony compounds", "antimony trioxide"], "7440-36-0")
_add("钴", "cobalt", ["cobalt compounds"], "7440-48-4")
_add("锰", "manganese", ["manganese compounds"], "7439-96-5")
_add("钡", "barium", ["barium compounds"], "7440-39-3")
_add("煤焦油", "coal tar", ["coal tar pitch"], "8008-20-6")
_add("煤沥青", "coal tar pitch", ["coal tar"], "")
_add("煤烟", "soot", ["soot exposure"], "")
_add("矿物油", "mineral oil", ["mineral oils"], "8012-95-1")
_add("柴油尾气", "diesel exhaust", ["diesel engine exhaust", "diesel particulate matter", "DPM"], "")
_add("柴油废气", "diesel exhaust", ["diesel engine exhaust"], "")
_add("汽油", "gasoline", ["gasoline engine exhaust", "benzene"], "")
_add("木尘", "wood dust", ["wood dusts"], "")
_add("皮革尘", "leather dust", ["leather dusts"], "")
_add("皮革鞣制", "leather tanning", ["leather industry"], "")
_add("硫酸雾", "sulfuric acid mist", ["sulphuric acid mist"], "")
_add("硫酸盐雾", "sulfate aerosol", ["sulphate aerosol"], "")
_add("硬质合金粉尘", "hard metal dust", ["cobalt and tungsten carbide"], "")
_add("铝电解烟气", "aluminium smelting fumes", ["aluminum smelting fumes"], "")
_add("焦炉逸散物", "coke oven emissions", ["coke-oven emissions"], "")
_add("四氯化碳", "carbon tetrachloride", ["tetrachloromethane"], "56-23-5")
_add("三氯乙烯", "trichloroethylene", ["trichloroethene", "TCE"], "79-01-6")
_add("四氯乙烯", "tetrachloroethylene", ["perchloroethylene", "PCE"], "127-18-4")
_add("二氯苯", "dichlorobenzene", ["1,4-dichlorobenzene", "paradichlorobenzene"], "95-50-1")
_add("1,3-丁二烯", "1,3-butadiene", ["butadiene"], "106-99-0")
_add("苯胺", "aniline", ["aniline dyes"], "62-53-3")
_add("联苯胺", "benzidine", ["3,3'-dichlorobenzidine"], "92-87-5")
_add("氯乙烯", "vinyl chloride", ["chloroethene"], "75-01-4")
_add("氯气", "chlorine gas", ["chlorine"], "7782-50-5")
_add("氨", "ammonia", ["ammonia"], "7664-41-7")
_add("邻苯二甲酸酐", "phthalic anhydride", ["phthalic acid anhydride"], "85-44-9")
_add("多氯联苯", "polychlorinated biphenyls", ["PCBs", "polychlorinated biphenyl"], "1336-36-3")
_add("二噁英", "dioxin", ["2,3,7,8-tetrachlorodibenzo-p-dioxin", "TCDD"], "1746-01-6")
_add("呋喃", "furan", ["furan compounds"], "")
_add("丙烯酰胺", "acrylamide", ["acrylamide compounds"], "79-06-1")
_add("马兜铃酸", "aristolochic acid", ["aristolochic acids"], "")
_add("幽门螺杆菌", "Helicobacter pylori", ["H. pylori"], "")
_add("人乳头瘤病毒", "human papillomavirus", ["HPV"], "")
_add("乙型肝炎病毒", "hepatitis B virus", ["HBV"], "")
_add("EB病毒", "Epstein-Barr virus", ["EBV"], "")
_add("电离辐射", "ionizing radiation", ["ionising radiation", "X-radiation", "gamma radiation"], "")
_add("紫外线辐射", "ultraviolet radiation", ["solar radiation", "UV radiation"], "")
_add("阳光", "solar radiation", ["ultraviolet radiation"], "")
_add("X射线", "X-radiation", ["ionizing radiation"], "")
_add("高温烹饪油烟", "cooking oil fumes", ["high-temperature frying", "cooking fumes"], "")
_add("腌菜", "pickled vegetables", ["salted fish", "pickled food", "Chinese-style salted fish"], "")
_add("咸鱼", "salted fish", ["Chinese-style salted fish", "pickled fish"], "")
_add("红肉", "red meat", ["processed meat"], "")
_add("加工肉", "processed meat", ["processed meat products"], "")
_add("咖啡", "coffee", ["coffee drinking"], "")
_add("茶", "tea", ["tea drinking"], "")
_add("糖精", "saccharin", ["saccharin and cyclamate"], "")
_add("焦糖色", "caramel colour", ["caramel color", "4-MEI"], "")
_add("咖啡因", "caffeine", [], "")
_add("微囊藻毒素", "microcystin", ["microcystins"], "")
_add("苏铁苷", "cycasin", [], "")
_add("补骨脂素", "psoralen", ["psoralens"], "")
_add("氯甲醚", "bis(chloromethyl) ether", ["BCME"], "")
_add("环氧乙烷", "ethylene oxide", ["ethylene oxide"], "75-21-8")
_add("乙烯叉氯", "vinylidene chloride", [], "")
_add("丙烯腈", "acrylonitrile", [], "107-13-1")
_add("氧化乙烯", "ethylene oxide", ["ethylene oxide"], "")
_add("己内酰胺", "caprolactam", [], "")
_add("玻璃纤维", "glass fibers", ["glass wool", "man-made glass fibers"], "")
_add("陶瓷纤维", "ceramic fibers", ["refractory ceramic fibers"], "")
_add("亚硝基化合物", "N-nitroso compounds", ["nitroso compounds"], "")
_add("烟草特有亚硝胺", "tobacco-specific nitrosamines", ["TSNA"], "")
_add("二硫化碳", "carbon disulfide", [], "75-15-0")
_add("溴乙烷", "ethyl bromide", [], "")
_add("氯丁二烯", "chloroprene", [], "126-99-8")
_add("苯乙烯", "styrene", ["styrene oxide"], "100-42-5")
_add("乙炔", "acetylene", [], "")
_add("硫酸", "sulfuric acid", [], "7664-93-9")
_add("肼", "hydrazine", ["hydrazine hydrate"], "302-01-2")
_add("甲基乙基酮", "methyl ethyl ketone", [], "78-93-3")
_add("叔丁基过氧化氢", "tert-butyl hydroperoxide", [], "")
_add("黄磷", "yellow phosphorus", ["phosphorus"], "")
_add("无机粉尘", "inorganic dust", [], "")

# --------------------------------------------------------------------------- #
# 识别与翻译
# --------------------------------------------------------------------------- #

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def has_cjk(text: str) -> bool:
    """文本里是否含中日韩统一表意文字。"""
    return bool(_CJK_RE.search(text or ""))


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", (text or "")).strip()


def lookup_dictionary(topic: str) -> Optional[TermInfo]:
    """在词典中查找。优先精确匹配，其次按包含关系匹配（取最长命中）。"""
    key = _normalize(topic)
    if not key:
        return None
    if key in CARCINOGEN_TERMS:
        return CARCINOGEN_TERMS[key]

    # 主题里可能带修饰词（如「石棉粉尘的职业健康效应」），找最长命中
    best_key = ""
    for candidate in CARCINOGEN_TERMS:
        if candidate in key and len(candidate) > len(best_key):
            best_key = candidate
    if best_key:
        return CARCINOGEN_TERMS[best_key]
    return None


#: 模型翻译用的提示词
_TRANSLATE_PROMPT = """你是一个医学与毒理学检索词翻译助手。

请把下面的中文物质名翻译成英文文献数据库（PubMed / Europe PMC / OpenAlex）可用的检索词。

要求：
1. `english` 给出最标准、最常用的英文名称（优先 IARC/WHO 使用的官方英文名）。
2. `synonyms` 给出 2-4 个常用同义词或相关检索词（不要超过 4 个）。
3. `cas` 给出 CAS 号（不确定就留空字符串）。
4. 只输出 JSON，不要任何解释文字。

输出格式：
{{"english": "...", "synonyms": ["..."], "cas": "..."}}

中文物质名：{topic}
"""


def translate_term(topic: str, client: Optional[Any] = None) -> TermTranslation:
    """把中文物质名翻译成英文检索词。

    优先级：内置词典 → 模型翻译 → 标【未运行】。
    """
    original = (topic or "").strip()
    translation = TermTranslation(original=original)

    if not original:
        translation.note = "选题为空。"
        return translation

    # 1) 词典
    info = lookup_dictionary(original)
    if info is not None:
        translation.english = info.english
        translation.synonyms = list(info.synonyms)
        translation.cas = info.cas
        translation.source = "dictionary"
        translation.status = STATUS_VERIFIED
        translation.note = (
            f"命中内置术语词典：{original} → {info.english}"
            + (f"（CAS {info.cas}）" if info.cas else "")
        )
        return translation

    # 2) 已经就是英文，直接放行
    if not has_cjk(original):
        translation.english = original
        translation.source = "passthrough"
        translation.status = STATUS_VERIFIED
        translation.note = "选题本身为英文，直接作为检索词使用。"
        return translation

    # 3) 模型翻译（仅真实模式）
    if client is not None and not getattr(client, "demo", False):
        payload = None
        try:
            payload = client.think_json(
                [{"role": "user", "content": _TRANSLATE_PROMPT.format(topic=original)}],
                temperature=0.0,
            )
        except Exception:  # noqa: BLE001 - 翻译失败不致命，降级为未运行
            payload = None
        if isinstance(payload, dict):
            english = str(payload.get("english") or "").strip()
            if english:
                synonyms = [
                    str(s).strip()
                    for s in (payload.get("synonyms") or [])
                    if str(s).strip()
                ][:4]
                translation.english = english
                translation.synonyms = synonyms
                translation.cas = str(payload.get("cas") or "").strip()
                translation.source = "model"
                translation.status = STATUS_VERIFIED
                translation.note = f"由模型翻译得到：{original} → {english}"
                return translation

    # 4) 翻译不到 —— 如实标注
    translation.source = "none"
    translation.status = STATUS_NOT_RUN
    translation.note = (
        f"未能确定「{original}」的英文检索词（词典未收录、模型不可用）。"
        "本次对英文文献库的检索可能召回不全，相关结论须按【未运行】处理。"
    )
    return translation


# --------------------------------------------------------------------------- #
# 检索式构造
# --------------------------------------------------------------------------- #


def build_search_queries(
    topic: str,
    translation: TermTranslation,
    *,
    extra_keywords: Optional[List[str]] = None,
    limit: int = 6,
) -> List[str]:
    """构造用于英文文献库的检索式。

    检索词以英文主名为主干，必要时叠加同义词与主题限定词。
    """
    names = translation.all_names
    if not names:
        # 翻译失败时退回原始选题，并让上层知道这次检索很可能打不中
        base = [(topic or "").strip()]
    else:
        base = [names[0]]

    queries: List[str] = []

    def push(text: str) -> None:
        text = re.sub(r"\s+", " ", (text or "")).strip()
        if text and text not in queries:
            queries.append(text)

    # 1) 主名
    for name in base:
        push(name)

    # 2) 主名 + 主题限定词
    #    限定词若是中文，拼到英文检索式里等于把查询打回零命中，直接跳过
    for keyword in extra_keywords or []:
        keyword = (keyword or "").strip()
        if not keyword or has_cjk(keyword):
            continue
        for name in base:
            push(f"{name} {keyword}")

    # 3) 同义词（补充召回）
    for synonym in names[1:]:
        push(synonym)

    # 4) 固定搭配：MeSH 主题词 + 系统综述 + 暴露
    for name in base:
        push(f"{name}[MeSH Terms]")
        push(f"{name} carcinogen")
        push(f"{name} occupational exposure")
        push(f"{name} systematic review")

    return queries[:limit]


def iarc_match_names(translation: TermTranslation) -> List[str]:
    """IARC 官方列表页匹配用的候选英文名（大小写不敏感匹配由调用方处理）。"""
    names = translation.all_names
    return names or []
