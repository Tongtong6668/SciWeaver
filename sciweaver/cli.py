"""命令行入口：``python -m sciweaver.cli <子命令>``。

存在意义：网页界面适合交互探索，但**验证真实模型端到端能力**需要一条可复现、
可贴进终端记录、无需浏览器的一次性命令。三类场景：

* ``write``  —— Agent 1 端到端：检索 → 证据 → 大纲 → 成稿 → 核查 → 反思 → 交付，
  产物落盘为 Markdown 稿件 / 参考文献 / 审核报告 / 运行日志 / JSON 包。
* ``layout`` —— Agent 2 端到端：Markdown → 排版方案 → 内联样式 HTML → 导出。
* ``doctor`` —— 环境自检：模型是否配置、检索接口是否可达、数据库是否可用。

约定：

* **所有结论标注执行状态**（已运行 / 理论推断 / 未运行），不混用。
* 无 API Key 时进入**演示模式**：检索为真实调用，写作产出带【演示数据】横幅，
  绝不把模拟写作冒充真实模型输出。
* API Key 只从环境变量 / ``.env`` 读取，命令输出里一律脱敏。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import Settings, get_settings
from .knowledge.store import Store
from .llm.client import build_client
from .llm.runtime import TaskModels
from .pipeline.orchestrator import ArticlePipeline, LayoutPipeline
from .rendering.engine import render_html_document, render_with_check
from .rendering.themes import THEME_ORDER, get_theme
from .rendering import doocs as doocs_renderer

# --------------------------------------------------------------------------- #
# 输出辅助
# --------------------------------------------------------------------------- #

_LABEL_WIDTH = 12


def _rule(title: str = "") -> None:
    if title:
        print(f"\n\033[1m── {title} {'─' * max(0, 56 - len(title))}\033[0m")
    else:
        print("─" * 60)


def _kv(key: str, value: Any) -> None:
    print(f"{key:<{_LABEL_WIDTH}} {value}")


def _status_line(label: str, status: str) -> None:
    """按三类执行状态着色输出。"""
    color = {"已运行": "\033[32m", "理论推断": "\033[33m", "未运行": "\033[31m"}.get(status, "")
    reset = "\033[0m" if color else ""
    print(f"{label:<{_LABEL_WIDTH}} {color}{status}{reset}")


def _timestamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


# --------------------------------------------------------------------------- #
# write —— Agent 1 端到端
# --------------------------------------------------------------------------- #


def cmd_write(args: argparse.Namespace) -> int:
    _override_demo_mode(get_settings(), args)
    settings: Settings = get_settings()
    store = Store(settings.db_path)
    models = TaskModels(settings, store)
    settings.ensure_dirs()

    _rule("SciWeaver · 科普文章创作（Agent 1）")
    _kv("选题", args.topic)
    _kv("模型", models.label())
    _status_line("执行模式", "未运行" if models.demo else "已运行")
    if models.demo:
        print(
            "  \033[33m注意\033[0m：演示模式下**检索是真实调用**，"
            "**写作产出为模板占位**（稿件内会带【演示数据】横幅）。"
        )
    _rule()

    out_dir = _resolve_output_dir(args.output, settings, args.topic)
    out_dir.mkdir(parents=True, exist_ok=True)

    pipeline = ArticlePipeline(settings, store)

    def on_step(name: str, message: str, payload: Dict[str, Any]) -> None:
        print(f"  [{name}] {message}")

    started = time.time()
    try:
        package = pipeline.run(
            args.topic,
            on_step=on_step,
            research_rounds=args.rounds,
            reflection_rounds=args.reflect_rounds,
            style_text=args.style or "",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"\n\033[31m流程中断：{exc}\033[0m", file=sys.stderr)
        return 2
    elapsed = time.time() - started

    _rule("交付物")
    files: Dict[str, Path] = {}

    md_path = out_dir / f"{args.topic}_稿件.md"
    md_path.write_text(package.markdown, encoding="utf-8")
    files["稿件"] = md_path

    if package.references:
        ref_lines = ["# 参考文献", ""]
        for ref in package.references:
            index = ref.get("index") or ""
            prefix = f"{index}. " if index else "- "
            tail = ref.get("doi") or ref.get("url") or ref.get("pmid") or ""
            ref_lines.append(
                f"{prefix}{ref.get('title', '')}. {ref.get('journal', '')}. "
                f"{ref.get('year', '')}. {tail}".strip()
            )
        ref_path = out_dir / f"{args.topic}_参考文献.md"
        ref_path.write_text("\n".join(ref_lines), encoding="utf-8")
        files["参考文献"] = ref_path

    if package.review:
        review_path = out_dir / f"{args.topic}_审核报告.md"
        review_path.write_text(package.review.to_markdown(), encoding="utf-8")
        files["审核报告"] = review_path

    log_path = out_dir / f"{args.topic}_运行日志.txt"
    log_path.write_text("\n".join(package.log), encoding="utf-8")
    files["运行日志"] = log_path

    json_path = out_dir / f"{args.topic}_交付包.json"
    json_path.write_text(
        json.dumps(package.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["交付包 JSON"] = json_path

    for label, path in files.items():
        _kv(label, str(path))

    _rule("结果摘要")
    _status_line("流程状态", package.status)
    if package.evidence:
        _kv("检索记录数", package.evidence.count)
        _kv("检索失败项", len(package.evidence.failures))
        _status_line("检索执行", "已运行")
    if package.review:
        _status_line("审核状态", package.review.status)
        _kv("审核结论", package.review.verdict)
        _kv("待处理条目", len(package.review.issues))
    _kv("正文长度", f"{len(package.markdown)} 字符")
    _kv("耗时", f"{elapsed:.1f} 秒")

    if package.evidence and package.evidence.failures:
        _rule("检索失败明细（未运行项）")
        for item in package.evidence.failures:
            print(f"  - {item}")

    if models.demo:
        _rule("演示模式声明")
        print("  本次写作产出为模板占位，不是真实模型生成；")
        print("  检索到的文献为真实记录（DOI / 链接可核）。")

    return 0


# --------------------------------------------------------------------------- #
# layout —— Agent 2 端到端
# --------------------------------------------------------------------------- #


def cmd_layout(args: argparse.Namespace) -> int:
    settings = get_settings()
    _rule("SciWeaver · 公众号排版（Agent 2）")

    source = Path(args.input) if args.input else None
    if source is not None:
        if not source.exists():
            print(f"\033[31m输入文件不存在：{source}\033[0m", file=sys.stderr)
            return 2
        markdown = source.read_text(encoding="utf-8")
        source_name = source.name
    else:
        markdown = sys.stdin.read()
        source_name = "标准输入"

    if not markdown.strip():
        print("\033[31m输入内容为空\033[0m", file=sys.stderr)
        return 2

    _kv("输入", source_name)
    _kv("字符数", len(markdown))

    theme = args.theme
    if theme == "auto":
        planner = LayoutPipeline(store=Store(settings.db_path), settings=settings).plan(markdown)
        layout_plan = planner["layout"]
        theme = layout_plan.get("suggested_theme", "academic")
        _kv("自动选型", f"{theme}（{layout_plan.get('rationale', '')}）")

    # ---- 引擎选择 ----
    engine = args.engine
    if engine == "auto":
        engine = "doocs" if doocs_renderer.is_available() else "local"
    _kv("渲染引擎", engine)

    if engine == "doocs":
        _kv("主题", f"{doocs_renderer.DOOCS_THEMES.get(args.doocs_theme, args.doocs_theme)}（doocs/md 官方）")
        result = doocs_renderer.render_with_fallback(markdown, args.doocs_theme)
        if not result.ok:
            print(f"\n\033[31m渲染失败：{result.error}\033[0m", file=sys.stderr)
            return 3
        if result.fallback:
            print(
                f"\033[33m官方管线不可用，已回退自研引擎：{result.error}\033[0m",
                file=sys.stderr,
            )
        html = result.html
        _status_line("保真校验", "已运行")
        _kv("校验结果", "正文逐字一致（官方管线包含性校验）")
        theme_label = args.doocs_theme
    else:
        _kv("主题", theme)
        try:
            theme_obj = get_theme(theme)
            # render_with_check 在保真校验失败时抛 RenderError —— 校验与渲染合一
            render_with_check(markdown, theme_obj)
            html = render_html_document(markdown, theme_obj, title=source_name)
        except Exception as exc:  # noqa: BLE001
            print(f"\n\033[31m渲染失败：{exc}\033[0m", file=sys.stderr)
            return 3
        _status_line("保真校验", "已运行")
        _kv("校验结果", "正文逐字一致")
        theme_label = theme

    out_dir = Path(args.output) if args.output else settings.export_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem if source is not None else "稿件"
    html_path = out_dir / f"{stem}_{theme_label}.html"
    html_path.write_text(html, encoding="utf-8")
    _kv("HTML 输出", str(html_path))

    if args.md_out:
        md_path = Path(args.md_out)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(markdown, encoding="utf-8")
        _kv("Markdown", str(md_path))

    return 0


# --------------------------------------------------------------------------- #
# doctor —— 环境自检
# --------------------------------------------------------------------------- #


def cmd_doctor(args: argparse.Namespace) -> int:
    settings = get_settings()
    _rule("SciWeaver · 环境自检")

    _kv("项目根目录", settings.root)
    _kv("数据目录", settings.data_dir)
    _kv("数据库", settings.db_path)

    _rule("模型服务")
    _kv("LLM_MODEL_ID", settings.llm.model_id or "（未配置）")
    _kv("LLM_BASE_URL", settings.llm.base_url or "（未配置）")
    _kv("LLM_API_KEY", settings.llm.masked_key())
    _status_line("模型配置", "已运行" if settings.llm.configured else "未运行")
    if not settings.llm.configured:
        print(
            "  \033[33m提示\033[0m：未配置模型时系统进入演示模式。"
            "检索仍为真实调用，写作为模板占位。"
        )
        print("  真实模式请在项目根目录建 .env，参考 .env.example：")
        print("    LLM_MODEL_ID=gpt-4o-mini")
        print("    LLM_BASE_URL=https://api.openai.com/v1")
        print("    LLM_API_KEY=sk-...")

    _rule("检索接口可达性")
    from .tools.registry import build_default_toolbox

    if not settings.tools.openalex_mailto:
        print(
            "  \033[33m提示\033[0m：未设置 OPENALEX_MAILTO —— OpenAlex 匿名池按出口 IP 限流，"
            "很容易 429。填一个真实邮箱即可进入 polite pool。\n"
        )

    toolbox = build_default_toolbox(
        timeout=settings.tools.request_timeout,
        retries=1,
        user_agent=settings.tools.user_agent,
        pubmed_api_key=settings.tools.pubmed_api_key,
        openalex_mailto=settings.tools.openalex_mailto,
    )
    probe = args.probe or "石棉"

    # 英文库必须用英文检索词，否则会静默返回 0 条（看着像「没查到」）
    from .agents.terminology import translate_term

    translation = translate_term(probe)
    if translation.ok and translation.english != probe:
        _kv("探测词", f"{probe} → {translation.english}")
    else:
        _kv("探测词", probe)
    _status_line("术语翻译", translation.status)

    for name in sorted(toolbox.names()):
        tool = toolbox.get(name)
        if tool is None:
            continue
        kwargs = {}
        if name == "iarc_classification" and translation.all_names:
            kwargs["english_names"] = translation.all_names
        try:
            result = tool.run(translation.english or probe, **kwargs)
            ok = getattr(result, "ok", False)
            count = len(getattr(result, "records", []) or [])
            if ok:
                _status_line(name, "已运行")
                print(f"{'':<{_LABEL_WIDTH}} 返回 {count} 条记录")
            else:
                _status_line(name, "未运行")
                print(f"{'':<{_LABEL_WIDTH}} {getattr(result, 'error', '返回空结果')}")
        except Exception as exc:  # noqa: BLE001
            _status_line(name, "未运行")
            print(f"{'':<{_LABEL_WIDTH}} {exc}")

    _rule("存储层")
    try:
        store = Store(settings.db_path)
        drafts = len(store.list_drafts(limit=1000))
        runs = len(store.list_runs(limit=1000))
        size = settings.db_path.stat().st_size if settings.db_path.exists() else 0
        _status_line("数据库", "已运行")
        print(f"{'':<{_LABEL_WIDTH}} 稿件 {drafts} 条 · 运行记录 {runs} 条 · {size / 1024:.1f} KB")
    except Exception as exc:  # noqa: BLE001
        _status_line("数据库", "未运行")
        print(f"{'':<{_LABEL_WIDTH}} {exc}")

    return 0


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #


def _override_demo_mode(settings: Settings, args: argparse.Namespace) -> None:
    """``--demo`` / ``--real`` 强制切换演示模式（仅影响本次进程）。"""
    if getattr(args, "demo", False):
        os.environ["SCIWEAVER_DEMO_MODE"] = "1"
        get_settings.cache_clear()
    elif getattr(args, "real", False):
        os.environ["SCIWEAVER_DEMO_MODE"] = "0"
        get_settings.cache_clear()


def _resolve_output_dir(output: Optional[str], settings: Settings, topic: str) -> Path:
    if output:
        return Path(output)
    safe = "".join(ch for ch in topic if ch.isalnum() or ch in "-_（）() ").strip() or "输出"
    return settings.export_dir / f"{_timestamp()}_{safe}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sciweaver",
        description="SciWeaver —— 科普内容创作与微信公众号智能排版（命令行入口）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- write ---- #
    p_write = sub.add_parser("write", help="科普文章创作端到端")
    p_write.add_argument("--topic", required=True, help="选题（致癌物名称）")
    p_write.add_argument("--output", default="", help="输出目录（默认 data/exports/<时间戳_选题>）")
    p_write.add_argument("--rounds", type=int, default=None, help="检索轮数")
    p_write.add_argument("--reflect-rounds", type=int, default=None, help="反思改稿轮数")
    p_write.add_argument("--style", default="", help="风格库文本（注入写作提示词）")
    p_write.add_argument("--demo", action="store_true", help="强制演示模式")
    p_write.add_argument("--real", action="store_true", help="强制真实模式（需已配 Key）")
    p_write.set_defaults(func=cmd_write)

    # ---- layout ---- #
    p_layout = sub.add_parser("layout", help="公众号排版端到端")
    p_layout.add_argument("--input", default="", help="输入文件（Markdown/TXT），缺省读标准输入")
    p_layout.add_argument(
        "--theme",
        default="auto",
        choices=["auto", *THEME_ORDER],
        help="主题（auto = 由智能体按内容结构自动选型）",
    )
    p_layout.add_argument(
        "--engine",
        default="auto",
        choices=["auto", "doocs", "local"],
        help="渲染引擎（auto = 官方 doocs/md 优先，不可用时回退自研引擎）",
    )
    p_layout.add_argument(
        "--doocs-theme",
        default="default",
        choices=["default", "grace", "simple"],
        help="doocs/md 官方主题（经典 / 优雅 / 简洁）",
    )
    p_layout.add_argument("--output", default="", help="HTML 输出目录（默认 data/exports）")
    p_layout.add_argument("--md-out", default="", help="同时导出一份 Markdown 副本")
    p_layout.set_defaults(func=cmd_layout)

    # ---- doctor ---- #
    p_doctor = sub.add_parser("doctor", help="环境自检：模型配置 / 检索可达性 / 存储")
    p_doctor.add_argument("--probe", default="", help="检索探测用关键词（默认「石棉」）")
    p_doctor.set_defaults(func=cmd_doctor)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n\033[33m已中断\033[0m", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
