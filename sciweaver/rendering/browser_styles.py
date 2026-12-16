"""浏览器计算样式客户端（项目侧）。

对应任务书 4.1「优秀公众号排版案例库」的参数提取环节。

**核心原则：不猜样式，问浏览器。**

正则扫描 CSS 声明只能得到"声明了什么"，得不到"最终是什么"。
官方主题底板（``h2 { background: #28594B }``）与自定义样式
（``.container h2 { background: transparent }``）同时存在于同一份 CSS 里，
谁生效由层叠规则决定——只有浏览器算得准。

因此本模块把 HTML 交给 Chromium，用 ``getComputedStyle()`` 读出真正生效的
样式，再把结果整理成案例参数。

**运行时关系**
------------
项目 venv 里**没有** Playwright（本机 Playwright 装在 WorkBuddy 内置
Python 里）。做法与既有 doocs/md 渲染桥接（子进程调 node）一致：
找到带 Playwright 的解释器，**子进程**调用 ``scripts/probe_styles.py``。

找不到可用解释器或浏览器时，**如实返回不可用**，不静默退回正则推断——
宁可没有参数，也不要给出一份编造的样式。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

#: 探测的目标元素——与 scripts/probe_styles.py 保持一致
PROBE_TARGETS: List[str] = [
    "body",
    "container",
    "h1",
    "h2",
    "h3",
    "p",
    "blockquote",
    "ul",
    "ol",
    "li",
    "table",
    "th",
    "td",
    "img",
    "figure",
    "figcaption",
    "a",
    "code",
    "pre",
]

#: 默认视口——手机端与桌面端分别保存
DEFAULT_VIEWPORTS: List[int] = [375, 1440]

#: 参数来源标记
SOURCE_MANUAL = "manual"
SOURCE_RENDERED = "rendered"
SOURCE_MODEL = "model"
#: 浏览器实测（本模块产出）
SOURCE_BROWSER = "browser"

SOURCE_LABELS: Dict[str, str] = {
    SOURCE_MANUAL: "人工录入",
    SOURCE_RENDERED: "渲染配置",
    SOURCE_MODEL: "模型推断",
    SOURCE_BROWSER: "浏览器实测",
}

#: 案例来源类型
SOURCE_SCREENSHOT = "screenshot"
SOURCE_HTML = "html"
SOURCE_MARKDOWN = "markdown"
SOURCE_SELF_PUBLISHED = "self_published"
SOURCE_LINK = "link"

CASE_SOURCE_LABELS: Dict[str, str] = {
    SOURCE_SCREENSHOT: "截图",
    SOURCE_HTML: "HTML",
    SOURCE_MARKDOWN: "已有 Markdown 案例",
    SOURCE_SELF_PUBLISHED: "本人已发布文章",
    SOURCE_LINK: "公众号链接",
}


@dataclass
class ProbeResult:
    """一次浏览器实测的结果。"""

    ok: bool
    engine: str = ""
    #: 视口宽度 → 该视口下探测到的元素样式
    viewports: Dict[int, Dict[str, Dict[str, Any]]] = field(default_factory=dict)
    #: 未能加载的外部样式表（每个视口一份）
    missing_external_styles: Dict[int, List[str]] = field(default_factory=dict)
    #: 被拦截的外部请求
    blocked_requests: Dict[int, List[str]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def is_complete(self) -> bool:
        """结果是否完整——外部样式没加载全就不算完整。"""
        if not self.ok:
            return False
        return not any(self.missing_external_styles.values())

    def element(self, viewport: int, key: str) -> Dict[str, Any]:
        """取某个视口下某个元素的探测结果（不存在返回未检测）。"""
        entry = self.viewports.get(viewport, {}).get(key)
        if not entry:
            return {"detected": False, "count": 0, "styles": {}}
        return entry

    def styles(self, viewport: int, key: str) -> Dict[str, str]:
        """取某个视口下某个元素的计算样式。"""
        return dict(self.element(viewport, key).get("styles") or {})


# --------------------------------------------------------------------------- #
# 解释器定位
# --------------------------------------------------------------------------- #


def _candidate_interpreters() -> List[Path]:
    """找出可能装有 Playwright 的 Python 解释器。

    顺序：项目 venv → WorkBuddy 内置 Python → PATH 上的 python。
    """
    candidates: List[Path] = []

    # 1) 当前解释器（项目 venv 运行 Streamlit 时就是它）
    if sys.executable:
        candidates.append(Path(sys.executable))

    # 2) WorkBuddy 内置 Python（Playwright 实际装在这里）
    wb_root = Path.home() / ".workbuddy" / "binaries" / "python" / "envs"
    if wb_root.exists():
        for env_dir in sorted(wb_root.iterdir()):
            for rel in ("Scripts/python.exe", "bin/python"):
                path = env_dir / rel
                if path.exists():
                    candidates.append(path)

    # 3) PATH 上的 python
    for name in ("python", "python3"):
        from shutil import which

        found = which(name)
        if found:
            candidates.append(Path(found))

    # 去重并保持顺序
    seen: set = set()
    unique: List[Path] = []
    for path in candidates:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _has_playwright(interpreter: Path) -> bool:
    """检查某解释器是否装了 Playwright。"""
    try:
        result = subprocess.run(
            [str(interpreter), "-c", "import playwright; print('ok')"],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and b"ok" in result.stdout


def find_playwright_interpreter() -> Optional[Path]:
    """找到带 Playwright 的解释器。找不到返回 ``None``。"""
    for interpreter in _candidate_interpreters():
        if _has_playwright(interpreter):
            return interpreter
    return None


# --------------------------------------------------------------------------- #
# 探测入口
# --------------------------------------------------------------------------- #


def probe_html_styles(
    html: str,
    *,
    viewports: Optional[Sequence[int]] = None,
    timeout: float = 180.0,
) -> ProbeResult:
    """对 HTML 做浏览器计算样式探测。

    参数
    ----
    html
        要探测的完整 HTML（含 ``<style>``）。
    viewports
        视口宽度列表，默认 ``[375, 1440]``（手机端 + 桌面端）。

    返回
    ----
    :class:`ProbeResult`
        失败时 ``ok=False`` 并带 ``error``，**不会**退回正则推断。
    """
    widths = list(viewports or DEFAULT_VIEWPORTS)
    interpreter = find_playwright_interpreter()
    if interpreter is None:
        return ProbeResult(
            ok=False,
            error=(
                "未找到可用的 Playwright 解释器（Playwright 未安装在项目 venv，"
                "且 WorkBuddy 内置 Python 中也不可用）"
            ),
        )

    script = Path(__file__).resolve().parents[2] / "scripts" / "probe_styles.py"
    if not script.exists():
        return ProbeResult(ok=False, error=f"探针脚本不存在：{script}")

    with tempfile.TemporaryDirectory(prefix="sciweaver_probe_") as tmp:
        tmp_dir = Path(tmp)
        html_path = tmp_dir / "case.html"
        html_path.write_text(html or "", encoding="utf-8")
        out_path = tmp_dir / "result.json"

        cmd = [
            str(interpreter),
            str(script),
            "--html",
            str(html_path),
            "--out",
            str(out_path),
        ]
        for width in widths:
            cmd += ["--viewport", str(width)]

        try:
            subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                cwd=str(tmp_dir),
            )
        except subprocess.TimeoutExpired:
            return ProbeResult(ok=False, error=f"浏览器探测超时（>{timeout:.0f}s）")
        except (OSError, subprocess.SubprocessError) as exc:
            return ProbeResult(ok=False, error=f"无法启动探针进程：{exc}")

        if not out_path.exists():
            return ProbeResult(ok=False, error="探针未产出结果文件")

        try:
            raw = json.loads(out_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            return ProbeResult(ok=False, error=f"探针结果解析失败：{exc}")

    if not raw.get("ok"):
        return ProbeResult(ok=False, error=str(raw.get("error") or "探针执行失败"))

    result = ProbeResult(
        ok=True,
        engine=str(raw.get("engine") or ""),
        warnings=[str(w) for w in (raw.get("warnings") or [])],
    )
    for viewport in raw.get("viewports") or []:
        width = int(viewport.get("width") or 0)
        if not width:
            continue
        result.viewports[width] = dict(viewport.get("elements") or {})
        result.missing_external_styles[width] = list(viewport.get("missing_external_styles") or [])
        result.blocked_requests[width] = list(viewport.get("blocked_requests") or [])
    return result


# --------------------------------------------------------------------------- #
# 实测结果 → 案例参数
# --------------------------------------------------------------------------- #


def _rgb_to_hex(value: str) -> str:
    """``rgb(40, 89, 75)`` → ``#28594B``；透明或非法值返回空串。"""
    text = (value or "").strip().lower()
    if not text or text in ("transparent", "rgba(0, 0, 0, 0)", "none"):
        return ""
    if text.startswith("#"):
        return text.upper()
    if text.startswith("rgb("):
        inner = text[4:-1]
        parts = [p.strip() for p in inner.split(",")]
        if len(parts) < 3:
            return ""
        try:
            r, g, b = (int(float(p)) for p in parts[:3])
        except ValueError:
            return ""
        if len(parts) >= 4 and parts[3].startswith("0"):
            return ""  # 全透明
        return "#%02X%02X%02X" % (r, g, b)
    return ""


