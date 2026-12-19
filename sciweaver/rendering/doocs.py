"""doocs/md 官方渲染管线的 Python 适配层。

为什么不自己再写一个 Markdown → 公众号 HTML 的渲染器？
因为 doocs/md 已经是一个成熟项目（``https://github.com/doocs/md``，WTFPL v2），
它的 ``@md/core`` 实现了脚注、KaTeX、Mermaid、PlantUML、Ruby、TOC、Alert 等
一整套扩展语法，自研重复实现只会得到一个功能更少的版本。

本模块做的事情只有三件：

1. 找到本机的 doocs/md 检出（``.vendor/doocs-md``）；
2. 通过 ``.vendor/bridge/render-bridge.mjs`` 调用官方
   ``packages/mcp-server/src/render-article.ts`` 的 ``buildRenderedOutput()``；
3. 把返回的 HTML 包装成 SciWeaver 需要的完整文档 / 预览文档。

**内容保真**：本层不做任何 Markdown 解析与重写，正文原样进入官方渲染管线。
``verify_fidelity`` 仍然作用在原始 Markdown 与官方渲染产物上，用于校验
正文文字没有丢失。

若 Node / doocs/md / pnpm 依赖不可用，调用方应回退到
:mod:`sciweaver.rendering.engine`（自研引擎），它仍然完整可用。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: 官方主题 key → 中文名
DOOCS_THEMES: Dict[str, str] = {
    "default": "经典",
    "grace": "优雅",
    "simple": "简洁",
}

#: 官方主题 key 顺序
DOOCS_THEME_ORDER: List[str] = ["default", "grace", "simple"]

#: SciWeaver 现有主题 → doocs/md 官方主题的默认映射
#:
#: 自研主题与官方主题不是一一对应（自研的是"学术科普 / 极简杂志 / 现代医学"
#: 三套 token，官方是"经典 / 优雅 / 简洁"），这里按气质就近对应。
THEME_BRIDGE: Dict[str, str] = {
    "academic": "default",
    "minimal": "simple",
    "modern": "grace",
}

#: 桥接脚本相对路径
_BRIDGE_REL = Path("scripts") / "render-bridge.mjs"


@dataclass
class DoocsRenderResult:
    """一次 doocs/md 渲染的结果。"""

    ok: bool
    html: str = ""
    error: str = ""
    theme: str = ""
    reading_minutes: float = 0.0
    words: int = 0
    #: 是否走了自研回退引擎
    fallback: bool = False
    #: 官方渲染的 front-matter（如果有）
    front_matter: Dict[str, Any] = field(default_factory=dict)

    def summary(self) -> str:
        if self.ok:
            tag = "（回退引擎）" if self.fallback else ""
            return f"渲染成功{tag}：{self.theme} 主题，约 {self.reading_minutes:.1f} 分钟"
        return f"渲染失败：{self.error}"


def project_root() -> Path:
    """项目根目录（``sciweaver/rendering/`` 的上两级）。"""
    return Path(__file__).resolve().parents[2]


def vendor_dir() -> Path:
    return project_root() / ".vendor"


def doocs_root() -> Path:
    """doocs/md 检出目录。"""
    return vendor_dir() / "doocs-md"


def bridge_script() -> Path:
    """桥接脚本路径（本项目自己的文件，不在 ``.vendor/`` 里）。"""
    return project_root() / _BRIDGE_REL


def node_executable() -> Optional[str]:
    """定位 Node。找不到返回 ``None``。"""
    return shutil.which("node")


def is_available() -> bool:
    """doocs/md 官方管线在本机是否可用。

    三个条件全满足才可用：Node 存在、官方检出在位、桥接脚本在位。
    依赖装没装（``node_modules``）不在这里判断，由实际调用时的报错兜底。
    """
    return bool(
        node_executable()
        and (doocs_root() / "packages" / "mcp-server" / "src" / "render-article.ts").exists()
        and bridge_script().exists()
    )
def availability_report() -> Dict[str, Any]:
    """给 ``doctor`` 用的可用性报告。"""
    node = node_executable()
    report: Dict[str, Any] = {
        "node": node or "",
        "doocs_root": str(doocs_root()),
        "doocs_exists": doocs_root().exists(),
        "bridge_exists": bridge_script().exists(),
        "core_installed": (doocs_root() / "packages" / "core" / "node_modules").exists(),
        "available": False,
        "note": "",
    }
    if not node:
        report["note"] = "未找到 node —— doocs/md 官方排版管线不可用，将使用自研回退引擎"
    elif not report["doocs_exists"]:
        report["note"] = "未找到 .vendor/doocs-md —— 官方排版管线不可用，将使用自研回退引擎"
    elif not report["core_installed"]:
        report["note"] = "doocs/md 依赖未安装（需在 .vendor/doocs-md 执行 pnpm install）"
    else:
        report["available"] = True
        report["note"] = "doocs/md 官方排版管线可用"
    return report


def _tsx_loader() -> Optional[Path]:
    """定位 tsx loader（官方源码是 TypeScript，需要 tsx 才能直接跑）。"""
    candidate = doocs_root() / "packages" / "mcp-server" / "node_modules" / "tsx" / "dist" / "loader.mjs"
    if candidate.exists():
        return candidate
    # 退而求其次：找 pnpm store 里的 tsx
    store = doocs_root() / "node_modules" / ".pnpm"
    if store.exists():
        for entry in sorted(store.glob("tsx@*/node_modules/tsx/dist/loader.mjs")):
            return entry
    return None


def _file_url(path: Path) -> str:
    """Windows 路径 → ``file://`` URL。

    Node 的 ``--import`` 参数会按 URL 解析，传 ``E:\\...`` 会被当成「未知协议」，
    报 ``ERR_UNSUPPORTED_ESM_URL_SCHEME``；必须转成 ``file:///E:/...``。
    """
    from pathlib import PureWindowsPath
    raw = str(path)
    windows = PureWindowsPath(raw)
    if windows.is_absolute():
        return windows.as_uri()
    return Path(path).resolve().as_uri()


def render_markdown(
    markdown: str,
    theme: str = "default",
    *,
    primary_color: Optional[str] = None,
    font_size: Optional[str] = None,
    line_height: Optional[str] = None,
    justify: bool = False,
    indent: bool = False,
    timeout: float = 90.0,
    extra_options: Optional[Dict[str, Any]] = None,
) -> DoocsRenderResult:
    """用 doocs/md 官方管线渲染 Markdown。

    参数与官方 ``render_markdown`` 工具一一对应。失败时返回 ``ok=False``
    并带上明确原因，**不抛异常**。

    ``extra_options`` 用于传官方管线支持、但上面没单列的参数
    （如 ``customCSS`` / ``linkColor`` / ``blockquoteBackground`` / ``blockSpacing``）。
    """
    if theme not in DOOCS_THEMES:
        return DoocsRenderResult(ok=False, error=f"未知主题 {theme!r}")

    node = node_executable()
    if not node:
        return DoocsRenderResult(ok=False, error="未找到 node，可执行文件不在 PATH 中")

    loader = _tsx_loader()
    if loader is None:
        return DoocsRenderResult(
            ok=False,
            error="未找到 tsx loader（.vendor/doocs-md 依赖未安装，请执行 pnpm install）",
        )

    with tempfile.TemporaryDirectory(prefix="sciweaver-md-") as tmp:
        tmpdir = Path(tmp)
        src = tmpdir / "input.md"
        dst = tmpdir / "output.html"
        src.write_text(markdown, encoding="utf-8")

        cmd = [
            node,
            "--import",
            _file_url(loader),
            str(bridge_script()),
            "--in",
            str(src),
            "--out",
            str(dst),
            "--theme",
            theme,
        ]
        if primary_color:
            cmd += ["--primary", primary_color]
        if font_size:
            cmd += ["--font-size", font_size]
        if line_height:
            cmd += ["--line-height", line_height]
        if justify:
            cmd.append("--justify")
        if indent:
            cmd.append("--indent")

        # 品牌主题等需要 customCSS 等完整参数时，走 JSON 配置
        if extra_options:
            config_path = tmpdir / "config.json"
            config_path.write_text(
                json.dumps(extra_options, ensure_ascii=False), encoding="utf-8"
            )
            cmd += ["--config", str(config_path)]

        env = dict(os.environ)
        env.setdefault("NODE_OPTIONS", "")

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(doocs_root() / "packages" / "mcp-server"),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            return DoocsRenderResult(
                ok=False, error=f"官方渲染超时（{timeout:.0f} 秒）—— 已中止，请检查 Node 环境"
            )
        except OSError as exc:
            return DoocsRenderResult(ok=False, error=f"无法启动 Node：{exc}")

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = "\n".join(detail[-6:]) if detail else f"退出码 {proc.returncode}"
            return DoocsRenderResult(ok=False, error=f"官方渲染失败：{tail}")

        if not dst.exists():
            return DoocsRenderResult(ok=False, error="官方渲染未产出 HTML")

        html = dst.read_text(encoding="utf-8")

    minutes = 0.0
    words = 0
    for line in (proc.stderr or "").splitlines():
        if "阅读约" in line:
            # [bridge] 渲染完成：xxx（20218 字节，阅读约 3.59 分钟）
            try:
                minutes = float(line.split("阅读约")[1].split("分钟")[0].strip())
            except (IndexError, ValueError):
                minutes = 0.0
            for token in line.split("（")[1].split("字节")[0].split():
                if token.isdigit():
                    words = int(token)
                    break

    return DoocsRenderResult(
        ok=True,
        html=html,
        theme=DOOCS_THEMES.get(theme, theme),
        reading_minutes=minutes,
        words=words,
    )


def render_with_fallback(
    markdown: str,
    theme: str = "default",
    *,
    verify: bool = True,
    timeout: float = 90.0,
) -> DoocsRenderResult:
    """优先用官方管线；官方不可用或失败时回退到自研引擎。

    自研引擎的三个主题（academic / minimal / modern）通过
    :data:`THEME_BRIDGE` 映射到官方主题名；官方管线失败时，
    直接用对应的自研主题渲染，保证功能永远可用。
    """
    result = render_markdown(markdown, theme, timeout=timeout)
    if result.ok:
        if verify:
            ok, missing = verify_oocs_fidelity(markdown, result.html)
            if not ok:
                # 内容对不上就不要输出——宁可回退，也不给一份丢了段落的稿子
                return _fallback_result(markdown, theme, error=f"官方渲染正文保真校验失败：{missing}")
        return result

    return _fallback_result(markdown, theme, error=result.error)


def _fallback_result(markdown: str, theme: str, *, error: str) -> DoocsRenderResult:
    """回退到自研引擎渲染。"""
    from .engine import render_html_document  # 局部导入避免循环依赖
    from .themes import get_theme

    local_key = next((k for k, v in THEME_BRIDGE.items() if v == theme), "academic")
    local_theme = get_theme(local_key)
    html = render_html_document(markdown, local_theme)
    return DoocsRenderResult(
        ok=True,
        html=html,
        theme=f"{DOOCS_THEMES.get(theme, theme)}（自研回退）",
        fallback=True,
        error=error,
    )


# --------------------------------------------------------------------------- #
# 卫途品牌主题
# --------------------------------------------------------------------------- #


def render_brand_theme(
    markdown: str,
    theme_key: str = "weitu",
    *,
    overrides: Optional[Dict[str, Any]] = None,
    verify: bool = True,
    timeout: float = 90.0,
) -> DoocsRenderResult:
    """用卫途品牌主题渲染。

    品牌主题是「官方主题底板 + 官方 CSS 变量 + customCSS」的组合，
    **不重新实现渲染引擎**——底层仍是 doocs/md 官方管线。

    ``overrides`` 可覆盖单个参数（如 ``primary_color`` / ``font_size`` /
    ``line_height`` / ``paragraph_spacing``），用于用户临时调参。

    覆盖走 :func:`sciweaver.rendering.brand_themes.get_brand_theme_with_overrides`
    ——改的是 dataclass 字段，所以 ``customCSS`` 里的占位符和官方 CSS 变量
    **同时**跟着变，不会出现"主色改了但自定义样式还是旧颜色"。
    """
    from .brand_themes import get_brand_theme_with_overrides  # 局部导入避免循环依赖

    brand = get_brand_theme_with_overrides(theme_key, overrides)
    options = brand.to_render_options()

    base_theme = str(options.pop("theme", "default"))
    options["theme"] = base_theme

    result = render_markdown(
        markdown,
        base_theme,
        primary_color=str(options.get("primaryColor", "")) or None,
        font_size=str(options.get("fontSize", "")) or None,
        line_height=str(options.get("lineHeight", "")) or None,
        justify=bool(options.get("isUseJustify", False)),
        indent=bool(options.get("isUseIndent", False)),
        timeout=timeout,
        extra_options=options if options else None,
    )
    if not result.ok:
        # 品牌样式依赖 Node。失败时保留本地预览，同时明确标出样式已回退。
        fallback = _fallback_result(markdown, base_theme, error=result.error)
        if verify and not verify_oocs_fidelity(markdown, fallback.html)[0]:
            return DoocsRenderResult(ok=False, error="备用样式未通过正文校验，请核对原稿。")
        return fallback

    if verify:
        ok, missing = verify_oocs_fidelity(markdown, result.html)
        if not ok:
            return _fallback_result(markdown, base_theme, error=f"官方渲染正文保真校验失败：{missing}")

    result.theme = brand.label
    return result


def brand_theme_options() -> List[Dict[str, Any]]:
    """给 UI 用的品牌主题选项。"""
    from .brand_themes import brand_theme_to_dicts  # 局部导入避免循环依赖

    return brand_theme_to_dicts()


# --------------------------------------------------------------------------- #
# 保真校验
# --------------------------------------------------------------------------- #

_TAG_RE = re.compile(r"<[^>]+>")


def _html_to_text(html: str) -> str:
    """把 HTML 抽成纯文本（够用于保真比对，不追求完美还原）。

    标签剥离后用空格替换，会在 ``<em>``/``<strong>`` 边界留下多余空格
    （"N Engl J Med." 变成 "N Engl J Med . "）。因此这里额外产出一份
    **去掉全部空白**的紧凑文本，比对时任一形态命中即算通过。
    """
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    text = _TAG_RE.sub(" ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )
    return re.sub(r"\s+", " ", text)


def _norm(text: str) -> str:
    """归一化：去掉所有空白，便于逐行比对。"""
    return re.sub(r"\s+", "", text)


def _han(text: str) -> str:
    """只保留汉字（与标点、数字、拉丁字母无关）。

    为什么需要这一步：官方管线会把脚注上标插在句子中间，渲染成
    ``这个过程 潜伏期长达 20～40 年 [1] 。``——数字与标点被打断，
    但**汉字序列是连续的、没被破坏的**。只比汉字既能发现真正的内容丢失，
    又不会被脚注标记、强调标签（``<strong>``）、空格差异干扰。

    对纯英文稿件这段为空，此时退回用 :func:`_norm` 的结果比对。
    """
    return re.sub(r"[^一-鿿]", "", text)


def _comparable(text: str) -> str:
    """比对用的归一化文本。

    规则：整段**只要有一个汉字**，就只比汉字序列（数字、标点、拉丁字母
    一律忽略）——这样能避开脚注上标、强调标签造成的标点/空格差异。

    整段没有汉字时（纯英文文献名、纯年份），比去掉空白后的全文；
    这类内容官方渲染不会改动，能对上。
    """
    han = _han(text)
    return han if han else _norm(text)


def verify_oocs_fidelity(markdown: str, html: str) -> Tuple[bool, str]:
    """校验官方渲染没有丢正文。

    自研引擎用的是「解析结果 == 原稿文字」的严格相等校验；官方管线会额外
    生成脚注区块、阅读时长等附加内容，还会把脚注上标插在句子中间
    （"潜伏期长达 20～40 年[1]。"），所以这里改成**分段包含性**校验：

    把原稿每一行拆成较短的句子片段，逐段确认它出现在渲染后的纯文本里。
    这样既能发现整段丢失，又不会被脚注上标打断。

    返回 ``(是否通过, 缺失内容摘要)``。
    """
    from .engine import _markdown_source_text  # 局部导入避免循环依赖

    plain = _html_to_text(html)
    #: 两种可接受形态：汉字序列优先，其次去空白全文
    rendered_forms = {c for c in (_han(plain), _norm(plain)) if c}
    missing: List[str] = []
    for line in _markdown_source_text(markdown).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # 跳过纯结构行（标题符号、列表符号、表格分隔线等）
        if stripped.startswith(("|", "#", ">", "-", "*", "```")) and len(stripped) < 4:
            continue
        for fragment in _split_fragments(stripped):
            comparable = _comparable(fragment)
            if not comparable:
                continue
            # 命中任一形态即算通过
            if any(comparable in form for form in rendered_forms):
                continue
            missing.append(fragment[:60])
            if len(missing) >= 5:
                return (False, "；".join(missing))
    return (not missing, "；".join(missing) if missing else "")


def _split_fragments(line: str, limit: int = 18) -> List[str]:
    """把一行拆成便于逐段比对的短片段。

    只切**纯中文长句**：以中文句号/问号/叹号/分号为界，再长按逗号切。

    含拉丁字母的行不切——英文文献名被切碎后必然匹配不上（官方渲染会在
    强调标签边界插空格）。含非汉字数字的行（如表格里的年份）也不切，
    因为 ``_markdown_source_text`` 会把表格单元格拆成独立行，切了必错。
    """
    if len(line) <= limit or not _han(line) or _has_latin(line):
        return [line]
    parts = re.split(r"(?<=[。？！；])", line)
    fragments: List[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        fragments.extend(_split_long(part, limit))
    return fragments or [line]


def _has_latin(text: str) -> bool:
    """是否含有拉丁字母。"""
    return bool(re.search(r"[A-Za-z]", text))


def _split_long(part: str, limit: int) -> List[str]:
    """把过长的中文片段按逗号继续切，直到每段短于 ``limit``。"""
    if len(part) <= limit:
        return [part]
    sub = re.split(r"(?<=[，、])", part)
    out: List[str] = []
    for s in sub:
        s = s.strip()
        if not s:
            continue
        if len(s) > limit:
            # 连逗号都没有的长句：按固定长度硬切，保证能逐段比对
            for i in range(0, len(s), limit):
                out.append(s[i : i + limit])
        else:
            out.append(s)
    return out


def preview_document(markdown: str, theme: str = "default", *, timeout: float = 90.0) -> str:
    """手机端预览文档。

    官方管线产出的是**公众号兼容的内联样式 HTML**，本身就能在浏览器里直接
    打开；这里额外套一层 375px 视口容器，模拟公众号阅读宽度。
    """
    result = render_with_fallback(markdown, theme, timeout=timeout)
    body = result.html
    # 官方产物是完整 HTML 文档；预览时把 body 内容抠出来重新套壳。
    inner = _extract_body(body)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>SciWeaver 排版预览</title>
<style>
  html, body {{ margin:0; padding:0; background:#f4f4f5; }}
  .sw-phone {{
    max-width: 375px; margin: 0 auto; background: #fff;
    box-shadow: 0 0 0 1px rgba(0,0,0,.06);
    min-height: 100vh;
  }}
  .sw-phone > section, .sw-phone > div {{ padding: 16px 14px 40px; }}
</style>
</head>
<body>
<div class="sw-phone">
{inner}
</div>
</body>
</html>
"""


