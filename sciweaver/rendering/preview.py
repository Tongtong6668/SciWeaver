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
    max-width: 375px; margin: 0 auto; background: #fff;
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


def _shell(inner: str) -> str:
    return _PREVIEW_SHELL.format(
        inner=inner,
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


def preview_rendered_html(rendered_html: str) -> str:
    """Use the exact same verified render for preview and export."""
    return _shell(_extract_body(rendered_html))