def _has_visible_border(value: str) -> bool:
    """``3px solid rgb(...)`` → True；``0px none rgb(...)`` → False。"""
    text = (value or "").strip().lower()
    if not text or text.startswith("0px") or " none " in f" {text} ":
        return False
    parts = text.split()
    if len(parts) >= 2 and parts[1] == "none":
        return False
    return bool(parts and parts[0] not in ("0px", "0"))


def _px(value: str) -> Optional[float]:
    text = (value or "").strip()
    if text.endswith("px"):
        try:
            return float(text[:-2])
        except ValueError:
            return None
    return None


def describe_heading(styles: Dict[str, str]) -> str:
    """由计算样式描述标题层级的表现方式。"""
    traits: List[str] = []
    if _has_visible_border(styles.get("borderBottom", "")):
        traits.append("下划线")
    if _has_visible_border(styles.get("borderLeft", "")):
        traits.append("左竖线")
    radius = _px(styles.get("borderRadius", "0px"))
    if radius:
        traits.append("圆角")
    background = styles.get("backgroundColor", "")
    if _rgb_to_hex(background):
        traits.append("色块")
    if (styles.get("textAlign", "") or "").lower() == "center":
        traits.append("居中")
    if not traits:
        traits.append("无装饰")
    return " + ".join(traits)