def _extract_body(html: str) -> str:
    """从完整 HTML 文档里取出 ``<body>`` 内的内容。"""
    lowered = html.lower()
    start = lowered.find("<body")
    if start == -1:
        return html
    start = lowered.find(">", start) + 1
    end = lowered.rfind("</body>")
    if end == -1 or end < start:
        return html[start:]
    return html[start:end].strip()


def to_clipboard_html(markdown: str, theme: str = "default", *, timeout: float = 90.0) -> str:
    """返回可直接粘进公众号编辑器的富文本 HTML。

    官方产物里的 ``<style>`` 块已把样式内联化到选择器上；公众号编辑器
    会丢弃 ``<style>`` 标签，所以这里把 ``<style>`` 内容转成 ``style``
    属性挂在对应元素上会非常笨重。doocs/md 官方 Web 版的做法是依赖
    ``#output`` 容器 + 保留 ``<style>``（公众号实际是保留的），因此这里
    **保留 style 块**，与官方行为一致。
    """
    result = render_with_fallback(markdown, theme, timeout=timeout)
    if not result.ok:
        return ""
    return _extract_body(result.html)


def theme_options() -> List[Dict[str, str]]:
    """给 UI 用的官方主题选项。"""
    return [
        {"key": key, "label": DOOCS_THEMES[key], "name": key}
        for key in DOOCS_THEME_ORDER
    ]


