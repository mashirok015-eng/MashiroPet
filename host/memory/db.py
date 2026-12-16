"""S4 的 SQLite 访问层：**唯一写库入口**（单一提交者）。

纪律
----
* 只有本模块碰连接；上层拿到的是 ``dict``，拿不到游标（要查就加方法）。
* WAL + ``busy_timeout=2000``；迁移用 ``PRAGMA table_info`` 判缺列再 ``ALTER TABLE``。
* 窗口用「**分块丢弃**」：攒到 ``size + step`` 才一次性前移 ``window_floor``。
  逐条丢第一条会让 prompt 前缀每轮移动 —— 前缀缓存直接归零（参照 bot 的实测教训）。

表（``ARCHITECTURE.md`` §12 + 记账用的两张）
-------------------------------------------
``conversations`` / ``messages`` / ``relationship_states`` / ``character_memories``
/ ``mood_events`` / ``usage_sessions`` / ``settings_kv``
+ ``turn_traces``（每轮 in/hit/out，对齐参照 bot 的 ``turn_traces``）
+ ``meta``（内部游标，如窗口 floor 之外的抽取水位）
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

log = logging.getLogger("brain.db")

#: v2（task-23）：`character_memories.pinned` 小迁移（Q5 防淘汰标记；老库幂等 ALTER）。
#: v1 = 初始 schema；v2 = + pinned 列。
SCHEMA_VERSION = "2"
DEFAULT_USER_KEY = "__default__"
MAX_MEMORIES_DEFAULT = 300

#: 记忆内容归一化后的长度范围（design-memory-library §4.4；模型抽取仍 180 上限，手动可到 300）。
MEMORY_CONTENT_MIN = 2
MEMORY_CONTENT_MAX = 300

#: kind 白名单（与 ``relationship.MEMORY_KIND_LABELS`` 同源；db 层不 import 关系模块，写死同一集合）。
MEMORY_KINDS: tuple[str, ...] = (
    "manual", "favorite", "profile", "preference", "relationship", "note",
)

#: v2 审计/备份落点（task-23）：``_data/memory-audit.jsonl`` + ``_data/backups/memories-<ts>.json``。
#: 测试/自证可用 ``MemoryDB(..., audit_path=..., backup_dir=...)`` 覆盖到临时目录（不碰真实运行时文件）。
MEMORY_AUDIT_NAME = "memory-audit.jsonl"
MEMORY_BACKUP_DIR_NAME = "backups"
MEMORY_BACKUP_PREFIX = "memories-"
from shared.paths import app_root as _shared_app_root

_APP_ROOT = _shared_app_root()


def default_memory_audit_path() -> Path:
    """默认审计文件：``app/_data/memory-audit.jsonl``（运行时目录，gitignore）。"""
    return _APP_ROOT / "_data" / MEMORY_AUDIT_NAME


def default_memory_backup_dir() -> Path:
    """默认备份目录：``app/_data/backups/``（运行时目录，gitignore）。"""
    return _APP_ROOT / "_data" / MEMORY_BACKUP_DIR_NAME

#: 恋人关系基线（用户 2026-11-20 19:46）：可做下限保护的三个维度；mood 不在此列（保持动态）。
RELATIONSHIP_METRIC_KEYS = ("affection", "trust", "familiarity")
#: 关系基线（floors）持久化的 ``meta`` 键：``relationship.floors.<character>.<user_key>``。
#: 启动种子写入后，**所有** apply_relationship_delta/update_relationship_state（含 LLM 抽取路径）
#: 都会自动套用下限保护（不需要每个调用点都记得传参）。
RELATIONSHIP_FLOORS_META_KEY = "relationship.floors.%s.%s"

DDL = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    window_floor INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_character ON conversations(character);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    actions_json TEXT NOT NULL DEFAULT '[]',
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    llm_usage_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv_id, id);

CREATE TABLE IF NOT EXISTS relationship_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL,
    user_key TEXT NOT NULL DEFAULT '__default__',
    affection INTEGER NOT NULL DEFAULT 50,
    trust INTEGER NOT NULL DEFAULT 50,
    familiarity INTEGER NOT NULL DEFAULT 0,
    mood TEXT NOT NULL DEFAULT 'calm',
    mood_intensity INTEGER NOT NULL DEFAULT 20,
    summary TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL,
    UNIQUE(character, user_key)
);

CREATE TABLE IF NOT EXISTS character_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL,
    user_key TEXT NOT NULL DEFAULT '__default__',
    kind TEXT NOT NULL DEFAULT 'note',
    content TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 50,
    source_message_id INTEGER,
    created_at INTEGER NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    UNIQUE(character, user_key, content)
);
CREATE INDEX IF NOT EXISTS idx_memories_scope ON character_memories(character, user_key);

CREATE TABLE IF NOT EXISTS mood_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL,
    user_key TEXT NOT NULL DEFAULT '__default__',
    event_type TEXT NOT NULL DEFAULT 'interaction',
    affection_delta INTEGER NOT NULL DEFAULT 0,
    trust_delta INTEGER NOT NULL DEFAULT 0,
    familiarity_delta INTEGER NOT NULL DEFAULT 0,
    affection INTEGER,
    trust INTEGER,
    familiarity INTEGER,
    mood TEXT NOT NULL DEFAULT '',
    mood_intensity INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL DEFAULT '',
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    seconds INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings_kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS turn_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    character TEXT NOT NULL DEFAULT '',
    conv_id INTEGER NOT NULL DEFAULT 0,
    trigger_msg_id INTEGER,
    reply_msg_id INTEGER,
    segments_json TEXT NOT NULL DEFAULT '[]',
    memory_refs_json TEXT NOT NULL DEFAULT '[]',
    prompt_tokens INTEGER,
    cache_hit INTEGER,
    cache_miss INTEGER,
    output_tokens INTEGER,
    model TEXT,
    latency_ms INTEGER,
    first_token_ms INTEGER,
    outcome TEXT NOT NULL DEFAULT 'ok',
    error TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_traces_created ON turn_traces(created_at);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def _now() -> int:
    return int(time.time())


def _clamp(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


# --------------------------------------------------------------------------- #
# v2 记忆写 API 的纯函数工具（归一化 / match_key / owner 解析 / 审计快照）
# --------------------------------------------------------------------------- #
#: 审计快照只保留这些列（before/after 都过它；不写整行以免把内部列泄进 jsonl）。
_MEMORY_SNAPSHOT_KEYS = (
    "id", "character", "user_key", "kind", "content", "importance",
    "pinned", "source_message_id", "created_at",
)

#: 可编辑字段白名单（``update_character_memory`` 只认这三个；scope/owner 一律不可改）。
MEMORY_EDITABLE_FIELDS = ("content", "kind", "importance")


def normalize_memory_content(content: Any) -> str:
    """``" ".join(str.split())`` 归一化（与 ``add_memory`` 一致；去换行/制表/首尾空白）。"""
    return " ".join(str(content or "").split()).strip()


def resolve_memory_owner(character: str, scope: str = "character") -> str:
    """scope → 存储 owner：``global/user/cross`` = ``__global__``；其它 = 角色名。"""
    scope_norm = str(scope or "character").strip().lower()
    if scope_norm in ("global", "user", "cross", "跨角色"):
        return "__global__"
    return str(character or "").strip()


def memory_scope_of(owner: Any) -> str:
    """存储 owner → scope：``__global__`` = ``global``；其它 = ``character``。"""
    return "global" if str(owner or "") == "__global__" else "character"


def memory_match_key(scope: str, kind: Any, content: Any) -> str:
    """supersede/导入去重的 match_key：``scope|kind|去空白lower(content)``。

    比原版 BandoriPet 只归一化 content 更安全（S1 第十六轮建议）：跨 scope / 跨 kind
    的同文案不会互相误删。
    """
    body = re.sub(r"\s+", "", str(content or "")).strip().lower()
    return "%s|%s|%s" % (str(scope or "character"), str(kind or "note").strip().lower(), body)


def memory_snapshot_row(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """行 → 审计用快照（只留白名单列；``None`` 原样返回，表示「无 before/after」）。"""
    if not row:
        return None
    return {key: row.get(key) for key in _MEMORY_SNAPSHOT_KEYS if key in row}


def _utc_stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class MemoryDB:
    """一个进程一个实例；线程安全靠 ``check_same_thread=False`` + 上层串行调用。"""

    def __init__(
        self,
        path: str | Path,
        *,
        audit_path: str | Path | None = None,
        backup_dir: str | Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        #: v2 审计 jsonl / 备份目录（默认 ``app/_data/...``；测试传临时路径，绝不碰真实运行时文件）
        self.audit_path = Path(audit_path) if audit_path is not None else default_memory_audit_path()
        self.backup_dir = Path(backup_dir) if backup_dir is not None else default_memory_backup_dir()
        #: v2 写 API 与全部直接写库/审计方法共用同一把可重入锁（UI 写入在 asyncio 线程、
        #: 抽取写入在 executor 线程；``RLock`` 支持同线程内嵌套调用而不死锁）。
        self._write_lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=2.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=2000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    # -- 生命周期 -----------------------------------------------------------
    def _migrate(self) -> None:
        with self._write_lock:
            self.conn.executescript(DDL)
            self._add_column("messages", "source", "TEXT NOT NULL DEFAULT ''")
            self._add_column("messages", "display_name", "TEXT NOT NULL DEFAULT ''")
            self._add_column("turn_traces", "first_token_ms", "INTEGER")
            self._add_column("turn_traces", "trace", "TEXT")
            # v2（task-23）：pinned 小迁移——幂等（PRAGMA table_info 判缺列才 ALTER）；
            # 老库升级保留全部数据，新库 DDL 已带该列 → 这里是 no-op。
            self._add_column("character_memories", "pinned", "INTEGER NOT NULL DEFAULT 0")
            row = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is None:
                self.conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,))
            elif str(row["value"]) != SCHEMA_VERSION:
                log.info("brain.db schema_version %s -> %s（character_memories.pinned 小迁移，幂等）",
                         row["value"], SCHEMA_VERSION)
                self.conn.execute("UPDATE meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))
            self.conn.commit()

    def _add_column(self, table: str, column: str, decl: str) -> None:
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(%s)" % table)}
        if column not in cols:
            self.conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, decl))
            self.conn.commit()

    def close(self) -> None:
        with self._write_lock:
            try:
                self.conn.close()
            except Exception:                            # noqa: BLE001
                pass

    def __enter__(self) -> "MemoryDB":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- conversations ------------------------------------------------------
    def create_conversation(self, character: str, title: str = "") -> int:
        """强制新建一个会话（「新聊天」用；不复用旧会话，返回新 conv_id）。

        2026-11-23 用户要求：聊天窗「开启新聊天」= 换一个新 conversation（上下文从零），
        长期记忆库按 character/user_key 全局存储，不受会话切换影响。
        """
        with self._write_lock:
            now = _now()
            cur = self.conn.execute(
                "INSERT INTO conversations(character, title, window_floor, created_at, updated_at) "
                "VALUES(?,?,0,?,?)",
                (character, str(title or ""), now, now),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def ensure_conversation(self, character: str, title: str = "") -> int:
        with self._write_lock:
            now = _now()
            row = self.conn.execute(
                "SELECT id FROM conversations WHERE character=? ORDER BY id DESC LIMIT 1",
                (character,),
            ).fetchone()
            if row is not None:
                self.conn.execute(
                    "UPDATE conversations SET updated_at=? WHERE id=?", (now, int(row["id"]))
                )
                self.conn.commit()
                return int(row["id"])
            cur = self.conn.execute(
                "INSERT INTO conversations(character, title, window_floor, created_at, updated_at) "
                "VALUES(?,?,0,?,?)",
                (character, title, now, now),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def conversation(self, conv_id: int) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
        return dict(row) if row else {}

    # -- messages -----------------------------------------------------------
    def insert_message(
        self,
        conv_id: int,
        role: str,
        content: str,
        *,
        source: str = "",
        display_name: str = "",
        actions: Optional[Sequence[str]] = None,
        usage: Optional[Dict[str, Any]] = None,
    ) -> int:
        with self._write_lock:
            now = _now()
            cur = self.conn.execute(
                "INSERT INTO messages(conv_id, role, content, source, display_name, actions_json, "
                "llm_usage_json, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    conv_id,
                    role,
                    str(content),
                    str(source),
                    str(display_name),
                    json.dumps(list(actions or []), ensure_ascii=False),
                    json.dumps(dict(usage or {}), ensure_ascii=False),
                    now,
                ),
            )
            self.conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
            self.conn.commit()
            return int(cur.lastrowid)

    def _rows(self, sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def fetch_window_rows(self, conv_id: int, floor: int = 0) -> List[Dict[str, Any]]:
        return self._rows(
            "SELECT id, role, content, source, display_name, actions_json, created_at "
            "FROM messages WHERE conv_id=? AND id>? ORDER BY id ASC",
            (conv_id, int(floor)),
        )

    def window(self, conv_id: int, size: int = 40, step: int = 10) -> List[Dict[str, Any]]:
        """取出该进上下文的消息；必要时**一次性**前移 floor（保护前缀缓存）。"""
        with self._write_lock:
            conv = self.conversation(conv_id)
            floor = int(conv.get("window_floor") or 0)
            rows = self.fetch_window_rows(conv_id, floor)
            if size > 0 and len(rows) > size + max(0, step):
                drop = len(rows) - size
                new_floor = int(rows[drop - 1]["id"])
                self.conn.execute(
                    "UPDATE conversations SET window_floor=?, updated_at=? WHERE id=?",
                    (new_floor, _now(), conv_id),
                )
                self.conn.commit()
                rows = rows[drop:]
            return rows

    def recent_messages(self, conv_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._rows(
            "SELECT * FROM messages WHERE conv_id=? ORDER BY id DESC LIMIT ?", (conv_id, int(limit))
        )
        return list(reversed(rows))

    def count_messages(self, conv_id: int, after_id: int = 0) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM messages WHERE conv_id=? AND id>?", (conv_id, int(after_id))
        ).fetchone()
        return int(row["c"])

    def messages_after(
        self,
        conv_id: int,
        after_id: int = 0,
        *,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """会话结束补抽（task-24）：按 ``id > after_id`` 取 **user/assistant** 消息（升序）。

        ``after_id`` = 上次成功抽取的水位（``MemoryExtractor`` 存在 ``meta``）；
        只取 user/assistant（proactive/系统行不参与补抽 transcript）。
        """
        return self._rows(
            "SELECT id, conv_id, role, content, source, display_name, created_at "
            "FROM messages WHERE conv_id=? AND id>? AND role IN ('user','assistant') "
            "ORDER BY id ASC LIMIT ?",
            (int(conv_id), int(after_id), int(limit)),
        )

    # -- traces（记账：每轮 in/hit/out）-------------------------------------
    def insert_trace(
        self,
        *,
        character: str = "",
        conv_id: int = 0,
        trigger_msg_id: Optional[int] = None,
        reply_msg_id: Optional[int] = None,
        segments: Optional[Sequence[Dict[str, Any]]] = None,
        memory_refs: Optional[Sequence[Dict[str, Any]]] = None,
        prompt_tokens: Optional[int] = None,
        cache_hit: Optional[int] = None,
        cache_miss: Optional[int] = None,
        output_tokens: Optional[int] = None,
        model: Optional[str] = None,
        latency_ms: Optional[int] = None,
        first_token_ms: Optional[int] = None,
        outcome: str = "ok",
        error: Optional[str] = None,
        trace: str = "",
    ) -> int:
        with self._write_lock:
            cur = self.conn.execute(
                "INSERT INTO turn_traces(character, conv_id, trigger_msg_id, reply_msg_id, segments_json, "
                "memory_refs_json, prompt_tokens, cache_hit, cache_miss, output_tokens, model, latency_ms, "
                "first_token_ms, outcome, error, trace, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    character,
                    int(conv_id),
                    trigger_msg_id,
                    reply_msg_id,
                    json.dumps(list(segments or []), ensure_ascii=False),
                    json.dumps(list(memory_refs or []), ensure_ascii=False),
                    prompt_tokens,
                    cache_hit,
                    cache_miss,
                    output_tokens,
                    model,
                    latency_ms,
                    first_token_ms,
                    outcome,
                    error,
                    str(trace or ""),
                    _now(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_trace(self, trace_id: int) -> Dict[str, Any]:
        rows = self._rows("SELECT * FROM turn_traces WHERE id=?", (int(trace_id),))
        return rows[0] if rows else {}

    def usage_summary(self, since: Optional[int] = None, character: str = "") -> Dict[str, Any]:
        """汇总（给自证/设置页用）：轮数、总输入、缓存命中、总输出。"""
        sql = ("SELECT COUNT(*) AS turns, COALESCE(SUM(prompt_tokens),0) AS inp, "
               "COALESCE(SUM(cache_hit),0) AS hit, COALESCE(SUM(output_tokens),0) AS out, "
               "COALESCE(AVG(latency_ms),0) AS avg_ms, COALESCE(AVG(first_token_ms),0) AS avg_first_ms "
               "FROM turn_traces WHERE outcome='ok'")
        args: List[Any] = []
        if since:
            sql += " AND created_at>=?"
            args.append(int(since))
        if character:
            sql += " AND character=?"
            args.append(character)
        row = self.conn.execute(sql, args).fetchone()
        data = dict(row) if row else {}
        turns = int(data.get("turns") or 0)
        inp = int(data.get("inp") or 0)
        hit = int(data.get("hit") or 0)
        return {
            "turns": turns,
            "input_tokens": inp,
            "cache_hit_tokens": hit,
            "cache_hit_rate": round(hit / inp, 3) if inp else 0.0,
            "output_tokens": int(data.get("out") or 0),
            "avg_latency_ms": int(data.get("avg_ms") or 0),
            "avg_first_token_ms": int(data.get("avg_first_ms") or 0),
        }

    # -- relationship -------------------------------------------------------
    def get_relationship_state(self, character: str, user_key: str = DEFAULT_USER_KEY) -> Dict[str, Any]:
        rows = self._rows(
            "SELECT * FROM relationship_states WHERE character=? AND user_key=?",
            (character, user_key or DEFAULT_USER_KEY),
        )
        if rows:
            return rows[0]
        return {
            "id": 0,
            "character": character,
            "user_key": user_key or DEFAULT_USER_KEY,
            "affection": 50,
            "trust": 50,
            "familiarity": 0,
            "mood": "calm",
            "mood_intensity": 20,
            "summary": "",
            "updated_at": 0,
        }

    # -- 恋人关系基线（floors；用户 2026-11-20 19:46 指示）-------------------
    @staticmethod
    def _relationship_floors_key(character: str, user_key: str = DEFAULT_USER_KEY) -> str:
        return RELATIONSHIP_FLOORS_META_KEY % (str(character or ""),
                                               str(user_key or DEFAULT_USER_KEY))

    @staticmethod
    def _normalize_floors(floors: Optional[Dict[str, Any]]) -> Dict[str, int]:
        """把任意 floors 归一成 ``{affection,trust,familiarity: 0..100}``；缺失/坏值按 0。"""
        out: Dict[str, int] = {metric: 0 for metric in RELATIONSHIP_METRIC_KEYS}
        if not isinstance(floors, dict):
            return out
        for metric in RELATIONSHIP_METRIC_KEYS:
            try:
                value = int(floors.get(metric, 0) or 0)
            except (TypeError, ValueError):
                value = 0
            out[metric] = max(0, min(100, value))
        return out

    def relationship_floors(self, character: str, user_key: str = DEFAULT_USER_KEY) -> Dict[str, int]:
        """读持久化的关系基线（``ensure_relationship_baseline`` 写入）；无/坏 → 全 0。"""
        raw = self.meta_get(self._relationship_floors_key(character, user_key), "")
        if not raw:
            return {metric: 0 for metric in RELATIONSHIP_METRIC_KEYS}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            log.warning("关系基线 meta 解析失败（按无基线处理）：%r", raw)
            return {metric: 0 for metric in RELATIONSHIP_METRIC_KEYS}
        return self._normalize_floors(data if isinstance(data, dict) else None)

    def _persist_relationship_floors(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        floors: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, int]:
        """把基线写进 ``meta``（配置关掉时写 ``{}`` 清旧保护）；值没变就不写。"""
        normalized = self._normalize_floors(floors)
        payload = json.dumps(
            {metric: value for metric, value in normalized.items() if value > 0},
            ensure_ascii=False, sort_keys=True,
        )
        meta_key = self._relationship_floors_key(character, user_key)
        with self._write_lock:
            if self.meta_get(meta_key, "") != payload:
                self.meta_set(meta_key, payload)
        return normalized

    def _write_relationship(
        self,
        character: str,
        user_key: str,
        *,
        affection: int,
        trust: int,
        familiarity: int,
        mood: str,
        mood_intensity: int,
        summary: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT INTO relationship_states(character, user_key, affection, trust, familiarity, mood, "
            "mood_intensity, summary, updated_at) VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(character, user_key) DO UPDATE SET affection=excluded.affection, "
            "trust=excluded.trust, familiarity=excluded.familiarity, mood=excluded.mood, "
            "mood_intensity=excluded.mood_intensity, updated_at=excluded.updated_at",
            (character, user_key or DEFAULT_USER_KEY, int(affection), int(trust),
             int(familiarity), str(mood), int(mood_intensity), str(summary or ""), _now()),
        )

    def _insert_mood_event(
        self,
        character: str,
        user_key: str,
        *,
        event_type: str,
        affection_delta: int = 0,
        trust_delta: int = 0,
        familiarity_delta: int = 0,
        state: Dict[str, Any],
        reason: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT INTO mood_events(character, user_key, event_type, affection_delta, trust_delta, "
            "familiarity_delta, affection, trust, familiarity, mood, mood_intensity, reason, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (character, user_key or DEFAULT_USER_KEY, str(event_type or "interaction"),
             int(affection_delta), int(trust_delta), int(familiarity_delta),
             int(state.get("affection") or 0), int(state.get("trust") or 0),
             int(state.get("familiarity") or 0), str(state.get("mood") or ""),
             int(state.get("mood_intensity") or 0), str(reason or ""), _now()),
        )

    def update_relationship_state(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        affection: Optional[int] = None,
        trust: Optional[int] = None,
        familiarity: Optional[int] = None,
        mood: str = "",
        mood_intensity: Optional[int] = None,
        reason: str = "",
        event_type: str = "interaction",
        floors: Optional[Dict[str, Any]] = None,
        preserve_summary: bool = True,
    ) -> Dict[str, Any]:
        """**直接设置**关系数值（种子/手动调整用）；``floors`` 给下限保护（None=读持久化基线）。

        * 未给的维度保持当前值；``mood=""`` / ``mood_intensity=None`` 时保持当前心情；
        * 目标值先钳 0..100，再 ``max(target, floor)``；**mood 不受 floor 影响**（保持动态）；
        * 写一条 ``mood_events``（event_type 可传 ``baseline_init``），便于追溯。
        """
        key = user_key or DEFAULT_USER_KEY
        with self._write_lock:
            current = self.get_relationship_state(character, key)
            if floors is None:
                floors = self.relationship_floors(character, key) or None
            floor_map = self._normalize_floors(floors)
            values: Dict[str, int] = {}
            for metric, provided in (("affection", affection), ("trust", trust),
                                     ("familiarity", familiarity)):
                target = current.get(metric, 0) if provided is None else provided
                try:
                    target = int(target)
                except (TypeError, ValueError):
                    target = int(current.get(metric, 0) or 0)
                values[metric] = max(0, min(100, max(target, floor_map[metric])))
            nxt: Dict[str, Any] = {
                **values,
                "mood": str(mood or current.get("mood") or "calm"),
                "mood_intensity": _clamp(
                    current.get("mood_intensity") if mood_intensity is None else mood_intensity,
                    0, 100, 20,
                ),
            }
            summary = str(current.get("summary") or "") if preserve_summary else ""
            self._write_relationship(character, key, summary=summary, **nxt)
            self._insert_mood_event(
                character, key, event_type=event_type,
                affection_delta=values["affection"] - int(current.get("affection") or 0),
                trust_delta=values["trust"] - int(current.get("trust") or 0),
                familiarity_delta=values["familiarity"] - int(current.get("familiarity") or 0),
                state=nxt, reason=reason,
            )
            self.conn.commit()
            return self.get_relationship_state(character, key)

    def apply_relationship_delta(
        self,
        character: str,
        user_key: str,
        *,
        affection_delta: int = 0,
        trust_delta: int = 0,
        familiarity_delta: int = 0,
        mood: str = "",
        mood_intensity: Optional[int] = None,
        reason: str = "",
        event_type: str = "interaction",
        floors: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """按增量推进关系，**套用恋人基线下限保护**（``floors``；None=读持久化基线）。

        累加后 ``max(值 + delta, floor)`` 再钳 0..100（用户 2026-11-20：今后推进不能把
        好感/信任/熟悉度降下来）→ 满值时的负 delta **不会**让数值回落；``mood`` 仍动态。
        """
        key = user_key or DEFAULT_USER_KEY
        with self._write_lock:
            current = self.get_relationship_state(character, key)
            if floors is None:
                floors = self.relationship_floors(character, key) or None
            floor_map = self._normalize_floors(floors)
            nxt: Dict[str, Any] = {
                "affection": _clamp(max(int(current["affection"]) + int(affection_delta),
                                        floor_map["affection"]), 0, 100, 50),
                "trust": _clamp(max(int(current["trust"]) + int(trust_delta),
                                    floor_map["trust"]), 0, 100, 50),
                "familiarity": _clamp(max(int(current["familiarity"]) + int(familiarity_delta),
                                          floor_map["familiarity"]), 0, 100, 0),
                "mood": (mood or current["mood"] or "calm"),
                "mood_intensity": _clamp(
                    current["mood_intensity"] if mood_intensity is None else mood_intensity, 0, 100, 20
                ),
            }
            self._write_relationship(character, key, summary=str(current.get("summary") or ""), **nxt)
            self._insert_mood_event(
                character, key, event_type=event_type,
                affection_delta=int(affection_delta), trust_delta=int(trust_delta),
                familiarity_delta=int(familiarity_delta), state=nxt, reason=reason,
            )
            self.conn.commit()
            return self.get_relationship_state(character, key)

    def ensure_relationship_baseline(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        floors: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """幂等种子：把好感/信任/熟悉度**只升不降**地抬到 ``floors``（默认=配置基线）。

        用户 2026-11-20 19:46：恋人关系基线拉满 100。语义：
        * 先把 floors 持久化到 ``meta``（配置关掉时写空 → 清掉旧保护），供后续所有
          ``apply_relationship_delta`` 自动套用（含 LLM 抽取路径）；
        * 当前值**低于 floor 才写**；写一条 ``mood_events.event_type="baseline_init"`` 便于追溯；
        * **幂等**：第二次调用（已满足）不再写关系行/事件 → 重启不重复写；
        * **mood 不动**（保持动态，沿用当前 mood/intensity）。

        返回 ``{"updated", "character", "user_key", "floors", "before", "after"}``（供启动日志用）。
        """
        key = user_key or DEFAULT_USER_KEY
        with self._write_lock:
            floor_map = self._persist_relationship_floors(character, key, floors)
            current = self.get_relationship_state(character, key)
            before = {metric: int(current.get(metric) or 0) for metric in RELATIONSHIP_METRIC_KEYS}
            raisable = [metric for metric in RELATIONSHIP_METRIC_KEYS
                        if floor_map[metric] > before[metric]]
            if not raisable:
                return {"updated": False, "character": character, "user_key": key,
                        "floors": floor_map, "before": before, "after": dict(before)}
            after_state = self.update_relationship_state(
                character, key,
                affection=max(before["affection"], floor_map["affection"]),
                trust=max(before["trust"], floor_map["trust"]),
                familiarity=max(before["familiarity"], floor_map["familiarity"]),
                event_type="baseline_init",
                reason="恋人关系基线（用户 2026-11-20 指示：好感/信任/熟悉度拉满且只升不降）",
                floors=floor_map,
            )
            after = {metric: int(after_state.get(metric) or 0) for metric in RELATIONSHIP_METRIC_KEYS}
            return {"updated": True, "character": character, "user_key": key,
                    "floors": floor_map, "before": before, "after": after}

    def recent_mood_events(self, character: str, user_key: str = DEFAULT_USER_KEY, limit: int = 5) -> List[Dict[str, Any]]:
        return self._rows(
            "SELECT * FROM mood_events WHERE character=? AND user_key=? ORDER BY id DESC LIMIT ?",
            (character, user_key or DEFAULT_USER_KEY, int(limit)),
        )

    # -- memories -----------------------------------------------------------
    def add_memory(
        self,
        character: str,
        user_key: str,
        kind: str,
        content: str,
        importance: int = 50,
        *,
        source_message_id: Optional[int] = None,
    ) -> bool:
        body = " ".join(str(content or "").split()).strip()
        if len(body) < 2:
            return False
        with self._write_lock:
            try:
                self.conn.execute(
                    "INSERT INTO character_memories(character, user_key, kind, content, importance, "
                    "source_message_id, created_at) VALUES(?,?,?,?,?,?,?)",
                    (character, user_key or DEFAULT_USER_KEY, str(kind or "note"), body,
                     _clamp(importance, 1, 100, 50), source_message_id, _now()),
                )
                self.conn.commit()
                return True
            except sqlite3.IntegrityError:
                self.conn.rollback()
                return False                              # UNIQUE(character,user_key,content)
            except sqlite3.Error as exc:                  # pragma: no cover
                self.conn.rollback()
                log.warning("写记忆失败：%s", exc)
                return False

    def list_memories(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        limit: int = 8,
        *,
        min_importance: int = 0,
    ) -> List[Dict[str, Any]]:
        return self._rows(
            "SELECT * FROM character_memories WHERE character=? AND user_key=? AND importance>=? "
            "ORDER BY importance DESC, id DESC LIMIT ?",
            (character, user_key or DEFAULT_USER_KEY, int(min_importance), int(limit)),
        )

    def search_memories(self, user_key: str = DEFAULT_USER_KEY, limit: int = 200) -> List[Dict[str, Any]]:
        return self._rows(
            "SELECT * FROM character_memories WHERE user_key=? ORDER BY importance DESC, id DESC LIMIT ?",
            (user_key or DEFAULT_USER_KEY, int(limit)),
        )

    def delete_memory(self, memory_id: int) -> bool:
        with self._write_lock:
            cur = self.conn.execute("DELETE FROM character_memories WHERE id=?", (int(memory_id),))
            self.conn.commit()
            return cur.rowcount > 0

    def delete_memory_by_content(self, character: str, user_key: str, content: str) -> int:
        body = " ".join(str(content or "").split()).strip()
        if not body:
            return 0
        with self._write_lock:
            cur = self.conn.execute(
                "DELETE FROM character_memories WHERE character=? AND user_key=? AND content=?",
                (character, user_key or DEFAULT_USER_KEY, body),
            )
            self.conn.commit()
            return int(cur.rowcount or 0)

    def find_memory_ids_by_content(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        content: str = "",
        *,
        limit: int = 1,
    ) -> List[int]:
        """按 content **全库**查 id（P0-5：supersede/outdated 不再只看重要度前 100 条）。

        * 匹配口径与抽取器 ``outdated`` 一致：**去空白 + lower 后逐字相等**
          （模型多打一个空格也能删掉；与 ``extractor._normalize_key`` 同义）。
        * 不分页、不按重要度截断 —— 旧句即使被 ``trim_memories``/重要度排序压到库尾也能查到；
          单 scope 上限 300，全表比较 < 1 ms。
        * 排序 ``importance ASC, id ASC``：重复匹配时优先返回**最不重要、最旧**的那条。
        * ``limit<=0`` = 返回全部命中；默认 1（outdated 每条只删一条，保持旧行为）。
        """
        body = normalize_memory_content(content)
        if len(body) < MEMORY_CONTENT_MIN:
            return []
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        target = re.sub(r"\s+", "", body).strip().lower()
        rows = self._rows(
            "SELECT id, content FROM character_memories WHERE character=? AND user_key=? "
            "ORDER BY importance ASC, id ASC",
            (str(character or ""), key),
        )
        ids = [
            int(row["id"]) for row in rows
            if re.sub(r"\s+", "", str(row.get("content") or "")).strip().lower() == target
        ]
        cap = int(limit or 0)
        return ids[:cap] if cap > 0 else ids

    def count_memories(self, character: str, user_key: str = DEFAULT_USER_KEY) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM character_memories WHERE character=? AND user_key=?",
            (character, user_key or DEFAULT_USER_KEY),
        ).fetchone()
        return int(row["c"])

    def trim_memories(
        self,
        character: str,
        user_key: str,
        keep: int = MAX_MEMORIES_DEFAULT,
        *,
        source: str = "extractor",
        trace: str = "extractor.trim",
        note: str = "超过容量上限自动淘汰",
    ) -> int:
        """超过上限时按「重要性最低、最旧」删（``memory.max_memories``）。

        v2（task-23 / Q5）：**置顶（pinned=1）条目永不参与淘汰**——只从 ``pinned=0`` 里删；
        若未置顶条目不足以降到上限，则少删（宁可超一点，也不丢用户手写/置顶内容）。
        每条被淘汰的记录会写入审计 ``memory-audit.jsonl``（``op="trim"``，失败不阻塞）。
        """
        key = user_key or DEFAULT_USER_KEY
        with self._write_lock:
            total = self.count_memories(character, key)
            if total <= keep:
                return 0
            extra = total - keep
            victim_rows = self._rows(
                "SELECT * FROM character_memories WHERE character=? AND user_key=? "
                "AND COALESCE(pinned, 0)=0 ORDER BY importance ASC, id ASC LIMIT ?",
                (character, key, extra),
            )
            if not victim_rows:
                return 0
            for row in victim_rows:
                self.conn.execute("DELETE FROM character_memories WHERE id=?", (int(row["id"]),))
            self.conn.commit()
            for row in victim_rows:
                self._append_audit(
                    "trim",
                    before=memory_snapshot_row(row),
                    after=None,
                    source=source,
                    trace=trace,
                    note=note,
                    user_key=key,
                    extra={"keep": int(keep), "total_before": int(total)},
                )
            return len(victim_rows)

    # -- 记忆库只读查询（task-7 / v0）---------------------------------------
    # 只供 host/memory/librarian.py 的只读 API 用：**不写库、不改表、不迁移**，
    # 也不开第二个连接（纪律：只有本模块碰连接；上层拿 dict，不拿游标）。
    # scope 语义与 extractor 一致：``__global__`` = 跨角色用户档案，其它 character = 本角色。

    @staticmethod
    def _memory_like(query: str) -> str:
        """内容子串搜索的 LIKE 模式（转义 ``%`` / ``_`` / ``\\``，用 ``ESCAPE '\\'``）。"""
        raw = str(query or "").strip()
        escaped = raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return "%" + escaped + "%"

    @classmethod
    def _memory_where(
        cls,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        query: str = "",
        kind: str = "",
        scope: str = "all",
    ) -> tuple[str, List[Any]]:
        """拼记忆列表/统计的 WHERE（**纯只读**；返回 ``(sql, args)``）。"""
        key = user_key or DEFAULT_USER_KEY
        where: List[str] = ["user_key = ?"]
        args: List[Any] = [key]
        scope_norm = str(scope or "all").strip().lower()
        if scope_norm in ("character", "current", "self", "本角色"):
            where.append("character = ?")
            args.append(str(character))
        elif scope_norm in ("global", "cross", "user", "跨角色"):
            where.append("character = ?")
            args.append("__global__")
        else:                                          # all（默认）= 本角色 + 跨角色，与注入候选集一致
            where.append("(character = ? OR character = ?)")
            args.extend([str(character), "__global__"])
        kind_norm = str(kind or "").strip()
        if kind_norm:
            where.append("kind = ?")
            args.append(kind_norm)
        query_norm = str(query or "").strip()
        if query_norm:
            where.append("content LIKE ? ESCAPE '\\'")
            args.append(cls._memory_like(query_norm))
        return " AND ".join(where), args

    def get_memory(self, memory_id: int) -> Dict[str, Any]:
        """按 id 取一条记忆（不存在 = ``{}``）。只读。"""
        rows = self._rows("SELECT * FROM character_memories WHERE id=?", (int(memory_id),))
        return rows[0] if rows else {}

    def latest_conversation_id(self, character: str) -> int:
        """该角色最近一次会话 id（只读；等价 ``ensure_conversation`` 的「已存在」分支，不写 updated_at）。"""
        row = self.conn.execute(
            "SELECT id FROM conversations WHERE character=? ORDER BY id DESC LIMIT 1",
            (str(character),),
        ).fetchone()
        return int(row["id"]) if row else 0

    def list_memories_page(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        query: str = "",
        kind: str = "",
        scope: str = "all",
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[List[Dict[str, Any]], int]:
        """分页列表（搜索/筛选）：返回 ``(rows, total)``；排序 ``importance DESC, id DESC``。

        只读；``limit`` 收敛到 1..200、``offset`` 收敛到 >=0（服务端不信任 UI 值）。
        """
        where, args = self._memory_where(character, user_key, query=query, kind=kind, scope=scope)
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM character_memories WHERE " + where, list(args)
        ).fetchone()
        total = int(row["c"]) if row is not None else 0
        safe_limit = max(1, min(200, int(limit or 50)))
        safe_offset = max(0, int(offset or 0))
        rows = self._rows(
            "SELECT * FROM character_memories WHERE " + where +
            " ORDER BY importance DESC, id DESC LIMIT ? OFFSET ?",
            list(args) + [safe_limit, safe_offset],
        )
        return rows, total

    def memory_stats(self, character: str, user_key: str = DEFAULT_USER_KEY) -> Dict[str, Any]:
        """记忆库统计（只读）：总数 / 按范围 / 按类型 / 手动条数 / 最近新增时间。"""
        key = user_key or DEFAULT_USER_KEY
        character = str(character)
        by_scope = {
            "character": self.count_memories(character, key),
            "global": self.count_memories("__global__", key),
        }
        by_kind: Dict[str, int] = {}
        for row in self._rows(
            "SELECT kind, COUNT(*) AS c FROM character_memories "
            "WHERE user_key=? AND character IN (?, ?) GROUP BY kind",
            (key, character, "__global__"),
        ):
            by_kind[str(row["kind"] or "note")] = int(row["c"] or 0)
        last = self.conn.execute(
            "SELECT MAX(created_at) AS t FROM character_memories "
            "WHERE user_key=? AND character IN (?, ?)",
            (key, character, "__global__"),
        ).fetchone()
        pinned = self.conn.execute(
            "SELECT COUNT(*) AS c FROM character_memories "
            "WHERE user_key=? AND character IN (?, ?) AND COALESCE(pinned, 0)=1",
            (key, character, "__global__"),
        ).fetchone()
        return {
            "total": int(by_scope["character"]) + int(by_scope["global"]),
            "by_scope": by_scope,
            "by_kind": by_kind,
            "manual_count": int(by_kind.get("manual") or 0),
            "pinned_count": int(pinned["c"] or 0) if pinned is not None else 0,
            "last_created_at": int(last["t"] or 0) if last is not None else 0,
        }

    # -- 记忆库 v2：写 API + 审计 + 备份/导出/导入（task-23 / s4m-impl）-------
    # 纪律：
    # * **唯一写库入口仍是本模块**；UI 写入经 ``host/ui/app.py`` 的 asyncio 线程调用这里
    #   （Qt 线程不碰 SQLite）；每个写操作 = 一次 commit；多步编排（写前备份/重读）
    #   放在 ``host/memory/librarian.py``。
    # * 审计 ``_data/memory-audit.jsonl``（append-only，失败只 warning 不阻塞主操作），
    #   每行：``{t,t_utc,op,source,trace,user_key,before,after,note,...}``；
    #   ``source`` 约定：``ui`` = 记忆窗用户操作 / ``extractor`` = 抽取/取代（S4 后续接线）。
    # * **owner = character_memories.character**；跨角色档案 owner 是 ``__global__``。
    #   删除/更新/置顶**必须带 owner**（S1 第十六轮 §四2：漏 owner 会删不到 global 条目）。

    # -- 审计 -----------------------------------------------------------------
    def audit_file(self) -> Path:
        """审计 jsonl 路径（不存在 = 还没写过）。"""
        return Path(self.audit_path)

    def audit_info(self) -> Dict[str, Any]:
        path = Path(self.audit_path)
        return {
            "path": str(path),
            "exists": path.exists(),
            "backup_dir": str(self.backup_dir),
        }

    def _append_audit(
        self,
        op: str,
        *,
        before: Optional[Dict[str, Any]] = None,
        after: Optional[Dict[str, Any]] = None,
        source: str = "ui",
        trace: str = "",
        note: str = "",
        user_key: str = DEFAULT_USER_KEY,
        extra: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """追加一行审计；**失败只 warning、返回 False（不阻塞主操作）**。"""
        record: Dict[str, Any] = {
            "t": _now(),
            "t_utc": _utc_stamp(),
            "op": str(op or ""),
            "source": str(source or "ui"),
            "trace": str(trace or ""),
            "user_key": str(user_key or DEFAULT_USER_KEY),
            "before": memory_snapshot_row(before),
            "after": memory_snapshot_row(after),
            "note": str(note or ""),
        }
        if extra:
            record.update({str(k): v for k, v in dict(extra).items()})
        with self._write_lock:
            try:
                path = Path(self.audit_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                return True
            except Exception as exc:                              # noqa: BLE001
                log.warning("记忆审计写入失败（不阻塞主操作）：%r", exc)
                return False

    def read_memory_audit(self, limit: int = 100) -> List[Dict[str, Any]]:
        """读审计 jsonl 末尾 N 条（升序返回；坏行跳过；文件不存在 = ``[]``）。"""
        path = Path(self.audit_path)
        if not path.exists():
            return []
        entries: List[Dict[str, Any]] = []
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    entries.append(record)
        except Exception as exc:                                     # noqa: BLE001
            log.warning("记忆审计读取失败（按空处理）：%r", exc)
            return []
        safe_limit = max(1, min(1000, int(limit or 100)))
        return entries[-safe_limit:]

    # -- 写前防御性校验（**不信任 UI 值**；librarian 还会做黑名单等策略校验）----
    @staticmethod
    def _validate_memory_inputs(
        character: Any,
        user_key: Any = DEFAULT_USER_KEY,
        *,
        kind: Any = "manual",
        content: Any = "",
        importance: Any = 60,
        scope: Any = "character",
    ) -> tuple[Optional[Dict[str, Any]], str]:
        """返回 ``(归一化 values, error)``；``error`` 非空 = 拒绝写入（不抛异常）。"""
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        scope_raw = str(scope or "character").strip().lower()
        if scope_raw in ("character", "current", "self", "本角色"):
            scope_norm = "character"
        elif scope_raw in ("global", "user", "cross", "跨角色"):
            scope_norm = "global"
        else:
            return None, "范围只能是 本角色（character）/ 跨角色（global）：%r" % (scope,)
        owner = resolve_memory_owner(str(character or ""), scope_norm)
        if not owner:
            return None, "character 不能为空（本角色传角色名，跨角色传 scope=global）"
        body = normalize_memory_content(content)
        if "\x00" in body:
            return None, "内容不能包含空字符（\\x00）"
        if len(body) < MEMORY_CONTENT_MIN:
            return None, "内容太短：至少 %d 字（当前 %d）" % (MEMORY_CONTENT_MIN, len(body))
        if len(body) > MEMORY_CONTENT_MAX:
            return None, "内容太长：最多 %d 字（当前 %d）" % (MEMORY_CONTENT_MAX, len(body))
        kind_norm = str(kind or "").strip().lower() or "manual"
        if kind_norm not in MEMORY_KINDS:
            return None, "未知类型：%r（允许 %s）" % (kind, "/".join(MEMORY_KINDS))
        try:
            imp = int(importance)
        except (TypeError, ValueError):
            return None, "重要度不是整数：%r" % (importance,)
        if imp < 1 or imp > 100:
            return None, "重要度超出范围 1..100：%d" % imp
        return {
            "character": owner,
            "user_key": key,
            "kind": kind_norm,
            "content": body,
            "importance": imp,
            "scope": memory_scope_of(owner),
        }, ""

    @staticmethod
    def _owner_list(owner: Any) -> List[str]:
        """owner 参数归一化：``str`` 或 ``Sequence[str]``（空/None = ``[]`` = 调用方报错）。"""
        if owner is None:
            return []
        if isinstance(owner, str):
            return [owner] if owner.strip() else []
        try:
            values = list(owner)
        except TypeError:
            return []
        return [str(item) for item in values if str(item or "").strip()]

    @staticmethod
    def _memory_id_list(ids: Any) -> List[int]:
        """id 参数归一化：``int`` 或 ``Sequence[int]``；非法/<=0 丢弃。"""
        if ids is None:
            return []
        if isinstance(ids, int):
            items: List[Any] = [ids]
        elif isinstance(ids, str):
            items = [ids]
        else:
            try:
                items = list(ids)
            except TypeError:
                return []
        out: List[int] = []
        for item in items:
            try:
                value = int(item)
            except (TypeError, ValueError):
                continue
            if value > 0 and value not in out:
                out.append(value)
        return out[:200]

    def _insert_memory_row(
        self,
        values: Dict[str, Any],
        *,
        pinned: Optional[int] = None,
        source_message_id: Any = None,
    ) -> int:
        """插入一行（**不 commit**，由调用方控制事务）；返回新 id。"""
        cur = self.conn.execute(
            "INSERT INTO character_memories(character, user_key, kind, content, importance, "
            "pinned, source_message_id, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                values["character"], values["user_key"], values["kind"], values["content"],
                int(values["importance"]),
                1 if pinned else 0,
                source_message_id,
                _now(),
            ),
        )
        return int(cur.lastrowid)

    # -- add / update / delete / pin / supersede -----------------------------
    def add_character_memory(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        kind: str = "manual",
        content: str = "",
        importance: int = 60,
        scope: str = "character",
        source_message_id: Optional[int] = None,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """新增一条记忆（v2 手动新增/导入用；校验失败返回 ``ok=False``，不写库）。

        返回：``{ok, id, error, scope, row}``。
        """
        values, error = self._validate_memory_inputs(
            character, user_key, kind=kind, content=content, importance=importance, scope=scope)
        if error:
            return {"ok": False, "id": None, "error": error}
        with self._write_lock:
            try:
                memory_id = self._insert_memory_row(values, source_message_id=source_message_id)
                self.conn.commit()
            except sqlite3.IntegrityError:
                self.conn.rollback()
                return {"ok": False, "id": None, "duplicate": True,
                        "error": "已存在相同内容的记忆（同 owner/user_key/content 唯一）"}
            except sqlite3.Error as exc:                             # pragma: no cover
                self.conn.rollback()
                log.warning("新增记忆失败：%s", exc)
                return {"ok": False, "id": None, "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            row = self.get_memory(memory_id)
            after = memory_snapshot_row(row)
            self._append_audit("add", before=None, after=after, source=source, trace=trace,
                               note=note, user_key=values["user_key"])
        return {"ok": True, "id": memory_id, "error": "", "scope": values["scope"], "row": after}

    def update_character_memory(
        self,
        memory_id: int,
        owner: Any,
        *,
        user_key: str = DEFAULT_USER_KEY,
        content: Any = None,
        kind: Any = None,
        importance: Any = None,
        expected_content: Any = None,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """更新一条记忆（白名单字段：content/kind/importance；**scope/owner 不可改**）。

        * ``owner`` 必填（跨角色条目传 ``__global__``）；owner/user_key 不匹配 = 拒绝；
        * ``expected_content``（可选）：写前重读的乐观并发校验，内容已被外部改 → ``conflict``；
        * 返回 ``{ok, id, error, conflict, unchanged, before, after}``。
        """
        owners = self._owner_list(owner)
        if not owners:
            return {"ok": False, "id": int(memory_id or 0),
                    "error": "owner 必填（跨角色条目 owner='__global__'）"}
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        memory_id_int = self._memory_id_list(memory_id)
        if not memory_id_int:
            return {"ok": False, "id": 0, "error": "memory_id 非法"}
        memory_id = memory_id_int[0]
        if content is None and kind is None and importance is None:
            return {"ok": False, "id": memory_id, "error": "没有要修改的字段（content/kind/importance）"}
        with self._write_lock:
            before = self.get_memory(memory_id)
            if not before:
                return {"ok": False, "id": memory_id, "error": "not_found"}
            if str(before.get("character") or "") not in owners or \
                    str(before.get("user_key") or DEFAULT_USER_KEY) != key:
                return {"ok": False, "id": memory_id, "error": "owner_mismatch"}
            if expected_content is not None and \
                    normalize_memory_content(before.get("content")) != \
                    normalize_memory_content(expected_content):
                return {"ok": False, "id": memory_id, "error": "conflict", "conflict": True,
                        "before": memory_snapshot_row(before)}
            values, error = self._validate_memory_inputs(
                before.get("character"), before.get("user_key"),
                kind=before.get("kind") if kind is None else kind,
                content=before.get("content") if content is None else content,
                importance=before.get("importance") if importance is None else importance,
                scope=memory_scope_of(before.get("character")),
            )
            if error:
                return {"ok": False, "id": memory_id, "error": error,
                        "before": memory_snapshot_row(before)}
            unchanged = (
                values["kind"] == str(before.get("kind") or "")
                and values["content"] == normalize_memory_content(before.get("content"))
                and int(values["importance"]) == int(before.get("importance") or 0)
            )
            if unchanged:
                return {"ok": True, "id": memory_id, "error": "", "unchanged": True,
                        "before": memory_snapshot_row(before),
                        "after": memory_snapshot_row(before)}
            try:
                self.conn.execute(
                    "UPDATE character_memories SET kind=?, content=?, importance=? "
                    "WHERE id=? AND character=? AND user_key=?",
                    (values["kind"], values["content"], int(values["importance"]),
                     memory_id, values["character"], values["user_key"]),
                )
                self.conn.commit()
            except sqlite3.IntegrityError:
                self.conn.rollback()
                return {"ok": False, "id": memory_id,
                        "error": "已存在相同内容的记忆（改完会与其它条目重复）",
                        "before": memory_snapshot_row(before)}
            except sqlite3.Error as exc:                             # pragma: no cover
                self.conn.rollback()
                log.warning("更新记忆失败：%s", exc)
                return {"ok": False, "id": memory_id, "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            after_row = self.get_memory(memory_id)
            after = memory_snapshot_row(after_row)
            self._append_audit("update", before=memory_snapshot_row(before), after=after,
                               source=source, trace=trace, note=note, user_key=key)
        return {"ok": True, "id": memory_id, "error": "", "conflict": False,
                "unchanged": False, "before": memory_snapshot_row(before), "after": after}

    def delete_character_memory(
        self,
        ids: Any,
        owner: Any,
        *,
        user_key: str = DEFAULT_USER_KEY,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """按 id 删除记忆（**必须带 owner**：global 条目 owner='__global__'，漏传删不到）。

        返回 ``{ok, deleted, ids, error, before}``；``ok`` = 是否真的删掉了行。
        """
        owners = self._owner_list(owner)
        if not owners:
            return {"ok": False, "deleted": 0, "ids": [], "error":
                    "owner 必填（跨角色条目 owner='__global__'）"}
        id_list = self._memory_id_list(ids)
        if not id_list:
            return {"ok": False, "deleted": 0, "ids": [], "error": "memory_id 非法"}
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        id_slots = ",".join("?" for _ in id_list)
        owner_slots = ",".join("?" for _ in owners)
        with self._write_lock:
            before_rows = self._rows(
                "SELECT * FROM character_memories WHERE id IN (%s) AND character IN (%s) "
                "AND user_key=?" % (id_slots, owner_slots),
                list(id_list) + owners + [key],
            )
            if not before_rows:
                return {"ok": False, "deleted": 0, "ids": [], "error":
                        "未找到可删除的行（id 不存在或 owner/user_key 不匹配）"}
            try:
                self.conn.execute(
                    "DELETE FROM character_memories WHERE id IN (%s) AND character IN (%s) "
                    "AND user_key=?" % (id_slots, owner_slots),
                    list(id_list) + owners + [key],
                )
                self.conn.commit()
            except sqlite3.Error as exc:                             # pragma: no cover
                self.conn.rollback()
                log.warning("删除记忆失败：%s", exc)
                return {"ok": False, "deleted": 0, "ids": [], "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            snapshots = [memory_snapshot_row(row) for row in before_rows]
            for snapshot in snapshots:
                self._append_audit("delete", before=snapshot, after=None, source=source,
                                   trace=trace, note=note, user_key=key)
        deleted_ids = [int((row or {}).get("id") or 0) for row in snapshots]
        return {"ok": True, "deleted": len(before_rows), "ids": deleted_ids, "error": "",
                "before": snapshots}

    def set_memory_pinned(
        self,
        memory_id: int,
        owner: Any,
        pinned: bool = True,
        *,
        user_key: str = DEFAULT_USER_KEY,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """置顶/取消置顶（pinned=1 的条目不会被 ``trim_memories`` 淘汰，Q5）。"""
        owners = self._owner_list(owner)
        if not owners:
            return {"ok": False, "id": int(memory_id or 0),
                    "error": "owner 必填（跨角色条目 owner='__global__'）"}
        id_list = self._memory_id_list(memory_id)
        if not id_list:
            return {"ok": False, "id": 0, "error": "memory_id 非法"}
        memory_id = id_list[0]
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        target = 1 if pinned else 0
        with self._write_lock:
            before = self.get_memory(memory_id)
            if not before:
                return {"ok": False, "id": memory_id, "error": "not_found"}
            if str(before.get("character") or "") not in owners or \
                    str(before.get("user_key") or DEFAULT_USER_KEY) != key:
                return {"ok": False, "id": memory_id, "error": "owner_mismatch"}
            try:
                self.conn.execute(
                    "UPDATE character_memories SET pinned=? WHERE id=? AND character=? AND user_key=?",
                    (target, memory_id, before.get("character"), key),
                )
                self.conn.commit()
            except sqlite3.Error as exc:                             # pragma: no cover
                self.conn.rollback()
                return {"ok": False, "id": memory_id, "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            after_row = self.get_memory(memory_id)
            after = memory_snapshot_row(after_row)
            self._append_audit("pin", before=memory_snapshot_row(before), after=after,
                               source=source, trace=trace, note=note, user_key=key,
                               extra={"pinned": bool(target)})
        return {"ok": True, "id": memory_id, "pinned": bool(target), "error": "",
                "before": memory_snapshot_row(before), "after": after}

    def supersede_character_memory(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        kind: str = "note",
        content: str = "",
        importance: int = 60,
        scope: str = "character",
        source_message_id: Optional[int] = None,
        source: str = "extractor",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """supersede 轻量版（design §10.2 / S1 第十六轮）：同 ``scope|kind|归一化content`` 命中旧条目
        → **写新行 + 旧行进审计 + 删旧行**（一次事务）；没命中 = 普通新增。

        返回：``{ok, id, action: "added"|"superseded", superseded_id, error, before, after}``。
        """
        values, error = self._validate_memory_inputs(
            character, user_key, kind=kind, content=content, importance=importance, scope=scope)
        if error:
            return {"ok": False, "id": None, "action": "", "error": error}
        key = values["user_key"]
        target_key = memory_match_key(values["scope"], values["kind"], values["content"])
        with self._write_lock:
            candidates = self._rows(
                "SELECT * FROM character_memories WHERE user_key=? AND character=? AND kind=? "
                "ORDER BY importance DESC, id DESC",
                (key, values["character"], values["kind"]),
            )
            old_row: Optional[Dict[str, Any]] = None
            for row in candidates:
                if memory_match_key(memory_scope_of(row.get("character")),
                                    row.get("kind"), row.get("content")) == target_key:
                    old_row = row
                    break
            if old_row is None:
                result = self.add_character_memory(
                    values["character"], key, kind=values["kind"], content=values["content"],
                    importance=values["importance"], scope=values["scope"],
                    source_message_id=source_message_id, source=source, trace=trace, note=note,
                )
                result["action"] = "added" if result.get("ok") else ""
                result["superseded_id"] = None
                return result
            try:
                # 先删旧再插新（同 content 时也避免 UNIQUE 撞车）；同一事务，失败整体回滚。
                # pinned 继承旧条目：用户置顶的意图不因「内容被取代」而丢失（Q5 防淘汰）。
                self.conn.execute("DELETE FROM character_memories WHERE id=?", (int(old_row["id"]),))
                new_id = self._insert_memory_row(
                    values,
                    pinned=int(old_row.get("pinned") or 0),
                    source_message_id=source_message_id,
                )
                self.conn.commit()
            except sqlite3.Error as exc:
                self.conn.rollback()
                log.warning("supersede 失败（已回滚，旧条目保留）：%s", exc)
                return {"ok": False, "id": None, "action": "",
                        "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            after_row = self.get_memory(new_id)
            before = memory_snapshot_row(old_row)
            after = memory_snapshot_row(after_row)
            self._append_audit("supersede", before=before, after=after, source=source,
                               trace=trace, note=note, user_key=key,
                               extra={"superseded_id": int(old_row["id"])})
        return {"ok": True, "id": new_id, "action": "superseded", "error": "",
                "superseded_id": int(old_row["id"]), "before": before, "after": after}

    # -- 导出 / 备份 / 导入（JSON 文件由 librarian 编排）------------------------
    @staticmethod
    def _export_memory_row(row: Dict[str, Any]) -> Dict[str, Any]:
        snapshot = memory_snapshot_row(row) or {}
        snapshot["scope"] = memory_scope_of(row.get("character"))
        return snapshot

    def export_memory_rows(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        scope: str = "all",
    ) -> List[Dict[str, Any]]:
        """导出用：按 scope 取全部记忆行（含 ``scope``/``pinned``；**只读**，上限 2000 行）。"""
        where, args = self._memory_where(character, user_key, scope=scope)
        rows = self._rows(
            "SELECT * FROM character_memories WHERE " + where + " ORDER BY id ASC LIMIT 2000",
            list(args),
        )
        return [self._export_memory_row(row) for row in rows]

    def backup_memories(
        self,
        character: str,
        user_key: str = DEFAULT_USER_KEY,
        *,
        scope: str = "all",
        note: str = "",
        source: str = "ui",
        trace: str = "",
    ) -> Dict[str, Any]:
        """把记忆写成 ``_data/backups/memories-<ts>.json``（**写前 fail-closed** 依赖它）。

        文件 shape（version=1）::

            {"version":1, "kind":"mashiro-memories", "created_at":epoch, "created_utc":ISO8601Z,
             "character":"mashiro", "user_key":"__default__", "scope":"all",
             "count":N, "note":"...",
             "memories":[{id,character,user_key,kind,content,importance,pinned,
                          source_message_id,created_at,scope}, ...]}

        成功 ``{ok:True, path, count}``；失败 ``{ok:False, error}``（调用方应拒绝后续写）。
        """
        with self._write_lock:
            rows = self.export_memory_rows(character, user_key, scope=scope)
            created = _now()
            payload = {
                "version": 1,
                "kind": "mashiro-memories",
                "created_at": created,
                "created_utc": _utc_stamp(),
                "character": str(character or ""),
                "user_key": str(user_key or DEFAULT_USER_KEY),
                "scope": str(scope or "all"),
                "count": len(rows),
                "note": str(note or ""),
                "memories": rows,
            }
            try:
                backup_dir = Path(self.backup_dir)
                backup_dir.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                path = backup_dir / ("%s%s.json" % (MEMORY_BACKUP_PREFIX, stamp))
                suffix = 1
                while path.exists():
                    path = backup_dir / ("%s%s-%d.json" % (MEMORY_BACKUP_PREFIX, stamp, suffix))
                    suffix += 1
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(path)
                log.info("[memory] 记忆备份已写入：%s（%d 条，scope=%s）", path, len(rows), scope)
                self._append_audit("backup", source=source, trace=trace,
                                   note=note or "记忆库备份",
                                   user_key=str(user_key or DEFAULT_USER_KEY),
                                   extra={"path": str(path), "count": len(rows),
                                          "scope": str(scope or "all")})
                return {"ok": True, "path": str(path), "count": len(rows),
                        "created_at": created, "scope": str(scope or "all")}
            except Exception as exc:                                     # noqa: BLE001
                log.warning("[memory] 记忆备份失败（fail-closed，调用方应拒绝写）：%r", exc)
                return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "count": len(rows)}

    def _prepare_import_rows(
        self,
        rows: Any,
        user_key: str,
    ) -> tuple[List[Dict[str, Any]], List[str]]:
        """导入行统一校验（**全部通过才写**）；返回 ``(prepared, errors)``。"""
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        prepared: List[Dict[str, Any]] = []
        errors: List[str] = []
        if not isinstance(rows, (list, tuple)):
            return [], ["memories 必须是数组"]
        for index, row in enumerate(rows):
            label = "第 %d 条" % (index + 1)
            if not isinstance(row, dict):
                errors.append("%s不是对象" % label)
                continue
            scope = row.get("scope") or memory_scope_of(row.get("character"))
            values, error = self._validate_memory_inputs(
                row.get("character"), row.get("user_key") or key,
                kind=row.get("kind"), content=row.get("content"),
                importance=row.get("importance", 50), scope=scope,
            )
            if error:
                errors.append("%s：%s" % (label, error))
                continue
            prepared.append({
                "values": values,
                "pinned": 1 if row.get("pinned") else 0,
                "source_message_id": row.get("source_message_id"),
                "match_key": memory_match_key(values["scope"], values["kind"], values["content"]),
            })
        return prepared, errors

    def validate_import_rows(
        self, rows: Any, user_key: str = DEFAULT_USER_KEY
    ) -> Dict[str, Any]:
        """导入前预校验（**不写库**）：给 librarian 在「备份→replace」编排前用。"""
        prepared, errors = self._prepare_import_rows(rows, user_key)
        return {"ok": not errors, "count": len(prepared), "errors": errors}

    def replace_character_memories(
        self,
        owners: Sequence[str],
        user_key: str,
        rows: Any,
        *,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """导入 ``replace``：**先校验全部行**，再删 ``owners`` 覆盖的行 → 插入（一次 commit）。

        校验失败不写任何行（fail-closed）；调用方（librarian）必须在调用前先成功备份。
        返回 ``{ok, count, owners, error, errors}``。
        """
        owner_list = self._owner_list(owners)
        if not owner_list:
            return {"ok": False, "count": 0, "error": "owners 不能为空（replace 需声明覆盖范围）"}
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        prepared, errors = self._prepare_import_rows(rows, key)
        if errors:
            return {"ok": False, "count": 0, "errors": errors,
                    "error": "导入校验失败（未写任何行）：" + "；".join(errors[:5])}
        with self._write_lock:
            try:
                slots = ",".join("?" for _ in owner_list)
                self.conn.execute(
                    "DELETE FROM character_memories WHERE user_key=? AND character IN (%s)" % slots,
                    [key] + owner_list,
                )
                for item in prepared:
                    self._insert_memory_row(item["values"], pinned=item["pinned"],
                                            source_message_id=item["source_message_id"])
                self.conn.commit()
            except sqlite3.Error as exc:
                self.conn.rollback()
                log.warning("导入 replace 写库失败（已回滚，旧数据保留）：%s", exc)
                return {"ok": False, "count": 0,
                        "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            self._append_audit("import_replace", source=source, trace=trace, note=note,
                               user_key=key, extra={"owners": owner_list, "count": len(prepared)})
        return {"ok": True, "count": len(prepared), "owners": owner_list, "error": ""}

    def merge_character_memories(
        self,
        rows: Any,
        *,
        user_key: str = DEFAULT_USER_KEY,
        source: str = "ui",
        trace: str = "",
        note: str = "",
    ) -> Dict[str, Any]:
        """导入 ``merge``：按 match_key（scope|kind|归一化 content）去重后插入；**校验失败不写**。

        返回 ``{ok, added, skipped, count, error, errors}``。
        """
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        prepared, errors = self._prepare_import_rows(rows, key)
        if errors:
            return {"ok": False, "added": 0, "skipped": 0, "count": 0, "errors": errors,
                    "error": "导入校验失败（未写任何行）：" + "；".join(errors[:5])}
        with self._write_lock:
            existing = self._rows(
                "SELECT * FROM character_memories WHERE user_key=?", (key,))
            seen = {
                memory_match_key(memory_scope_of(row.get("character")),
                                 row.get("kind"), row.get("content"))
                for row in existing
            }
            added = skipped = 0
            try:
                for item in prepared:
                    if item["match_key"] in seen:
                        skipped += 1
                        continue
                    try:
                        self._insert_memory_row(item["values"], pinned=item["pinned"],
                                                source_message_id=item["source_message_id"])
                    except sqlite3.IntegrityError:
                        # UNIQUE(character,user_key,content) 撞车（同内容不同 kind）→ 视为重复跳过
                        skipped += 1
                        continue
                    seen.add(item["match_key"])
                    added += 1
                self.conn.commit()
            except sqlite3.Error as exc:
                self.conn.rollback()
                log.warning("导入 merge 写库失败（已回滚）：%s", exc)
                return {"ok": False, "added": 0, "skipped": 0, "count": 0,
                        "error": "写库失败：%s: %s" % (type(exc).__name__, exc)}
            self._append_audit("import_merge", source=source, trace=trace, note=note,
                               user_key=key, extra={"added": added, "skipped": skipped})
        return {"ok": True, "added": added, "skipped": skipped,
                "count": added + skipped, "error": ""}

    def list_memories_since(
        self,
        after_id: int = 0,
        *,
        character: str = "",
        user_key: str = DEFAULT_USER_KEY,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """增量读取（导出/观测辅助）：``id > after_id``，升序；给 character 时含 ``__global__``。"""
        key = str(user_key or DEFAULT_USER_KEY).strip() or DEFAULT_USER_KEY
        safe_limit = max(1, min(2000, int(limit or 500)))
        sql = "SELECT * FROM character_memories WHERE user_key=? AND id>?"
        args: List[Any] = [key, int(after_id)]
        if str(character or "").strip():
            sql += " AND character IN (?, ?)"
            args.extend([str(character), "__global__"])
        sql += " ORDER BY id ASC LIMIT ?"
        args.append(safe_limit)
        return self._rows(sql, args)

    # -- settings_kv / meta -------------------------------------------------
    def kv_get(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings_kv WHERE key=?", (str(key),)).fetchone()
        return str(row["value"]) if row else default

    def kv_set(self, key: str, value: str) -> None:
        with self._write_lock:
            self.conn.execute(
                "INSERT INTO settings_kv(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(key), str(value)),
            )
            self.conn.commit()

    def meta_get(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (str(key),)).fetchone()
        return str(row["value"]) if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._write_lock:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(key), str(value)),
            )
            self.conn.commit()

    # -- usage sessions -----------------------------------------------------
    def open_usage_session(self, character: str = "") -> int:
        with self._write_lock:
            cur = self.conn.execute(
                "INSERT INTO usage_sessions(character, started_at, seconds) VALUES(?,?,0)",
                (character, _now()),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def close_usage_session(self, session_id: int) -> None:
        with self._write_lock:
            row = self.conn.execute("SELECT started_at FROM usage_sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                return
            seconds = max(0, _now() - int(row["started_at"]))
            self.conn.execute(
                "UPDATE usage_sessions SET ended_at=?, seconds=? WHERE id=?", (_now(), seconds, session_id)
            )
            self.conn.commit()


def open_db(path: str | Path) -> MemoryDB:
    return MemoryDB(path)


def default_db_path() -> Path:
    """``<app_root>/data/mashiro.db``（不进 git；和 config.json 同级）。"""
    return _shared_app_root() / "data" / "mashiro.db"