def describe_quote(styles: Dict[str, str]) -> str:
    """由计算样式描述引用块样式。"""
    traits: List[str] = []
    if _rgb_to_hex(styles.get("backgroundColor", "")):
        traits.append("底色")
    if _has_visible_border(styles.get("borderLeft", "")):
        traits.append("左侧竖线")
    radius = _px(styles.get("borderRadius", "0px"))
    if radius:
        traits.append("圆角")
    if not traits:
        traits.append("无装饰")
    return " + ".join(traits)


def describe_caption(styles: Dict[str, str]) -> str:
    """由计算样式描述图注样式。"""
    traits: List[str] = []
    if (styles.get("textAlign", "") or "").lower() == "center":
        traits.append("居中")
    size = _px(styles.get("fontSize", ""))
    if size and size <= 14:
        traits.append("小字")
    if not traits:
        traits.append("无特殊样式")
    return " + ".join(traits)


def describe_image(styles: Dict[str, str]) -> str:
    """由计算样式描述图片布局。"""
    traits: List[str] = []
    if (styles.get("display", "") or "").lower() == "block":
        traits.append("块级")
    radius = _px(styles.get("borderRadius", "0px"))
    if radius:
        traits.append("圆角")
    if not traits:
        traits.append("默认")
    return " + ".join(traits)


def params_from_probe(result: ProbeResult, viewport: int) -> Dict[str, str]:
    """把某个视口的实测结果整理成案例参数。

    **只使用实际存在的元素**——不存在的一律留空，由调用方标记"未检测"，
    绝不凭空推断。
    """
    params: Dict[str, str] = {}

    h2 = result.styles(viewport, "h2")
    h3 = result.styles(viewport, "h3")
    paragraph = result.styles(viewport, "p")
    quote = result.styles(viewport, "blockquote")
    caption = result.styles(viewport, "figcaption")
    image = result.styles(viewport, "img")

    # 主色：优先取 h2 的文字色（卫途主题主色即标题色）
    primary = _rgb_to_hex(h2.get("color", "")) or _rgb_to_hex(h3.get("color", ""))
    if primary:
        params["primary_color"] = primary

    # 辅助色：引用块底色
    secondary = _rgb_to_hex(quote.get("backgroundColor", ""))
    if secondary:
        params["secondary_color"] = secondary

    if paragraph.get("fontSize"):
        params["body_font_size"] = paragraph["fontSize"]
    if paragraph.get("lineHeight"):
        params["line_height"] = paragraph["lineHeight"]
    if paragraph.get("letterSpacing"):
        params["letter_spacing"] = paragraph["letterSpacing"]

    # 段落间距：正文段落的上下外边距（取较大者，避免相邻段折叠后不一致）
    margin_top = _px(paragraph.get("marginTop", ""))
    margin_bottom = _px(paragraph.get("marginBottom", ""))
    if margin_top is not None and margin_bottom is not None:
        params["paragraph_gap"] = f"{max(margin_top, margin_bottom):g}px"
    elif margin_bottom is not None:
        params["paragraph_gap"] = f"{margin_bottom:g}px"

    # 标题层级：H1/H2/H3 分别描述
    heading_parts: List[str] = []
    for level in ("h1", "h2", "h3"):
        styles = result.styles(viewport, level)
        if not styles:
            continue
        heading_parts.append(f"{level.upper()} {describe_heading(styles)}")
    if heading_parts:
        params["heading_levels"] = " / ".join(heading_parts)

    if quote:
        params["quote_style"] = describe_quote(quote)
    if caption:
        params["caption_style"] = describe_caption(caption)
    if image:
        params["image_layout"] = describe_image(image)

    return params


def detected_elements(result: ProbeResult, viewport: int) -> Dict[str, bool]:
    """各目标元素在该视口下是否真实存在。"""
    out: Dict[str, bool] = {}
    for key in PROBE_TARGETS:
        out[key] = bool(result.element(viewport, key).get("detected"))
    return out
