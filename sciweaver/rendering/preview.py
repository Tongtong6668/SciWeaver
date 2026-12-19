"""生成品牌主题的**预览文档**（带阅读留白外壳）。

为什么要外壳：官方 doocs/md 把左右留白放在**预览容器**上，
而不是内容本身——因为粘贴到公众号编辑器时，公众号自带正文边距，
内容再带 padding 会出现双重缩进。本模块与官方保持一致：

* 预览文档：``.sw-phone`` 容器带左右留白，模拟 375px 阅读宽度；
* 复制内容：``.container`` 本身不带 padding，粘进公众号不双重缩进。
"""

from __future__ import annotations

import re
from typing import List, Optional

from .doocs import _extract_body, render_brand_theme, render_markdown

#: 预览外壳的左右留白（px）——对齐官方 Web 版的阅读观感
PREVIEW_PADDING_X = 14
PREVIEW_PADDING_TOP = 16
PREVIEW_PADDING_BOTTOM = 40

_PREVIEW_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>SciWeaver 排版预览</title>
<style>
  html, body {{ margin:0; padding:0; background:#f4f4f5; }}
  .sw-phone {{
    max-width: {width}px; margin: 0 auto; background: #fff;
    box-shadow: 0 0 0 1px rgba(0,0,0,.06);
    min-height: 100vh;
  }}
  .sw-phone > section, .sw-phone > div {{ padding: {top}px {side}px {bottom}px; }}
</style>
</head>
<body>
<div class="sw-phone">
{inner}
</div>
</body>
</html>
"""


def _shell(inner: str, width: int = 375) -> str:
    return _PREVIEW_SHELL.format(
        inner=inner,
        width=680 if width == 680 else 375,
        top=PREVIEW_PADDING_TOP,
        side=PREVIEW_PADDING_X,
        bottom=PREVIEW_PADDING_BOTTOM,
    )


def preview_brand_document(
    markdown: str,
    theme_key: str = "weitu",
    *,
    overrides: Optional[dict] = None,
    timeout: float = 90.0,
) -> str:
    """品牌主题的 375px 预览文档。"""
    result = render_brand_theme(
        markdown, theme_key, overrides=overrides, verify=False, timeout=timeout
    )
    if not result.ok:
        return ""
    return _shell(_extract_body(result.html))


def preview_official_document(
    markdown: str,
    theme: str = "default",
    *,
    timeout: float = 90.0,
) -> str:
    """官方主题的 375px 预览文档（与 :func:`preview_brand_document` 同壳）。"""
    result = render_markdown(markdown, theme, timeout=timeout)
    if not result.ok:
        return ""
    return _shell(_extract_body(result.html))


def preview_rendered_html(rendered_html: str, *, width: int = 375) -> str:
    """Use the exact same verified render for preview and export."""
    return _shell(_extract_body(rendered_html), width)


# This control exists only in the preview iframe. The document used for download
# never contains editor controls, scripts, or the phone's extra side margins.
_COPY_BAR = """<div id="sw-tools" style="position:sticky;top:0;background:#fff;z-index:10;display:flex;
align-items:center;gap:12px;padding:9px 12px;border-bottom:1px solid #dce6e1">
<button type="button" style="cursor:pointer;white-space:nowrap;color:#105849;background:#eef6f2;
border:1px solid #b5d8cc;border-radius:6px;padding:6px 12px;font-size:14px">复制微信正文</button>
<span role="status" style="color:#526d66;font:13px/1.5 sans-serif">保留正文格式</span></div>"""

_COPY_SCRIPT = """<script>
(() => {
  const tools = document.getElementById("sw-tools");
  const feedback = tools.querySelector('[role="status"]');
  const root = document.querySelector(".sw-phone");
  const article = ARTICLE_NODE;
  tools.querySelector("button").addEventListener("click", async () => {
    if (!article) {
      feedback.textContent = "未识别到正文，请下载 HTML";
      return;
    }
    const html = article === root ? root.innerHTML : article.outerHTML;
    const plain = article.innerText;
    const selection = window.getSelection();
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/html": new Blob([html], {type: "text/html"}),
        "text/plain": new Blob([plain], {type: "text/plain"})
      })]);
    } catch {
      const range = document.createRange();
      if (article === root) range.selectNodeContents(article);
      else range.selectNode(article);
      selection.removeAllRanges();
      selection.addRange(range);
      const copy = event => {
        if (!event.clipboardData) return;
        event.clipboardData.setData("text/html", html);
        event.clipboardData.setData("text/plain", plain);
        event.preventDefault();
      };
      document.addEventListener("copy", copy);
      let ok = false;
      try { ok = document.execCommand("copy"); } catch {}
      document.removeEventListener("copy", copy);
      if (!ok) {
        feedback.textContent = "正文已选中，请按 Ctrl+C 或手动复制";
        return;
      }
      selection.removeAllRanges();
    }
    feedback.textContent = "已复制正文，请粘贴后核对图片和格式";
  });
})();
</script>"""


def editor_preview(rendered_html: str, *, width: int = 375, publication: bool = False) -> str:
    """Copy only article content, excluding the preview shell and WeChat editor byline."""
    page = preview_rendered_html(rendered_html, width=width)
    # Publication.document puts its header and article in separate sibling sections.
    node = 'root.querySelector(":scope > div > section:last-child")' if publication else "root"
    script = _COPY_SCRIPT.replace("ARTICLE_NODE", node)
    head, end, tail = page.rpartition("</body>")
    return head.replace("<body>", "<body>" + _COPY_BAR, 1) + script + end + tail
