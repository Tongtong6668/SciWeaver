"""医学期刊编校初筛。只返回可追溯的提示，不改稿、不代替审稿决定。"""
from dataclasses import dataclass, field
from datetime import date
from io import BytesIO
import re


@dataclass(frozen=True)
class ReviewContext:
    ethics: str = "未核验"
    submission: str = "未核验"
    similarity: float | None = None
    limit: float | None = None
    ai_policy: bool = False
    year: int = field(default_factory=lambda: date.today().year)


@dataclass(frozen=True)
class Finding:
    grade: str
    item: str
    action: str
    line: int = 0
    excerpt: str = ""


LABELS = {"A": "暂停或退作者补正", "B": "编辑核改", "C": "与作者确认"}
MANUAL = (
    "核对关键词与 MeSH，检查外文缩略语首次出现时的中外文全称、医学名词和通用药名。",
    "核对文题页左下方基金名称、编号与证书，多项用分号隔开。检查共同署名和脚注。",
    "逐条确认文献正式发表情况。GB/T 7714 版本及作者大小写按编辑部通知，不自动切换。",
    "对照原版检查三线表、黑白图清晰度、图表编号与正文、图注缩写、误差棒定义和有效位数。",
    "核对统计量斜体、单位正体、均数与中位数、上下标及量纲。确认浓度和质量分数的区别。",
    "对照方法、结果、流程图和表格核对统计量、组别、纳排标准、基线与失访人数。",
)


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    paused: bool = False
    scope: str = ""

    def export(self) -> str:
        parts = ["医学期刊编校初筛", self.scope, "暂停编校，未执行后续扫描" if self.paused else "已执行文本扫描，仍须人工核验"]
        for grade, title in LABELS.items():
            group = [f for f in self.findings if f.grade == grade]
            parts.append(f"\n{grade} · {title}（{len(group)}）")
            for f in group:
                where = f"第 {f.line} 行  {f.excerpt}\n" if f.line else (f.excerpt + "\n" if f.excerpt else "")
                parts.append(f"{f.item}  {where}{f.action}")
        if not self.paused:
            parts.extend(["\n原件复核清单", *MANUAL])
        return "\n".join(parts)


