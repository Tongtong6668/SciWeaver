"""公众号论文推荐的固定版式。下载和复制共用内联正文，不加载远程资源。"""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from html import escape
from io import BytesIO
import re
from urllib.parse import urlsplit

from PIL import Image

KEY = "publication_final"
LABEL = "发表定稿"
RED = "#B52B35"
INK = "#252525"
FONT = "'Microsoft YaHei','PingFang SC',sans-serif"
RULE = '<section style="height:0;border-top:1px solid #ddd;margin:25px 0 30px"></section>'
ROLES = ("统筹", "三审", "复审", "初审", "排版")
SAMPLE = """# 读者对两种图表说明方式的理解
作者甲1)，作者乙1，2)，作者丙2)
1) 示例大学公共卫生学院
2) 示例研究中心信息设计室

摘要：目的：比较两种图表说明方式的可读性。方法：邀请志愿者分别阅读两组示例图表。结果：附带简短图注的图表更易读懂。结论：图注可能有助于读者理解图表。
关键词：图表；可读性；信息设计
引用格式：作者甲, 作者乙, 作者丙. 读者对两种图表说明方式的理解[J]. 示例学刊, 2026, 1(1): 1-3.
Jia A, Yi B, Bing C. Reader comprehension of two chart caption styles[J]. Example Journal, 2026, 1(1): 1-3."""
_CREDIT = re.compile(r"^(" + "|".join(ROLES) + r"|编辑)\s*[|｜：:]\s*(.*)$")
_RED_LABEL = re.compile(r"^(摘\s*要|关\s*键\s*词|引\s*用\s*格\s*式)\s*[：:]")
_BOLD = re.compile(r"(目的|方法|结果|结论)\s*[：:]")
_SUP = re.compile(r"(?<=[\u3400-\u9fffA-Za-z])(\d{1,2}(?:[,，、]\s*\d{1,2})*[)）])")
_UNIT = re.compile(r"\d{1,2}[)）][.．]?")
_PREFIX = re.compile(r"^#{1,6}\s+")
_HEAD = re.compile(r"^(?:论文(?:推介|推荐)\s*[|｜:：]\s*)+")
_SEPARATOR = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
_SCI = re.compile(
    r"<(sup|sub)>([^<>\n]{1,40})</\1>|(CD\d{1,3})([+＋⁺])"
    r"|(?<![A-Za-z])(r)[_]?([sS])(?=\s*[=＝])"
    r"|(?<![A-Za-z])([Pp])(\s*(?:[<>＝=≤≥＜＞]|[<>]=)\s*\d+(?:\.\d+)?)"
    r"|[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+"
)
_PAGES = re.compile(r"\b(?:19|20)\d{2}\s*[,，]\s*\d+(?:\s*[(（][^()（）]{1,12}[)）])?\s*[:：]\s*[\w–—.-]+")
_BODY = "font-size:17px;line-height:1.95;margin:0 0 24px;text-indent:0;"
_SCRIPT = 'style="font-size:70%;line-height:0"'
_NOBREAK = 'style="display:inline-block;max-width:100%;overflow-wrap:anywhere;text-align:left;text-indent:0"'


def headline(title):
    return "论文推荐｜" + _HEAD.sub("", title.strip()) if title.strip() else ""


@dataclass(frozen=True)
class Publication:
    title: str
    body: str

    def document(self, headline="", byline="", *, editor=False, width=None):
        """最外层仅用于预览或独立文档。复制时只取最后一个 section。"""
        top = ""
        heading = re.sub(r"^论文推介(?=[｜|：:])", "论文推荐", headline.strip())
        if heading:
            top = (f'<h1 style="font-size:26px;font-weight:500;line-height:1.45;margin:0 0 32px;'
                   f'text-align:left;text-wrap:balance">{_title_text(heading)}</h1>')
        author = byline or ("请输入作者" if editor else "")
        if author:
            top += f'<p style="font-size:14px;line-height:1.5;color:#666;margin:0 0 18px">{escape(author)}</p>'
        # iframe 可能比手机模拟区域更宽，按实际阅读栏宽度确定留白。
        padding = "24px 18px 32px" if width == 375 else "28px 24px 40px"
        return (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(heading or self.title or LABEL)}</title>'
            '<style>@media(max-width:480px){.sw-final{padding:24px 18px 32px!important}}'
            '@media print{.sw-final{padding:0!important}.closing,.refs{break-inside:avoid}}</style></head>'
            '<body style="margin:0;background:#fff">'
            f'<div class="sw-final" style="box-sizing:border-box;max-width:780px;margin:0 auto;'
            f'padding:{padding};color:{INK};font-family:{FONT};overflow-wrap:anywhere">'
            f'{top}{self.body}</div></body></html>'
        )


