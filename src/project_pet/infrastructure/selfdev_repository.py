"""SQLite 自改提案仓储；只保存待确认/已应用提案与差异，不保存任何凭据。"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Any

from project_pet.domain.selfdev import ProposalStatus, SelfDevChange, SelfDevProposal
from project_pet.infrastructure.serialization import (
    decode_json,
    encode_json,
    parse_time,
    require_time,
    utc_iso,
)

_utc_iso = partial(utc_iso, label="自改提案时间")


def _changes_from_json(raw: str) -> tuple[SelfDevChange, ...]:
    payload = decode_json(raw, "changes_json")
    if not isinstance(payload, list) or not payload:
        raise ValueError("数据库中的自改改动列表格式错误")
    changes: list[SelfDevChange] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("数据库中的自改改动条目格式错误")
        changes.append(
            SelfDevChange(
                path=str(item.get("path", "")),
                old_text=str(item.get("old_text", "")),
                new_text=str(item.get("new_text", "")),
            )
        )
    return tuple(changes)


def _changes_to_json(changes: tuple[SelfDevChange, ...]) -> str:
    return encode_json(
        [
            {"path": change.path, "old_text": change.old_text, "new_text": change.new_text}
            for change in changes
        ]
    )


class SQLiteSelfDevRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _row_to_proposal(self, row: sqlite3.Row) -> SelfDevProposal:
        return SelfDevProposal(
            id=int(row["id"]),
            source_message=row["source_message"],
            title=row["title"],
            summary=row["summary"],
            rationale=row["rationale"],
            diff=row["diff"],
            changes=_changes_from_json(row["changes_json"]),
            status=ProposalStatus(row["status"]),
            created_at=require_time(row["created_at"], label="created_at"),
            decided_at=parse_time(row["decided_at"], label="decided_at"),
            applied_at=parse_time(row["applied_at"], label="applied_at"),
            test_output=row["test_output"],
            backup_dir=row["backup_dir"],
            error=row["error"],
        )

    def save(self, proposal: SelfDevProposal) -> SelfDevProposal:
        if not isinstance(proposal, SelfDevProposal):
            raise TypeError("proposal 必须是 SelfDevProposal")
        if proposal.id != 0:
            raise ValueError("新建提案的 id 必须为 0")
        with self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO selfdev_proposals (
                    source_message, title, summary, rationale, diff, changes_json,
                    status, created_at, decided_at, applied_at, test_output,
                    backup_dir, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.source_message,
                    proposal.title,
                    proposal.summary,
                    proposal.rationale,
                    proposal.diff,
                    _changes_to_json(proposal.changes),
                    proposal.status.value,
                    _utc_iso(proposal.created_at),
                    None if proposal.decided_at is None else _utc_iso(proposal.decided_at),
                    None if proposal.applied_at is None else _utc_iso(proposal.applied_at),
                    proposal.test_output,
                    proposal.backup_dir,
                    proposal.error,
                ),
            )
        saved_id = int(cursor.lastrowid)
        return self.get(saved_id) or replace(proposal, id=saved_id)

    def update(self, proposal: SelfDevProposal) -> SelfDevProposal:
        if not isinstance(proposal, SelfDevProposal):
            raise TypeError("proposal 必须是 SelfDevProposal")
        if proposal.id <= 0:
            raise ValueError("更新提案时 id 必须大于 0")
        with self._connection:
            cursor = self._connection.execute(
                """
                UPDATE selfdev_proposals SET
                    title = ?, summary = ?, rationale = ?, diff = ?, changes_json = ?,
                    status = ?, decided_at = ?, applied_at = ?, test_output = ?,
                    backup_dir = ?, error = ?
                WHERE id = ?
                """,
                (
                    proposal.title,
                    proposal.summary,
                    proposal.rationale,
                    proposal.diff,
                    _changes_to_json(proposal.changes),
                    proposal.status.value,
                    None if proposal.decided_at is None else _utc_iso(proposal.decided_at),
                    None if proposal.applied_at is None else _utc_iso(proposal.applied_at),
                    proposal.test_output,
                    proposal.backup_dir,
                    proposal.error,
                    proposal.id,
                ),
            )
        if cursor.rowcount != 1:
            raise LookupError(f"找不到自改提案 {proposal.id}")
        return proposal

    def get(self, proposal_id: int) -> SelfDevProposal | None:
        if isinstance(proposal_id, bool) or not isinstance(proposal_id, int) or proposal_id <= 0:
            raise ValueError("提案编号必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM selfdev_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        return None if row is None else self._row_to_proposal(row)

    def list(self, *, limit: int = 30) -> tuple[SelfDevProposal, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("limit 必须是 1 到 200 的整数")
        rows = self._connection.execute(
            "SELECT * FROM selfdev_proposals ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(self._row_to_proposal(row) for row in rows)

    def count_since(self, since: datetime) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS count FROM selfdev_proposals WHERE created_at >= ?",
            (_utc_iso(since),),
        ).fetchone()
        return int(row["count"])


__all__ = ["SQLiteSelfDevRepository"]
