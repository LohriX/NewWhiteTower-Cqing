"""SQLite 自我层仓储：情绪游标、核心项目、信念、章节与好奇问题。"""

from __future__ import annotations

import logging
import math
import sqlite3
from datetime import date, datetime, timezone
from functools import partial

from project_pet.infrastructure.serialization import (
    decode_json,
    encode_json,
    parse_time,
    require_time,
    utc_iso,
)
from project_pet.selfhood.models import (
    TRAIT_AXES,
    CoreProject,
    CuriosityQuestion,
    LifeChapter,
    SelfBelief,
    SelfOperational,
)

logger = logging.getLogger(__name__)

_utc_iso = partial(utc_iso, label="自我层时间")
_require_time = partial(require_time, label="自我层时间")
_optional_time = partial(parse_time, label="自我层时间")
_PROJECT_STATUSES = frozenset({"active", "paused", "completed", "abandoned"})
_QUESTION_STATUSES = frozenset({"open", "exploring", "answered", "retired"})


def _moment(value: datetime, label: str = "now") -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} 必须是带时区的时间")
    return value.astimezone(timezone.utc)


def _limit(value: object, maximum: int = 100) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"limit 必须是 1 到 {maximum} 的整数")
    return value


class SQLiteSelfhoodRepository:
    """与状态、记忆共用同一 SQLite 连接；所有写入都在短事务内完成。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------ 情绪与游标

    @staticmethod
    def _state_from_row(row: sqlite3.Row) -> SelfOperational:
        return SelfOperational(
            valence=float(row["valence"]),
            arousal=float(row["arousal"]),
            security=float(row["security"]),
            last_solitude_at=_optional_time(row["last_solitude_at"]),
            solitude_day=row["solitude_day"],
            solitude_count=int(row["solitude_count"]),
            open_question=row["open_question"],
            last_thought=row["last_thought"],
            last_relationship_message_id=int(row["last_relationship_message_id"]),
            last_observed_event_id=int(row["last_observed_event_id"]),
            last_chapter_day=row["last_chapter_day"],
            updated_at=_require_time(row["updated_at"]),
        )

    def load_operational_state(self, now: datetime) -> SelfOperational:
        """读取单行状态；首次读取时创建中性默认值并落盘。"""

        moment = _moment(now)
        row = self._connection.execute(
            "SELECT * FROM self_state WHERE id = 1"
        ).fetchone()
        if row is not None:
            return self._state_from_row(row)
        state = SelfOperational(updated_at=moment)
        self.save_operational_state(state)
        return state

    def save_operational_state(self, state: SelfOperational) -> None:
        if not isinstance(state, SelfOperational):
            raise TypeError("state 必须是 SelfOperational")
        values = {
            "id": 1,
            "valence": float(state.valence),
            "arousal": float(state.arousal),
            "security": float(state.security),
            "updated_at": _utc_iso(state.updated_at),
            "last_solitude_at": (
                _utc_iso(state.last_solitude_at)
                if state.last_solitude_at is not None
                else None
            ),
            "solitude_day": state.solitude_day,
            "solitude_count": state.solitude_count,
            "open_question": state.open_question,
            "last_thought": state.last_thought,
            "last_relationship_message_id": state.last_relationship_message_id,
            "last_observed_event_id": state.last_observed_event_id,
            "last_chapter_day": state.last_chapter_day,
        }
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO self_state (
                    id, valence, arousal, security, updated_at, last_solitude_at,
                    solitude_day, solitude_count, open_question, last_thought,
                    last_relationship_message_id, last_observed_event_id, last_chapter_day
                ) VALUES (
                    :id, :valence, :arousal, :security, :updated_at, :last_solitude_at,
                    :solitude_day, :solitude_count, :open_question, :last_thought,
                    :last_relationship_message_id, :last_observed_event_id, :last_chapter_day
                )
                ON CONFLICT(id) DO UPDATE SET
                    valence = excluded.valence,
                    arousal = excluded.arousal,
                    security = excluded.security,
                    updated_at = excluded.updated_at,
                    last_solitude_at = excluded.last_solitude_at,
                    solitude_day = excluded.solitude_day,
                    solitude_count = excluded.solitude_count,
                    open_question = excluded.open_question,
                    last_thought = excluded.last_thought,
                    last_relationship_message_id = excluded.last_relationship_message_id,
                    last_observed_event_id = excluded.last_observed_event_id,
                    last_chapter_day = excluded.last_chapter_day
                """,
                values,
            )

    # ------------------------------------------------------------------ 长期项目

    @staticmethod
    def _project_from_row(row: sqlite3.Row) -> CoreProject:
        raw_milestones = decode_json(row["milestones_json"], "milestones_json")
        if not isinstance(raw_milestones, list) or any(
            not isinstance(item, str) for item in raw_milestones
        ):
            raise ValueError("数据库中的项目里程碑必须是字符串数组")
        return CoreProject(
            id=int(row["id"]),
            title=row["title"],
            description=row["description"],
            why=row["why"],
            milestones=tuple(raw_milestones),
            progress=int(row["progress"]),
            status=row["status"],
            priority=float(row["priority"]),
            origin=row["origin"],
            created_at=_require_time(row["created_at"]),
            updated_at=_require_time(row["updated_at"]),
            completed_at=_optional_time(row["completed_at"]),
        )

    def active_project(self) -> CoreProject | None:
        row = self._connection.execute(
            "SELECT * FROM core_projects WHERE status = 'active' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        return None if row is None else self._project_from_row(row)

    def get_project(self, project_id: int) -> CoreProject | None:
        if isinstance(project_id, bool) or not isinstance(project_id, int) or project_id <= 0:
            raise ValueError("project_id 必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM core_projects WHERE id = ?", (project_id,)
        ).fetchone()
        return None if row is None else self._project_from_row(row)

    def list_projects(
        self, *, status: str | None = None, limit: int = 10
    ) -> tuple[CoreProject, ...]:
        _limit(limit)
        if status is not None:
            if status not in _PROJECT_STATUSES:
                raise ValueError("未知的项目状态")
            rows = self._connection.execute(
                "SELECT * FROM core_projects WHERE status = ? ORDER BY id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT * FROM core_projects ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(self._project_from_row(row) for row in rows)

    def project_count(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM core_projects"
        ).fetchone()
        return int(row["total"])

    def create_project(
        self,
        *,
        title: str,
        description: str,
        why: str,
        milestones: tuple[str, ...],
        priority: float,
        origin: str,
        now: datetime,
    ) -> CoreProject | None:
        moment = _moment(now)
        draft = CoreProject(
            id=0,
            title=title.strip() if isinstance(title, str) else "",
            description=description.strip() if isinstance(description, str) else "",
            why=why.strip() if isinstance(why, str) else "",
            milestones=milestones,
            progress=0,
            status="active",
            priority=float(priority),
            origin=origin,
            created_at=moment,
            updated_at=moment,
        )
        values = {
            "title": draft.title.strip(),
            "description": draft.description.strip(),
            "why": draft.why.strip(),
            "milestones_json": encode_json(list(draft.milestones)),
            "priority": float(draft.priority),
            "origin": draft.origin,
            "created_at": _utc_iso(moment),
            "updated_at": _utc_iso(moment),
        }
        try:
            with self._connection:
                cursor = self._connection.execute(
                    """
                    INSERT INTO core_projects (
                        title, description, why, milestones_json, progress, status,
                        priority, origin, created_at, updated_at, completed_at
                    ) VALUES (
                        :title, :description, :why, :milestones_json, 0, 'active',
                        :priority, :origin, :created_at, :updated_at, NULL
                    )
                    """,
                    values,
                )
        except sqlite3.IntegrityError:
            logger.info("已有活跃核心项目，忽略新的项目创建")
            return None
        return self.get_project(int(cursor.lastrowid or 0))

    def advance_project(
        self, project_id: int, now: datetime
    ) -> tuple[CoreProject | None, bool]:
        """完成一个里程碑；返回更新后的项目与“是否刚刚完成整个项目”。"""

        moment = _moment(now)
        project = self.get_project(project_id)
        if project is None or project.status != "active":
            return project, False
        next_progress = min(project.progress + 1, len(project.milestones))
        completed = next_progress >= len(project.milestones)
        with self._connection:
            self._connection.execute(
                """
                UPDATE core_projects
                SET progress = :progress,
                    status = :status,
                    completed_at = :completed_at,
                    updated_at = :updated_at
                WHERE id = :id AND status = 'active'
                """,
                {
                    "id": project_id,
                    "progress": next_progress,
                    "status": "completed" if completed else "active",
                    "completed_at": _utc_iso(moment) if completed else None,
                    "updated_at": _utc_iso(moment),
                },
            )
        return self.get_project(project_id), completed

    # ------------------------------------------------------------------ 自我信念

    @staticmethod
    def _belief_from_row(row: sqlite3.Row) -> SelfBelief:
        return SelfBelief(
            id=int(row["id"]),
            statement=row["statement"],
            axis=row["axis"],
            confidence=float(row["confidence"]),
            evidence_count=int(row["evidence_count"]),
            status=row["status"],
            created_at=_require_time(row["created_at"]),
            updated_at=_require_time(row["updated_at"]),
        )

    def get_belief(self, belief_id: int) -> SelfBelief | None:
        if isinstance(belief_id, bool) or not isinstance(belief_id, int) or belief_id <= 0:
            raise ValueError("belief_id 必须是正整数")
        row = self._connection.execute(
            "SELECT * FROM self_beliefs WHERE id = ?", (belief_id,)
        ).fetchone()
        return None if row is None else self._belief_from_row(row)

    def list_beliefs(
        self, *, active_only: bool = True, limit: int = 10
    ) -> tuple[SelfBelief, ...]:
        _limit(limit)
        if active_only:
            rows = self._connection.execute(
                "SELECT * FROM self_beliefs WHERE status = 'active' "
                "ORDER BY confidence DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT * FROM self_beliefs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(self._belief_from_row(row) for row in rows)

    def _retire_excess_beliefs(self, now: datetime, *, maximum: int = 8) -> None:
        rows = self._connection.execute(
            "SELECT id FROM self_beliefs WHERE status = 'active' "
            "ORDER BY confidence DESC, id DESC"
        ).fetchall()
        for row in rows[maximum:]:
            self._connection.execute(
                "UPDATE self_beliefs SET status = 'retired', updated_at = ? WHERE id = ?",
                (_utc_iso(now), int(row["id"])),
            )

    def upsert_belief(
        self,
        *,
        statement: str,
        axis: str,
        confidence: float,
        evidence_delta: int = 1,
        now: datetime,
    ) -> SelfBelief | None:
        """新看法入库；旧看法按证据加权更新；已退休的不自动复活。"""

        moment = _moment(now)
        if isinstance(evidence_delta, bool) or not isinstance(evidence_delta, int) or evidence_delta < 1:
            raise ValueError("evidence_delta 必须是正整数")
        cleaned = " ".join(statement.split()) if isinstance(statement, str) else ""
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(float(confidence)):
            raise ValueError("confidence 必须是有限数字")
        bounded = max(0.2, min(0.95, float(confidence)))
        # 先构造一次，复用领域层的完整校验。
        SelfBelief(
            id=0,
            statement=cleaned,
            axis=axis,
            confidence=bounded,
            evidence_count=evidence_delta,
            status="active",
            created_at=moment,
            updated_at=moment,
        )
        existing = self._connection.execute(
            "SELECT * FROM self_beliefs WHERE statement = ?", (cleaned,)
        ).fetchone()
        with self._connection:
            if existing is not None:
                old = self._belief_from_row(existing)
                if old.status != "active":
                    return None
                total = old.evidence_count + evidence_delta
                blended = (
                    old.confidence * old.evidence_count + bounded * evidence_delta
                ) / total
                self._connection.execute(
                    """
                    UPDATE self_beliefs
                    SET confidence = :confidence,
                        evidence_count = :evidence_count,
                        updated_at = :updated_at
                    WHERE id = :id
                    """,
                    {
                        "id": old.id,
                        "confidence": round(max(0.2, min(0.95, blended)), 4),
                        "evidence_count": total,
                        "updated_at": _utc_iso(moment),
                    },
                )
                belief_id = old.id
            else:
                cursor = self._connection.execute(
                    """
                    INSERT INTO self_beliefs (
                        statement, axis, confidence, evidence_count, status, created_at, updated_at
                    ) VALUES (
                        :statement, :axis, :confidence, :evidence_count, 'active',
                        :created_at, :updated_at
                    )
                    """,
                    {
                        "statement": cleaned,
                        "axis": axis,
                        "confidence": round(bounded, 4),
                        "evidence_count": evidence_delta,
                        "created_at": _utc_iso(moment),
                        "updated_at": _utc_iso(moment),
                    },
                )
                belief_id = int(cursor.lastrowid or 0)
            self._retire_excess_beliefs(moment)
        belief = self.get_belief(belief_id)
        return belief if belief is not None and belief.status == "active" else None

    def nudge_beliefs(self, axis: str, delta: float, now: datetime) -> int:
        if axis not in TRAIT_AXES:
            raise ValueError("未知的成长轴")
        if (
            isinstance(delta, bool)
            or not isinstance(delta, (int, float))
            or not math.isfinite(float(delta))
        ):
            raise ValueError("delta 必须是有限数字")
        moment = _moment(now)
        with self._connection:
            cursor = self._connection.execute(
                """
                UPDATE self_beliefs
                SET confidence = MAX(0.2, MIN(0.95, confidence + :delta)),
                    updated_at = :updated_at
                WHERE status = 'active' AND axis = :axis
                """,
                {"axis": axis, "delta": float(delta), "updated_at": _utc_iso(moment)},
            )
        return int(cursor.rowcount)

    # ------------------------------------------------------------------ 自传章节

    @staticmethod
    def _chapter_from_row(row: sqlite3.Row) -> LifeChapter:
        raw_citations = decode_json(row["citations_json"], "citations_json")
        if not isinstance(raw_citations, list):
            raise ValueError("数据库中的章节引用必须是整数数组")
        return LifeChapter(
            id=int(row["id"]),
            day=date.fromisoformat(row["day"]),
            title=row["title"],
            summary=row["summary"],
            citations=tuple(raw_citations),
            created_at=_require_time(row["created_at"]),
            updated_at=_require_time(row["updated_at"]),
        )

    def get_chapter(self, day: date) -> LifeChapter | None:
        if not isinstance(day, date) or isinstance(day, datetime):
            raise TypeError("day 必须是 date")
        row = self._connection.execute(
            "SELECT * FROM life_chapters WHERE day = ?", (day.isoformat(),)
        ).fetchone()
        return None if row is None else self._chapter_from_row(row)

    def latest_chapters(self, limit: int = 3) -> tuple[LifeChapter, ...]:
        _limit(limit, 50)
        rows = self._connection.execute(
            "SELECT * FROM life_chapters ORDER BY day DESC LIMIT ?", (limit,)
        ).fetchall()
        return tuple(self._chapter_from_row(row) for row in rows)

    def save_chapter(
        self,
        *,
        day: date,
        title: str,
        summary: str,
        citations: tuple[int, ...],
        now: datetime,
    ) -> LifeChapter:
        moment = _moment(now)
        LifeChapter(
            id=0,
            day=day,
            title=title,
            summary=summary,
            citations=citations,
            created_at=moment,
            updated_at=moment,
        )
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO life_chapters (
                    day, title, summary, citations_json, created_at, updated_at
                ) VALUES (
                    :day, :title, :summary, :citations_json, :created_at, :updated_at
                )
                ON CONFLICT(day) DO UPDATE SET
                    title = excluded.title,
                    summary = excluded.summary,
                    citations_json = excluded.citations_json,
                    updated_at = excluded.updated_at
                """,
                {
                    "day": day.isoformat(),
                    "title": title.strip(),
                    "summary": summary.strip(),
                    "citations_json": encode_json(list(citations)),
                    "created_at": _utc_iso(moment),
                    "updated_at": _utc_iso(moment),
                },
            )
        chapter = self.get_chapter(day)
        if chapter is None:  # pragma: no cover - 写入成功后不应发生
            raise RuntimeError("保存生活章节失败")
        return chapter

    # ------------------------------------------------------------------ 自主好奇

    @staticmethod
    def _question_from_row(row: sqlite3.Row) -> CuriosityQuestion:
        return CuriosityQuestion(
            id=int(row["id"]),
            question=row["question"],
            topic=row["topic"],
            status=row["status"],
            source=row["source"],
            created_at=_require_time(row["created_at"]),
            explored_at=_optional_time(row["explored_at"]),
        )

    def add_curiosity(
        self,
        *,
        question: str,
        topic: str,
        source: str,
        now: datetime,
    ) -> CuriosityQuestion | None:
        moment = _moment(now)
        CuriosityQuestion(
            id=0,
            question=question,
            topic=topic,
            status="open",
            source=source,
            created_at=moment,
        )
        with self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO curiosity_questions (
                    question, topic, status, source, created_at, explored_at
                ) VALUES (
                    :question, :topic, 'open', :source, :created_at, NULL
                )
                """,
                {
                    "question": question.strip(),
                    "topic": topic,
                    "source": source.strip(),
                    "created_at": _utc_iso(moment),
                },
            )
        row = self._connection.execute(
            "SELECT * FROM curiosity_questions WHERE id = ?",
            (int(cursor.lastrowid or 0),),
        ).fetchone()
        return None if row is None else self._question_from_row(row)

    def list_curiosity(
        self, status: str | None = None, limit: int = 6
    ) -> tuple[CuriosityQuestion, ...]:
        _limit(limit)
        if status is not None:
            if status not in _QUESTION_STATUSES:
                raise ValueError("未知的问题状态")
            rows = self._connection.execute(
                "SELECT * FROM curiosity_questions WHERE status = ? "
                "ORDER BY id ASC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self._connection.execute(
                "SELECT * FROM curiosity_questions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(self._question_from_row(row) for row in rows)

    def next_open_curiosity(self) -> CuriosityQuestion | None:
        row = self._connection.execute(
            "SELECT * FROM curiosity_questions WHERE status = 'open' "
            "ORDER BY id ASC LIMIT 1"
        ).fetchone()
        return None if row is None else self._question_from_row(row)

    def find_open_curiosity(
        self, question: str, topic: str
    ) -> CuriosityQuestion | None:
        row = self._connection.execute(
            "SELECT * FROM curiosity_questions "
            "WHERE question = ? AND topic = ? AND status IN ('open', 'exploring') "
            "ORDER BY id ASC LIMIT 1",
            (question, topic),
        ).fetchone()
        return None if row is None else self._question_from_row(row)

    def mark_curiosity(self, question_id: int, status: str, now: datetime) -> bool:
        if (
            isinstance(question_id, bool)
            or not isinstance(question_id, int)
            or question_id <= 0
        ):
            raise ValueError("question_id 必须是正整数")
        if status not in _QUESTION_STATUSES:
            raise ValueError("未知的问题状态")
        moment = _moment(now)
        explored_at = None if status == "open" else _utc_iso(moment)
        with self._connection:
            cursor = self._connection.execute(
                "UPDATE curiosity_questions SET status = ?, explored_at = ? WHERE id = ?",
                (status, explored_at, question_id),
            )
        return cursor.rowcount > 0

    def count_open_curiosity(self) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) AS total FROM curiosity_questions WHERE status = 'open'"
        ).fetchone()
        return int(row["total"])