def _reader(qr: bytes, url: str) -> str:
    url = url.strip()
    if not qr and not url:
        return ""
    if url:
        try:
            link = urlsplit(url)
            valid = (link.scheme in ("http", "https") and link.hostname and not link.username
                     and not link.password and not re.search(r"[\s\\\x00-\x1f]", url))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("文章链接须为完整的 http 或 https 网址。")
    content = _qr_image(qr) if qr else ""
    caption = "手机扫码阅读" if qr else "点击阅读原文"
    content += (f'<b style="display:block;font-size:16px;color:{RED};margin-top:12px;'
                f'line-height:1.5">{caption}</b>')
    if url:
        content = (f'<a href="{escape(url)}" style="text-decoration:none;color:{RED}" '
                   f'target="_blank" rel="noopener noreferrer">{content}</a>')
    return f'{RULE}<section class="qr" style="text-align:center">{content}</section>{RULE}'


def _qr_image(data: bytes) -> str:
    if len(data) > 2 * 1024 * 1024:
        raise ValueError("请上传不超过 2 MB 的二维码。")
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if max(image.size) > 4096 or getattr(image, "is_animated", False):
                raise ValueError
            fmt = image.format.lower()
            image.verify()
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("二维码需为有效的 PNG 或 JPG 静态图片，最长边不超过 4096 像素。") from exc
    uri = f"data:image/{fmt};base64," + b64encode(data).decode("ascii")
    return (f'<img alt="文章二维码" src="{uri}" width="166" '
            'style="display:block;margin:0 auto;width:166px;max-width:100%;height:auto">')


def _plain(line: str) -> str:
    return re.sub(r"\*\*([^*\n]+)\*\*", r"\1", _PREFIX.sub("", line.strip()))


def _inline(line):
    """只接受有限的上下标语法，所有其他输入当作纯文本。"""
    result = []
    pos = 0
    for m in _SCI.finditer(line):
        result.append(escape(line[pos:m.start()]))
        if m[1]:
            value = f'<{m[1]} {_SCRIPT}>{escape(m[2])}</{m[1]}>'
        elif m[3]:
            value = f'{m[3]}<sup {_SCRIPT}>{m[4]}</sup>'
        elif m[5]:
            value = f'<i>r</i><sub {_SCRIPT}>{m[6]}</sub>'
        elif m[7]:
            value = f'<i>{m[7]}</i>{escape(m[8])}'
        else:
            value = escape(m[0])
        result.append(value if m[1] or len(m[0]) > 16 else f'<span style="white-space:nowrap">{value}</span>')
        pos = m.end()
    return "".join(result) + escape(line[pos:])


def _title_text(line):
    # 在常见的“对…的影响”“…的研究进展”题名中尽量按短语断行。
    parts = re.split(r"(论文推荐｜|(?<=对)[\u3400-\u9fff]{1,5}?(?:癌|病|症)|"
                     r"[\u3400-\u9fff]{2,6}(?=测评工具|评价方法)|研究进展|肿瘤|的影响|"
                     r"及对[\u3400-\u9fff]{1,5}的启示)", line)
    return "".join(f'<span style="white-space:nowrap">{escape(s)}</span>' if i % 2 else _inline(s)
                   for i, s in enumerate(parts))


def _authors(line):
    # 先拆出作者，避开多单位上标中的逗号。
    line = _SUP.sub(r"<sup>\1</sup>", line)
    tokens = re.split(r"(<sup>[^<>]*</sup>|[，,、])", line)
    names, current = [], ""
    for part in tokens:
        current += part
        if part in ("，", ",", "、"):
            names.append(current)
            current = ""
    if current:
        names.append(current)
    return "".join(f'<span {_NOBREAK}>{_inline(name)}</span>' for name in names)


def _units(lines):
    units = []
    for line in lines:
        units.extend(re.split(r"\s+(?=" + _UNIT.pattern + ")", line))
    return "".join(f'<span style="display:block;text-wrap:balance">{_inline(s)}</span>' for s in units)


def _citation(line, *, english=False):
    match = re.match(r"^(.+?[.．])(?=\s+[A-Z])", line) if english else None
    first = f'<b>{escape(match[1])}</b>' if match else ""
    rest = line[match.end():] if match else line
    pages = _PAGES.search(rest)
    if not pages:
        return first + _inline(rest)
    tag = "b" if english else "span"
    return (first + _inline(rest[:pages.start()]) + f'<{tag} {_NOBREAK}>{escape(pages[0])}</{tag}>'
            + _inline(rest[pages.end():]))


def _paragraph(kind, content):
    align = "justify" if kind in ("abstract", "text") else "left"
    return f'<p class="{kind}" style="{_BODY}text-align:{align}">{content}</p>'