def bridge_sciweaver_theme(local_theme_key: str) -> str:
    """SciWeaver 主题 key → 官方主题 key。"""
    return THEME_BRIDGE.get(local_theme_key, "default")


# --------------------------------------------------------------------------- #
# 官方 Web 编辑器深链
# --------------------------------------------------------------------------- #

#: 官方 Web 版的默认地址（本机 vite dev server）
WEB_EDITOR_BASE = "http://127.0.0.1:5173/md/"

#: 稿件托管服务的默认端口（供官方编辑器抓取）
SERVE_PORT = 8765


def web_editor_available() -> bool:
    """官方 Web 版是否在本机运行中。"""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(WEB_EDITOR_BASE, timeout=3) as resp:
            return resp.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


class _DraftServer:
    """把稿件以 HTTP 形式提供给官方编辑器抓取。

    为什么不用 Streamlit 的 ``static/`` 目录：实测 ``/app/static/<name>``
    返回的是 Streamlit 应用页（``content-type: text/html``），不是文件本身。
    所以这里起一个**极小的本地静态服务**——Python 标准库，无新依赖，
    只监听 127.0.0.1，只暴露 ``data/exports`` 目录下的稿件文件。

    服务是**按需**启动的：``publish_to_web_editor`` 第一次调用时才拉起，
    进程退出时随之结束。
    """

    _instance: Optional["_DraftServer"] = None
    _lock = threading.Lock()

    def __init__(self, root: Path, port: int = SERVE_PORT) -> None:
        self.root = root
        self.port = port
        self._server = None
        self._thread = None

    @classmethod
    def instance(cls, root: Path, port: int = SERVE_PORT) -> "_DraftServer":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(root, port)
            return cls._instance

    def start(self) -> bool:
        """启动服务；已在运行返回 True。"""
        if self._server is not None:
            return True
        try:
            from http.server import SimpleHTTPRequestHandler
            from socketserver import ThreadingTCPServer

            root = str(self.root)

            class _Handler(SimpleHTTPRequestHandler):
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    super().__init__(*args, directory=root, **kwargs)

                def _allowed(self):
                    import re
                    return bool(re.fullmatch(r"/sciweaver_[0-9a-f]{10}\.md", self.path))

                def do_GET(self):
                    if not self._allowed():
                        self.send_error(404)
                        return
                    super().do_GET()

                def do_HEAD(self):
                    if not self._allowed():
                        self.send_error(404)
                        return
                    super().do_HEAD()

                def list_directory(self, path):
                    self.send_error(404)
                    return None

                def end_headers(self) -> None:
                    # 官方编辑器跑在 5173 端口，来 8765 取稿件属于**跨源**请求，
                    # 没有 CORS 头浏览器会直接报 "Failed to fetch"。
                    origin = self.headers.get("Origin", "")
                    if origin in {"http://127.0.0.1:5173", "http://localhost:5173"}:
                        self.send_header("Access-Control-Allow-Origin", origin)
                        self.send_header("Vary", "Origin")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Cache-Control", "no-store")
                    super().end_headers()

                def log_message(self, *args: Any) -> None:  # 静音
                    pass

            self._server = ThreadingTCPServer(("127.0.0.1", self.port), _Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(
                target=self._server.serve_forever, name="sciweaver-draft-server", daemon=True
            )
            self._thread.start()
            return True
        except OSError:
            self._server = None
            return False

    def publish(self, filename: str, content: str) -> Optional[str]:
        """写入稿件并返回可访问 URL；失败返回 None。"""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / filename).write_text(content, encoding="utf-8")
        except OSError:
            return None
        if not self.start():
            return None
        return f"http://127.0.0.1:{self.port}/{filename}"

    def alive(self) -> bool:
        return self._server is not None