class ProofreadingAgent:
    def run(self, text: str, context: ReviewContext | None = None, *, word: bytes | None = None) -> Report:
        ctx = context or ReviewContext()
        if not text.strip():
            raise ValueError("请提供非空稿件")
        if any(v is not None and not 0 <= v <= 100 for v in (ctx.limit, ctx.similarity)):
            raise ValueError("复制比和上限须在 0 至 100 之间")
        ratio = "未提供" if ctx.similarity is None else f"{ctx.similarity:g}%"
        limit = "未设定" if ctx.limit is None else f"{ctx.limit:g}%"
        report = Report(scope=f"伦理 {ctx.ethics} ｜ 投稿声明 {ctx.submission} ｜ 复制比 {ratio} ｜ 上限 {limit} ｜ "
                              f"近五年 {ctx.year-4}—{ctx.year} ｜ AIGC 披露检查 {'启用' if ctx.ai_policy else '未启用'}")
        lines = [re.sub(r"[*#\u200b]", "", s).strip() for s in text.splitlines()]

        def add(grade, item, action, line=0, position=0):
            quote = lines[line-1][max(0, position-22):position+65] if line else ""
            report.findings.append(Finding(grade, item, action, line, quote))

        if ctx.ethics == "缺失或不匹配":
            add("A", "伦理批件", "按编辑核验结果补交批件，核对机构、编号、题目、对象与时间。")
        elif ctx.ethics == "未核验":
            add("C", "伦理适用性", "确认是否涉及人或动物研究、豁免情形以及正文机构和批号与批件是否一致。")
        if ctx.submission == "发现重复投稿或发表线索":
            add("A", "重复投稿风险", "请编辑核对投稿信、重合来源与作者说明，暂不作学术不端定性。")
        elif ctx.submission == "未核验":
            add("C", "投稿声明", "核对投稿信的独家投稿声明及重合文献。")
        if ctx.similarity is None or ctx.limit is None:
            add("C", "复制比", "缺检测值或编辑部上限，未作超限判断。")
        elif ctx.similarity > ctx.limit:
            add("A", "复制比超限", f"检测值 {ratio} 超过 {limit}，核查检测报告和重合来源。")
        if any(f.grade == "A" for f in report.findings):
            report.paused = True
            return report

        end = next((i for i, s in enumerate(lines) if re.fullmatch(r"参考文献[：:]?|References[:：]?", s, re.I)), len(lines))
        body = "\n".join(lines[:end])
        keys = re.search(r"(?m)^[【\[]?关[ \t]*键[ \t]*词[】\]]?[：: \t]*(.*)$", body)
        if keys:
            num = body.count("\n", 0, keys.start()) + 1
            words = keys[1].strip()
            count = len([v for v in re.split("[；;,，、]", words) if v.strip()])
            if not 3 <= count <= 5 or re.search("[,，、]", words):
                add("B", "关键词", f"按分隔符识别到 {count} 个，请核为 3 至 5 个，以分号分隔。", num)
        else:
            add("C", "关键词", "未定位独立关键词行，核对完整原稿。")

        abstract = re.search(r"(?m)^[【\[]?摘[ \t]*要[】\]]?[：: \t]*", body)
        if abstract:
            stop = keys.start() if keys and keys.start() > abstract.end() else len(body)
            block = re.split(r"(?m)^(?:引言|前言|1\s+|Abstract\b)", body[abstract.end():stop])[0]
            num = body.count("\n", 0, abstract.start()) + 1
            labels = list(re.finditer(r"(?:^|[\s。；【])(?:目的|方法|结果|结论)[】:：\s]*", block))
            if [re.search("目的|方法|结果|结论", x[0])[0] for x in labels] != ["目的", "方法", "结果", "结论"]:
                add("C", "摘要结构", "未可靠识别目的、方法、结果、结论四部分，核对原稿。", num)
            else:
                result = block[labels[2].end():labels[3].start()]
                if not re.search(r"\d", result):
                    add("A", "摘要结果", "未见数字，请作者补充关键结果数据或核对原件。", num)
            if len(re.sub(r"\s", "", block)) > 300:
                add("B", "摘要篇幅", "按非空白字符估算超过 300 字，核对计字范围并精简。", num)
        else:
            add("C", "摘要结构", "未识别中文摘要标题，请核对稿件类型及结构式摘要。")

        self._references(lines, end, ctx.year, add)
        self._language(lines[:end], body, add, bool(word))
        if word:
            self._word_styles(word, report)
        if ctx.ai_policy:
            add("C", "AIGC 披露", "核对工具名称、版本及使用范围。" if re.search(r"AIGC|人工智能|生成式AI|ChatGPT|DeepSeek", body, re.I)
                else "未检出常见披露标识，按期刊政策确认是否使用及是否需要披露。")
        return report

    @staticmethod
    def _word_styles(payload, report):
        """只按明确的字符属性给出核改项，继承样式不作错误判定。"""
        from docx import Document

        for index, paragraph in enumerate(Document(BytesIO(payload)).paragraphs, 1):
            raw = paragraph.text
            if re.fullmatch(r"\s*(?:参考文献|References)[:：]?\s*", raw, re.I):
                break
            if not re.search(r"[PntFrχ]|×|mg|mL|mmHg", raw):
                continue
            runs = [run for run in paragraph.runs for _ in run.text]
            if len(runs) != len(raw):
                continue
            for hit in re.finditer(r"×\s*109/L", raw):
                pos = hit.end() - 3
                if runs[pos].font.superscript is not True:
                    report.findings.append(Finding("C", "指数上标",
                        f"Word 正文第 {index} 段，未见显式上标，请核对 ×10⁹/L。", excerpt=raw[max(0,pos-18):pos+25]))
                    break
            for pattern, italic, advice in (
                (r"(?<![a-zA-Z])[PntFrχ](?=[²2]?\s*(?:值|[=＝<>≤≥]))", False, "统计符号应核为斜体"),
                (r"(?<=\d)\s*(mg|mL|mmHg)(?![a-zA-Z])", True, "单位符号应核为正体"),
            ):
                for hit in re.finditer(pattern, raw):
                    pos = hit.start(1) if hit.lastindex else hit.start()
                    if runs[pos].italic is italic:
                        report.findings.append(Finding("B", "Word 正斜体",
                            f"Word 正文第 {index} 段，{advice}。", excerpt=raw[max(0,pos-18):pos+25]))
                        break

    @staticmethod
    def _references(lines, end, year, add):
        entries = []
        for n, s in enumerate(lines[end+1:], end+2):
            if re.match(r"^(?:\[\d+\]|［\d+］|\d+[.、])", s):
                entries.append((n, s))
            elif entries and s:
                entries[-1] = (entries[-1][0], entries[-1][1] + " " + s)
        recent = unknown = 0
        for n, s in entries:
            years = set(map(int, re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", re.split(r"doi:|https?://", s, flags=re.I)[0])))
            if len(years) != 1 or max(years) > year:
                unknown += 1
            elif year-4 <= next(iter(years)):
                recent += 1
            if re.search(r"预印本|preprint|medrxiv|biorxiv", s, re.I):
                add("C", "文献发表状态", "核对是否已有正式发表版本。", n)
        total = len(entries)
        if not total or unknown or 2*recent < total:
            add("C", "参考文献时效", f"识别编号文献 {total} 条，近五年 {recent} 条，年份待核 {unknown} 条。"
                "请按完整文献表复核是否达到 50%，显著不足时退作者补正。", end+1 if end < len(lines) else 0)

    @staticmethod
    def _language(lines, body, add, has_word):
        checks = [
            ("A", "共同署名", r"(?<!无)(?<!非)共同(?:第一|通讯|通信)作者|并列第一作者", "核对署名说明，联系作者确认调整。"),
            ("B", "组合单位", r"mg/kg/d(?![a-zA-Z])", "核对后改为 mg/(kg·d)。"),
            ("B", "容量单位", r"(?<=\d)\s*cc(?![a-zA-Z])", "核对后将 cc 写作 mL。"),
            ("B", "单位间距", r"\d(?:mg|mL|mmol|mmHg|kg|g/L|U/L)(?![A-Za-z])", "数值与单位符号间留空隙。"),
            ("B", "定型词", r"(?<!\d)(?:3羧酸|1氧化碳|12指肠)", "核对三羧酸、一氧化碳、十二指肠等固定写法。"),
            ("C", "指数上标", r"×\s*10\^9/L" if has_word else r"×\s*10\^?9/L", "对照原件核对 ×10⁹/L，纯文本可能丢失上标。"),
            ("C", "统计符号", r"(?<![A-Za-z])(?:SD|SE|Mean)(?![A-Za-z])", "结合含义核对均数、标准差或标准误符号。"),
        ]
        checks.extend([
            ("C", "基金项目", r"^基金项目[：:](?!.*[（(].+[）)])", "未定位括号中的项目编号，对照证书和文题页确认。"),
            ("C", "图注", r"^图\s*\d+.*(?:误差棒|误差线)(?!.*(?:标准差|标准误|SD|SE|置信区间|CI))", "核对图中误差线定义是否明确。"),
            ("B", "组合单位", r"(?<![A-Za-z/])(?!mg/kg/d)(?:mg|μg|g|mL|mmol|U)/(?:kg|L|mL)/(?:d|min|h|s)(?![a-zA-Z/])", "疑似多重斜线，请核对量纲后合并分母。"),
        ])
        if re.search(r"观察性|回顾性|横断面|病例对照|队列研究", body):
            checks.append(("C", "因果措辞", r"导致|引起|证明了|致使", "对照研究设计，确认是否仅支持关联。"))
        samples = {}
        for n, s in enumerate(lines, 1):
            for grade, item, pattern, action in checks:
                hit = re.search(pattern, s)
                if hit:
                    add(grade, item, action, n, hit.start())
            for hit in re.finditer(r"(?:共纳入|总样本量[为：: ]*|总计|合计)\s*(\d+)\s*(?:例|人|名)", s):
                samples.setdefault(hit[1], (n, hit.start()))
        if len(samples) > 1:
            for value, (n, pos) in samples.items():
                add("C", "样本量", f"发现不同总人数（此处 {value}），核对筛选、失访与分析集，矛盾属实时退修。", n, pos)
        for a, b in (("食管", "食道"), ("围术期", "围手术期"), ("综合征", "综合症"), ("适应证", "适应症"), ("并发症", "合并症")):
            if a in body and b in body:
                n = next(i for i,s in enumerate(lines, 1) if b in s)
                add("C" if a == "并发症" else "B", "术语混用", f"核对“{a}”与“{b}”的语义，只有同义时才统一。", n, lines[n-1].index(b))
        if re.search(r"统计学方法|统计分析|统计学分析|检验|方差分析", body):
            if not re.search(r"(?:SPSS|SAS|Stata|GraphPad(?: Prism)?|Prism|R\b|Python|RevMan)[^\n\d]{0,12}\d+(?:\.\d+)+", body, re.I):
                add("C", "统计软件", "未可靠识别统计软件和版本，请核实，确实缺失时请作者补充。")
            for method, symbol in ((r"(?<![a-zA-Z])t\s*检验", "t"), ("方差分析", "F"), (r"卡方检验|χ[²2]检验", "χ[²2]")):
                if re.search(method, body) and re.search(r"P\s*[=<>＜＞≤≥＝]\s*\d", body, re.I) and not re.search(
                        rf"(?<![a-zA-Z]){symbol}\s*(?:值)?\s*[=＝为]\s*[-−]?\d", body):
                    add("C", "统计量", f"检出 {re.search(method, body)[0]} 和 P 值，未定位对应统计量。核对表格及结果，确认缺失后退修。")
