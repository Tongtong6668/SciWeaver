"""发表定稿。用本地内联样式排版，微信标题栏与正文分开，不加载外部资源。"""
from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from html import escape
from io import BytesIO
import re

from PIL import Image

KEY = "publication_final"
LABEL = "发表定稿"
RED = "#C8202C"
INK = "#222222"
FONT = "Arial,'Microsoft YaHei','PingFang SC',sans-serif"
RULE = '<section style="height:0;border-top:1px solid #dedede;margin:24px 0 30px"></section>'
ROLES = ("统筹", "三审", "复审", "初审", "排版")
_CREDIT = re.compile(r"^(?:" + "|".join(ROLES) + r")\s*[|｜：:]\s*.+$")
_RED_LABEL = re.compile(r"^(摘\s*要|关\s*键\s*词|引\s*用\s*格\s*式)\s*[：:]")
_BOLD = re.compile(r"(目的|方法|结果|结论)\s*[：:]")
_SUP = re.compile(r"&lt;sup&gt;([0-9,，、)）* ]+)&lt;/sup&gt;|(?<=[\u3400-\u9fffA-Za-z])(\d{1,2}(?:[,，、]\d{1,2})*[)）])")
_PREFIX = re.compile(r"^#{1,6}\s+")
_SEPARATOR = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


@dataclass(frozen=True)
class Publication:
    title: str
    body: str

    def document(self, headline="", byline="", *, editor=False):
        """标题和作者属于微信编辑器，正文导出时不重复插入。"""
        top = ""
        if headline:
            top = (f'<p style="font-size:23px;line-height:1.25;color:#333333;margin:0 0 12px">'
                   f'{escape(headline)}</p>')
        author = byline or ("请输入作者" if editor else "")
        if author:
            top += f'<p style="font-size:14px;line-height:1.5;color:#999999;margin:0">{escape(author)}</p>'
        if top:
            top = f'<section style="margin-bottom:18px">{top}</section>'
        return (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(headline or self.title or LABEL)}</title></head>'
            '<body style="margin:0;background:#fff">'
            f'<div style="max-width:560px;margin:0 auto;font-family:{FONT};overflow-wrap:anywhere">'
            f'{top}{self.body}</div></body></html>'
        )


def _qr_block(data: bytes) -> str:
    if not data:
        return ""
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
    return (RULE + '<section style="text-align:center;margin:36px 0 12px">'
            f'<img alt="文章二维码" src="{uri}" style="display:block;margin:0 auto;'
            'width:145px;max-width:100%;height:auto">'
            f'<p style="color:{RED};font-size:16px;line-height:1.6;margin:20px 0 0;'
            'font-weight:bold;text-align:center">手机扫码阅读</p></section>')


def _plain(line: str) -> str:
    return re.sub(r"\*\*([^*\n]+)\*\*", r"\1", _PREFIX.sub("", line.strip()))


def _inline(line: str, *, authors=False, abstract=False):
    # 只识别有限的稿件标记，其他 HTML 全部当作文字。
    value = escape(line)
    if authors:
        value = _SUP.sub(lambda m: '<sup style="font-size:65%;vertical-align:super;line-height:0">'
                         + (m[1] or m[2]) + '</sup>', value)
    if abstract:
        value = _BOLD.sub(lambda m: f'<strong style="color:{INK}">{m[0]}</strong>', value)
    return _RED_LABEL.sub(lambda m: f'<strong style="color:{RED}">{m[0]}</strong>　', value)


def _credit_lines(lines):
    return [s.strip() for s in lines.splitlines() if s.strip()]


def has_credits(text):
    return any(_CREDIT.fullmatch(_plain(line)) for line in text.splitlines())


def render(text: str, *, credits: str = "", qr: bytes = b"") -> Publication:
    """论文题名、作者、单位、摘要、关键词、引用、署名。未知行保留原位。"""
    lines = [_plain(line) for line in text.splitlines() if line.strip()]
    lines = [line for line in lines if line]
    if not lines:
        raise ValueError("请先填写稿件。")
    title = "" if _RED_LABEL.match(lines[0]) else lines.pop(0)
    parts = []
    if title:
        parts.append(f'<p style="margin:0 0 26px;color:{RED};font-size:18px;text-align:center;'
                     f'line-height:1.5;font-weight:bold">{escape(title)}</p>')
    before = next((i for i, s in enumerate(lines) if re.match(r"^摘\s*要\s*[:：]", s)), None)
    if before is None and lines and _SUP.search(escape(lines[0])):
        before = 1
    pending_rule = False
    previous = ""
    for i, line in enumerate(lines):
        if _SEPARATOR.fullmatch(line):
            pending_rule = True
            continue
        start = _RED_LABEL.match(line)
        label = re.sub(r"\s", "", start[1]) if start else ""
        if pending_rule or (label == "摘要" and previous):
            parts.append(RULE)
        pending_rule = False
        if label == "摘要" or (previous == "abstract" and _BOLD.match(line)):
            content = _inline(line, abstract=True)
            if previous == "abstract" and not label and parts[-1].endswith("</p>"):
                parts[-1] = parts[-1][:-4] + " " + content + "</p>"
            else:
                parts.append(f'<p style="margin:0 0 24px;line-height:2;text-align:justify">{content}</p>')
            previous = "abstract"
        elif _CREDIT.fullmatch(line):
            if previous != "credit":
                parts.append('<section style="height:12px"></section>')
            parts.append(_credit(line))
            previous = "credit"
        elif before is not None and i < before:
            value = _inline(line, authors=i == 0)
            parts.append(f'<p style="margin:0 0 22px;line-height:1.6;text-align:left">{value}</p>')
            previous = "meta"
        else:
            height = "1.875" if previous == "citation" and not label else "2"
            gap = "24px" if label == "关键词" else "12px"
            parts.append(f'<p style="margin:0 0 {gap};line-height:{height};text-align:justify">'
                         f'{_inline(line)}</p>')
            previous = "citation" if label == "引用格式" else "text"
    if credits.strip() and not has_credits(text):
        parts.append('<section style="height:12px"></section>')
        parts.extend(_credit(value) for value in _credit_lines(credits))
    if pending_rule and not qr:
        parts.append(RULE)
    parts.append(_qr_block(qr))
    body = (f'<section style="background:#fff;color:{INK};font-size:16px;font-family:{FONT};'
            'line-height:2;overflow-wrap:anywhere;word-break:break-word">' + "".join(parts) + "</section>")
    return Publication(title, body)


def _credit(line):
    return ('<p style="text-align:center;white-space:pre-wrap;margin:0;font-size:16px;line-height:1.65;'
            f'font-family:SimSun,STSong,serif">{escape(line)}</p>')
