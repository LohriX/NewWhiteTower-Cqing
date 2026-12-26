"""SQLite 行动权限审计仓储：只追加动作，撤销只改状态，不删除历史。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime

from project_pet.domain.agency import (
    AgencyAction,
    AgencyCapability,
    AgencyLevel,
    AgencyStatus,
)
from project_pet.infrastructure.serialization import decode_json, require_time, utc_iso


def _object(raw: str, label: str) -> dict[str, object]:
    value = decode_json(raw, label)
    if not isinstance(value, dict):
        raise ValueError(f"数据库字段 {label} 必须是 JSON 对象")
    return {str(key): item for key, item in value.items()}


class SQLiteAgencyRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @staticmethod
    def _row_to_action(row: sqlite3.Row) -> AgencyAction:
        return AgencyAction(
            id=int(row["id"]),
            capability=AgencyCapability(row["capability"]),
            level=AgencyLevel(row["level"]),
            status=AgencyStatus(row["status"]),
            summary=row["summary"],
            payload=_object(row["payload_json"], "agency_actions.payload_json"),
            created_at=require_time(row["created_at"], label="created_at"),
            expires_at=(
                None
                if row["expires_at"] is None
                else require_time(row["expires_at"], label="expires_at")
            ),
            undone_at=(
                None
                if row["undone_at"] is None
                else require_time(row["undone_at"], label="undone_at")
            ),
        )

    def append_action(
        self,
        *,
        capability: AgencyCapability,
        level: AgencyLevel,
        status: AgencyStatus,
        summary: str,
        payload: Mapping[str, object],
        created_at: datetime,
        expires_at: datetime | None,
    ) -> AgencyAction:
        body = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True)
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO agency_actions(capability, level, status, summary, payload_json, "
                "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    capability.value,
                    level.value,
                    status.value,
                    summary,
                    body,
                    utc_iso(created_at),
                    utc_iso(expires_at) if expires_at is not None else None,
                ),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("行动审计写入后没有返回编号")
        action = self.get_action(int(cursor.lastrowid))
        if action is None:
            raise RuntimeError("行动审计写入后无法读取")
        return action

    def get_action(self, action_id: int) -> AgencyAction | None:
        row = self._connection.execute(
            "SELECT * FROM agency_actions WHERE id = ?", (action_id,)
        ).fetchone()
        return None if row is None else self._row_to_action(row)

    def list_actions(self, *, limit: int = 20) -> tuple[AgencyAction, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit 必须是 1 到 100 的整数")
        rows = self._connection.execute(
            "SELECT * FROM agency_actions ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return tuple(self._row_to_action(row) for row in rows)

    def count_since(self, since: datetime) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM agency_actions "
            "WHERE created_at >= ? AND status IN ('applied', 'undone')",
            (utc_iso(since),),
        ).fetchone()
        return int(row["total"]) if row is not None else 0

    def mark_undone(self, action_id: int, *, now: datetime) -> bool:
        with self._connection:
            cursor = self._connection.execute(
                "UPDATE agency_actions SET status = 'undone', undone_at = ? "
                "WHERE id = ? AND status = 'applied'",
                (utc_iso(now), action_id),
            )
        return cursor.rowcount > 0

    def mark_status(self, action_id: int, status: AgencyStatus) -> bool:
        if status is AgencyStatus.UNDONE:
            raise ValueError("撤销必须走 mark_undone")
        with self._connection:
            cursor = self._connection.execute(
                "UPDATE agency_actions SET status = ? WHERE id = ? AND status = 'applied'",
                (status.value, action_id),
            )
        return cursor.rowcount > 0
