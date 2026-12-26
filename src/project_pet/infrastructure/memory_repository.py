"""SQLite 长期记忆仓储：FTS5 索引、来源、替代链与提炼游标。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from functools import partial

from project_pet.memory.models import (
    Memory,
    MemoryCursors,
    MemoryDeletionSchedule,
    MemoryDraft,
    MemoryKind,
    MemoryRetentionPolicy,
    MemoryStatus,
)
from project_pet.memory.retrieval import fts_trigram_query, lexical_features, normalize_text
from project_pet.infrastructure.serialization import (
    decode_json,
    encode_json,
    require_time,
    utc_iso,
)

# 记忆库的时间 label 统一为“记忆时间”，读写两条路径共用同一份实现。
_utc_iso = partial(utc_iso, label="记忆时间")
_parse_time = partial(require_time, label="记忆时间")


def _decode_ids(raw: str) -> tuple[int, ...]:
    decoded = decode_json(raw, "memory.source_event_ids_json")
    if not isinstance(decoded, list) or any(
        isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in decoded
    ):
        raise ValueError("记忆来源事件编号格式错误")
    if len(set(decoded)) != len(decoded):
        raise ValueError("记忆来源事件编号重复")
    return tuple(decoded)


def _encode_ids(values: tuple[int, ...]) -> str:
    return encode_json(list(values))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SQLiteMemoryRepository:
    """使用状态仓储的同一 SQLite 连接，保证日志与记忆提炼在同一进程内有序。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> Memory:
        last_accessed = row["last_accessed_at"]
        return Memory(
            id=int(row["id"]),
            kind=MemoryKind(row["kind"]),
            content=row["content"],
            memory_key=row["memory_key"],
            topic=row["topic"],
            subject=row["subject"],
            stance=row["stance"],
            importance=float(row["importance"]),
            confidence=float(row["confidence"]),
            source=row["source"],
            source_detail=row["source_detail"],
            source_event_ids=_decode_ids(row["source_event_ids_json"]),
            created_at=_parse_time(row["created_at"]),
            updated_at=_parse_time(row["updated_at"]),
            last_accessed_at=_parse_time(last_accessed) if last_accessed is not None else None,
            access_count=int(row["access_count"]),
            occurrence_count=int(row["occurrence_count"]),
            status=MemoryStatus(row["status"]),
            superseded_by=(
                int(row["superseded_by"]) if row["superseded_by"] is not None else None
            ),
            supersedes_id=(
                int(row["supersedes_id"]) if row["supersedes_id"] is not None else None
            ),
            valence=float(row["valence"]),
        )

    def _insert_row(
        self,
        draft: MemoryDraft,
        *,
        created_at: datetime,
        updated_at: datetime,
        supersedes_id: int | None = None,
    ) -> Memory:
        cursor = self._connection.execute(
            """
            INSERT INTO memories(
                kind, content, memory_key, topic, subject, stance, importance, confidence,
                source, source_detail, source_event_ids_json, created_at, updated_at,
                supersedes_id, status, valence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (
                draft.kind.value,
                draft.content.strip(),
                draft.memory_key.strip(),
                draft.topic.strip() if draft.topic is not None else None,
                draft.subject.strip() if draft.subject is not None else None,
                draft.stance.strip() if draft.stance is not None else None,
                float(draft.importance),
                float(draft.confidence),
                draft.source,
                draft.source_detail.strip() if draft.source_detail is not None else None,
                _encode_ids(draft.source_event_ids),
                _utc_iso(created_at),
                _utc_iso(updated_at),
                supersedes_id,
                float(draft.valence),
            ),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("记忆写入后没有返回编号")
        return Memory(
            id=int(cursor.lastrowid),
            kind=draft.kind,
            content=draft.content.strip(),
            memory_key=draft.memory_key.strip(),
            topic=draft.topic.strip() if draft.topic is not None else None,
            subject=draft.subject.strip() if draft.subject is not None else None,
            stance=draft.stance.strip() if draft.stance is not None else None,
            importance=float(draft.importance),
            confidence=float(draft.confidence),
            source=draft.source,
            source_detail=draft.source_detail.strip() if draft.source_detail is not None else None,
            source_event_ids=draft.source_event_ids,
            created_at=created_at.astimezone(timezone.utc),
            updated_at=updated_at.astimezone(timezone.utc),
            last_accessed_at=None,
            access_count=0,
            occurrence_count=1,
            status=MemoryStatus.ACTIVE,
            superseded_by=None,
            supersedes_id=supersedes_id,
            valence=float(draft.valence),
        )

    def insert_draft(
        self, draft: MemoryDraft, *, created_at: datetime, updated_at: datetime
    ) -> Memory:
        with self._connection:
            return self._insert_row(draft, created_at=created_at, updated_at=updated_at)

    def get_memory(self, memory_id: int) -> Memory | None:
        row = self._connection.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        return None if row is None else self._row_to_memory(row)

    def find_active_by_key(self, memory_key: str) -> Memory | None:
        row = self._connection.execute(
            "SELECT * FROM memories WHERE memory_key = ? AND status = 'active'",
            (memory_key,),
        ).fetchone()
        return None if row is None else self._row_to_memory(row)

    def update_memory(self, memory: Memory) -> None:
        """更新已有记录的强化、访问或替代信息；content 变化由触发器同步 FTS。"""

        with self._connection:
            cursor = self._connection.execute(
                """
                UPDATE memories SET
                    content = ?, importance = ?, confidence = ?, source_detail = ?,
                    source_event_ids_json = ?,
                    updated_at = ?, last_accessed_at = ?, access_count = ?, occurrence_count = ?,
                    status = ?, superseded_by = ?, supersedes_id = ?, valence = ?
                WHERE id = ?
                """,
                (
                    memory.content,
                    float(memory.importance),
                    float(memory.confidence),
                    memory.source_detail,
                    _encode_ids(memory.source_event_ids),
                    _utc_iso(memory.updated_at),
                    _utc_iso(memory.last_accessed_at) if memory.last_accessed_at is not None else None,
                    memory.access_count,
                    memory.occurrence_count,
                    memory.status.value,
                    memory.superseded_by,
                    memory.supersedes_id,
                    float(memory.valence),
                    memory.id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"记忆不存在：{memory.id}")

    def supersede_with_new(
        self, old_id: int, draft: MemoryDraft, *, now: datetime
    ) -> Memory:
        """在同一个事务里把旧记录标为被替代，再插入同一键的新生效记录。"""

        with self._connection:
            old = self.get_memory(old_id)
            if old is None or old.status is not MemoryStatus.ACTIVE:
                raise ValueError("只能替代生效中的记忆")
            self._connection.execute(
                "UPDATE memories SET status = 'superseded', superseded_by = NULL, updated_at = ? "
                "WHERE id = ?",
                (_utc_iso(now), old_id),
            )
            created = self._insert_row(
                draft, created_at=now, updated_at=now, supersedes_id=old_id
            )
            self._connection.execute(
                "UPDATE memories SET superseded_by = ? WHERE id = ?",
                (created.id, old_id),
            )
            return created

    def list_memories(
        self,
        *,
        status: MemoryStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Memory, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("limit 必须是 1 到 200 的整数")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset 必须是非负整数")
        if status is None:
            rows = self._connection.execute(
                "SELECT * FROM memories ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, "
                "updated_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT * FROM memories WHERE status = ? ORDER BY updated_at DESC, id DESC "
                "LIMIT ? OFFSET ?",
                (status.value, limit, offset),
            ).fetchall()
        return tuple(self._row_to_memory(row) for row in rows)

    def count_memories(self, status: MemoryStatus | None = None) -> int:
        if status is None:
            row = self._connection.execute("SELECT COUNT(*) AS total FROM memories").fetchone()
        else:
            row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM memories WHERE status = ?",
                (status.value,),
            ).fetchone()
        return int(row["total"])

    def counts_by_kind(self) -> dict[MemoryKind, int]:
        rows = self._connection.execute(
            "SELECT kind, COUNT(*) AS total FROM memories WHERE status = 'active' GROUP BY kind"
        ).fetchall()
        return {MemoryKind(row["kind"]): int(row["total"]) for row in rows}

    def search_active_candidates(self, query: str, *, limit: int = 200) -> tuple[Memory, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        normalized = normalize_text(query)
        if not normalized:
            return self.list_memories(status=MemoryStatus.ACTIVE, limit=limit)
        rows: list[sqlite3.Row] = []
        seen_ids: set[int] = set()
        fts_query = fts_trigram_query(normalized)
        if fts_query is not None:
            try:
                rows = self._connection.execute(
                    "SELECT m.* FROM memory_fts JOIN memories m ON m.id = memory_fts.rowid "
                    "WHERE memory_fts MATCH ? AND m.status = 'active' "
                    "ORDER BY bm25(memory_fts), m.updated_at DESC, m.id DESC LIMIT ?",
                    (fts_query, limit),
                ).fetchall()
                seen_ids = {int(row["id"]) for row in rows}
            except sqlite3.OperationalError:
                # 极少数 FTS 查询语法/索引异常时仍用 LIKE，记忆不因此不可读。
                rows = []
        # FTS trigram 只共享完整三字片段；自然问句与记忆用词不完全一致时，
        # 再用双字词项补候选，最终仍由统一的覆盖度/重要度/时间排序决定。
        terms = lexical_features(normalized, max_features=20)
        if terms and len(rows) < limit:
            clauses: list[str] = []
            parameters: list[object] = []
            for _term in terms:
                clauses.append(
                    "(content LIKE ? ESCAPE '\\' OR COALESCE(topic, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(subject, '') LIKE ? ESCAPE '\\' OR COALESCE(stance, '') LIKE ? ESCAPE '\\')"
                )
                pattern = f"%{_escape_like(_term)}%"
                parameters.extend((pattern, pattern, pattern, pattern))
            parameters.append(limit)
            like_rows = self._connection.execute(
                "SELECT * FROM memories WHERE status = 'active' AND ("
                + " OR ".join(clauses)
                + ") ORDER BY importance DESC, updated_at DESC, id DESC LIMIT ?",
                parameters,
            ).fetchall()
            for row in like_rows:
                row_id = int(row["id"])
                if row_id in seen_ids:
                    continue
                rows.append(row)
                seen_ids.add(row_id)
                if len(rows) >= limit:
                    break
        if not rows:
            return ()
        return tuple(self._row_to_memory(row) for row in rows)

    def mark_accessed(self, memory_id: int, *, now: datetime) -> None:
        with self._connection:
            self._connection.execute(
                "UPDATE memories SET access_count = access_count + 1, last_accessed_at = ? "
                "WHERE id = ? AND status = 'active'",
                (_utc_iso(now), memory_id),
            )

    def delete_memory(self, memory_id: int) -> bool:
        with self._connection:
            cursor = self._connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_schedule(row: sqlite3.Row) -> MemoryDeletionSchedule:
        return MemoryDeletionSchedule(
            memory_id=int(row["memory_id"]),
            delete_after=_parse_time(row["delete_after"]),
            created_at=_parse_time(row["created_at"]),
        )

    def save_deletion_schedule(
        self,
        memory_id: int,
        delete_after: datetime,
        *,
        created_at: datetime,
    ) -> MemoryDeletionSchedule:
        """新增或改期；外键确保只能给仍存在的长期记忆排定删除。"""

        with self._connection:
            self._connection.execute(
                """
                INSERT INTO memory_deletion_schedules(memory_id, delete_after, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    delete_after = excluded.delete_after,
                    created_at = excluded.created_at
                """,
                (memory_id, _utc_iso(delete_after), _utc_iso(created_at)),
            )
        schedule = self.get_deletion_schedule(memory_id)
        if schedule is None:
            raise KeyError(f"记忆不存在，无法排定定时删除：{memory_id}")
        return schedule

    def get_deletion_schedule(self, memory_id: int) -> MemoryDeletionSchedule | None:
        row = self._connection.execute(
            "SELECT memory_id, delete_after, created_at "
            "FROM memory_deletion_schedules WHERE memory_id = ?",
            (memory_id,),
        ).fetchone()
        return None if row is None else self._row_to_schedule(row)

    def delete_deletion_schedule(self, memory_id: int) -> bool:
        with self._connection:
            cursor = self._connection.execute(
                "DELETE FROM memory_deletion_schedules WHERE memory_id = ?",
                (memory_id,),
            )
        return cursor.rowcount > 0

    def list_deletion_schedules(
        self, *, due_before: datetime | None = None, limit: int = 200
    ) -> tuple[MemoryDeletionSchedule, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        if due_before is None:
            rows = self._connection.execute(
                "SELECT memory_id, delete_after, created_at "
                "FROM memory_deletion_schedules "
                "ORDER BY delete_after, memory_id LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT memory_id, delete_after, created_at "
                "FROM memory_deletion_schedules WHERE delete_after <= ? "
                "ORDER BY delete_after, memory_id LIMIT ?",
                (_utc_iso(due_before), limit),
            ).fetchall()
        return tuple(self._row_to_schedule(row) for row in rows)

    def get_retention_policy(self) -> MemoryRetentionPolicy:
        row = self._connection.execute(
            "SELECT enabled, episode_days, activity_summary_days, preference_days, "
            "fact_days, updated_at FROM memory_retention_policy WHERE id = 1"
        ).fetchone()
        if row is None:
            return MemoryRetentionPolicy()
        return MemoryRetentionPolicy(
            enabled=bool(row["enabled"]),
            episode_days=int(row["episode_days"]),
            activity_summary_days=int(row["activity_summary_days"]),
            preference_days=int(row["preference_days"]),
            fact_days=int(row["fact_days"]),
            updated_at=_parse_time(row["updated_at"]),
        )

    def save_retention_policy(
        self, policy: MemoryRetentionPolicy, *, now: datetime
    ) -> MemoryRetentionPolicy:
        if not isinstance(policy, MemoryRetentionPolicy):
            raise TypeError("policy 必须是 MemoryRetentionPolicy")
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO memory_retention_policy(
                    id, enabled, episode_days, activity_summary_days,
                    preference_days, fact_days, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    enabled = excluded.enabled,
                    episode_days = excluded.episode_days,
                    activity_summary_days = excluded.activity_summary_days,
                    preference_days = excluded.preference_days,
                    fact_days = excluded.fact_days,
                    updated_at = excluded.updated_at
                """,
                (
                    int(policy.enabled),
                    policy.episode_days,
                    policy.activity_summary_days,
                    policy.preference_days,
                    policy.fact_days,
                    _utc_iso(now),
                ),
            )
        return self.get_retention_policy()

    def list_memories_updated_before(
        self, before: datetime, *, kind: MemoryKind, limit: int = 200
    ) -> tuple[Memory, ...]:
        if not isinstance(kind, MemoryKind):
            raise TypeError("kind 必须是 MemoryKind")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        rows = self._connection.execute(
            "SELECT * FROM memories WHERE kind = ? AND updated_at <= ? "
            "ORDER BY updated_at, id LIMIT ?",
            (kind.value, _utc_iso(before), limit),
        ).fetchall()
        return tuple(self._row_to_memory(row) for row in rows)

    def load_cursors(self) -> MemoryCursors:
        row = self._connection.execute(
            "SELECT goal_cursor, summary_cursor, updated_at FROM memory_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return MemoryCursors()
        updated = row["updated_at"]
        return MemoryCursors(
            goal_cursor=int(row["goal_cursor"]),
            summary_cursor=int(row["summary_cursor"]),
            updated_at=_parse_time(updated) if updated is not None else None,
        )

    def save_cursors(self, cursors: MemoryCursors) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO memory_state(id, goal_cursor, summary_cursor, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    goal_cursor = excluded.goal_cursor,
                    summary_cursor = excluded.summary_cursor,
                    updated_at = excluded.updated_at
                """,
                (
                    cursors.goal_cursor,
                    cursors.summary_cursor,
                    _utc_iso(cursors.updated_at) if cursors.updated_at is not None else None,
                ),
            )
