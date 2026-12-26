"""SQLite 生活工坊仓储：兴趣线索、活动、作品与房间物品。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from functools import partial
from typing import Any

from project_pet.infrastructure.serialization import (
    decode_json,
    encode_json,
    parse_time,
    require_time,
    utc_iso,
)
from project_pet.workshop.models import (
    Artifact,
    ArtifactKind,
    InterestThread,
    RoomItem,
    RoomSlot,
    ThreadStage,
    ThreadStatus,
    WorkshopActivity,
    WorkshopKind,
)

_utc_iso = partial(utc_iso, label="工坊时间")
_require_time = partial(require_time, label="工坊时间")
_optional_time = partial(parse_time, label="工坊时间")


def _limit(value: object, maximum: int = 200) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"limit 必须是 1 到 {maximum} 的整数")
    return value


def _notes(raw: str) -> tuple[str, ...]:
    value = decode_json(raw, "workshop_threads.notes_json")
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("数据库字段 workshop_threads.notes_json 必须是字符串列表")
    return tuple(value)


def _details(raw: str, label: str) -> dict[str, Any]:
    value = decode_json(raw, label)
    if not isinstance(value, dict):
        raise ValueError(f"数据库字段 {label} 必须是对象")
    return value


class SQLiteWorkshopRepository:
    """与状态、记忆共用同一 SQLite 连接；每次写入都是一个短事务。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------ 兴趣线索

    @staticmethod
    def _thread_from_row(row: sqlite3.Row) -> InterestThread:
        return InterestThread(
            id=int(row["id"]),
            title=row["title"],
            category=row["category"],
            question=row["question"],
            stage=ThreadStage(row["stage"]),
            status=ThreadStatus(row["status"]),
            notes=_notes(row["notes_json"]),
            next_question=row["next_question"],
            curiosity=float(row["curiosity"]),
            familiarity=float(row["familiarity"]),
            boredom=float(row["boredom"]),
            explorations=int(row["explorations"]),
            artifacts=int(row["artifacts"]),
            revisits=int(row["revisits"]),
            origin=row["origin"],
            created_at=_require_time(row["created_at"]),
            updated_at=_require_time(row["updated_at"]),
            last_explored_at=_optional_time(row["last_explored_at"]),
            last_web_at=_optional_time(row["last_web_at"]),
            revisit_after=_optional_time(row["revisit_after"]),
        )

    def list_threads(
        self, *, status: str | None = None, limit: int = 50
    ) -> tuple[InterestThread, ...]:
        checked_limit = _limit(limit)
        if status is not None and status not in {item.value for item in ThreadStatus}:
            raise ValueError("status 必须是 active、resting 或 completed")
        if status is None:
            rows = self._connection.execute(
                """
                SELECT * FROM workshop_threads
                ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'resting' THEN 1 ELSE 2 END,
                         updated_at DESC, id DESC
                LIMIT ?
                """,
                (checked_limit,),
            ).fetchall()
        else:
            rows = self._connection.execute(
                """
                SELECT * FROM workshop_threads
                WHERE status = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (status, checked_limit),
            ).fetchall()
        return tuple(self._thread_from_row(row) for row in rows)

    def get_thread(self, thread_id: int) -> InterestThread | None:
        if isinstance(thread_id, bool) or not isinstance(thread_id, int) or thread_id <= 0:
            raise ValueError("thread_id 必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM workshop_threads WHERE id = ?", (thread_id,)
        ).fetchone()
        return None if row is None else self._thread_from_row(row)

    def count_threads(self, *, status: str | None = None) -> int:
        if status is None:
            row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM workshop_threads"
            ).fetchone()
        else:
            row = self._connection.execute(
                "SELECT COUNT(*) AS total FROM workshop_threads WHERE status = ?",
                (status,),
            ).fetchone()
        return int(row["total"])

    def save_thread(self, thread: InterestThread) -> InterestThread:
        if not isinstance(thread, InterestThread):
            raise TypeError("thread 必须是 InterestThread")
        values = {
            "title": thread.title,
            "category": thread.category,
            "question": thread.question,
            "stage": thread.stage.value,
            "status": thread.status.value,
            "notes_json": encode_json(list(thread.notes)),
            "next_question": thread.next_question,
            "curiosity": float(thread.curiosity),
            "familiarity": float(thread.familiarity),
            "boredom": float(thread.boredom),
            "explorations": thread.explorations,
            "artifacts": thread.artifacts,
            "revisits": thread.revisits,
            "origin": thread.origin,
            "created_at": _utc_iso(thread.created_at),
            "updated_at": _utc_iso(thread.updated_at),
            "last_explored_at": (
                _utc_iso(thread.last_explored_at)
                if thread.last_explored_at is not None
                else None
            ),
            "last_web_at": (
                _utc_iso(thread.last_web_at) if thread.last_web_at is not None else None
            ),
            "revisit_after": (
                _utc_iso(thread.revisit_after)
                if thread.revisit_after is not None
                else None
            ),
        }
        with self._connection:
            if thread.id == 0:
                cursor = self._connection.execute(
                    """
                    INSERT INTO workshop_threads (
                        title, category, question, stage, status, notes_json,
                        next_question, curiosity, familiarity, boredom, explorations,
                        artifacts, revisits, origin, created_at, updated_at,
                        last_explored_at, last_web_at, revisit_after
                    ) VALUES (
                        :title, :category, :question, :stage, :status, :notes_json,
                        :next_question, :curiosity, :familiarity, :boredom, :explorations,
                        :artifacts, :revisits, :origin, :created_at, :updated_at,
                        :last_explored_at, :last_web_at, :revisit_after
                    )
                    """,
                    values,
                )
                return InterestThread(**{**thread.__dict__, "id": int(cursor.lastrowid)})
            values["id"] = thread.id
            self._connection.execute(
                """
                UPDATE workshop_threads SET
                    title = :title, category = :category, question = :question,
                    stage = :stage, status = :status, notes_json = :notes_json,
                    next_question = :next_question, curiosity = :curiosity,
                    familiarity = :familiarity, boredom = :boredom,
                    explorations = :explorations, artifacts = :artifacts,
                    revisits = :revisits, origin = :origin, created_at = :created_at,
                    updated_at = :updated_at, last_explored_at = :last_explored_at,
                    last_web_at = :last_web_at, revisit_after = :revisit_after
                WHERE id = :id
                """,
                values,
            )
        return thread

    # ------------------------------------------------------------------ 活动

    @staticmethod
    def _activity_from_row(row: sqlite3.Row) -> WorkshopActivity:
        return WorkshopActivity(
            id=int(row["id"]),
            kind=WorkshopKind(row["kind"]),
            behavior=row["behavior"],
            title=row["title"],
            summary=row["summary"],
            thread_id=int(row["thread_id"]) if row["thread_id"] is not None else None,
            artifact_id=(
                int(row["artifact_id"]) if row["artifact_id"] is not None else None
            ),
            success=bool(row["success"]),
            score=float(row["score"]),
            details=_details(row["details_json"], "workshop_activities.details_json"),
            created_at=_require_time(row["created_at"]),
        )

    def list_activities(self, *, limit: int = 50) -> tuple[WorkshopActivity, ...]:
        checked_limit = _limit(limit)
        rows = self._connection.execute(
            """
            SELECT * FROM workshop_activities
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (checked_limit,),
        ).fetchall()
        return tuple(self._activity_from_row(row) for row in rows)

    def count_activities(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM workshop_activities"
        ).fetchone()
        return int(row["total"])

    def save_activity(self, activity: WorkshopActivity) -> WorkshopActivity:
        if not isinstance(activity, WorkshopActivity):
            raise TypeError("activity 必须是 WorkshopActivity")
        values = {
            "kind": activity.kind.value,
            "behavior": activity.behavior,
            "title": activity.title,
            "summary": activity.summary,
            "thread_id": activity.thread_id,
            "artifact_id": activity.artifact_id,
            "success": 1 if activity.success else 0,
            "score": float(activity.score),
            "details_json": encode_json(dict(activity.details)),
            "created_at": _utc_iso(activity.created_at),
        }
        with self._connection:
            if activity.id == 0:
                cursor = self._connection.execute(
                    """
                    INSERT INTO workshop_activities (
                        kind, behavior, title, summary, thread_id, artifact_id,
                        success, score, details_json, created_at
                    ) VALUES (
                        :kind, :behavior, :title, :summary, :thread_id, :artifact_id,
                        :success, :score, :details_json, :created_at
                    )
                    """,
                    values,
                )
                return WorkshopActivity(**{**activity.__dict__, "id": int(cursor.lastrowid)})
            values["id"] = activity.id
            self._connection.execute(
                """
                UPDATE workshop_activities SET
                    kind = :kind, behavior = :behavior, title = :title,
                    summary = :summary, thread_id = :thread_id,
                    artifact_id = :artifact_id, success = :success,
                    score = :score, details_json = :details_json,
                    created_at = :created_at
                WHERE id = :id
                """,
                values,
            )
        return activity

    # ------------------------------------------------------------------ 作品

    @staticmethod
    def _artifact_from_row(row: sqlite3.Row) -> Artifact:
        return Artifact(
            id=int(row["id"]),
            kind=ArtifactKind(row["kind"]),
            title=row["title"],
            content=row["content"],
            thread_id=int(row["thread_id"]) if row["thread_id"] is not None else None,
            activity_id=(
                int(row["activity_id"]) if row["activity_id"] is not None else None
            ),
            details=_details(row["details_json"], "workshop_artifacts.details_json"),
            in_room=bool(row["in_room"]),
            room_slot=RoomSlot(row["room_slot"]) if row["room_slot"] else None,
            created_at=_require_time(row["created_at"]),
        )

    def list_artifacts(self, *, limit: int = 100) -> tuple[Artifact, ...]:
        checked_limit = _limit(limit, maximum=500)
        rows = self._connection.execute(
            """
            SELECT * FROM workshop_artifacts
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (checked_limit,),
        ).fetchall()
        return tuple(self._artifact_from_row(row) for row in rows)

    def get_artifact(self, artifact_id: int) -> Artifact | None:
        if isinstance(artifact_id, bool) or not isinstance(artifact_id, int) or artifact_id <= 0:
            raise ValueError("artifact_id 必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM workshop_artifacts WHERE id = ?", (artifact_id,)
        ).fetchone()
        return None if row is None else self._artifact_from_row(row)

    def count_artifacts(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM workshop_artifacts"
        ).fetchone()
        return int(row["total"])

    def save_artifact(self, artifact: Artifact) -> Artifact:
        if not isinstance(artifact, Artifact):
            raise TypeError("artifact 必须是 Artifact")
        values = {
            "kind": artifact.kind.value,
            "title": artifact.title,
            "content": artifact.content,
            "thread_id": artifact.thread_id,
            "activity_id": artifact.activity_id,
            "details_json": encode_json(dict(artifact.details)),
            "in_room": 1 if artifact.in_room else 0,
            "room_slot": artifact.room_slot.value if artifact.room_slot is not None else None,
            "created_at": _utc_iso(artifact.created_at),
        }
        with self._connection:
            if artifact.id == 0:
                cursor = self._connection.execute(
                    """
                    INSERT INTO workshop_artifacts (
                        kind, title, content, thread_id, activity_id, details_json,
                        in_room, room_slot, created_at
                    ) VALUES (
                        :kind, :title, :content, :thread_id, :activity_id, :details_json,
                        :in_room, :room_slot, :created_at
                    )
                    """,
                    values,
                )
                return Artifact(**{**artifact.__dict__, "id": int(cursor.lastrowid)})
            values["id"] = artifact.id
            self._connection.execute(
                """
                UPDATE workshop_artifacts SET
                    kind = :kind, title = :title, content = :content,
                    thread_id = :thread_id, activity_id = :activity_id,
                    details_json = :details_json, in_room = :in_room,
                    room_slot = :room_slot, created_at = :created_at
                WHERE id = :id
                """,
                values,
            )
        return artifact

    # ------------------------------------------------------------------ 房间

    @staticmethod
    def _room_item_from_row(row: sqlite3.Row) -> RoomItem:
        return RoomItem(
            id=int(row["id"]),
            kind=row["kind"],
            name=row["name"],
            description=row["description"],
            slot=RoomSlot(row["slot"]),
            artifact_id=(
                int(row["artifact_id"]) if row["artifact_id"] is not None else None
            ),
            acquired_at=_require_time(row["acquired_at"]),
        )

    def list_room_items(self) -> tuple[RoomItem, ...]:
        rows = self._connection.execute(
            "SELECT * FROM workshop_room_items ORDER BY acquired_at ASC, id ASC"
        ).fetchall()
        return tuple(self._room_item_from_row(row) for row in rows)

    def count_room_items(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM workshop_room_items"
        ).fetchone()
        return int(row["total"])

    def save_room_item(self, item: RoomItem) -> RoomItem:
        if not isinstance(item, RoomItem):
            raise TypeError("item 必须是 RoomItem")
        values = {
            "kind": item.kind,
            "name": item.name,
            "description": item.description,
            "slot": item.slot.value,
            "artifact_id": item.artifact_id,
            "acquired_at": _utc_iso(item.acquired_at),
        }
        with self._connection:
            if item.id == 0:
                cursor = self._connection.execute(
                    """
                    INSERT INTO workshop_room_items (
                        kind, name, description, slot, artifact_id, acquired_at
                    ) VALUES (
                        :kind, :name, :description, :slot, :artifact_id, :acquired_at
                    )
                    """,
                    values,
                )
                return RoomItem(**{**item.__dict__, "id": int(cursor.lastrowid)})
            values["id"] = item.id
            self._connection.execute(
                """
                UPDATE workshop_room_items SET
                    kind = :kind, name = :name, description = :description,
                    slot = :slot, artifact_id = :artifact_id,
                    acquired_at = :acquired_at
                WHERE id = :id
                """,
                values,
            )
        return item
