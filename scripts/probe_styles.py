"""浏览器计算样式探针（独立脚本）。

为什么单独一个脚本
------------------
本项目的运行时是项目 venv（Streamlit），而 **Playwright 安装在 WorkBuddy
内置 Python 里**——项目 venv 没有 playwright 包，也不该为了取样式去装
浏览器。做法与既有 doocs/md 渲染桥接（子进程调 node）一致：**子进程调用**。

用法
----
    python probe_styles.py --html <文件> --out <结果.json> [--viewport 375 ...]

安全约束
--------
1. **禁止执行用户脚本**——浏览器上下文设 ``java_script_enabled=False``，
   页面里的 ``<script>`` 与内联事件都不会跑；但 ``page.evaluate`` 仍可用
   （它是调试协议注入，不受页面脚本开关影响），照样能取计算样式。
2. **默认阻止外部网络请求**——所有 http/https/ws/wss 请求一律 abort。
   外部样式因此不会生效，提取结果会被标记为**不完整**。
3. **不访问本地任意路径**——只允许读取本脚本所在临时目录内的 ``file://``
   资源，其余一律 abort。
4. **不把未加载的外部样式当成已验证样式**——外部样式表被拦下时，
   在结果里如实写明缺了什么。

输出 JSON 结构
--------------
    {
      "ok": true,
      "engine": "chromium-1255",
      "viewports": [
        {
          "width": 375,
          "elements": {
            "h2": {"detected": true, "count": 3, "styles": {...}},
            "img": {"detected": false, "count": 0, "styles": {}}
          },
          "blocked_requests": ["https://..."],
          "missing_external_styles": ["https://..."]
        }
      ],
      "warnings": ["..."]
    }
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

#: 需要探测的元素——只探测**实际存在**的元素，不存在就标记未检测
PROBE_TARGETS: List[Dict[str, str]] = [
    {"key": "body", "selector": "body"},
    {"key": "container", "selector": ".container"},
    {"key": "h1", "selector": "h1"},
    {"key": "h2", "selector": "h2"},
    {"key": "h3", "selector": "h3"},
    {"key": "p", "selector": "p"},
    {"key": "blockquote", "selector": "blockquote"},
    {"key": "ul", "selector": "ul"},
    {"key": "ol", "selector": "ol"},
    {"key": "li", "selector": "li"},
    {"key": "table", "selector": "table"},
    {"key": "th", "selector": "th"},
    {"key": "td", "selector": "td"},
    {"key": "img", "selector": "img"},
    {"key": "figure", "selector": "figure"},
    {"key": "figcaption", "selector": "figcaption"},
    {"key": "a", "selector": "a"},
    {"key": "code", "selector": "code"},
    {"key": "pre", "selector": "pre"},
]

#: 每次探测读取的计算样式属性
PROBE_PROPERTIES: List[str] = [
    "color",
    "backgroundColor",
    "fontFamily",
    "fontSize",
    "fontWeight",
    "lineHeight",
    "letterSpacing",
    "marginTop",
    "marginBottom",
    "padding",
    "borderLeft",
    "borderBottom",
    "borderRight",
    "borderTop",
    "borderRadius",
    "textAlign",
    "display",
    "width",
    "maxWidth",
]

_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_HREF_RE = re.compile(r"href\s*=\s*[\"']([^\"']+)[\"']", re.I)
_EXTERNAL_RE = re.compile(r"^(?:https?:)?//", re.I)


# --------------------------------------------------------------------------- #
# 浏览器定位
# --------------------------------------------------------------------------- #


def _resolve_chromium(playwright: Any) -> Optional[str]:
    """找一个能用的 Chromium 可执行文件。

    优先用 Playwright 自带的；若版本对不上（本机缓存 1255，而包期望 1243），
    就在 Playwright 缓存目录里扫一个实际存在的。都没有就退回系统 Edge。
    """
    from shutil import which
    candidates: List[str] = [os.environ.get("SCIWEAVER_BROWSER_EXECUTABLE", "")]
    try:
        candidates.append(str(playwright.chromium.executable_path))
    except Exception:  # pragma: no cover - 取决于本机安装状态
        pass

    roots = [
        Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")),
        Path.home() / "AppData" / "Local" / "ms-playwright",
        Path.home() / ".cache" / "ms-playwright",
    ]
    for root in roots:
        if not root or not str(root) or not root.exists():
            continue
        for pattern in (
            "chromium-*/chrome-win64/chrome.exe",
            "chromium-*/chrome-win/chrome.exe",
            "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
            "chromium_headless_shell-*/chrome-win/headless_shell.exe",
        ):
            for found in sorted(root.glob(pattern), reverse=True):
                if found.exists():
                    candidates.append(str(found))

    candidates.extend(which(name) or "" for name in ("chromium", "chromium-browser", "google-chrome", "msedge"))
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def _engine_label(executable: Optional[str]) -> str:
    if not executable:
        return "unknown"
    name = Path(executable).name.lower()
    if "chrome" in name and "shell" not in name:
        return Path(executable).parent.parent.name
    if "shell" in name:
        return Path(executable).parent.parent.name
    return Path(executable).name


# --------------------------------------------------------------------------- #
# 探测
# --------------------------------------------------------------------------- #


def _build_probe_script() -> str:
    """注入页面的取样式脚本。

    页面脚本已被禁用，这里用 ``page.evaluate`` 注入——它是调试协议调用，
    不依赖页面自身的 JS 是否被允许执行。
    """
    return """
    (config) => {
      const targets = config.targets;
      const props = config.props;
      const out = {};
      for (const t of targets) {
        let nodes = [];
        try { nodes = Array.from(document.querySelectorAll(t.selector)); } catch (e) { nodes = []; }
        if (!nodes.length) {
          out[t.key] = { detected: false, count: 0, styles: {} };
          continue;
        }
        const el = nodes[0];
        const cs = getComputedStyle(el);
        const styles = {};
        for (const p of props) {
          let v = '';
          try { v = cs[p]; } catch (e) { v = ''; }
          styles[p] = (v === undefined || v === null) ? '' : String(v);
        }
        out[t.key] = { detected: true, count: nodes.length, styles: styles };
      }
      return out;
    }
    """


def _scan_external_styles(html: str) -> List[str]:
    """扫描 HTML 里引用的外部样式表（http/https 协议外链）。"""
    found: List[str] = []
    for tag in _LINK_RE.findall(html or ""):
        if "stylesheet" not in tag.lower():
            continue
        match = _HREF_RE.search(tag)
        if not match:
            continue
        href = match.group(1).strip()
        if _EXTERNAL_RE.match(href) or href.lower().startswith(("http:", "https:")):
            found.append(href)
    return found


def probe_file(html_path: Path, viewports: List[int], timeout_ms: int = 30000) -> Dict[str, Any]:
    """对本地 HTML 文件做多视口计算样式探测。"""
    from playwright.sync_api import sync_playwright

    html = html_path.read_text(encoding="utf-8", errors="replace")
    allowed_dir = str(html_path.parent.resolve())
    external_styles = _scan_external_styles(html)
    results: List[Dict[str, Any]] = []
    warnings: List[str] = []
    executable = None
    targets_json = json.dumps(PROBE_TARGETS, ensure_ascii=False)
    props_json = json.dumps(PROBE_PROPERTIES, ensure_ascii=False)

    with sync_playwright() as pw:
        executable = _resolve_chromium(pw)
        try:
            browser = pw.chromium.launch(
                headless=True,
                executable_path=executable,
                args=["--disable-gpu", "--no-sandbox"],
            )
        except Exception as exc:
            return {
                "ok": False,
                "error": f"无法启动 Chromium：{exc}",
                "viewports": [],
                "warnings": warnings,
            }
        try:
            for width in viewports:
                blocked: List[str] = []
                context = browser.new_context(
                    viewport={"width": width, "height": 900},
                    java_script_enabled=False,  # 安全：禁止执行用户脚本
                    bypass_csp=False,
                    service_workers="block",
                )

                # Playwright 的路由回调会传 (route, request) 两个位置参数，
                # 因此这里必须用 **kwargs 形式接，否则 route 会被 request 覆盖。
                def _route(_route_obj: Any = None, _request_obj: Any = None, **_: Any) -> None:
                    route = _route_obj
                    if route is None:
                        return
                    url = route.request.url
                    scheme = url.split(":", 1)[0].lower() if ":" in url else ""
                    if scheme in ("http", "https", "ws", "wss"):
                        blocked.append(url)
                        route.abort()
                        return
                    if scheme == "file":
                        try:
                            resolved = str(Path(url.split("?", 1)[0]).resolve())
                        except Exception:
                            resolved = url
                        if resolved.startswith(allowed_dir):
                            route.continue_()
                            return
                        blocked.append(url)
                        route.abort()
                        return
                    route.abort()

                context.route("**/*", _route)
                page = context.new_page()
                try:
                    page.set_content(html, wait_until="load", timeout=timeout_ms)
                    elements = page.evaluate(
                        _build_probe_script(),
                        {"targets": json.loads(targets_json), "props": json.loads(props_json)},
                    )
                except Exception as exc:
                    warnings.append(f"{width}px 视口探测失败：{exc}")
                    elements = {}
                finally:
                    page.close()
                    context.close()

                # 外部样式被拦截 = 没能加载 = 该视口结果不完整。
                # 这里取「HTML 里声明的外部样式」与「实际成功加载的」之差，
                # 拦截掉的自然落在差集里。
                loaded_ok = [
                    href for href in external_styles if href not in set(blocked)
                ]
                missing = [href for href in external_styles if href not in set(loaded_ok)]
                results.append(
                    {
                        "width": width,
                        "elements": elements or {},
                        "blocked_requests": sorted(set(blocked)),
                        "missing_external_styles": missing,
                    }
                )
                if missing:
                    warnings.append(
                        f"{width}px：{len(missing)} 个外部样式表未能加载，提取结果不完整"
                    )
        finally:
            browser.close()

    return {
        "ok": all(bool(v["elements"]) for v in results) and bool(results),
        "engine": _engine_label(executable),
        "viewports": results,
        "warnings": warnings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="浏览器计算样式探针")
    parser.add_argument("--html", required=True, help="本地 HTML 文件路径")
    parser.add_argument("--out", required=True, help="结果 JSON 输出路径")
    parser.add_argument(
        "--viewport",
        type=int,
        action="append",
        default=None,
        help="视口宽度，可重复；默认 375 与 1440",
    )
    args = parser.parse_args(argv)

    html_path = Path(args.html).resolve()
    if not html_path.exists():
        print(json.dumps({"ok": False, "error": f"HTML 不存在：{html_path}"}, ensure_ascii=False))
        return 2
    viewports = args.viewport or [375, 1440]

    try:
        result = probe_file(html_path, viewports)
    except Exception as exc:  # pragma: no cover - 兜底
        print(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
        )
        return 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": result.get("ok"), "out": str(out_path)}, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
