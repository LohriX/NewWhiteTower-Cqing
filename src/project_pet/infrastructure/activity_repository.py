"""用户活动会话的 SQLite 仓储。

只读写 ``user_activity_sessions`` 一张表：类别、应用名、短主题与起止时间。
表里**没有**原始窗口标题，写入前已经由 ``environment.activity`` 压成主题片段。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from project_pet.environment.activity import ACTIVITY_KINDS, ActivitySession, UserActivity
from project_pet.infrastructure.serialization import parse_time, utc_iso


def _parse(value: str) -> datetime:
    parsed = parse_time(value, label="用户活动时间")
    assert parsed is not None
    return parsed


class SQLiteUserActivityRepository:
    """与状态仓储共用同一个 SQLite 连接，避免 WAL 下出现第二个写者。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def append_session(self, session: ActivitySession) -> int:
        """写入一段已结束的活动会话，返回行号。"""

        if not isinstance(session, ActivitySession):
            raise TypeError("session 必须是 ActivitySession")
        with self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO user_activity_sessions(
                    kind, app, topic, started_at, ended_at, duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    session.activity.kind,
                    session.activity.app,
                    session.activity.topic,
                    utc_iso(session.started_at, label="活动开始时间"),
                    utc_iso(session.ended_at, label="活动结束时间"),
                    float(session.duration_seconds),
                ),
            )
        return int(cursor.lastrowid or 0)

    def recent_sessions(self, *, limit: int = 20) -> tuple[ActivitySession, ...]:
        """最近的活动会话，最新在前。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        rows = self._connection.execute(
            """
            SELECT kind, app, topic, started_at, ended_at
            FROM user_activity_sessions
            ORDER BY started_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return self._build(rows)

    def sessions_between(
        self, start: datetime, end: datetime, *, limit: int = 500
    ) -> tuple[ActivitySession, ...]:
        """时间区间内的活动会话，最新在前；用于按日汇总。"""

        if end < start:
            raise ValueError("结束时间不能早于开始时间")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 2000:
            raise ValueError("limit 必须是 1 到 2000 的整数")
        rows = self._connection.execute(
            """
            SELECT kind, app, topic, started_at, ended_at
            FROM user_activity_sessions
            WHERE started_at >= ? AND started_at <= ?
            ORDER BY started_at DESC, id DESC
            LIMIT ?
            """,
            (
                utc_iso(start, label="区间开始时间"),
                utc_iso(end, label="区间结束时间"),
                limit,
            ),
        ).fetchall()
        return self._build(rows)

    def totals_by_kind(self, start: datetime, end: datetime) -> dict[str, float]:
        """区间内按类别的累计秒数；用于生成"今天写了多久代码"。"""

        rows = self._connection.execute(
            """
            SELECT kind, SUM(duration_seconds) AS total
            FROM user_activity_sessions
            WHERE started_at >= ? AND started_at <= ?
            GROUP BY kind
            """,
            (
                utc_iso(start, label="区间开始时间"),
                utc_iso(end, label="区间结束时间"),
            ),
        ).fetchall()
        totals: dict[str, float] = {}
        for row in rows:
            kind = str(row["kind"])
            if kind in ACTIVITY_KINDS:
                totals[kind] = float(row["total"] or 0.0)
        return totals

    def top_apps_for(self, kind: str, start: datetime, end: datetime, *, limit: int = 1) -> tuple[str, ...]:
        """区间内某类别下用时最长的应用名；用一句话概括当天"主要用什么"。"""

        if kind not in ACTIVITY_KINDS:
            raise ValueError(f"kind 必须是 {ACTIVITY_KINDS} 之一")
        rows = self._connection.execute(
            """
            SELECT app, SUM(duration_seconds) AS total
            FROM user_activity_sessions
            WHERE kind = ? AND started_at >= ? AND started_at <= ?
            GROUP BY app
            ORDER BY total DESC, app ASC
            LIMIT ?
            """,
            (
                kind,
                utc_iso(start, label="区间开始时间"),
                utc_iso(end, label="区间结束时间"),
                limit,
            ),
        ).fetchall()
        return tuple(str(row["app"]) for row in rows if str(row["app"]).strip())

    def prune_before(self, cutoff: datetime) -> int:
        """删除早于 cutoff 的会话，返回删除行数；原始标题本就没有落库。"""

        with self._connection:
            cursor = self._connection.execute(
                "DELETE FROM user_activity_sessions WHERE started_at < ?",
                (utc_iso(cutoff, label="保留截止时间"),),
            )
        return int(cursor.rowcount or 0)

    def count_sessions(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM user_activity_sessions"
        ).fetchone()
        return int(row["total"]) if row is not None else 0

    @staticmethod
    def _build(rows: Any) -> tuple[ActivitySession, ...]:
        sessions: list[ActivitySession] = []
        for row in rows:
            try:
                activity = UserActivity(
                    kind=str(row["kind"]),
                    app=str(row["app"]),
                    process="",
                    topic=row["topic"],
                )
                sessions.append(
                    ActivitySession(
                        activity=activity,
                        started_at=_parse(row["started_at"]),
                        ended_at=_parse(row["ended_at"]),
                    )
                )
            except (TypeError, ValueError):
                # 旧行可能来自已下线的类别；跳过而不是让整个列表失败。
                continue
        return tuple(sessions)
