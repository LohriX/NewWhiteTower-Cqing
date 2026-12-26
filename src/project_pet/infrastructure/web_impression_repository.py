"""SQLite 网上见闻卡仓储：与状态、记忆共用同一连接，按到期时间直接淡忘。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from functools import partial

from project_pet.domain.web_impressions import WebImpression
from project_pet.infrastructure.serialization import parse_time, require_time, utc_iso

_utc_iso = partial(utc_iso, label="见闻时间")
_parse_time = partial(require_time, label="见闻时间")
_parse_optional = partial(parse_time, label="见闻时间")


class SQLiteWebImpressionRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @staticmethod
    def _row_to_impression(row: sqlite3.Row) -> WebImpression:
        spoken = row["spoken_at"]
        engaged = row["engaged_at"]
        promoted = row["promoted_at"]
        memory_id = row["memory_id"]
        return WebImpression(
            id=int(row["id"]),
            kind=row["kind"],
            topic_key=row["topic_key"],
            topic=row["topic"],
            query=row["query"],
            source=row["source"],
            title=row["title"],
            summary=row["summary"],
            event_id=int(row["event_id"]),
            seen_at=_parse_time(row["seen_at"]),
            expires_at=_parse_time(row["expires_at"]),
            spoken_at=_parse_optional(spoken) if spoken is not None else None,
            engaged_at=_parse_optional(engaged) if engaged is not None else None,
            memory_id=int(memory_id) if memory_id is not None else None,
            promotion_reason=row["promotion_reason"],
            promoted_at=_parse_optional(promoted) if promoted is not None else None,
        )

    def insert(self, impression: WebImpression) -> WebImpression:
        if not isinstance(impression, WebImpression):
            raise TypeError("impression 必须是 WebImpression")
        if impression.id != 0:
            raise ValueError("只能插入尚未保存的见闻卡（id=0）")
        cursor = self._connection.execute(
            """
            INSERT INTO web_impressions(
                kind, topic_key, topic, query, source, title, summary, event_id,
                seen_at, expires_at, spoken_at, engaged_at, memory_id,
                promotion_reason, promoted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                impression.kind,
                impression.topic_key,
                impression.topic,
                impression.query,
                impression.source,
                impression.title,
                impression.summary,
                impression.event_id,
                _utc_iso(impression.seen_at),
                _utc_iso(impression.expires_at),
                _utc_iso(impression.spoken_at) if impression.spoken_at else None,
                _utc_iso(impression.engaged_at) if impression.engaged_at else None,
                impression.memory_id,
                impression.promotion_reason,
                _utc_iso(impression.promoted_at) if impression.promoted_at else None,
            ),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("见闻卡写入后没有返回编号")
        return self.get(int(cursor.lastrowid))  # type: ignore[return-value]

    def update(self, impression: WebImpression) -> None:
        if not isinstance(impression, WebImpression) or impression.id <= 0:
            raise ValueError("只能更新已保存的见闻卡")
        with self._connection:
            cursor = self._connection.execute(
                """
                UPDATE web_impressions SET
                    spoken_at = ?, engaged_at = ?, memory_id = ?,
                    promotion_reason = ?, promoted_at = ?
                WHERE id = ?
                """,
                (
                    _utc_iso(impression.spoken_at) if impression.spoken_at else None,
                    _utc_iso(impression.engaged_at) if impression.engaged_at else None,
                    impression.memory_id,
                    impression.promotion_reason,
                    _utc_iso(impression.promoted_at) if impression.promoted_at else None,
                    impression.id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"见闻卡不存在：{impression.id}")

    def get(self, impression_id: int) -> WebImpression | None:
        if isinstance(impression_id, bool) or not isinstance(impression_id, int) or impression_id <= 0:
            raise ValueError("见闻卡 id 必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM web_impressions WHERE id = ?", (impression_id,)
        ).fetchone()
        return self._row_to_impression(row) if row is not None else None

    def purge_expired(self, cutoff: datetime) -> int:
        with self._connection:
            cursor = self._connection.execute(
                "DELETE FROM web_impressions WHERE expires_at <= ?", (_utc_iso(cutoff),)
            )
        return int(cursor.rowcount)

    def list_active(
        self, *, now: datetime, limit: int = 80
    ) -> tuple[WebImpression, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        rows = self._connection.execute(
            "SELECT * FROM web_impressions WHERE expires_at > ? "
            "ORDER BY seen_at DESC, id DESC LIMIT ?",
            (_utc_iso(now), limit),
        ).fetchall()
        return tuple(self._row_to_impression(row) for row in rows)

    def list_by_topic(
        self, topic_key: str, *, now: datetime, limit: int = 10
    ) -> tuple[WebImpression, ...]:
        if not isinstance(topic_key, str) or not topic_key.strip():
            raise ValueError("topic_key 不能为空")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit 必须是 1 到 100 的整数")
        rows = self._connection.execute(
            "SELECT * FROM web_impressions WHERE topic_key = ? AND expires_at > ? "
            "ORDER BY seen_at DESC, id DESC LIMIT ?",
            (topic_key, _utc_iso(now), limit),
        ).fetchall()
        return tuple(self._row_to_impression(row) for row in rows)