def publish_to_web_editor(markdown: str, *, port: int = SERVE_PORT) -> Optional[str]:
    """把稿件发布到本地托管服务，返回可供官方编辑器抓取的 URL。

    官方编辑器支持 ``?open=<URL>`` 深链：打开后会弹出「从网络链接导入」
    对话框并**自动**拉取该 URL 的内容（见官方
    ``apps/web/src/composables/useDeepLinkImport.ts``）。

    返回 ``None`` 表示发布失败（端口被占用 / 目录不可写），
    调用方应回退到只给官方编辑器首页。
    """
    import uuid

    server = _DraftServer.instance(project_root() / "data" / "exports" / "web_editor", port)
    name = f"sciweaver_{uuid.uuid4().hex[:10]}.md"
    return server.publish(name, markdown)


def web_editor_url(markdown: str, *, port: int = SERVE_PORT) -> str:
    """生成「把当前稿件送进官方编辑器」的深链。

    调用前会先把稿件发布到本地托管服务；失败时回退到官方编辑器首页。
    """
    from urllib.parse import quote

    try:
        content_url = publish_to_web_editor(markdown, port=port)
    except Exception:  # noqa: BLE001 - 失败不应让整个排版页崩掉
        content_url = None
    if not content_url:
        return WEB_EDITOR_BASE
    return f"{WEB_EDITOR_BASE}?open={quote(content_url, safe='')}"
