"""SQLite 状态仓储：领域对象与数据库行之间的唯一转换点。"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from project_pet.autonomy.models import (
    ActiveBehavior,
    Behavior,
    BehaviorContextStat,
    BehaviorStat,
    Goal,
    GoalWish,
    GoalStatus,
    Intent,
    IntentKind,
    PlanStep,
    ZonePreference,
)
from project_pet.domain.models import Activity, ActivityLogEntry, InternalState, SelfDay
from project_pet.infrastructure.activity_repository import SQLiteUserActivityRepository
from project_pet.infrastructure.agency_repository import SQLiteAgencyRepository
from project_pet.infrastructure.cognition_repository import SQLiteCognitionRepository
from project_pet.infrastructure.db import Database
from project_pet.infrastructure.memory_repository import SQLiteMemoryRepository
from project_pet.infrastructure.serialization import decode_json, require_time, utc_iso
from project_pet.infrastructure.selfhood_repository import SQLiteSelfhoodRepository
from project_pet.infrastructure.selfdev_repository import SQLiteSelfDevRepository
from project_pet.infrastructure.workshop_repository import SQLiteWorkshopRepository
from project_pet.infrastructure.web_impression_repository import SQLiteWebImpressionRepository

logger = logging.getLogger(__name__)

# 状态库只认一个时间 label：读写出错时的提示与表名对得上，不再各写一份包装。
_utc_iso = partial(utc_iso, label="数据库时间")
_parse_time = partial(require_time, label="数据库时间")


class SQLiteStateStore:
    def __init__(self, path: Path | str) -> None:
        self._database = Database(Path(path))
        self._database.initialize()
        self._connection = self._database.connect()
        self.memory = SQLiteMemoryRepository(self._connection)
        self.cognition = SQLiteCognitionRepository(self._connection)
        self.user_activity = SQLiteUserActivityRepository(self._connection)
        self.agency = SQLiteAgencyRepository(self._connection)
        self.web_impressions = SQLiteWebImpressionRepository(self._connection)
        self.selfhood = SQLiteSelfhoodRepository(self._connection)
        self.workshop = SQLiteWorkshopRepository(self._connection)
        self.selfdev = SQLiteSelfDevRepository(self._connection)

    @property
    def path(self) -> Path:
        return self._database.path

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> SQLiteStateStore:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def load_state(self) -> InternalState | None:
        row = self._connection.execute(
            "SELECT activity, energy, curiosity, social, focus, mood_pressure, interests_json, "
            "current_goal, plan_json, updated_at, revision FROM pet_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return None
        raw_interests = decode_json(row["interests_json"], "interests_json")
        raw_plan = decode_json(row["plan_json"], "plan_json")
        if not isinstance(raw_interests, list) or not isinstance(raw_plan, list):
            raise ValueError("数据库中的兴趣或计划格式错误")
        interests: list[tuple[str, float]] = []
        for item in raw_interests:
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError("数据库中的兴趣条目格式错误")
            name, affinity = item
            if not isinstance(name, str) or isinstance(affinity, bool) or not isinstance(
                affinity, (int, float)
            ):
                raise ValueError("数据库中的兴趣条目类型错误")
            interests.append((name, float(affinity)))
        if any(not isinstance(step, str) for step in raw_plan):
            raise ValueError("数据库中的计划步骤必须是字符串")
        return InternalState(
            activity=Activity(row["activity"]),
            energy=float(row["energy"]),
            curiosity=float(row["curiosity"]),
            interests=tuple(interests),
            current_goal=row["current_goal"],
            plan=tuple(raw_plan),
            updated_at=_parse_time(row["updated_at"]),
            revision=int(row["revision"]),
            social=float(row["social"]),
            focus=float(row["focus"]),
            mood_pressure=float(row["mood_pressure"]),
        )

    def save_state(self, state: InternalState) -> None:
        interests = [[name, float(affinity)] for name, affinity in state.interests]
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO pet_state (
                    id, activity, energy, curiosity, social, focus, mood_pressure, interests_json,
                    current_goal, plan_json, updated_at, revision
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    activity = excluded.activity,
                    energy = excluded.energy,
                    curiosity = excluded.curiosity,
                    social = excluded.social,
                    focus = excluded.focus,
                    mood_pressure = excluded.mood_pressure,
                    interests_json = excluded.interests_json,
                    current_goal = excluded.current_goal,
                    plan_json = excluded.plan_json,
                    updated_at = excluded.updated_at,
                    revision = excluded.revision
                """,
                (
                    state.activity.value,
                    float(state.energy),
                    float(state.curiosity),
                    float(state.social),
                    float(state.focus),
                    float(state.mood_pressure),
                    json.dumps(interests, ensure_ascii=False),
                    state.current_goal,
                    json.dumps(list(state.plan), ensure_ascii=False),
                    _utc_iso(state.updated_at),
                    state.revision,
                ),
            )

    def append_event(
        self,
        *,
        occurred_at: datetime,
        kind: str,
        message: str,
        activity: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> ActivityLogEntry:
        normalized_activity = Activity(activity)
        metadata_copy = dict(metadata or {})
        encoded = json.dumps(metadata_copy, ensure_ascii=False, sort_keys=True)
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO activity_log(occurred_at, kind, message, activity, metadata_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    _utc_iso(occurred_at),
                    kind,
                    message,
                    normalized_activity.value,
                    encoded,
                ),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("活动日志写入后没有返回编号")
        return ActivityLogEntry(
            id=int(cursor.lastrowid),
            occurred_at=occurred_at.astimezone(timezone.utc),
            kind=kind,
            message=message,
            activity=normalized_activity,
            metadata=metadata_copy,
        )

    def recent_events(self, limit: int = 5) -> tuple[ActivityLogEntry, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit 必须是大于等于 0 的整数")
        if limit == 0:
            return ()
        rows = self._connection.execute(
            "SELECT id, occurred_at, kind, message, activity, metadata_json "
            "FROM activity_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        events: list[ActivityLogEntry] = []
        for row in rows:
            raw_metadata = decode_json(row["metadata_json"], "metadata_json")
            if not isinstance(raw_metadata, dict):
                raise ValueError("数据库中的活动元数据必须是对象")
            events.append(
                ActivityLogEntry(
                    id=int(row["id"]),
                    occurred_at=_parse_time(row["occurred_at"]),
                    kind=row["kind"],
                    message=row["message"],
                    activity=Activity(row["activity"]),
                    metadata=raw_metadata,
                )
            )
        return tuple(events)

    def recent_events_by_kinds(
        self, kinds: Sequence[str], limit: int = 80
    ) -> tuple[ActivityLogEntry, ...]:
        """按事件类型读取最近日志；供上网/搜索页使用，不受观察窗日志条数限制。"""

        if not isinstance(kinds, Sequence) or isinstance(kinds, (str, bytes)):
            raise TypeError("kinds 必须是事件类型序列")
        normalized = tuple(dict.fromkeys(kinds))
        if not normalized or any(
            not isinstance(kind, str) or not kind.strip() for kind in normalized
        ):
            raise ValueError("kinds 必须是非空事件类型")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        placeholders = ", ".join("?" for _ in normalized)
        rows = self._connection.execute(
            "SELECT id, occurred_at, kind, message, activity, metadata_json "
            f"FROM activity_log WHERE kind IN ({placeholders}) ORDER BY id DESC LIMIT ?",
            (*normalized, limit),
        ).fetchall()
        return tuple(_event_from_row(row) for row in rows)

    def events_after(self, after_id: int, *, limit: int = 500) -> tuple[ActivityLogEntry, ...]:
        """按编号从旧到新读取尚未提炼的活动；供本地记忆整理使用。"""

        if isinstance(after_id, bool) or not isinstance(after_id, int) or after_id < 0:
            raise ValueError("after_id 必须是非负整数")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 2000:
            raise ValueError("limit 必须是 1 到 2000 的整数")
        rows = self._connection.execute(
            "SELECT id, occurred_at, kind, message, activity, metadata_json "
            "FROM activity_log WHERE id > ? ORDER BY id ASC LIMIT ?",
            (after_id, limit),
        ).fetchall()
        return tuple(_event_from_row(row) for row in rows)

    def rollup_events_before(self, cutoff: datetime, *, now: datetime) -> int:
        """把早于 cutoff 的原始日志折叠成（日, 类型）计数后删除原文，返回删除条数。

        归档日按 UTC 日期切分（日志本身也以 UTC 存储），只保留计数，
        不再保留逐条消息或元数据——这是"日志无限增长"的唯一出口。
        """

        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("cutoff 必须带时区")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now 必须带时区")
        cutoff_iso = _utc_iso(cutoff)
        stamp = _utc_iso(now)
        with self._connection:
            rows = self._connection.execute(
                "SELECT substr(occurred_at, 1, 10) AS day, kind, COUNT(*) AS total "
                "FROM activity_log WHERE occurred_at < ? GROUP BY day, kind",
                (cutoff_iso,),
            ).fetchall()
            for row in rows:
                self._connection.execute(
                    """
                    INSERT INTO activity_daily_rollup(day, kind, count, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(day, kind) DO UPDATE SET
                        count = excluded.count,
                        updated_at = excluded.updated_at
                    """,
                    (row["day"], row["kind"], int(row["total"]), stamp),
                )
            cursor = self._connection.execute(
                "DELETE FROM activity_log WHERE occurred_at < ?", (cutoff_iso,)
            )
            removed = cursor.rowcount if cursor.rowcount is not None else 0
        if rows:
            logger.info(
                "活动日志归档：折叠 %d 组（%d 条）到 activity_daily_rollup",
                len(rows),
                removed,
            )
        return removed

    def archived_totals(self) -> tuple[int, int]:
        """返回（归档条数, 归档天数），供界面提示"更早的记录已折叠"。"""

        row = self._connection.execute(
            "SELECT COALESCE(SUM(count), 0) AS total, COUNT(DISTINCT day) AS days "
            "FROM activity_daily_rollup"
        ).fetchone()
        if row is None:
            return 0, 0
        return int(row["total"]), int(row["days"])

    def events_between(
        self, start: datetime, end: datetime, *, limit: int = 2000
    ) -> tuple[ActivityLogEntry, ...]:
        """读取一个时间段内的原始日志，供每日自述统计；不改变当前状态。"""

        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("start 必须带时区")
        if end.tzinfo is None or end.utcoffset() is None:
            raise ValueError("end 必须带时区")
        if end <= start:
            raise ValueError("end 必须晚于 start")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5000:
            raise ValueError("limit 必须是 1 到 5000 的整数")
        rows = self._connection.execute(
            "SELECT id, occurred_at, kind, message, activity, metadata_json "
            "FROM activity_log WHERE occurred_at >= ? AND occurred_at < ? "
            "ORDER BY id ASC LIMIT ?",
            (_utc_iso(start), _utc_iso(end), limit),
        ).fetchall()
        return tuple(_event_from_row(row) for row in rows)

    def load_self_day(self, day: date) -> SelfDay | None:
        if not isinstance(day, date) or isinstance(day, datetime):
            raise TypeError("day 必须是 date")
        row = self._connection.execute(
            "SELECT day, summary, mood, highlights_json, behavior_count, "
            "goal_completed, created_at FROM self_days WHERE day = ?",
            (day.isoformat(),),
        ).fetchone()
        return None if row is None else _self_day_from_row(row)

    def save_self_day(self, day: SelfDay) -> SelfDay:
        if not isinstance(day, SelfDay):
            raise TypeError("day 必须是 SelfDay")
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO self_days (
                    day, summary, mood, highlights_json, behavior_count,
                    goal_completed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(day) DO UPDATE SET
                    summary = excluded.summary,
                    mood = excluded.mood,
                    highlights_json = excluded.highlights_json,
                    behavior_count = excluded.behavior_count,
                    goal_completed = excluded.goal_completed,
                    created_at = excluded.created_at
                """,
                (
                    day.day.isoformat(),
                    day.summary,
                    day.mood,
                    json.dumps(list(day.highlights), ensure_ascii=False),
                    day.behavior_count,
                    day.goal_completed,
                    _utc_iso(day.created_at),
                ),
            )
        return day

    def recent_self_days(self, limit: int = 7) -> tuple[SelfDay, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 60:
            raise ValueError("limit 必须是 1 到 60 的整数")
        rows = self._connection.execute(
            "SELECT day, summary, mood, highlights_json, behavior_count, "
            "goal_completed, created_at FROM self_days ORDER BY day DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(_self_day_from_row(row) for row in rows)

    def load_window_position(self) -> tuple[int, int] | None:
        row = self._connection.execute(
            "SELECT x, y FROM ui_window_state WHERE id = 1"
        ).fetchone()
        if row is None or row["x"] is None or row["y"] is None:
            return None
        return int(row["x"]), int(row["y"])

    def save_window_position(self, x: int, y: int, updated_at: datetime) -> None:
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
            raise TypeError("窗口坐标必须是整数")
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO ui_window_state(id, x, y, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    x = excluded.x,
                    y = excluded.y,
                    updated_at = excluded.updated_at
                """,
                (x, y, _utc_iso(updated_at)),
            )

    # --- 自主行为：目标、历史结果和正在执行的行为 -------------------------

    @staticmethod
    def _goal_from_row(row: sqlite3.Row) -> Goal:
        raw_plan = decode_json(row["plan_json"], "goals.plan_json")
        if not isinstance(raw_plan, list) or not raw_plan:
            raise ValueError("数据库中的目标计划格式错误")
        steps: list[PlanStep] = []
        for item in raw_plan:
            if not isinstance(item, dict):
                raise ValueError("数据库中的计划步骤必须是对象")
            title = item.get("title")
            behavior = item.get("behavior")
            completed = item.get("completed", False)
            if not isinstance(title, str) or not isinstance(behavior, str):
                raise ValueError("数据库中的计划步骤缺少标题或行为")
            steps.append(
                PlanStep(
                    title=title,
                    behavior=Behavior(behavior),
                    completed=completed,
                )
            )
        completed_at = row["completed_at"]
        return Goal(
            id=int(row["id"]),
            title=row["title"],
            description=row["description"],
            template=row["template"],
            source=row["source"],
            priority=float(row["priority"]),
            status=GoalStatus(row["status"]),
            plan=tuple(steps),
            created_at=_parse_time(row["created_at"]),
            updated_at=_parse_time(row["updated_at"]),
            completed_at=_parse_time(completed_at) if completed_at is not None else None,
        )

    def list_goals(
        self, *, status: GoalStatus | None = None, limit: int = 50
    ) -> tuple[Goal, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit 必须是大于等于 0 的整数")
        if limit == 0:
            return ()
        columns = (
            "id, title, description, template, source, priority, status, "
            "plan_json, created_at, updated_at, completed_at"
        )
        if status is None:
            rows = self._connection.execute(
                f"SELECT {columns} FROM goals ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = self._connection.execute(
                f"SELECT {columns} FROM goals WHERE status = ? ORDER BY id DESC LIMIT ?",
                (GoalStatus(status).value, limit),
            ).fetchall()
        return tuple(self._goal_from_row(row) for row in rows)

    def load_active_goal(self) -> Goal | None:
        goals = self.list_goals(status=GoalStatus.ACTIVE, limit=1)
        return goals[0] if goals else None

    def create_goal(
        self,
        *,
        title: str,
        description: str,
        template: str,
        source: str,
        priority: float,
        plan: Sequence[PlanStep],
        created_at: datetime,
    ) -> Goal:
        steps = tuple(plan)
        if not steps:
            raise ValueError("新目标至少需要一个计划步骤")
        encoded = json.dumps(
            [
                {"title": step.title, "behavior": step.behavior.value, "completed": step.completed}
                for step in steps
            ],
            ensure_ascii=False,
        )
        moment = _utc_iso(created_at)
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO goals(title, description, template, source, priority, status, "
                "plan_json, created_at, updated_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                (title, description, template, source, priority, GoalStatus.ACTIVE.value, encoded, moment, moment),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("目标写入后没有返回编号")
        return Goal(
            id=int(cursor.lastrowid),
            title=title,
            description=description,
            template=template,
            source=source,
            priority=float(priority),
            status=GoalStatus.ACTIVE,
            plan=steps,
            created_at=created_at.astimezone(timezone.utc),
            updated_at=created_at.astimezone(timezone.utc),
        )

    def save_goal(self, goal: Goal) -> None:
        encoded = json.dumps(
            [
                {"title": step.title, "behavior": step.behavior.value, "completed": step.completed}
                for step in goal.plan
            ],
            ensure_ascii=False,
        )
        completed_at = _utc_iso(goal.completed_at) if goal.completed_at is not None else None
        with self._connection:
            cursor = self._connection.execute(
                "UPDATE goals SET title = ?, description = ?, template = ?, source = ?, "
                "priority = ?, status = ?, plan_json = ?, updated_at = ?, completed_at = ? "
                "WHERE id = ?",
                (
                    goal.title, goal.description, goal.template, goal.source, goal.priority,
                    goal.status.value, encoded, _utc_iso(goal.updated_at), completed_at, goal.id,
                ),
            )
        if cursor.rowcount != 1:
            raise ValueError(f"要更新的目标不存在：{goal.id}")

    def load_behavior_stats(self) -> dict[Behavior, BehaviorStat]:
        rows = self._connection.execute(
            "SELECT behavior, attempts, successes, avg_reward, last_occurred_at FROM behavior_stats"
        ).fetchall()
        stats: dict[Behavior, BehaviorStat] = {}
        for row in rows:
            occurred = row["last_occurred_at"]
            stat = BehaviorStat(
                behavior=Behavior(row["behavior"]),
                attempts=int(row["attempts"]),
                successes=int(row["successes"]),
                avg_reward=float(row["avg_reward"]),
                last_occurred_at=_parse_time(occurred) if occurred is not None else None,
            )
            stats[stat.behavior] = stat
        return stats

    def save_behavior_stat(self, stat: BehaviorStat) -> None:
        occurred = _utc_iso(stat.last_occurred_at) if stat.last_occurred_at is not None else None
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO behavior_stats(behavior, attempts, successes, avg_reward, last_occurred_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(behavior) DO UPDATE SET
                    attempts = excluded.attempts,
                    successes = excluded.successes,
                    avg_reward = excluded.avg_reward,
                    last_occurred_at = excluded.last_occurred_at
                """,
                (stat.behavior.value, stat.attempts, stat.successes, stat.avg_reward, occurred),
            )

    def load_behavior_context_stats(
        self,
    ) -> dict[tuple[Behavior, str], BehaviorContextStat]:
        rows = self._connection.execute(
            "SELECT behavior, bucket, attempts, successes, avg_reward, last_occurred_at "
            "FROM behavior_context_stats"
        ).fetchall()
        result: dict[tuple[Behavior, str], BehaviorContextStat] = {}
        for row in rows:
            occurred = row["last_occurred_at"]
            stat = BehaviorContextStat(
                behavior=Behavior(row["behavior"]),
                bucket=str(row["bucket"]),
                attempts=int(row["attempts"]),
                successes=int(row["successes"]),
                avg_reward=float(row["avg_reward"]),
                last_occurred_at=_parse_time(occurred) if occurred is not None else None,
            )
            result[(stat.behavior, stat.bucket)] = stat
        return result

    def save_behavior_context_stat(self, stat: BehaviorContextStat) -> None:
        occurred = (
            _utc_iso(stat.last_occurred_at) if stat.last_occurred_at is not None else None
        )
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO behavior_context_stats(
                    behavior, bucket, attempts, successes, avg_reward, last_occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(behavior, bucket) DO UPDATE SET
                    attempts = excluded.attempts,
                    successes = excluded.successes,
                    avg_reward = excluded.avg_reward,
                    last_occurred_at = excluded.last_occurred_at
                """,
                (
                    stat.behavior.value,
                    stat.bucket,
                    stat.attempts,
                    stat.successes,
                    stat.avg_reward,
                    occurred,
                ),
            )

    def load_zone_preferences(self, hour_bucket: str) -> dict[str, ZonePreference]:
        rows = self._connection.execute(
            "SELECT zone, hour_bucket, visits, avg_reward, updated_at "
            "FROM zone_preferences WHERE hour_bucket = ?",
            (hour_bucket,),
        ).fetchall()
        result: dict[str, ZonePreference] = {}
        for row in rows:
            preference = ZonePreference(
                zone=str(row["zone"]),
                hour_bucket=str(row["hour_bucket"]),
                visits=int(row["visits"]),
                avg_reward=float(row["avg_reward"]),
                updated_at=_parse_time(row["updated_at"]),
            )
            result[preference.zone] = preference
        return result

    def save_zone_preference(self, preference: ZonePreference) -> None:
        updated = (
            _utc_iso(preference.updated_at)
            if preference.updated_at is not None
            else _utc_iso(datetime.now(timezone.utc))
        )
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO zone_preferences(zone, hour_bucket, visits, avg_reward, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(zone, hour_bucket) DO UPDATE SET
                    visits = excluded.visits,
                    avg_reward = excluded.avg_reward,
                    updated_at = excluded.updated_at
                """,
                (
                    preference.zone,
                    preference.hour_bucket,
                    preference.visits,
                    preference.avg_reward,
                    updated,
                ),
            )

    def load_active_behavior(self) -> ActiveBehavior | None:
        row = self._connection.execute(
            "SELECT behavior, label, reason, goal_id, step_index, duration_seconds, "
            "remaining_seconds, start_energy, start_curiosity, started_at, "
            "target_x, target_y, target_zone FROM autonomy_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return None
        return ActiveBehavior(
            behavior=Behavior(row["behavior"]),
            label=row["label"],
            reason=row["reason"],
            goal_id=int(row["goal_id"]) if row["goal_id"] is not None else None,
            step_index=int(row["step_index"]) if row["step_index"] is not None else None,
            duration_seconds=float(row["duration_seconds"]),
            remaining_seconds=float(row["remaining_seconds"]),
            start_energy=float(row["start_energy"]),
            start_curiosity=float(row["start_curiosity"]),
            started_at=_parse_time(row["started_at"]),
            target_x=int(row["target_x"]) if row["target_x"] is not None else None,
            target_y=int(row["target_y"]) if row["target_y"] is not None else None,
            target_zone=row["target_zone"],
        )

    def save_active_behavior(self, active: ActiveBehavior | None) -> None:
        with self._connection:
            if active is None:
                self._connection.execute("DELETE FROM autonomy_state WHERE id = 1")
                return
            self._connection.execute(
                """
                INSERT INTO autonomy_state(
                    id, behavior, label, reason, goal_id, step_index, duration_seconds,
                    remaining_seconds, start_energy, start_curiosity, started_at,
                    target_x, target_y, target_zone
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    behavior = excluded.behavior,
                    label = excluded.label,
                    reason = excluded.reason,
                    goal_id = excluded.goal_id,
                    step_index = excluded.step_index,
                    duration_seconds = excluded.duration_seconds,
                    remaining_seconds = excluded.remaining_seconds,
                    start_energy = excluded.start_energy,
                    start_curiosity = excluded.start_curiosity,
                    started_at = excluded.started_at,
                    target_x = excluded.target_x,
                    target_y = excluded.target_y,
                    target_zone = excluded.target_zone
                """,
                (
                    active.behavior.value, active.label, active.reason, active.goal_id,
                    active.step_index, active.duration_seconds, active.remaining_seconds,
                    active.start_energy, active.start_curiosity, _utc_iso(active.started_at),
                    active.target_x, active.target_y, active.target_zone,
                ),
            )

    # ------------------------------------------------------------------ 念头（意图）

    def list_intents(self) -> tuple[Intent, ...]:
        rows = self._connection.execute(
            "SELECT id, kind, label, behavior, priority, created_at, expires_at, "
            "attempts, zone FROM intents ORDER BY priority DESC, id ASC"
        ).fetchall()
        intents: list[Intent] = []
        for row in rows:
            intents.append(
                Intent(
                    id=int(row["id"]),
                    kind=IntentKind(row["kind"]),
                    label=row["label"],
                    behavior=Behavior(row["behavior"]),
                    priority=float(row["priority"]),
                    created_at=_parse_time(row["created_at"]),
                    expires_at=_parse_time(row["expires_at"]),
                    attempts=int(row["attempts"]),
                    zone=row["zone"],
                )
            )
        return tuple(intents)

    def save_intent(self, intent: Intent) -> Intent:
        with self._connection:
            if intent.id > 0:
                self._connection.execute(
                    """
                    INSERT INTO intents(
                        id, kind, label, behavior, priority, created_at, expires_at,
                        attempts, zone
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        kind = excluded.kind,
                        label = excluded.label,
                        behavior = excluded.behavior,
                        priority = excluded.priority,
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at,
                        attempts = excluded.attempts,
                        zone = excluded.zone
                    """,
                    (
                        intent.id,
                        intent.kind.value,
                        intent.label,
                        intent.behavior.value,
                        float(intent.priority),
                        _utc_iso(intent.created_at),
                        _utc_iso(intent.expires_at),
                        int(intent.attempts),
                        intent.zone,
                    ),
                )
                return intent
            cursor = self._connection.execute(
                """
                INSERT INTO intents(
                    kind, label, behavior, priority, created_at, expires_at,
                    attempts, zone
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    intent.kind.value,
                    intent.label,
                    intent.behavior.value,
                    float(intent.priority),
                    _utc_iso(intent.created_at),
                    _utc_iso(intent.expires_at),
                    int(intent.attempts),
                    intent.zone,
                ),
            )
            new_id = int(cursor.lastrowid or 0)
        return intent if new_id <= 0 else Intent(
            id=new_id,
            kind=intent.kind,
            label=intent.label,
            behavior=intent.behavior,
            priority=intent.priority,
            created_at=intent.created_at,
            expires_at=intent.expires_at,
            attempts=intent.attempts,
            zone=intent.zone,
        )

    def delete_intent(self, intent_id: int) -> bool:
        if isinstance(intent_id, bool) or not isinstance(intent_id, int) or intent_id <= 0:
            raise ValueError("intent_id 必须是正整数")
        with self._connection:
            cursor = self._connection.execute(
                "DELETE FROM intents WHERE id = ?", (intent_id,)
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------------------ 模型愿望

    def save_goal_wish(self, wish: GoalWish) -> GoalWish:
        if not isinstance(wish, GoalWish):
            raise TypeError("wish 必须是 GoalWish")
        with self._connection:
            cursor = self._connection.execute(
                """
                INSERT INTO goal_wishes(
                    title, description, template, reason, created_at, consumed_at, plan_json, project_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wish.title,
                    wish.description,
                    wish.template,
                    wish.reason,
                    _utc_iso(wish.created_at),
                    _utc_iso(wish.consumed_at) if wish.consumed_at is not None else None,
                    json.dumps(
                        [
                            {"behavior": behavior.value, "title": title}
                            for behavior, title in wish.plan
                        ],
                        ensure_ascii=False,
                    ),
                    wish.project_id,
                ),
            )
            new_id = int(cursor.lastrowid or 0)
        return GoalWish(
            id=new_id,
            title=wish.title,
            description=wish.description,
            template=wish.template,
            reason=wish.reason,
            created_at=wish.created_at,
            consumed_at=wish.consumed_at,
            plan=wish.plan,
            project_id=wish.project_id,
        )

    def latest_goal_wish(self, *, include_consumed: bool = False) -> GoalWish | None:
        where = "" if include_consumed else "WHERE consumed_at IS NULL"
        row = self._connection.execute(
            f"SELECT * FROM goal_wishes {where} ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return None if row is None else _goal_wish_from_row(row)

    def consume_goal_wish(self, wish_id: int, now: datetime) -> bool:
        if isinstance(wish_id, bool) or not isinstance(wish_id, int) or wish_id <= 0:
            raise ValueError("wish_id 必须是正整数")
        with self._connection:
            cursor = self._connection.execute(
                "UPDATE goal_wishes SET consumed_at = ? "
                "WHERE id = ? AND consumed_at IS NULL",
                (_utc_iso(now), wish_id),
            )
        return cursor.rowcount > 0

    def list_goal_wishes(self, *, limit: int = 10) -> tuple[GoalWish, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit 必须是 1 到 100 的整数")
        rows = self._connection.execute(
            "SELECT * FROM goal_wishes ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return tuple(_goal_wish_from_row(row) for row in rows)


def _event_from_row(row: sqlite3.Row) -> ActivityLogEntry:
    """活动日志行转领域对象；三处日志查询共用同一套字段校验。"""

    raw_metadata = decode_json(row["metadata_json"], "metadata_json")
    if not isinstance(raw_metadata, dict):
        raise ValueError("数据库中的活动元数据必须是对象")
    return ActivityLogEntry(
        id=int(row["id"]),
        occurred_at=_parse_time(row["occurred_at"]),
        kind=row["kind"],
        message=row["message"],
        activity=Activity(row["activity"]),
        metadata=raw_metadata,
    )


def _goal_wish_from_row(row: sqlite3.Row) -> GoalWish:
    raw_plan = decode_json(row["plan_json"] or "[]", "plan_json")
    plan: list[tuple[Behavior, str]] = []
    if isinstance(raw_plan, list):
        for item in raw_plan:
            if not isinstance(item, Mapping):
                continue
            try:
                plan.append((Behavior(str(item["behavior"])), str(item["title"])))
            except (KeyError, TypeError, ValueError):
                continue
    return GoalWish(
        id=int(row["id"]),
        title=row["title"],
        description=row["description"],
        template=row["template"],
        reason=row["reason"],
        created_at=_parse_time(row["created_at"]),
        consumed_at=(
            _parse_time(row["consumed_at"]) if row["consumed_at"] is not None else None
        ),
        plan=tuple(plan),
        project_id=(
            int(row["project_id"])
            if "project_id" in row.keys() and row["project_id"] is not None
            else 0
        ),
    )


def _self_day_from_row(row: sqlite3.Row) -> SelfDay:
    raw_highlights = decode_json(row["highlights_json"], "highlights_json")
    if not isinstance(raw_highlights, list) or any(
        not isinstance(item, str) for item in raw_highlights
    ):
        raise ValueError("数据库中的自述要点必须是字符串数组")
    return SelfDay(
        day=date.fromisoformat(row["day"]),
        summary=row["summary"],
        mood=row["mood"],
        highlights=tuple(raw_highlights),
        behavior_count=int(row["behavior_count"]),
        goal_completed=int(row["goal_completed"]),
        created_at=_parse_time(row["created_at"]),
    )
