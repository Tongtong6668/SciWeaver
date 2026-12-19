"""知识库与偏好存储（SQLite）。

存储五类数据：

* ``drafts``          历史稿件
* ``preferences``     用户全局偏好（键值对）
* ``style_profiles``  风格库条目
* ``evidence_cache``  检索证据缓存（避免重复请求）
* ``runs``            运行日志

编辑工作台（范文库 / 致癌物档案 / 证据卡片 / 排版案例 / 版本链 / 审美偏好）
的表结构与访问器在 :mod:`sciweaver.knowledge.editorial`，以 mixin 形式挂在本类上，
复用同一个连接与事务机制。

模型配置 / 任务路由 / 用量统计的表结构与访问器在
:mod:`sciweaver.knowledge.model_store`，同样以 mixin 形式挂载。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

from .editorial import EditorialStore
from .model_store import ModelStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    id           TEXT PRIMARY KEY,
    agent        TEXT NOT NULL DEFAULT 'writer',
    title        TEXT NOT NULL DEFAULT '',
    topic        TEXT NOT NULL DEFAULT '',
    content_md   TEXT NOT NULL DEFAULT '',
    content_html TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft',
    theme        TEXT NOT NULL DEFAULT '',
    meta_json    TEXT NOT NULL DEFAULT '{}',
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS preferences (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL DEFAULT 'null',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS style_profiles (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    tone             TEXT NOT NULL DEFAULT '',
    forbidden_terms  TEXT NOT NULL DEFAULT '[]',
    preferred_terms  TEXT NOT NULL DEFAULT '[]',
    sample_text      TEXT NOT NULL DEFAULT '',
    is_active        INTEGER NOT NULL DEFAULT 0,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_cache (
    id          TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    identifier  TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    year        TEXT NOT NULL DEFAULT '',
    snippet     TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    fetched_at  REAL NOT NULL,
    UNIQUE (source, identifier)
);

CREATE TABLE IF NOT EXISTS runs (
    id          TEXT PRIMARY KEY,
    agent       TEXT NOT NULL,
    topic       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'running',
    started_at  REAL NOT NULL,
    finished_at REAL,
    stats_json  TEXT NOT NULL DEFAULT '{}',
    log_text    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS articles (
    id       TEXT PRIMARY KEY,
    run_id   TEXT NOT NULL DEFAULT '',
    authors  TEXT NOT NULL DEFAULT '',
    title    TEXT NOT NULL DEFAULT '',
    journal  TEXT NOT NULL DEFAULT '',
    year     TEXT NOT NULL DEFAULT '',
    doi      TEXT NOT NULL DEFAULT '',
    pmid     TEXT NOT NULL DEFAULT '',
    url      TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_drafts_updated ON drafts (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_topic ON runs (topic);
"""