def _labelled(line, match):
    key = re.sub(r"\s", "", match[1])
    kind = {"摘要": "abstract", "关键词": "keywords", "引用格式": "citation"}[key]
    label = f'<strong style="color:{RED};font-weight:bold;margin-right:.6em">{escape(match[0])}</strong>'
    value = line[match.end():].lstrip()
    if kind == "keywords":
        content = "".join(f'<span {_NOBREAK}>{_inline(word)}</span>'
                          for word in re.findall(r"[^；;]+[；;]?|[；;]", value))
    elif kind == "abstract":
        content = _BOLD.sub(lambda m: f'<strong style="color:{INK}">{m[0]}</strong>', _inline(value))
    else:
        content = _citation(value)
    return kind, _paragraph(kind, label + content)


def source_credits(text):
    return "\n".join(f"{m[1]}｜{m[2]}" for line in text.splitlines()
                     if (m := _CREDIT.fullmatch(_plain(line))) and m[1] in ROLES)


def has_credits(text):
    return bool(source_credits(text))


def _closing(credits, qr, url):
    items = [s.strip() for s in credits.splitlines() if s.strip()]
    content = ""
    if items:
        content = ('<section class="credits" style="display:inline-block;min-width:6em;'
                   'text-align:left;font-size:15px;line-height:1.9;margin:36px auto 0">'
                   + "".join(f'<p style="margin:0;text-align:left;font-size:15px;line-height:1.9">'
                             f'{escape(s)}</p>' for s in items) + '</section>')
    content += _reader(qr, url)
    return f'<section class="closing" style="text-align:center">{content}</section>' if content else ""


def render(text: str, *, credits: str | None = None, qr: bytes = b"", url: str = "") -> Publication:
    """保持题名、原始数据和引文。未识别的正文逐段保留，不补写文献信息。"""
    lines = [_plain(s) for s in text.splitlines() if s.strip()]
    lines = [s for s in lines if s and not _CREDIT.fullmatch(s)]
    if not lines:
        raise ValueError("请先填写稿件。")
    title = "" if _RED_LABEL.match(lines[0]) else _HEAD.sub("", lines.pop(0))
    if title and lines and lines[0] == title and _HEAD.match(_plain(text.lstrip().splitlines()[0])):
        lines.pop(0)
    parts = []
    if title:
        parts.append(f'<p style="margin:0 0 22px;color:{RED};font-size:21px;text-align:center;'
                     f'line-height:1.5;font-weight:bold;text-wrap:balance">{_title_text(title)}</p>')
    end = next((i for i, s in enumerate(lines) if _RED_LABEL.match(s) or _SEPARATOR.fullmatch(s)), 0)
    if not end and lines and (_SUP.search(lines[0]) or "<sup>" in lines[0]):
        end = 1
    if end:
        meta = lines[:end]
        if not _UNIT.match(meta[0]):
            parts.append('<p class="authors" style="text-align:center;font-size:15px;line-height:1.8;'
                         f'margin:10px 0">{_authors(meta.pop(0))}</p>')
        if meta:
            parts.append('<div class="units" style="text-align:center;font-size:14px;line-height:1.8;'
                         f'margin:10px 0">{_units(meta)}</div>')
    if end or (lines and _RED_LABEL.match(lines[0]) and title):
        parts.append(RULE)

    previous = ""
    i = end
    while i < len(lines):
        line = lines[i]
        i += 1
        if _SEPARATOR.fullmatch(line):
            if parts and parts[-1] != RULE:
                parts.append(RULE)
            continue
        start = _RED_LABEL.match(line)
        if start:
            if re.sub(r"\s", "", start[1]) == "摘要":
                while i < len(lines) and _BOLD.match(lines[i]):
                    line += lines[i]
                    i += 1
            previous, section = _labelled(line, start)
            parts.append(section)
        elif previous == "citation" and re.match(r"^[A-Za-zÀ-ž]", line):
            parts.append('<p class="english" lang="en" style="font-family:Arial,'
                         "'SimHei','Heiti SC',sans-serif;font-size:16px;line-height:1.85;"
                         f'text-align:left;margin:-12px 0 24px">{_citation(line, english=True)}</p>')
            previous = "english"
        else:
            parts.append(_paragraph("text", _inline(line)))
            previous = "text"
    parts.append(_closing(source_credits(text) if credits is None else credits, qr, url))
    body = (f'<section style="background:#fff;color:{INK};font-size:17px;font-family:{FONT};'
            'line-height:1.95;overflow-wrap:anywhere;word-break:normal">' + "".join(parts) + "</section>")
    return Publication(title, body)
