"""稿件版本链与人工修改反馈学习。

对应任务书 3.6：

* 每个稿件保留四类版本：AI 初稿 / AI 审核修改稿 / 人工编辑稿 / 最终发布稿。
* **版本对比识别用户实际改了什么**——靠文本差异，不靠人工描述。
* 修改原因分类记录（事实错误 / 证据不足 / 表达生硬 / 内容啰嗦 / 结构不合理 /
  风格不符 / 标题不满 / 其他）。
* 有模型时把修改记录提炼成**候选偏好**，但**必须经用户确认**才进长期风格库。
* **区分单篇修改与通用偏好**；个人偏好不得凌驾科学准确性。

关键约束：偏好候选一律先进"待确认"状态——一次误操作不该污染后续所有排版。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..knowledge.editorial import (
    REASON_CODES,
    REASON_LABELS,
    VERSION_AI_DRAFT,
    VERSION_AI_REVIEWED,
    VERSION_HUMAN_EDITED,
    VERSION_LABELS,
    VERSION_PUBLISHED,
    DraftVersion,
)

#: 偏好作用域
SCOPE_ARTICLE = "article"
SCOPE_GLOBAL = "global"

#: 科学准确性优先——涉及事实错误的修改，其偏好不能作为"风格"沉淀
FACT_REASON_CODES = {"fact_error", "evidence_insufficient"}


@dataclass
class DiffChunk:
    """一段差异。"""

    kind: str  # equal / insert / delete / replace
    old_text: str = ""
    new_text: str = ""
    tag: str = ""  # 变更类型标签

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "old_text": self.old_text,
            "new_text": self.new_text,
            "tag": self.tag,
        }


@dataclass
class VersionDiff:
    """两个版本的差异。"""

    old_label: str = ""
    new_label: str = ""
    chunks: List[DiffChunk] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        """是否存在实质改动。

        ``chunks`` 里包含 ``equal`` 块（为了能还原全文），
        所以判定只看**非 equal** 的块——两版完全相同时必须是 False。
        """
        return any(c.kind != "equal" for c in self.chunks)

    @property
    def summary(self) -> str:
        if not self.changed:
            return "两版内容一致"
        parts = [f"{k} {v} 处" for k, v in self.stats.items() if v]
        return "；".join(parts) or "有差异"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "old_label": self.old_label,
            "new_label": self.new_label,
            "summary": self.summary,
            "stats": self.stats,
            "chunks": [c.to_dict() for c in self.chunks],
        }

    def to_markdown(self) -> str:
        lines = [f"### {self.old_label} → {self.new_label}", ""]
        lines.append(f"差异统计：{self.summary}")
        lines.append("")
        for chunk in self.chunks:
            if chunk.kind == "equal":
                continue
            prefix = {"insert": "＋", "delete": "－", "replace": "±"}[chunk.kind]
            label = f"（{chunk.tag}）" if chunk.tag else ""
            lines.append(f"- {prefix}{label} {chunk.old_text.strip()[:80]}")
            if chunk.kind in {"insert", "replace"} and chunk.new_text.strip():
                lines.append(f"   → {chunk.new_text.strip()[:80]}")
        if not self.chunks:
            lines.append("（两版内容一致）")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 差异计算
# --------------------------------------------------------------------------- #

#: 标题行
_TITLE_RE = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
#: 列表项
_LIST_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
#: 引用
_QUOTE_RE = re.compile(r"^>\s?", re.MULTILINE)


def _classify_change(old: str, new: str) -> str:
    """给一处改动打标签——用户能看懂自己改了什么。"""
    if old.startswith("#") and new.startswith("#"):
        return "标题"
    if _LIST_RE.match(old) and _LIST_RE.match(new):
        return "列表"
    if _QUOTE_RE.match(old) and _QUOTE_RE.match(new):
        return "引用"
    if re.search(r"\d", old) != re.search(r"\d", new):
        return "数据"
    if len(new) < len(old) * 0.7:
        return "删减"
    if len(new) > len(old) * 1.4:
        return "扩写"
    return "改写"


def diff_versions(old_text: str, new_text: str, *, old_label: str = "", new_label: str = "") -> VersionDiff:
    """计算两版文本差异。

    用行级 diff，再对替换行做词级细分——用户要看到"哪句改了、改成了什么"。
    """
    result = VersionDiff(old_label=old_label, new_label=new_label)
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()

    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    stats: Dict[str, int] = {"新增": 0, "删除": 0, "改写": 0}

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.chunks.append(
                DiffChunk(kind="equal", old_text="\n".join(old_lines[i1:i2]))
            )
            continue
        if tag == "insert":
            for line in new_lines[j1:j2]:
                result.chunks.append(
                    DiffChunk(kind="insert", new_text=line, tag=_classify_change("", line))
                )
                stats["新增"] += 1
        elif tag == "delete":
            for line in old_lines[i1:i2]:
                result.chunks.append(
                    DiffChunk(kind="delete", old_text=line, tag=_classify_change(line, ""))
                )
                stats["删除"] += 1
        else:  # replace
            old_block = old_lines[i1:i2]
            new_block = new_lines[j1:j2]
            # 行数不等时，先按行数对齐：多出来的算删除/新增，
            # 否则整块会被算成一次"改写"，掩盖真实的删减。
            if len(old_block) != len(new_block):
                common = min(len(old_block), len(new_block))
                for k in range(common):
                    result.chunks.append(
                        DiffChunk(
                            kind="replace",
                            old_text=old_block[k],
                            new_text=new_block[k],
                            tag=_classify_change(old_block[k], new_block[k]),
                        )
                    )
                    stats["改写"] += 1
                for line in old_block[common:]:
                    result.chunks.append(
                        DiffChunk(kind="delete", old_text=line, tag=_classify_change(line, ""))
                    )
                    stats["删除"] += 1
                for line in new_block[common:]:
                    result.chunks.append(
                        DiffChunk(kind="insert", new_text=line, tag=_classify_change("", line))
                    )
                    stats["新增"] += 1
                continue
            # 词级配对，识别"这一句被改成了那一句"
            word_matcher = difflib.SequenceMatcher(None, old_block, new_block)
            for wtag, wi1, wi2, wj1, wj2 in word_matcher.get_opcodes():
                if wtag == "equal":
                    result.chunks.append(
                        DiffChunk(kind="equal", old_text="\n".join(old_block[wi1:wi2]))
                    )
                elif wtag == "delete":
                    result.chunks.append(
                        DiffChunk(
                            kind="delete",
                            old_text="\n".join(old_block[wi1:wi2]),
                            tag=_classify_change("\n".join(old_block[wi1:wi2]), ""),
                        )
                    )
                    stats["删除"] += 1
                elif wtag == "insert":
                    result.chunks.append(
                        DiffChunk(
                            kind="insert",
                            new_text="\n".join(new_block[wj1:wj2]),
                            tag=_classify_change("", "\n".join(new_block[wj1:wj2])),
                        )
                    )
                    stats["新增"] += 1
                else:  # replace
                    old_seg = "\n".join(old_block[wi1:wi2])
                    new_seg = "\n".join(new_block[wj1:wj2])
                    result.chunks.append(
                        DiffChunk(
                            kind="replace",
                            old_text=old_seg,
                            new_text=new_seg,
                            tag=_classify_change(old_seg, new_seg),
                        )
                    )
                    stats["改写"] += 1

    result.stats = stats
    return result


def diff_by_line(old_text: str, new_text: str) -> List[Dict[str, Any]]:
    """更细的逐行差异，用于版本对比界面。"""
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
    out: List[Dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        out.append(
            {
                "tag": tag,
                "old": "\n".join(old_lines[i1:i2]),
                "new": "\n".join(new_lines[j1:j2]),
                "change_type": _classify_change(
                    "\n".join(old_lines[i1:i2]), "\n".join(new_lines[j1:j2])
                ),
            }
        )
    return out


# --------------------------------------------------------------------------- #
# 反馈学习
# --------------------------------------------------------------------------- #


@dataclass
class PreferenceCandidate:
    """一条候选编辑偏好（待用户确认）。"""

    scope: str = SCOPE_GLOBAL
    kind: str = "writing"
    payload: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    reason_code: str = ""
    draft_id: str = ""
    evidence: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scope": self.scope,
            "kind": self.kind,
            "payload": self.payload,
            "reason": self.reason,
            "reason_code": self.reason_code,
            "reason_label": REASON_LABELS.get(self.reason_code, ""),
            "draft_id": self.draft_id,
            "evidence": self.evidence,
        }


class EditFeedbackAgent:
    """人工修改反馈学习器。"""

    def __init__(self, client: Any = None) -> None:
        self.client = client

    @property
    def model_ready(self) -> bool:
        if self.client is None:
            return False
        if getattr(self.client, "demo", False):
            return False
        return bool(getattr(self.client, "available", True))

    # ------------------------------------------------------------------ #
    @staticmethod
    def classify_scope(reason_code: str, diff: Optional[VersionDiff] = None) -> str:
        """区分「针对某篇文章的修改」与「适用于所有文章的长期偏好」。

        事实错误与证据不足**永远是单篇问题**——那是这篇稿子的科学问题，
        不是可推广的风格偏好。
        """
        if reason_code in FACT_REASON_CODES:
            return SCOPE_ARTICLE
        # 只改了一处 → 更可能是单篇调整
        if diff is not None and diff.stats.get("改写", 0) <= 1 and diff.stats.get("新增", 0) == 0:
            return SCOPE_ARTICLE
        return SCOPE_GLOBAL

    # ------------------------------------------------------------------ #
    def mine_preferences(
        self,
        feedback: List[Dict[str, Any]],
        *,
        draft_id: str = "",
        scope_filter: Optional[str] = None,
    ) -> List[PreferenceCandidate]:
        """从修改记录里提炼候选偏好。

        有模型时用模型归纳；无 Key 时用**确定性规则**（按原因码归类），
        只做"分组"不做"编造"——不会凭空生成偏好描述。
        """
        candidates: List[PreferenceCandidate] = []
        buckets: Dict[str, List[Dict[str, Any]]] = {}

        for item in feedback:
            reason_code = item.get("reason_code", "") or ""
            if reason_code not in REASON_CODES:
                continue
            scope = item.get("scope") or ""
            if not scope:
                scope = self.classify_scope(reason_code)
            if scope_filter and scope != scope_filter:
                continue
            buckets.setdefault(f"{scope}::{reason_code}", []).append(item)

        for key, items in buckets.items():
            scope, reason_code = key.split("::", 1)
            if reason_code in FACT_REASON_CODES:
                # 事实问题不沉淀为风格偏好
                continue
            label = REASON_LABELS.get(reason_code, reason_code)
            evidence = [str(i.get("reason_text", ""))[:120] for i in items if i.get("reason_text")]
            candidates.append(
                PreferenceCandidate(
                    scope=scope,
                    kind="writing",
                    payload={
                        "reason_code": reason_code,
                        "label": label,
                        "occurrences": len(items),
                        "drafts": sorted({str(i.get("draft_id", "")) for i in items if i.get("draft_id")}),
                    },
                    reason=f"{label}（{len(items)} 次）",
                    reason_code=reason_code,
                    draft_id=draft_id,
                    evidence=evidence[:5],
                )
            )
        return candidates

    # ------------------------------------------------------------------ #
    @staticmethod
    def render_candidates(candidates: List[PreferenceCandidate]) -> str:
        """给用户确认用的展示文本。"""
        if not candidates:
            return "（没有可提炼的候选偏好）"
        lines = ["以下是从你的修改记录里提炼出的候选偏好：", ""]
        for idx, cand in enumerate(candidates, start=1):
            scope_label = "适用于所有文章" if cand.scope == SCOPE_GLOBAL else "仅本篇"
            lines.append(f"{idx}. 【{scope_label}】{cand.reason}")
            if cand.evidence:
                lines.append(f"   依据：{cand.evidence[0][:80]}")
        lines.append("")
        lines.append("确认后才会进入长期风格库；涉及科学事实的修改不会作为风格偏好保存。")
        return "\n".join(lines)

    # ------------------------------------------------------------------ #
    def model_summarize(self, candidates: List[PreferenceCandidate]) -> str:
        """模型层：把候选偏好改写成更具体的编辑指导。

        无 Key 时**不执行**，返回空串——不假装做了归纳。
        """
        if not self.model_ready or not candidates:
            return ""
        from ..llm.prompts import PREFERENCE_SUMMARY_SYSTEM, PREFERENCE_SUMMARY_USER

        blocks = "\n".join(
            f"- {c.reason}；依据：{('；'.join(c.evidence))[:200]}" for c in candidates
        )
        try:
            reply = self.client.think(
                [
                    {"role": "system", "content": PREFERENCE_SUMMARY_SYSTEM},
                    {"role": "user", "content": PREFERENCE_SUMMARY_USER.format(block=blocks)},
                ],
                temperature=0.3,
            )
        except Exception:  # noqa: BLE001
            return ""
        return str(reply)[:2000]


def build_version_ladder(versions: List[DraftVersion]) -> List[Dict[str, Any]]:
    """把版本列表整理成"版本链"结构，供 UI 展示。"""
    order = [
        VERSION_AI_DRAFT,
        VERSION_AI_REVIEWED,
        VERSION_HUMAN_EDITED,
        VERSION_PUBLISHED,
    ]
    by_kind: Dict[str, DraftVersion] = {}
    for version in versions:
        by_kind[version.version_kind] = version

    ladder: List[Dict[str, Any]] = []
    for kind in order:
        version = by_kind.get(kind)
        ladder.append(
            {
                "kind": kind,
                "label": VERSION_LABELS.get(kind, kind),
                "exists": version is not None,
                "version_id": version.id if version else "",
                "created_at": version.created_at if version else 0.0,
                "char_count": len(version.content_md) if version else 0,
            }
        )
    return ladder