#: runs 表后来新增的进度字段。幂等迁移：缺哪列补哪列，不动已有数据。
RUN_PROGRESS_COLUMNS = [
    ("stage", "TEXT NOT NULL DEFAULT ''"),
    ("stage_message", "TEXT NOT NULL DEFAULT ''"),
    ("cancel_requested", "INTEGER NOT NULL DEFAULT 0"),
    ("heartbeat_at", "REAL NOT NULL DEFAULT 0"),
    ("payload_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("draft_id", "TEXT NOT NULL DEFAULT ''"),
]


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class Draft:
    id: str
    agent: str
    title: str
    topic: str
    content_md: str
    content_html: str
    status: str
    theme: str
    meta: Dict[str, Any]
    created_at: float
    updated_at: float


class Store(ModelStore, EditorialStore):
    """SQLite 存储层。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self.init_schema()
        self.init_editorial_schema()
        self.init_model_schema()

    # ------------------------------------------------------------------ #
    def init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(SCHEMA)
            self._migrate_runs()

    def _migrate_runs(self) -> None:
        """为旧库补齐 runs 表的进度字段（幂等）。"""
        existing = {row[1] for row in self._conn.execute("PRAGMA table_info(runs)")}
        for column, ddl in RUN_PROGRESS_COLUMNS:
            if column not in existing:
                self._conn.execute(f"ALTER TABLE runs ADD COLUMN {column} {ddl}")

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # ------------------------------------------------------------------ #
    # 稿件
    # ------------------------------------------------------------------ #
    def save_draft(
        self,
        *,
        content_md: str = "",
        content_html: str = "",
        title: str = "",
        topic: str = "",
        agent: str = "writer",
        status: str = "draft",
        theme: str = "",
        meta: Optional[Dict[str, Any]] = None,
        draft_id: Optional[str] = None,
    ) -> str:
        now = _now()
        ident = draft_id or _new_id("dft")
        payload = json.dumps(meta or {}, ensure_ascii=False)
        with self.transaction() as conn:
            existing = conn.execute("SELECT id FROM drafts WHERE id = ?", (ident,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE drafts
                       SET title = ?, topic = ?, content_md = ?, content_html = ?,
                           status = ?, theme = ?, meta_json = ?, updated_at = ?
                     WHERE id = ?
                    """,
                    (title, topic, content_md, content_html, status, theme, payload, now, ident),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO drafts (id, agent, title, topic, content_md, content_html,
                                        status, theme, meta_json, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        ident,
                        agent,
                        title,
                        topic,
                        content_md,
                        content_html,
                        status,
                        theme,
                        payload,
                        now,
                        now,
                    ),
                )
        return ident

    def get_draft(self, draft_id: str) -> Optional[Draft]:
        row = self._conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_draft(row)

    def set_draft_meta(self, draft_id: str, key: str, value: Any) -> bool:
        """只更新 meta 里的一个键，**不动稿件其他字段**。

        为什么不能直接用 :meth:`save_draft`：那个方法是全量覆盖，
        拿它改一个 meta 键会把 title / content_md 一并清空。
        """
        row = self._conn.execute(
            "SELECT meta_json FROM drafts WHERE id = ?", (draft_id,)
        ).fetchone()
        if row is None:
            return False
        try:
            meta = json.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta[key] = value
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE drafts SET meta_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(meta, ensure_ascii=False), _now(), draft_id),
            )
        return cur.rowcount > 0

    def get_draft_meta(self, draft_id: str, key: str, default: Any = None) -> Any:
        row = self._conn.execute(
            "SELECT meta_json FROM drafts WHERE id = ?", (draft_id,)
        ).fetchone()
        if row is None:
            return default
        try:
            meta = json.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            return default
        if not isinstance(meta, dict):
            return default
        return meta.get(key, default)

    @staticmethod
    def _draft_filter(agent, keyword, archived):
        clauses: List[str] = []
        params: List[Any] = []
        if agent:
            clauses.append("agent = ?")
            params.append(agent)
        if keyword:
            clauses.append("(title LIKE ? OR topic LIKE ? OR content_md LIKE ?)")
            like = f"%{keyword}%"
            params.extend([like, like, like])
        if archived is not None:
            clauses.append("status = 'archived'" if archived else "COALESCE(status, '') <> 'archived'")
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def count_drafts(self, *, agent=None, keyword="", archived=None) -> int:
        where, params = self._draft_filter(agent, keyword, archived)
        return self._conn.execute("SELECT COUNT(*) FROM drafts" + where, params).fetchone()[0]

    def list_drafts(
        self, *, agent: Optional[str] = None, keyword: str = "", limit: int = 100,
        offset: int = 0, archived: Optional[bool] = None,
    ) -> List[Draft]:
        where, params = self._draft_filter(agent, keyword, archived)
        sql = "SELECT * FROM drafts" + where + " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_draft(r) for r in rows]

    def delete_draft(self, draft_id: str, *, soft: bool = True) -> bool:
        with self.transaction() as conn:
            if soft:
                cur = conn.execute(
                    "UPDATE drafts SET status = 'archived', updated_at = ? WHERE id = ?",
                    (_now(), draft_id),
                )
            else:
                cur = conn.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_draft(row: sqlite3.Row) -> Draft:
        try:
            meta = json.loads(row["meta_json"] or "{}")
        except json.JSONDecodeError:
            meta = {}
        return Draft(
            id=row["id"],
            agent=row["agent"],
            title=row["title"],
            topic=row["topic"],
            content_md=row["content_md"],
            content_html=row["content_html"],
            status=row["status"],
            theme=row["theme"],
            meta=meta if isinstance(meta, dict) else {},
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # 偏好
    # ------------------------------------------------------------------ #
    def set_preference(self, key: str, value: Any) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO preferences (key, value_json, updated_at) VALUES (?,?,?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
                                             updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), _now()),
            )

    def get_preference(self, key: str, default: Any = None) -> Any:
        row = self._conn.execute(
            "SELECT value_json FROM preferences WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value_json"])
        except json.JSONDecodeError:
            return default

    def all_preferences(self) -> Dict[str, Any]:
        rows = self._conn.execute("SELECT key, value_json FROM preferences").fetchall()
        result: Dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except json.JSONDecodeError:
                result[row["key"]] = row["value_json"]
        return result

    # ------------------------------------------------------------------ #
    # 风格库
    # ------------------------------------------------------------------ #
    def add_style_profile(
        self,
        *,
        name: str,
        tone: str = "",
        forbidden_terms: Optional[List[str]] = None,
        preferred_terms: Optional[List[str]] = None,
        sample_text: str = "",
        is_active: bool = False,
    ) -> str:
        ident = _new_id("sty")
        now = _now()
        with self.transaction() as conn:
            if is_active:
                conn.execute("UPDATE style_profiles SET is_active = 0")
            conn.execute(
                """
                INSERT INTO style_profiles (id, name, tone, forbidden_terms, preferred_terms,
                                            sample_text, is_active, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    name,
                    tone,
                    json.dumps(forbidden_terms or [], ensure_ascii=False),
                    json.dumps(preferred_terms or [], ensure_ascii=False),
                    sample_text,
                    1 if is_active else 0,
                    now,
                    now,
                ),
            )
        return ident

    def update_style_profile(self, profile_id: str, **fields: Any) -> bool:
        allowed = {
            "name",
            "tone",
            "forbidden_terms",
            "preferred_terms",
            "sample_text",
            "is_active",
        }
        updates: List[str] = []
        params: List[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in {"forbidden_terms", "preferred_terms"}:
                value = json.dumps(value or [], ensure_ascii=False)
            elif key == "is_active":
                value = 1 if value else 0
            updates.append(f"{key} = ?")
            params.append(value)
        if not updates:
            return False
        params.extend([_now(), profile_id])
        with self.transaction() as conn:
            if fields.get("is_active"):
                conn.execute("UPDATE style_profiles SET is_active = 0 WHERE id != ?", (profile_id,))
            cur = conn.execute(
                f"UPDATE style_profiles SET {', '.join(updates)}, updated_at = ? WHERE id = ?",
                params,
            )
            return cur.rowcount > 0

    def list_style_profiles(self) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM style_profiles ORDER BY is_active DESC, updated_at DESC"
        ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "tone": row["tone"],
                    "forbidden_terms": _safe_json_list(row["forbidden_terms"]),
                    "preferred_terms": _safe_json_list(row["preferred_terms"]),
                    "sample_text": row["sample_text"],
                    "is_active": bool(row["is_active"]),
                    "updated_at": row["updated_at"],
                }
            )
        return result

    def get_active_style(self) -> Optional[Dict[str, Any]]:
        for profile in self.list_style_profiles():
            if profile["is_active"]:
                return profile
        return None

    def delete_style_profile(self, profile_id: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM style_profiles WHERE id = ?", (profile_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------ #
    # 证据缓存
    # ------------------------------------------------------------------ #
    def cache_evidence(
        self, *, source: str, identifier: str, title: str = "", url: str = "", year: str = "",
        snippet: str = "", payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO evidence_cache (id, source, identifier, title, url, year,
                                            snippet, payload_json, fetched_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source, identifier) DO UPDATE SET
                    title = excluded.title, url = excluded.url, year = excluded.year,
                    snippet = excluded.snippet, payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at
                """,
                (
                    _new_id("evd"),
                    source,
                    identifier,
                    title,
                    url,
                    year,
                    snippet,
                    json.dumps(payload or {}, ensure_ascii=False),
                    _now(),
                ),
            )

    def get_cached_evidence(self, source: str, identifier: str) -> Optional[Dict[str, Any]]:
        row = self._conn.execute(
            "SELECT * FROM evidence_cache WHERE source = ? AND identifier = ?",
            (source, identifier),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        return {
            "source": row["source"],
            "identifier": row["identifier"],
            "title": row["title"],
            "url": row["url"],
            "year": row["year"],
            "snippet": row["snippet"],
            "payload": payload,
            "fetched_at": row["fetched_at"],
        }

    def list_cached_evidence(self, limit: int = 200) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM evidence_cache ORDER BY fetched_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ #
    # 运行日志
    # ------------------------------------------------------------------ #
    def start_run(self, agent: str, topic: str = "", *, status: str = "running") -> str:
        ident = _new_id("run")
        now = _now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO runs (id, agent, topic, status, started_at, heartbeat_at) "
                "VALUES (?,?,?,?,?,?)",
                (ident, agent, topic, status, now, now),
            )
        return ident

    def enqueue_resume(self, parent_id, topic, payload):
        """原子创建后继任务。保留源任务、日志、费用和失败状态。"""
        ident, now = _new_id("run"), _now()
        with self.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM runs WHERE agent='writer' AND status IN ('queued','running')").fetchone():
                raise ValueError("已有创作任务执行中")
            if conn.execute("SELECT 1 FROM runs WHERE json_extract(payload_json, '$.package.parameters.resume_from')=?",
                            (parent_id,)).fetchone():
                raise ValueError("该任务已续跑，请查看后继任务")
            payload["package"]["run_id"] = ident
            conn.execute("INSERT INTO runs (id,agent,topic,status,started_at,heartbeat_at,stage,payload_json) "
                         "VALUES (?,'writer',?,'queued',?,?,'queued',?)",
                         (ident, topic, now, now, json.dumps(payload, ensure_ascii=False)))
        return ident

    def resumable_runs(self):
        rows = self._conn.execute("""
            SELECT id,topic,started_at,json_array_length(payload_json,'$.evidence_records') AS hits
            FROM runs AS src WHERE agent='writer' AND status IN ('failed','interrupted','cancelled')
            AND json_array_length(payload_json,'$.evidence_records') > 0
            AND json_extract(payload_json,'$.package.parameters.topic')=topic
            AND json_extract(payload_json,'$.package.plan') IS NOT NULL
            AND coalesce(json_extract(payload_json,'$.package.markdown'),'')=''
            AND NOT EXISTS (SELECT 1 FROM runs AS child
                WHERE json_extract(child.payload_json,'$.package.parameters.resume_from')=src.id)
            ORDER BY started_at DESC""")
        return [dict(row) for row in rows]

    def update_run(
        self,
        run_id: str,
        *,
        status: Optional[str] = None,
        stage: Optional[str] = None,
        message: Optional[str] = None,
        stats: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        draft_id: Optional[str] = None,
        log_append: str = "",
        heartbeat: bool = True,
    ) -> bool:
        """局部更新运行记录。

        只在确实传了值的字段上写库，避免把其它字段覆盖成空。
        日志用 SQL 追加，避免"读出→改→写回"在并发下丢行。
        """
        sets: List[str] = []
        params: List[Any] = []
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if stage is not None:
            sets.append("stage = ?")
            params.append(stage)
        if message is not None:
            sets.append("stage_message = ?")
            params.append(message)
        if stats is not None:
            sets.append("stats_json = ?")
            params.append(json.dumps(stats, ensure_ascii=False, default=str))
        if payload is not None:
            sets.append("payload_json = ?")
            params.append(json.dumps(payload, ensure_ascii=False, default=str))
        if draft_id is not None:
            sets.append("draft_id = ?")
            params.append(draft_id)
        if heartbeat:
            sets.append("heartbeat_at = ?")
            params.append(_now())
        if log_append:
            sets.append(
                "log_text = CASE WHEN log_text = '' THEN ? "
                "ELSE log_text || char(10) || ? END"
            )
            params.extend([log_append, log_append])
        if not sets:
            return False
        params.append(run_id)
        with self.transaction() as conn:
            cur = conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id = ?", params)
            return cur.rowcount > 0

    def request_cancel(self, run_id: str) -> bool:
        """标记取消请求。只对排队中/执行中的任务生效。"""
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE runs SET cancel_requested = 1 "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (run_id,),
            )
            return cur.rowcount > 0

    def cancel_requested(self, run_id: str) -> bool:
        row = self._conn.execute(
            "SELECT cancel_requested FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        return bool(row and row["cancel_requested"])

    def finish_run(
        self,
        run_id: str,
        *,
        status: str = "done",
        stats: Optional[Dict[str, Any]] = None,
        log_text: str = "",
    ) -> None:
        now = _now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE runs SET status = ?, finished_at = ?, stats_json = ?,
                                log_text = ?, heartbeat_at = ?
                 WHERE id = ?
                """,
                (
                    status,
                    now,
                    json.dumps(stats or {}, ensure_ascii=False),
                    log_text,
                    now,
                    run_id,
                ),
            )

    def _run_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        for column, key in (("stats_json", "stats"), ("payload_json", "payload")):
            raw = item.pop(column, "{}")
            try:
                item[key] = json.loads(raw or "{}")
            except (json.JSONDecodeError, TypeError):
                item[key] = {}
        return item

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        if not run_id:
            return None
        row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._run_to_dict(row) if row else None

    def latest_run(self, agent: str = "") -> Optional[Dict[str, Any]]:
        if agent:
            row = self._conn.execute(
                "SELECT * FROM runs WHERE agent = ? ORDER BY started_at DESC LIMIT 1",
                (agent,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
        return self._run_to_dict(row) if row else None

    def active_runs(self, agent: str = "") -> List[Dict[str, Any]]:
        """排队中或执行中的任务。"""
        sql = "SELECT * FROM runs WHERE status IN ('queued', 'running')"
        params: List[Any] = []
        if agent:
            sql += " AND agent = ?"
            params.append(agent)
        sql += " ORDER BY started_at DESC"
        return [self._run_to_dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def mark_orphaned_runs(
        self, alive_ids: Optional[Iterable[str]] = None, *, note: str = "任务失去执行器（程序重启或界面中断），已标记为运行中断"
    ) -> List[str]:
        """把没有执行器的活跃记录标成 interrupted，返回被改动的 run_id 列表。

        程序重启后内存里的执行线程已经没了，但数据库状态仍是 running——
        不处理就会永远显示"运行中"。
        """
        alive = set(alive_ids or [])
        rows = self._conn.execute(
            "SELECT id, log_text FROM runs WHERE status IN ('queued', 'running')"
        ).fetchall()
        changed: List[str] = []
        now = _now()
        with self.transaction() as conn:
            for row in rows:
                if row["id"] in alive:
                    continue
                log_text = row["log_text"] or ""
                log_text = f"{log_text}\n{note}" if log_text else note
                conn.execute(
                    "UPDATE runs SET status = 'interrupted', finished_at = ?, log_text = ? "
                    "WHERE id = ? AND status IN ('queued', 'running')",
                    (now, log_text, row["id"]),
                )
                changed.append(row["id"])
        return changed

    def list_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._run_to_dict(r) for r in rows]

    # ------------------------------------------------------------------ #
    # 文献条目
    # ------------------------------------------------------------------ #
    def save_article(self, *, run_id: str = "", **fields: Any) -> str:
        ident = _new_id("art")
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO articles (id, run_id, authors, title, journal, year, doi, pmid, url)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    ident,
                    run_id,
                    fields.get("authors", ""),
                    fields.get("title", ""),
                    fields.get("journal", ""),
                    fields.get("year", ""),
                    fields.get("doi", ""),
                    fields.get("pmid", ""),
                    fields.get("url", ""),
                ),
            )
        return ident

    def list_articles(self, run_id: str = "", limit: int = 100) -> List[Dict[str, Any]]:
        if run_id:
            rows = self._conn.execute(
                "SELECT * FROM articles WHERE run_id = ? LIMIT ?", (run_id, limit)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM articles ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]


def _safe_json_list(raw: str) -> List[str]:
    try:
        value = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else []
