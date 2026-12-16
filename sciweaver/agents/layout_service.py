"""语义排版方案与存储层的胶水。

把 :mod:`sciweaver.agents.semantic_layout` 产出的方案落进 SQLite，
让排版页可以按稿件读取历史方案与配图计划。

**边界**：本模块只写"方案"与"建议"，**不碰正文**。
文字修改建议（``text_edits``）只是记录，等用户逐条确认后才会由人工执行。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from ..agents.semantic_layout import (
    IllustrationPlan,
    SemanticLayoutAgent,
    SemanticLayoutPlan,
)
from ..knowledge.store import Store


def save_layout_plan(
    store: Store,
    draft_id: str,
    plan: SemanticLayoutPlan,
) -> None:
    """把语义排版方案存进稿件的元数据。"""
    store.set_draft_meta(draft_id, "semantic_layout", json.dumps(plan.to_dict(), ensure_ascii=False))


def load_layout_plan(store: Store, draft_id: str) -> Optional[Dict[str, Any]]:
    """读回语义排版方案；没有则返回 ``None``。"""
    raw = store.get_draft_meta(draft_id, "semantic_layout")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def save_illustration_plans(
    store: Store,
    draft_id: str,
    plans: List[IllustrationPlan],
    *,
    replace: bool = True,
) -> List[str]:
    """把配图建议落库，返回新建记录的 id 列表。

    ``replace=True`` 会先清掉该稿件已有的规划记录——重排一次就该覆盖，
    否则每次点"重新规划"都会堆一份。
    """
    if replace:
        for row in store.list_illustration_plans(draft_id):
            store.delete_illustration_plan(row["id"])
    ids: List[str] = []
    for item in plans:
        ids.append(
            store.add_illustration_plan(
                draft_id=draft_id,
                anchor=item.anchor,
                kind=item.kind,
                caption=item.caption,
                description=item.description,
                size_hint=item.size_hint,
                style_hint=item.style_hint,
                status=item.status,
            )
        )
    return ids


def plan_and_store(
    store: Store,
    draft_id: str,
    markdown: str,
    *,
    topic: str = "",
    article_type: str = "",
    max_inline: int = 3,
) -> Dict[str, Any]:
    """跑一遍语义排版 + 配图规划并落库，返回可展示的摘要。"""
    agent = SemanticLayoutAgent()
    layout = agent.plan(markdown)

    illus_agent = _illustration_agent()
    suggestions, illus_status = illus_agent.plan(
        layout, topic=topic, article_type=article_type, max_inline=max_inline
    )

    save_layout_plan(store, draft_id, layout)
    save_illustration_plans(store, draft_id, suggestions)

    return {
        "layout": layout.to_dict(),
        "illustrations": [s.to_dict() for s in suggestions],
        "illustration_status": illus_status,
    }


def _illustration_agent():
    from ..agents.semantic_layout import IllustrationAgent

    return IllustrationAgent()
