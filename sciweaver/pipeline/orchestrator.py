"""编排层：把各个智能体串成一条可观测、可中断的流水线。

阶段顺序：

    1. plan       研究计划（Plan-and-Solve）
    2. research   多轮检索（DeepResearch + ReAct）
    3. evidence   证据整理
    4. outline    大纲
    5. write      成稿
    6. review     科学性审核
    7. reflect    反思改稿
    8. package    交付（稿件 + 参考文献 + 审核报告）

每个阶段通过 ``on_step`` 回调向外汇报状态，UI 层据此显示进度与日志。
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from ..agents.layout_agent import LayoutPlanner
from ..agents.planner import ResearchPlanner
from ..agents.reflection_loop import ReflectionLoop
from ..agents.reviewer import ScienceReviewer
from ..agents.types import ArticlePackage, Evidence, STATUS_NOT_RUN, STATUS_VERIFIED
from ..agents.writer import (
    ArticleWriter,
    EvidenceOrganizer,
    OutlineWriter,
    build_references,
    reference_corpus,
)
from ..config import Settings, get_settings
from ..knowledge.store import Store
from ..llm.client import LLMClient, build_client, LLMError
from ..llm.runtime import TaskModels
from ..knowledge.model_store import TASK_RESEARCH_PLAN, TASK_EVIDENCE, TASK_OUTLINE, TASK_WRITING, TASK_FACT_REVIEW, TASK_POLISH, TASK_LAYOUT
from ..tools.registry import ToolBox, build_default_toolbox
from .research import DeepResearcher
from .task_state import STATUS_CANCELLED, TaskCancelled

StepCallback = Callable[[str, str, Dict[str, Any]], None]


class ArticlePipeline:
    """Agent 1：致癌物科普文章创作流水线。"""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        store: Optional[Store] = None,
        *,
        client: Optional[LLMClient] = None,
        toolbox: Optional[ToolBox] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.store = store
        self.models = TaskModels(self.settings, store, client=client)
        self.client = client  # injected clients remain supported
        self.toolbox = toolbox or build_default_toolbox(
            timeout=self.settings.tools.request_timeout,
            retries=self.settings.tools.max_retries,
            user_agent=self.settings.tools.user_agent,
            pubmed_api_key=self.settings.tools.pubmed_api_key,
            openalex_mailto=self.settings.tools.openalex_mailto,
        )

    # ------------------------------------------------------------------ #
    def run(
        self,
        topic: str,
        *,
        on_step: Optional[StepCallback] = None,
        on_checkpoint: Optional[Callable[[str, ArticlePackage], None]] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        run_id: str = "",
        research_rounds: Optional[int] = None,
        reflection_rounds: Optional[int] = None,
        style_text: str = "",
        options: Optional[Dict[str, str]] = None,
        resume: Optional[ArticlePackage] = None,
    ) -> ArticlePackage:
        """跑完一条科普创作流水线。

        ``on_checkpoint(stage, package)``：每个阶段结束后回调，供后台任务把
        中间成果落库；``should_cancel()``：协作式取消检查，返回 True 时在
        下一个安全检查点抛 :class:`TaskCancelled`，不再发起后续模型调用。
        """
        topic = (topic or "").strip()
        if not topic:
            raise ValueError("选题不能为空")

        started = time.time()
        log: List[str] = []
        # 后台任务会先建好 run 再传进来，避免重复建一条运行记录
        run_id = run_id or (self.store.start_run("writer", topic) if self.store else "")

        self.models.reset(run_id, cancel_check=should_cancel)

        def _cancelled() -> bool:
            if should_cancel is None:
                return False
            try:
                return bool(should_cancel())
            except Exception:  # noqa: BLE001 - 取消检查失败按未取消处理
                return False

        def step(name: str, message: str, payload: Optional[Dict[str, Any]] = None) -> None:
            if _cancelled():
                raise TaskCancelled("用户已取消任务")
            line = f"[{name}] {message}"
            log.append(line)
            if on_step:
                on_step(name, message, payload or {})

        def checkpoint(stage: str) -> None:
            """阶段完成即汇报，供持久化中间成果。"""
            if on_checkpoint is None:
                return
            try:
                on_checkpoint(stage, package)
            except Exception as exc:
                log.append(f"[checkpoint:{stage}] 保存失败：{exc}")
                if stage in {"research", "evidence", "outline"}:
                    raise LLMError("检查点未写入，已停止后续请求") from exc

        options = options or {}
        package = ArticlePackage(topic=topic, log=log, run_id=run_id, demo=self.models.demo)

        try:
            # 1) 计划
            if options:
                style_text += "\n" + ("专题解读，仅限用户指定问题。" if options.get("article_type") == "专题文献解读" else "综合科普，不能缩成单一癌种。")
                if topic.lower() in ("苯", "benzene") and options.get("article_type") != "专题文献解读":
                    style_text += "优先核对人体白血病与造血损伤，肺癌仅补充。"
            if resume is not None:
                if resume.topic != topic or not resume.plan or not resume.evidence or resume.markdown:
                    raise ValueError("无法从该任务继续")
                if resume.demo != self.models.demo:
                    raise ValueError("原任务与当前演示模式不一致，请核对模型设置")
                package = resume
                package.run_id, package.log = run_id, log
                self.models.guard.prior_task_usd = package.parameters.get("prior_cost", 0)
                self.models.guard.requests = package.parameters.get("prior_requests", 0)
                bundle = package.evidence
                step("research", f"复用 {package.parameters.get('resume_from')} 的计划与 {bundle.count} 条记录，跳过检索")
            else:
                step("plan", "正在制定研究计划…")
                plan = ResearchPlanner(self.models.for_task(TASK_RESEARCH_PLAN)).plan(topic)
                package.plan = plan
                step("plan", f"研究计划共 {len(plan.steps)} 步（状态：{plan.status}）", {"plan": plan.to_dict()})
                checkpoint("plan")

                # 2) 检索
                rounds = research_rounds or self.settings.max_research_rounds
                step("research", f"开始多轮检索（最多 {rounds} 轮）…")

                def on_round(index: int, hint: str) -> None:
                    step("research", f"第 {index} 轮检索，{hint}")

                researcher = DeepResearcher(self.models.for_task(TASK_EVIDENCE), self.toolbox)
                bundle = researcher.research(topic, plan, rounds=rounds, on_round=on_round, depth=options.get("depth", ""))
                package.evidence = bundle
                step(
                    "research",
                    f"检索完成：共 {bundle.count} 条记录，失败 {len(bundle.failures)} 项",
                    {"evidence": bundle.to_dict()},
                )
                checkpoint("research")

            # 3) 证据整理
            step("evidence", "正在整理证据条目…")
            if package.evidence_items and package.references:
                evidences = [Evidence(**{k:v for k,v in row.items() if k in Evidence.__dataclass_fields__})
                             for row in package.evidence_items]
                references = package.references
                step("evidence", f"复用 {len(evidences)} 条已整理证据")
            else:
                corpus = reference_corpus(bundle)
                if not package.demo:
                    from ..agents.writer import _source_excerpt
                    corpus.records = [r for r in corpus.records if _source_excerpt(r)[1]]
                if not package.demo and not corpus.records:
                    raise LLMError("没有检索到有效记录，停止正式写作。")

                def batch_done(start, count, state):
                    # Fail closed if a paid checkpoint cannot be persisted.
                    if on_checkpoint and state != "复用":
                        on_checkpoint("evidence", package)
                    step("evidence", f"文献 {start+1}–{start+count}：{state}")

                evidences = EvidenceOrganizer(self.models.for_task(TASK_EVIDENCE)).organize(
                    topic, corpus, cache=package.evidence_batches, on_batch=batch_done)
                package.evidence_items = [item.to_dict() for item in evidences]
                step("evidence", f"整理出 {len(evidences)} 条证据条目", {"count": len(evidences)})

                references = build_references(corpus, selected=True)
                for ref in references:
                    if self.store:
                        self.store.save_article(run_id=run_id, **ref)
                package.references = references
                checkpoint("evidence")

            # 4) 大纲
            if package.outline:
                outline = package.outline
                step("outline", "复用已保存大纲")
            else:
                step("outline", "正在生成文章大纲…")
                outline = OutlineWriter(self.models.for_task(TASK_OUTLINE)).build(topic, evidences, brief=style_text)
                package.outline = outline
                step("outline", f"大纲共 {len(outline.sections)} 节", {"outline": outline.to_dict()})
                checkpoint("outline")

            # 5) 成稿
            step("write", "正在撰写正文…")
            if self.store and not options:
                from ..agents.editorial_style import recall_style
                style_text = "\n".join(x for x in (style_text, recall_style(self.store, topic)) if x)
            article = ArticleWriter(self.models.for_task(TASK_WRITING)).write(
                topic, outline, evidences, references, style_text=style_text
            )
            from ..agents.writer import compact_citations, body_length
            if not package.demo:
                article, references, evidences = compact_citations(article, references, evidences)
                package.evidence_items = [e.to_dict() for e in evidences]
            package.markdown = article
            package.references = references
            step("write", f"正文完成，净正文 {body_length(article)} 字", {"chars": len(article)})
            checkpoint("write")
            if self.store and run_id:
                self.store.add_version(draft_id=run_id, content_md=article, note="初稿")

            # 6) 审核
            step("review", "正在做科学性核查…")
            comprehensive = options.get("article_type") != "专题文献解读"
            reviewer = ScienceReviewer(self.models.for_task(TASK_FACT_REVIEW))
            review = reviewer.review(topic, article, references, evidences, target=options.get("length", ""), comprehensive=comprehensive)
            package.review = review
            step(
                "review",
                f"审核结论：{review.verdict}，待处理 {len(review.issues)} 条",
                {"review": review.to_dict()},
            )
            checkpoint("review")

            # 7) 反思改稿
            max_reflect = reflection_rounds if reflection_rounds is not None else self.settings.max_reflection_rounds
            if max_reflect > 0:
                step("reflect", f"进入反思改稿（最多 {max_reflect} 轮）…")
                revised, final_review, trace = ReflectionLoop(self.models.for_task(TASK_POLISH), review_client=self.models.for_task(TASK_FACT_REVIEW)).run(
                    topic,
                    article,
                    review,
                    references,
                    evidences,
                    max_rounds=max_reflect, target=options.get("length", ""), brief=style_text, comprehensive=comprehensive,
                    on_revision=lambda n, md: self.store.add_version(
                        draft_id=run_id, content_md=md, note=f"反思第{n}轮候选稿"
                    ) if self.store and run_id else None,
                )
                package.markdown = revised
                package.evidence_items = [e.to_dict() for e in evidences]
                package.review = final_review
                package.reflection_rounds = trace
                step(
                    "reflect",
                    f"反思完成，共 {len(trace)} 轮记录，最终结论 {final_review.verdict}",
                    {"trace": trace},
                )
                checkpoint("reflect")

            from ..agents.language_quality import LanguageQualityAgent
            quality = LanguageQualityAgent()
            language = quality.audit(package.markdown)
            if not package.demo and not self.models.guard.exhausted:
                quality.client = self.models.for_task(TASK_POLISH)
                language = quality.model_audit(package.markdown, language)
            else:
                language.status = STATUS_NOT_RUN
            package.language_report = language.to_dict()
            package.status = STATUS_VERIFIED if (not package.demo and package.review and package.review.status == STATUS_VERIFIED and package.review.verdict == "pass" and not self.models.guard.exhausted) else STATUS_NOT_RUN
            step("done", f"流程结束（待人工审核），用时 {time.time() - started:.1f} 秒")

        except TaskCancelled:
            package.status = STATUS_NOT_RUN
            if self.store and run_id:
                self.store.finish_run(
                    run_id,
                    status=STATUS_CANCELLED,
                    stats={"cancelled": True, "elapsed": round(time.time() - started, 2)},
                    log_text="\n".join(log),
                )
            raise
        except Exception as exc:  # noqa: BLE001
            if _cancelled():
                # 模型守卫在取消后抛的是 LLMError，同样归为"已取消"而不是失败
                package.status = STATUS_NOT_RUN
                if self.store and run_id:
                    self.store.finish_run(
                        run_id,
                        status=STATUS_CANCELLED,
                        stats={"cancelled": True, "elapsed": round(time.time() - started, 2)},
                        log_text="\n".join(log),
                    )
                raise TaskCancelled("用户已取消任务") from exc
            package.status = STATUS_NOT_RUN
            step("error", f"流程中断：{exc}")
            if on_checkpoint is not None:
                try:
                    on_checkpoint("failed", package)
                except Exception:  # noqa: BLE001 - 失败现场保存失败不掩盖原异常
                    pass
            if self.store and run_id:
                self.store.finish_run(
                    run_id,
                    status="failed",
                    stats={"error": str(exc), "elapsed": time.time() - started},
                    log_text="\n".join(log),
                )
            if package.markdown:
                return package
            raise

        if self.store and run_id and on_checkpoint is None:
            self.store.finish_run(
                run_id,
                status="done" if package.status == STATUS_VERIFIED else "incomplete",
                stats={
                    "elapsed": round(time.time() - started, 2),
                    "records": package.evidence.count if package.evidence else 0,
                    "references": len(package.references),
                    "verdict": package.review.verdict if package.review else "",
                    "demo": package.demo,
                },
                log_text="\n".join(log),
            )

        return package


# --------------------------------------------------------------------------- #
# 排版流水线
# --------------------------------------------------------------------------- #


class LayoutPipeline:
    """Agent 2：公众号排版流水线（不含模型调用也能跑通）。"""

    def __init__(self, client: Optional[LLMClient] = None, *, store=None, settings=None) -> None:
        self.client = TaskModels(settings or get_settings(), store, client=client, agent="layout").for_task(TASK_LAYOUT)

    def plan(self, markdown: str) -> Dict[str, Any]:
        planner = LayoutPlanner(self.client)
        layout_plan = planner.plan(markdown)
        info = planner.analyze(markdown)
        return {"layout": layout_plan.to_dict(), "structure": info}
