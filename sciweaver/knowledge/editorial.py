"""编辑工作台的数据层：范文库、致癌物档案、证据卡片、排版案例、版本链、偏好候选。

设计原则：

* **增量为主**。本模块以独立的表和独立的访问器挂在现有 :class:`~sciweaver.knowledge.store.Store`
  之后，不改动既有 7 张表与既有方法，既有测试与历史数据零影响。
* **来源可追溯**。致癌物档案与证据卡片都带"来源 + 来源类型"字段——
  官方评估、普通论文检索、降级路径三者必须区分，绝不混为一谈。
* **访问级别显式**。证据卡片记录文献正文拿到什么程度（仅元数据 / 已摘要 / 已全文），
  禁止依据标题或元数据反推研究结论。
* **人工与模型分离**。凡"AI 分析"的字段都带 ``*_source`` 标记（``model`` / ``manual``），
  人工录入的配置不冒充模型输出。

所有写操作使用事务；失败回滚并抛出，不静默吞错。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# --------------------------------------------------------------------------- #
# 表结构
# --------------------------------------------------------------------------- #

EDITORIAL_SCHEMA = """
-- 3.1 优质科普范文库 -------------------------------------------------- #
CREATE TABLE IF NOT EXISTS exemplars (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    author        TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT '',
    url           TEXT NOT NULL DEFAULT '',
    article_type  TEXT NOT NULL DEFAULT '',
    audience      TEXT NOT NULL DEFAULT '',
    tags_json     TEXT NOT NULL DEFAULT '[]',
    rating        INTEGER NOT NULL DEFAULT 0,
    liked_reason  TEXT NOT NULL DEFAULT '',
    license_note  TEXT NOT NULL DEFAULT '',
    content_md    TEXT NOT NULL DEFAULT '',
    -- 结构化风格分析（10 个维度）
    style_title_design     TEXT NOT NULL DEFAULT '',
    style_opening          TEXT NOT NULL DEFAULT '',
    style_narrative        TEXT NOT NULL DEFAULT '',
    style_concept         TEXT NOT NULL DEFAULT '',
    style_term_usage       TEXT NOT NULL DEFAULT '',
    style_paragraph        TEXT NOT NULL DEFAULT '',
    style_rhythm           TEXT NOT NULL DEFAULT '',
    style_citation         TEXT NOT NULL DEFAULT '',
    style_risk_comm        TEXT NOT NULL DEFAULT '',
    style_ending           TEXT NOT NULL DEFAULT '',
    style_source           TEXT NOT NULL DEFAULT 'manual',
    -- 检索用维度
    topic          TEXT NOT NULL DEFAULT '',
    length_bucket  TEXT NOT NULL DEFAULT '',
    imported_at    REAL NOT NULL,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exemplars_topic ON exemplars (topic);
CREATE INDEX IF NOT EXISTS idx_exemplars_rating ON exemplars (rating DESC);

-- 3.2 致癌物科学知识库 ------------------------------------------------ #
CREATE TABLE IF NOT EXISTS carcinogens (
    id                   TEXT PRIMARY KEY,
    name_cn              TEXT NOT NULL DEFAULT '',
    name_en              TEXT NOT NULL DEFAULT '',
    synonyms_json        TEXT NOT NULL DEFAULT '[]',
    cas                  TEXT NOT NULL DEFAULT '',
    iarc_class           TEXT NOT NULL DEFAULT '',
    iarc_year            TEXT NOT NULL DEFAULT '',
    iarc_volume          TEXT NOT NULL DEFAULT '',
    iarc_source          TEXT NOT NULL DEFAULT '',
    iarc_source_type     TEXT NOT NULL DEFAULT '',
    iarc_verified        INTEGER NOT NULL DEFAULT 0,
    exposure_sources     TEXT NOT NULL DEFAULT '',
    exposure_routes      TEXT NOT NULL DEFAULT '',
    occupational          TEXT NOT NULL DEFAULT '',
    cancer_types         TEXT NOT NULL DEFAULT '',
    human_evidence       TEXT NOT NULL DEFAULT '',
    animal_evidence      TEXT NOT NULL DEFAULT '',
    mechanism            TEXT NOT NULL DEFAULT '',
    dose_conditions      TEXT NOT NULL DEFAULT '',
    protection_advice    TEXT NOT NULL DEFAULT '',
    limitations          TEXT NOT NULL DEFAULT '',
    last_verified        TEXT NOT NULL DEFAULT '',
    notes                TEXT NOT NULL DEFAULT '',
    created_at           REAL NOT NULL,
    updated_at           REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_carcinogens_cn ON carcinogens (name_cn);
CREATE INDEX IF NOT EXISTS idx_carcinogens_en ON carcinogens (name_en);

-- 3.3 结构化证据卡片 -------------------------------------------------- #
CREATE TABLE IF NOT EXISTS evidence_cards (
    id               TEXT PRIMARY KEY,
    evidence_no      TEXT NOT NULL DEFAULT '',
    conclusion       TEXT NOT NULL DEFAULT '',
    excerpt          TEXT NOT NULL DEFAULT '',
    title            TEXT NOT NULL DEFAULT '',
    authors          TEXT NOT NULL DEFAULT '',
    year             TEXT NOT NULL DEFAULT '',
    doi              TEXT NOT NULL DEFAULT '',
    pmid             TEXT NOT NULL DEFAULT '',
    pmcid            TEXT NOT NULL DEFAULT '',
    url              TEXT NOT NULL DEFAULT '',
    data_source      TEXT NOT NULL DEFAULT '',
    study_type       TEXT NOT NULL DEFAULT '',
    population       TEXT NOT NULL DEFAULT '',
    applicability    TEXT NOT NULL DEFAULT '',
    limitations      TEXT NOT NULL DEFAULT '',
    -- 元数据 / 摘要 / 全文
    access_level     TEXT NOT NULL DEFAULT 'metadata',
    -- 未核查 / 已核查 / 有疑问
    verify_status    TEXT NOT NULL DEFAULT 'unchecked',
    category         TEXT NOT NULL DEFAULT '',
    -- 正文定位（全文可得时）
    locator          TEXT NOT NULL DEFAULT '',
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL,
    UNIQUE (doi, pmid, evidence_no)
);

CREATE INDEX IF NOT EXISTS idx_evidence_no ON evidence_cards (evidence_no);
CREATE INDEX IF NOT EXISTS idx_evidence_access ON evidence_cards (access_level);

-- 正文结论 ↔ 证据编号映射 --------------------------------------------- #
CREATE TABLE IF NOT EXISTS article_evidence_map (
    id           TEXT PRIMARY KEY,
    draft_id     TEXT NOT NULL DEFAULT '',
    claim_text   TEXT NOT NULL DEFAULT '',
    evidence_no  TEXT NOT NULL DEFAULT '',
    section      TEXT NOT NULL DEFAULT '',
    line_no      INTEGER NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_aem_draft ON article_evidence_map (draft_id);

-- 3.6 稿件版本链 ------------------------------------------------------ #
CREATE TABLE IF NOT EXISTS draft_versions (
    id          TEXT PRIMARY KEY,
    draft_id    TEXT NOT NULL DEFAULT '',
    -- ai_draft / ai_reviewed / human_edited / published
    version_kind TEXT NOT NULL DEFAULT 'ai_draft',
    title       TEXT NOT NULL DEFAULT '',
    content_md  TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    meta_json   TEXT NOT NULL DEFAULT '{}',
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_versions_draft ON draft_versions (draft_id, created_at);

-- 人工修改反馈 -------------------------------------------------------- #
CREATE TABLE IF NOT EXISTS edit_feedback (
    id             TEXT PRIMARY KEY,
    draft_id       TEXT NOT NULL DEFAULT '',
    from_version   TEXT NOT NULL DEFAULT '',
    to_version     TEXT NOT NULL DEFAULT '',
    reason_code    TEXT NOT NULL DEFAULT '',
    reason_text    TEXT NOT NULL DEFAULT '',
    diff_json      TEXT NOT NULL DEFAULT '{}',
    created_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_draft ON edit_feedback (draft_id);

-- 4.1 公众号排版案例库 ------------------------------------------------ #
CREATE TABLE IF NOT EXISTS layout_cases (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '',
    source           TEXT NOT NULL DEFAULT '',
    url              TEXT NOT NULL DEFAULT '',
    style_name       TEXT NOT NULL DEFAULT '',
    article_type     TEXT NOT NULL DEFAULT '',
    primary_color    TEXT NOT NULL DEFAULT '',
    secondary_color  TEXT NOT NULL DEFAULT '',
    body_font_size   TEXT NOT NULL DEFAULT '',
    line_height      TEXT NOT NULL DEFAULT '',
    letter_spacing   TEXT NOT NULL DEFAULT '',
    paragraph_gap    TEXT NOT NULL DEFAULT '',
    heading_levels   TEXT NOT NULL DEFAULT '',
    image_layout     TEXT NOT NULL DEFAULT '',
    quote_style      TEXT NOT NULL DEFAULT '',
    caption_style    TEXT NOT NULL DEFAULT '',
    rating           INTEGER NOT NULL DEFAULT 0,
    liked_reason     TEXT NOT NULL DEFAULT '',
    disliked_reason  TEXT NOT NULL DEFAULT '',
    -- 截图 / HTML 案例的本地路径
    asset_path       TEXT NOT NULL DEFAULT '',
    -- 参数来源：manual = 人工录入 / rendered = 渲染配置 / browser = 浏览器实测
    params_source    TEXT NOT NULL DEFAULT 'manual',
    -- 浏览器实测：视口宽度 → 参数 JSON（手机端与桌面端分别保存）
    viewport_params_json TEXT NOT NULL DEFAULT '{}',
    -- 浏览器实测：视口宽度 → 各元素是否存在（未检测的元素不会推断）
    viewport_detected_json TEXT NOT NULL DEFAULT '{}',
    -- 提取时间
    extracted_at     REAL NOT NULL DEFAULT 0,
    -- 提取是否完整（外部样式未加载全则为 0）
    is_complete      INTEGER NOT NULL DEFAULT 1,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_layout_cases_style ON layout_cases (style_name);

-- 4.6 审美偏好候选（需用户确认后才进长期库） ------------------------- #
CREATE TABLE IF NOT EXISTS aesthetic_preferences (
    id             TEXT PRIMARY KEY,
    -- writing / visual
    scope          TEXT NOT NULL DEFAULT 'visual',
    draft_id       TEXT NOT NULL DEFAULT '',
    layout_case_id TEXT NOT NULL DEFAULT '',
    payload_json   TEXT NOT NULL DEFAULT '{}',
    reason         TEXT NOT NULL DEFAULT '',
    -- pending / confirmed / rejected
    status         TEXT NOT NULL DEFAULT 'pending',
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_aesthetic_status ON aesthetic_preferences (status);

-- 4.4 配图规划 -------------------------------------------------------- #
CREATE TABLE IF NOT EXISTS illustration_plans (
    id             TEXT PRIMARY KEY,
    draft_id       TEXT NOT NULL DEFAULT '',
    anchor         TEXT NOT NULL DEFAULT '',
    kind           TEXT NOT NULL DEFAULT '',
    caption        TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    size_hint      TEXT NOT NULL DEFAULT '',
    style_hint     TEXT NOT NULL DEFAULT '',
    asset_path     TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'planned',
    created_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_illu_draft ON illustration_plans (draft_id);
"""

# --------------------------------------------------------------------------- #
# 枚举常量
# --------------------------------------------------------------------------- #

#: 文献正文访问级别——不得依据标题或元数据反推结论
ACCESS_METADATA = "metadata"
ACCESS_ABSTRACT = "abstract"
ACCESS_FULLTEXT = "fulltext"

ACCESS_LABELS = {
    ACCESS_METADATA: "仅元数据",
    ACCESS_ABSTRACT: "已获摘要",
    ACCESS_FULLTEXT: "已获全文",
}

#: 证据核查状态
VERIFY_UNCHECKED = "unchecked"
VERIFY_CHECKED = "checked"
VERIFY_DOUBT = "doubt"

VERIFY_LABELS = {
    VERIFY_UNCHECKED: "未核查",
    VERIFY_CHECKED: "已核查",
    VERIFY_DOUBT: "有疑问",
}

#: 官方评估来源类型——决定结论能不能当作官方分类用
SOURCE_OFFICIAL = "official"
SOURCE_PAPER = "paper"
SOURCE_DEGRADED = "degraded"
SOURCE_MANUAL = "manual"

SOURCE_LABELS = {
    SOURCE_OFFICIAL: "官方评估",
    SOURCE_PAPER: "论文检索",
    SOURCE_DEGRADED: "降级路径",
    SOURCE_MANUAL: "人工录入",
}

#: 风格分析来源
STYLE_MANUAL = "manual"
STYLE_MODEL = "model"

#: 稿件版本类型
VERSION_AI_DRAFT = "ai_draft"
VERSION_AI_REVIEWED = "ai_reviewed"
VERSION_HUMAN_EDITED = "human_edited"
VERSION_PUBLISHED = "published"

VERSION_LABELS = {
    VERSION_AI_DRAFT: "AI 初稿",
    VERSION_AI_REVIEWED: "AI 审核修改稿",
    VERSION_HUMAN_EDITED: "人工编辑稿",
    VERSION_PUBLISHED: "最终发布稿",
}

#: 人工修改原因分类
REASON_CODES = (
    "fact_error",
    "evidence_insufficient",
    "awkward_expression",
    "verbose",
    "structure",
    "style_mismatch",
    "title_dissatisfied",
    "other",
)

REASON_LABELS = {
    "fact_error": "科学事实错误",
    "evidence_insufficient": "证据不足",
    "awkward_expression": "表达生硬",
    "verbose": "内容啰嗦",
    "structure": "结构不合理",
    "style_mismatch": "不符合个人风格",
    "title_dissatisfied": "标题不满意",
    "other": "其他",
}

#: 排版案例 / 审美偏好的参数来源
PARAMS_MANUAL = "manual"
PARAMS_MODEL = "model"


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _safe_json(raw: Any, default: Any) -> Any:
    """宽松解析 JSON 字段。"""
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #


@dataclass
class Exemplar:
    """一篇科普范文。"""

    id: str
    title: str = ""
    author: str = ""
    source: str = ""
    url: str = ""
    article_type: str = ""
    audience: str = ""
    tags: List[str] = field(default_factory=list)
    rating: int = 0
    liked_reason: str = ""
    license_note: str = ""
    content_md: str = ""
    style: Dict[str, str] = field(default_factory=dict)
    style_source: str = STYLE_MANUAL
    topic: str = ""
    length_bucket: str = ""
    imported_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0


@dataclass
class Carcinogen:
    """一种致癌物的档案。"""

    id: str
    name_cn: str = ""
    name_en: str = ""
    synonyms: List[str] = field(default_factory=list)
    cas: str = ""
    iarc_class: str = ""
    iarc_year: str = ""
    iarc_volume: str = ""
    iarc_source: str = ""
    iarc_source_type: str = SOURCE_MANUAL
    iarc_verified: bool = False
    exposure_sources: str = ""
    exposure_routes: str = ""
    occupational: str = ""
    cancer_types: str = ""
    human_evidence: str = ""
    animal_evidence: str = ""
    mechanism: str = ""
    dose_conditions: str = ""
    protection_advice: str = ""
    limitations: str = ""
    last_verified: str = ""
    notes: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.iarc_source_type, self.iarc_source_type)

    @property
    def classifiable(self) -> bool:
        """分类结论能否当作官方分类引用。

        只有**官方评估**来源才算数——普通论文检索或降级路径的结果
        只能作为线索，不能冒充 IARC 官方分类依据。
        """
        return bool(self.iarc_class) and self.iarc_source_type == SOURCE_OFFICIAL


@dataclass
class EvidenceCard:
    """一条结构化证据卡片。"""

    id: str
    evidence_no: str = ""
    conclusion: str = ""
    excerpt: str = ""
    title: str = ""
    authors: str = ""
    year: str = ""
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""
    url: str = ""
    data_source: str = ""
    study_type: str = ""
    population: str = ""
    applicability: str = ""
    limitations: str = ""
    access_level: str = ACCESS_METADATA
    verify_status: str = VERIFY_UNCHECKED
    category: str = ""
    locator: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def access_label(self) -> str:
        return ACCESS_LABELS.get(self.access_level, self.access_level)

    @property
    def verify_label(self) -> str:
        return VERIFY_LABELS.get(self.verify_status, self.verify_status)

    @property
    def supports_conclusion(self) -> bool:
        """这条卡片能否支撑一条具体结论。

        仅元数据（只有题名与作者）**不能**支撑具体研究结论——
        必须至少拿到摘要或全文。
        """
        return self.access_level in (ACCESS_ABSTRACT, ACCESS_FULLTEXT)


@dataclass
class LayoutCase:
    """一个公众号排版案例。"""

    id: str
    title: str = ""
    source: str = ""
    url: str = ""
    style_name: str = ""
    article_type: str = ""
    params: Dict[str, str] = field(default_factory=dict)
    rating: int = 0
    liked_reason: str = ""
    disliked_reason: str = ""
    asset_path: str = ""
    params_source: str = PARAMS_MANUAL
    #: 浏览器实测：视口宽度（字符串）→ 该视口下的参数
    viewport_params: Dict[str, Any] = field(default_factory=dict)
    #: 浏览器实测：视口宽度（字符串）→ 各元素是否存在
    viewport_detected: Dict[str, Any] = field(default_factory=dict)
    #: 提取时间（Unix 时间戳）
    extracted_at: float = 0.0
    #: 提取是否完整（外部样式未加载全则为 False）
    is_complete: bool = True
    created_at: float = 0.0
    updated_at: float = 0.0


@dataclass
class DraftVersion:
    """稿件的一个版本。"""

    id: str
    draft_id: str = ""
    version_kind: str = VERSION_AI_DRAFT
    title: str = ""
    content_md: str = ""
    note: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0

    @property
    def kind_label(self) -> str:
        return VERSION_LABELS.get(self.version_kind, self.version_kind)


# --------------------------------------------------------------------------- #
# 访问器
# --------------------------------------------------------------------------- #


class EditorialStore:
    """编辑工作台数据访问器。

    以 mixin 形式挂在 :class:`~sciweaver.knowledge.store.Store` 上，
    复用同一个 SQLite 连接与事务机制。
    """

    def init_editorial_schema(self) -> None:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.executescript(EDITORIAL_SCHEMA)
        self._migrate_layout_cases()

    def _migrate_layout_cases(self) -> None:
        """给 layout_cases 补齐浏览器实测相关列（幂等）。

        老库没有这些列时补上，已有数据不动。
        """
        columns = {
            "viewport_params_json": "TEXT NOT NULL DEFAULT '{}'",
            "viewport_detected_json": "TEXT NOT NULL DEFAULT '{}'",
            "extracted_at": "REAL NOT NULL DEFAULT 0",
            "is_complete": "INTEGER NOT NULL DEFAULT 1",
        }
        with self.transaction() as conn:  # type: ignore[attr-defined]
            existing = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(layout_cases)").fetchall()
            }
            for name, spec in columns.items():
                if name in existing:
                    continue
                conn.execute(f"ALTER TABLE layout_cases ADD COLUMN {name} {spec}")

    # ------------------------------------------------------------------ #
    # 3.1 范文库
    # ------------------------------------------------------------------ #
    def add_exemplar(self, **fields: Any) -> str:
        """新增一篇范文。``style`` 传字典，键为 10 个风格维度名。"""
        ident = _new_id("exm")
        now = _now()
        style = fields.get("style") or {}
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO exemplars (
                    id, title, author, source, url, article_type, audience,
                    tags_json, rating, liked_reason, license_note, content_md,
                    style_title_design, style_opening, style_narrative,
                    style_concept, style_term_usage, style_paragraph,
                    style_rhythm, style_citation, style_risk_comm, style_ending,
                    style_source, topic, length_bucket,
                    imported_at, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    fields.get("title", ""),
                    fields.get("author", ""),
                    fields.get("source", ""),
                    fields.get("url", ""),
                    fields.get("article_type", ""),
                    fields.get("audience", ""),
                    json.dumps(fields.get("tags") or [], ensure_ascii=False),
                    int(fields.get("rating", 0) or 0),
                    fields.get("liked_reason", ""),
                    fields.get("license_note", ""),
                    fields.get("content_md", ""),
                    style.get("title_design", ""),
                    style.get("opening", ""),
                    style.get("narrative", ""),
                    style.get("concept", ""),
                    style.get("term_usage", ""),
                    style.get("paragraph", ""),
                    style.get("rhythm", ""),
                    style.get("citation", ""),
                    style.get("risk_comm", ""),
                    style.get("ending", ""),
                    fields.get("style_source", STYLE_MANUAL),
                    fields.get("topic", ""),
                    fields.get("length_bucket", ""),
                    now,
                    now,
                    now,
                ),
            )
        return ident

    def update_exemplar(self, exemplar_id: str, **fields: Any) -> bool:
        """更新范文字段。``style`` 传字典则整体替换风格分析。"""
        allowed = {
            "title", "author", "source", "url", "article_type", "audience",
            "rating", "liked_reason", "license_note", "content_md",
            "style_source", "topic", "length_bucket",
        }
        style_fields = {
            "title_design": "style_title_design",
            "opening": "style_opening",
            "narrative": "style_narrative",
            "concept": "style_concept",
            "term_usage": "style_term_usage",
            "paragraph": "style_paragraph",
            "rhythm": "style_rhythm",
            "citation": "style_citation",
            "risk_comm": "style_risk_comm",
            "ending": "style_ending",
        }
        updates: List[str] = []
        params: List[Any] = []
        style = fields.get("style")
        if isinstance(style, dict):
            for key, column in style_fields.items():
                if key in style:
                    updates.append(f"{column} = ?")
                    params.append(str(style[key] or ""))
        for key in allowed:
            if key not in fields:
                continue
            value = fields[key]
            if key == "tags":
                continue
            if key == "rating":
                value = int(value or 0)
            updates.append(f"{key} = ?")
            params.append(value)
        if "tags" in fields:
            updates.append("tags_json = ?")
            params.append(json.dumps(fields.get("tags") or [], ensure_ascii=False))
        if not updates:
            return False
        params.extend([_now(), exemplar_id])
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                f"UPDATE exemplars SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def list_exemplars(
        self, *, topic: str = "", article_type: str = "", audience: str = "",
        min_rating: int = 0, limit: int = 100,
    ) -> List[Exemplar]:
        """按主题 / 类型 / 受众 / 评分检索范文。

        写作前的风格召回走这个入口：无 Key 时也完全可用。
        """
        sql = "SELECT * FROM exemplars"
        clauses: List[str] = []
        params: List[Any] = []
        if topic:
            clauses.append("(topic LIKE ? OR title LIKE ? OR tags_json LIKE ?)")
            like = f"%{topic}%"
            params.extend([like, like, like])
        if article_type:
            clauses.append("article_type = ?")
            params.append(article_type)
        if audience:
            clauses.append("audience = ?")
            params.append(audience)
        if min_rating:
            clauses.append("rating >= ?")
            params.append(int(min_rating))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY rating DESC, updated_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_exemplar(r) for r in rows]

    def get_exemplar(self, exemplar_id: str) -> Optional[Exemplar]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM exemplars WHERE id = ?", (exemplar_id,)
        ).fetchone()
        return self._row_to_exemplar(row) if row else None

    def delete_exemplar(self, exemplar_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM exemplars WHERE id = ?", (exemplar_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_exemplar(row: sqlite3.Row) -> Exemplar:
        return Exemplar(
            id=row["id"],
            title=row["title"],
            author=row["author"],
            source=row["source"],
            url=row["url"],
            article_type=row["article_type"],
            audience=row["audience"],
            tags=_safe_json(row["tags_json"], []),
            rating=row["rating"],
            liked_reason=row["liked_reason"],
            license_note=row["license_note"],
            content_md=row["content_md"],
            style={
                "title_design": row["style_title_design"],
                "opening": row["style_opening"],
                "narrative": row["style_narrative"],
                "concept": row["style_concept"],
                "term_usage": row["style_term_usage"],
                "paragraph": row["style_paragraph"],
                "rhythm": row["style_rhythm"],
                "citation": row["style_citation"],
                "risk_comm": row["style_risk_comm"],
                "ending": row["style_ending"],
            },
            style_source=row["style_source"],
            topic=row["topic"],
            length_bucket=row["length_bucket"],
            imported_at=row["imported_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # 3.2 致癌物档案
    # ------------------------------------------------------------------ #
    def add_carcinogen(self, **fields: Any) -> str:
        ident = _new_id("car")
        now = _now()
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO carcinogens (
                    id, name_cn, name_en, synonyms_json, cas,
                    iarc_class, iarc_year, iarc_volume, iarc_source,
                    iarc_source_type, iarc_verified,
                    exposure_sources, exposure_routes, occupational,
                    cancer_types, human_evidence, animal_evidence, mechanism,
                    dose_conditions, protection_advice, limitations,
                    last_verified, notes, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    fields.get("name_cn", ""),
                    fields.get("name_en", ""),
                    json.dumps(fields.get("synonyms") or [], ensure_ascii=False),
                    fields.get("cas", ""),
                    fields.get("iarc_class", ""),
                    fields.get("iarc_year", ""),
                    fields.get("iarc_volume", ""),
                    fields.get("iarc_source", ""),
                    fields.get("iarc_source_type", SOURCE_MANUAL),
                    1 if fields.get("iarc_verified") else 0,
                    fields.get("exposure_sources", ""),
                    fields.get("exposure_routes", ""),
                    fields.get("occupational", ""),
                    fields.get("cancer_types", ""),
                    fields.get("human_evidence", ""),
                    fields.get("animal_evidence", ""),
                    fields.get("mechanism", ""),
                    fields.get("dose_conditions", ""),
                    fields.get("protection_advice", ""),
                    fields.get("limitations", ""),
                    fields.get("last_verified", ""),
                    fields.get("notes", ""),
                    now,
                    now,
                ),
            )
        return ident

    def update_carcinogen(self, carcinogen_id: str, **fields: Any) -> bool:
        allowed = {
            "name_cn", "name_en", "cas", "iarc_class", "iarc_year", "iarc_volume",
            "iarc_source", "iarc_source_type", "iarc_verified",
            "exposure_sources", "exposure_routes", "occupational", "cancer_types",
            "human_evidence", "animal_evidence", "mechanism", "dose_conditions",
            "protection_advice", "limitations", "last_verified", "notes",
        }
        updates: List[str] = []
        params: List[Any] = []
        for key in allowed:
            if key not in fields:
                continue
            value = fields[key]
            if key == "iarc_verified":
                value = 1 if value else 0
            updates.append(f"{key} = ?")
            params.append(value)
        if "synonyms" in fields:
            updates.append("synonyms_json = ?")
            params.append(json.dumps(fields.get("synonyms") or [], ensure_ascii=False))
        if not updates:
            return False
        params.extend([_now(), carcinogen_id])
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                f"UPDATE carcinogens SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def list_carcinogens(
        self, *, keyword: str = "", iarc_class: str = "", limit: int = 200,
    ) -> List[Carcinogen]:
        sql = "SELECT * FROM carcinogens"
        clauses: List[str] = []
        params: List[Any] = []
        if keyword:
            clauses.append(
                "(name_cn LIKE ? OR name_en LIKE ? OR synonyms_json LIKE ? OR cas LIKE ?)"
            )
            like = f"%{keyword}%"
            params.extend([like, like, like, like])
        if iarc_class:
            clauses.append("iarc_class = ?")
            params.append(iarc_class)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY name_cn LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_carcinogen(r) for r in rows]

    def get_carcinogen(self, carcinogen_id: str) -> Optional[Carcinogen]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM carcinogens WHERE id = ?", (carcinogen_id,)
        ).fetchone()
        return self._row_to_carcinogen(row) if row else None

    def delete_carcinogen(self, carcinogen_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM carcinogens WHERE id = ?", (carcinogen_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_carcinogen(row: sqlite3.Row) -> Carcinogen:
        return Carcinogen(
            id=row["id"],
            name_cn=row["name_cn"],
            name_en=row["name_en"],
            synonyms=_safe_json(row["synonyms_json"], []),
            cas=row["cas"],
            iarc_class=row["iarc_class"],
            iarc_year=row["iarc_year"],
            iarc_volume=row["iarc_volume"],
            iarc_source=row["iarc_source"],
            iarc_source_type=row["iarc_source_type"],
            iarc_verified=bool(row["iarc_verified"]),
            exposure_sources=row["exposure_sources"],
            exposure_routes=row["exposure_routes"],
            occupational=row["occupational"],
            cancer_types=row["cancer_types"],
            human_evidence=row["human_evidence"],
            animal_evidence=row["animal_evidence"],
            mechanism=row["mechanism"],
            dose_conditions=row["dose_conditions"],
            protection_advice=row["protection_advice"],
            limitations=row["limitations"],
            last_verified=row["last_verified"],
            notes=row["notes"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # 3.3 证据卡片
    # ------------------------------------------------------------------ #
    def add_evidence_card(self, **fields: Any) -> str:
        ident = _new_id("evc")
        now = _now()
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO evidence_cards (
                    id, evidence_no, conclusion, excerpt, title, authors, year,
                    doi, pmid, pmcid, url, data_source, study_type, population,
                    applicability, limitations, access_level, verify_status,
                    category, locator, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    fields.get("evidence_no", ""),
                    fields.get("conclusion", ""),
                    fields.get("excerpt", ""),
                    fields.get("title", ""),
                    fields.get("authors", ""),
                    fields.get("year", ""),
                    fields.get("doi", ""),
                    fields.get("pmid", ""),
                    fields.get("pmcid", ""),
                    fields.get("url", ""),
                    fields.get("data_source", ""),
                    fields.get("study_type", ""),
                    fields.get("population", ""),
                    fields.get("applicability", ""),
                    fields.get("limitations", ""),
                    fields.get("access_level", ACCESS_METADATA),
                    fields.get("verify_status", VERIFY_UNCHECKED),
                    fields.get("category", ""),
                    fields.get("locator", ""),
                    now,
                    now,
                ),
            )
        return ident

    def update_evidence_card(self, card_id: str, **fields: Any) -> bool:
        allowed = {
            "evidence_no", "conclusion", "excerpt", "title", "authors", "year",
            "doi", "pmid", "pmcid", "url", "data_source", "study_type",
            "population", "applicability", "limitations", "access_level",
            "verify_status", "category", "locator",
        }
        updates: List[str] = []
        params: List[Any] = []
        for key in allowed:
            if key not in fields:
                continue
            updates.append(f"{key} = ?")
            params.append(fields[key])
        if not updates:
            return False
        params.extend([_now(), card_id])
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                f"UPDATE evidence_cards SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def list_evidence_cards(
        self, *, evidence_no: str = "", access_level: str = "",
        verify_status: str = "", keyword: str = "", limit: int = 200,
    ) -> List[EvidenceCard]:
        sql = "SELECT * FROM evidence_cards"
        clauses: List[str] = []
        params: List[Any] = []
        if evidence_no:
            clauses.append("evidence_no = ?")
            params.append(evidence_no)
        if access_level:
            clauses.append("access_level = ?")
            params.append(access_level)
        if verify_status:
            clauses.append("verify_status = ?")
            params.append(verify_status)
        if keyword:
            clauses.append(
                "(conclusion LIKE ? OR title LIKE ? OR excerpt LIKE ? OR doi LIKE ?)"
            )
            like = f"%{keyword}%"
            params.extend([like, like, like, like])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_card(r) for r in rows]

    def get_evidence_card(self, card_id: str) -> Optional[EvidenceCard]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM evidence_cards WHERE id = ?", (card_id,)
        ).fetchone()
        return self._row_to_card(row) if row else None

    def delete_evidence_card(self, card_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM evidence_cards WHERE id = ?", (card_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> EvidenceCard:
        return EvidenceCard(
            id=row["id"],
            evidence_no=row["evidence_no"],
            conclusion=row["conclusion"],
            excerpt=row["excerpt"],
            title=row["title"],
            authors=row["authors"],
            year=row["year"],
            doi=row["doi"],
            pmid=row["pmid"],
            pmcid=row["pmcid"],
            url=row["url"],
            data_source=row["data_source"],
            study_type=row["study_type"],
            population=row["population"],
            applicability=row["applicability"],
            limitations=row["limitations"],
            access_level=row["access_level"],
            verify_status=row["verify_status"],
            category=row["category"],
            locator=row["locator"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # -- 正文结论 ↔ 证据编号映射 -------------------------------------- #
    def map_claim_to_evidence(
        self, *, draft_id: str, claim_text: str, evidence_no: str,
        section: str = "", line_no: int = 0,
    ) -> str:
        ident = _new_id("aem")
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO article_evidence_map
                    (id, draft_id, claim_text, evidence_no, section, line_no, created_at)
                VALUES (?,?,?,?,?,?,?)
                """,
                (ident, draft_id, claim_text, evidence_no, section, line_no, _now()),
            )
        return ident

    def list_claim_mappings(self, draft_id: str = "") -> List[Dict[str, Any]]:
        if draft_id:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM article_evidence_map WHERE draft_id = ? ORDER BY line_no",
                (draft_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM article_evidence_map ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_claim_mappings(self, draft_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "DELETE FROM article_evidence_map WHERE draft_id = ?", (draft_id,)
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------ #
    # 3.6 版本链与修改反馈
    # ------------------------------------------------------------------ #
    def add_version(
        self, *, draft_id: str, version_kind: str = VERSION_AI_DRAFT,
        title: str = "", content_md: str = "", note: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        ident = _new_id("ver")
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO draft_versions
                    (id, draft_id, version_kind, title, content_md, note, meta_json, created_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    draft_id,
                    version_kind,
                    title,
                    content_md,
                    note,
                    json.dumps(meta or {}, ensure_ascii=False),
                    _now(),
                ),
            )
        return ident

    def list_versions(self, draft_id: str = "") -> List[DraftVersion]:
        if draft_id:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM draft_versions WHERE draft_id = ? ORDER BY created_at",
                (draft_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM draft_versions ORDER BY created_at DESC"
            ).fetchall()
        return [self._row_to_version(r) for r in rows]

    def get_version(self, version_id: str) -> Optional[DraftVersion]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM draft_versions WHERE id = ?", (version_id,)
        ).fetchone()
        return self._row_to_version(row) if row else None

    def set_published_version(self, draft_id: str, version_id: str) -> bool:
        """把指定版本标记为最终发布稿（同一稿件只保留一个发布稿）。"""
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "UPDATE draft_versions SET version_kind = ? "
                "WHERE draft_id = ? AND version_kind = ?",
                (VERSION_AI_DRAFT, draft_id, VERSION_PUBLISHED),
            )
            cur = conn.execute(
                "UPDATE draft_versions SET version_kind = ? WHERE id = ? AND draft_id = ?",
                (VERSION_PUBLISHED, version_id, draft_id),
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_version(row: sqlite3.Row) -> DraftVersion:
        return DraftVersion(
            id=row["id"],
            draft_id=row["draft_id"],
            version_kind=row["version_kind"],
            title=row["title"],
            content_md=row["content_md"],
            note=row["note"],
            meta=_safe_json(row["meta_json"], {}),
            created_at=row["created_at"],
        )

    def add_edit_feedback(
        self, *, draft_id: str, reason_code: str = "", reason_text: str = "",
        from_version: str = "", to_version: str = "",
        diff: Optional[Dict[str, Any]] = None,
    ) -> str:
        ident = _new_id("fbk")
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO edit_feedback
                    (id, draft_id, from_version, to_version, reason_code,
                     reason_text, diff_json, created_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    draft_id,
                    from_version,
                    to_version,
                    reason_code,
                    reason_text,
                    json.dumps(diff or {}, ensure_ascii=False),
                    _now(),
                ),
            )
        return ident

    def list_edit_feedback(self, draft_id: str = "") -> List[Dict[str, Any]]:
        if draft_id:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM edit_feedback WHERE draft_id = ? ORDER BY created_at",
                (draft_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM edit_feedback ORDER BY created_at DESC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["diff"] = _safe_json(item.pop("diff_json"), {})
            item["reason_label"] = REASON_LABELS.get(item.get("reason_code", ""), "")
            result.append(item)
        return result

    # ------------------------------------------------------------------ #
    # 4.1 排版案例库
    # ------------------------------------------------------------------ #
    def add_layout_case(self, **fields: Any) -> str:
        ident = _new_id("lcs")
        now = _now()
        params_obj = fields.get("params") or {}
        viewport_params = fields.get("viewport_params") or {}
        viewport_detected = fields.get("viewport_detected") or {}
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO layout_cases (
                    id, title, source, url, style_name, article_type,
                    primary_color, secondary_color, body_font_size, line_height,
                    letter_spacing, paragraph_gap, heading_levels, image_layout,
                    quote_style, caption_style, rating, liked_reason,
                    disliked_reason, asset_path, params_source,
                    viewport_params_json, viewport_detected_json,
                    extracted_at, is_complete, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    fields.get("title", ""),
                    fields.get("source", ""),
                    fields.get("url", ""),
                    fields.get("style_name", ""),
                    fields.get("article_type", ""),
                    params_obj.get("primary_color", ""),
                    params_obj.get("secondary_color", ""),
                    params_obj.get("body_font_size", ""),
                    params_obj.get("line_height", ""),
                    params_obj.get("letter_spacing", ""),
                    params_obj.get("paragraph_gap", ""),
                    params_obj.get("heading_levels", ""),
                    params_obj.get("image_layout", ""),
                    params_obj.get("quote_style", ""),
                    params_obj.get("caption_style", ""),
                    int(fields.get("rating", 0) or 0),
                    fields.get("liked_reason", ""),
                    fields.get("disliked_reason", ""),
                    fields.get("asset_path", ""),
                    fields.get("params_source", PARAMS_MANUAL),
                    json.dumps(viewport_params, ensure_ascii=False),
                    json.dumps(viewport_detected, ensure_ascii=False),
                    float(fields.get("extracted_at", 0) or 0),
                    1 if fields.get("is_complete", True) else 0,
                    now,
                    now,
                ),
            )
        return ident

    def update_layout_case(self, case_id: str, **fields: Any) -> bool:
        allowed = {
            "title", "source", "url", "style_name", "article_type", "rating",
            "liked_reason", "disliked_reason", "asset_path", "params_source",
            "extracted_at", "is_complete",
        }
        param_columns = {
            "primary_color": "primary_color",
            "secondary_color": "secondary_color",
            "body_font_size": "body_font_size",
            "line_height": "line_height",
            "letter_spacing": "letter_spacing",
            "paragraph_gap": "paragraph_gap",
            "heading_levels": "heading_levels",
            "image_layout": "image_layout",
            "quote_style": "quote_style",
            "caption_style": "caption_style",
        }
        updates: List[str] = []
        params: List[Any] = []
        params_obj = fields.get("params")
        if isinstance(params_obj, dict):
            for key, column in param_columns.items():
                if key in params_obj:
                    updates.append(f"{column} = ?")
                    params.append(str(params_obj[key] or ""))
        if "viewport_params" in fields and isinstance(fields["viewport_params"], dict):
            updates.append("viewport_params_json = ?")
            params.append(json.dumps(fields["viewport_params"], ensure_ascii=False))
        if "viewport_detected" in fields and isinstance(fields["viewport_detected"], dict):
            updates.append("viewport_detected_json = ?")
            params.append(json.dumps(fields["viewport_detected"], ensure_ascii=False))
        for key in allowed:
            if key not in fields:
                continue
            value = fields[key]
            if key == "rating":
                value = int(value or 0)
            elif key == "is_complete":
                value = 1 if value else 0
            elif key == "extracted_at":
                value = float(value or 0)
            updates.append(f"{key} = ?")
            params.append(value)
        if not updates:
            return False
        params.extend([_now(), case_id])
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                f"UPDATE layout_cases SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def list_layout_cases(
        self, *, style_name: str = "", article_type: str = "",
        min_rating: int = 0, limit: int = 100,
    ) -> List[LayoutCase]:
        sql = "SELECT * FROM layout_cases"
        clauses: List[str] = []
        params: List[Any] = []
        if style_name:
            clauses.append("style_name = ?")
            params.append(style_name)
        if article_type:
            clauses.append("article_type = ?")
            params.append(article_type)
        if min_rating:
            clauses.append("rating >= ?")
            params.append(int(min_rating))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY rating DESC, updated_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        return [self._row_to_case(r) for r in rows]

    def get_layout_case(self, case_id: str) -> Optional[LayoutCase]:
        row = self._conn.execute(  # type: ignore[attr-defined]
            "SELECT * FROM layout_cases WHERE id = ?", (case_id,)
        ).fetchone()
        return self._row_to_case(row) if row else None

    def delete_layout_case(self, case_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM layout_cases WHERE id = ?", (case_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_case(row: sqlite3.Row) -> LayoutCase:
        keys = set(row.keys())
        viewport_params: Dict[str, Any] = {}
        viewport_detected: Dict[str, Any] = {}
        if "viewport_params_json" in keys:
            viewport_params = _safe_json(row["viewport_params_json"], {})
        if "viewport_detected_json" in keys:
            viewport_detected = _safe_json(row["viewport_detected_json"], {})
        return LayoutCase(
            id=row["id"],
            title=row["title"],
            source=row["source"],
            url=row["url"],
            style_name=row["style_name"],
            article_type=row["article_type"],
            params={
                "primary_color": row["primary_color"],
                "secondary_color": row["secondary_color"],
                "body_font_size": row["body_font_size"],
                "line_height": row["line_height"],
                "letter_spacing": row["letter_spacing"],
                "paragraph_gap": row["paragraph_gap"],
                "heading_levels": row["heading_levels"],
                "image_layout": row["image_layout"],
                "quote_style": row["quote_style"],
                "caption_style": row["caption_style"],
            },
            rating=row["rating"],
            liked_reason=row["liked_reason"],
            disliked_reason=row["disliked_reason"],
            asset_path=row["asset_path"],
            params_source=row["params_source"],
            viewport_params=viewport_params,
            viewport_detected=viewport_detected,
            extracted_at=row["extracted_at"] if "extracted_at" in keys else 0.0,
            is_complete=bool(row["is_complete"]) if "is_complete" in keys else True,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # 4.6 审美偏好候选
    # ------------------------------------------------------------------ #
    def add_preference_candidate(
        self, *, scope: str = "visual", payload: Optional[Dict[str, Any]] = None,
        reason: str = "", draft_id: str = "", layout_case_id: str = "",
    ) -> str:
        """新偏好一律先进「待确认」状态。

        未经用户确认的偏好**不能**进长期风格库——
        否则一次误操作就污染后续所有排版。
        """
        ident = _new_id("prf")
        now = _now()
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO aesthetic_preferences
                    (id, scope, draft_id, layout_case_id, payload_json, reason,
                     status, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    scope,
                    draft_id,
                    layout_case_id,
                    json.dumps(payload or {}, ensure_ascii=False),
                    reason,
                    "pending",
                    now,
                    now,
                ),
            )
        return ident

    def confirm_preference(self, pref_id: str, *, confirm: bool = True) -> bool:
        """用户确认（或否决）一条偏好候选。"""
        status = "confirmed" if confirm else "rejected"
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "UPDATE aesthetic_preferences SET status = ?, updated_at = ? WHERE id = ?",
                (status, _now(), pref_id),
            )
            return cur.rowcount > 0

    def list_preferences(
        self, *, scope: str = "", status: str = "confirmed", limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """取偏好。默认只返回**已确认**的——那是能进长期库的部分。"""
        sql = "SELECT * FROM aesthetic_preferences"
        clauses: List[str] = []
        params: List[Any] = []
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()  # type: ignore[attr-defined]
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = _safe_json(item.pop("payload_json"), {})
            result.append(item)
        return result

    def list_pending_preferences(self, scope: str = "", limit: int = 100) -> List[Dict[str, Any]]:
        return self.list_preferences(scope=scope, status="pending", limit=limit)

    def delete_preference(self, pref_id: str) -> bool:
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute("DELETE FROM aesthetic_preferences WHERE id = ?", (pref_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------ #
    # 4.4 配图规划
    # ------------------------------------------------------------------ #
    def add_illustration_plan(self, **fields: Any) -> str:
        ident = _new_id("ill")
        with self.transaction() as conn:  # type: ignore[attr-defined]
            conn.execute(
                """
                INSERT INTO illustration_plans
                    (id, draft_id, anchor, kind, caption, description,
                     size_hint, style_hint, asset_path, status, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    fields.get("draft_id", ""),
                    fields.get("anchor", ""),
                    fields.get("kind", ""),
                    fields.get("caption", ""),
                    fields.get("description", ""),
                    fields.get("size_hint", ""),
                    fields.get("style_hint", ""),
                    fields.get("asset_path", ""),
                    fields.get("status", "planned"),
                    _now(),
                ),
            )
        return ident

    def list_illustration_plans(self, draft_id: str = "") -> List[Dict[str, Any]]:
        if draft_id:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM illustration_plans WHERE draft_id = ? ORDER BY created_at",
                (draft_id,),
            ).fetchall()
        else:
            rows = self._conn.execute(  # type: ignore[attr-defined]
                "SELECT * FROM illustration_plans ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_illustration_plan(self, plan_id: str, **fields: Any) -> bool:
        allowed = {
            "anchor", "kind", "caption", "description", "size_hint",
            "style_hint", "asset_path", "status",
        }
        updates: List[str] = []
        params: List[Any] = []
        for key in allowed:
            if key not in fields:
                continue
            updates.append(f"{key} = ?")
            params.append(fields[key])
        if not updates:
            return False
        params.append(plan_id)
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                f"UPDATE illustration_plans SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def delete_illustration_plan(self, plan_id: str) -> bool:
        """删掉一条配图规划。

        重排一次就把旧方案清掉——否则每点一次"重新规划"都会堆一份，
        页面上会出现同一位置的重复配图建议。
        """
        with self.transaction() as conn:  # type: ignore[attr-defined]
            cur = conn.execute(
                "DELETE FROM illustration_plans WHERE id = ?", (plan_id,)
            )
            return cur.rowcount > 0
