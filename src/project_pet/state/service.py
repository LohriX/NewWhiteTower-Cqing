"""把状态规则、时钟和持久化组合成可测试的状态服务。"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any

from project_pet.domain.models import (
    ACTIVITY_LABELS,
    Activity,
    ActivityLogEntry,
    InternalState,
    SelfDay,
    describe_state,
)
from project_pet.domain.ports import StateStore
from project_pet.state.rules import DEFAULT_DYNAMICS, StateDynamics, advance_state


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PetStateService:
    """拥有当前状态快照、暂停标志与最近经历。

    - 启动时只恢复已保存快照，不补算应用关闭期间的时间。
    - 运行中的 tick 推进内存状态；flush 才写入内存中的最新快照。
    - 暂停期间不累计时间；恢复时把时钟锚点移到当前时刻。
    """

    def __init__(
        self,
        store: StateStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        dynamics: StateDynamics = DEFAULT_DYNAMICS,
        recent_limit: int = 5,
    ) -> None:
        if isinstance(recent_limit, bool) or not isinstance(recent_limit, int) or recent_limit <= 0:
            raise ValueError("recent_limit 必须是大于 0 的整数")
        self._store = store
        self._clock = clock
        self._dynamics = dynamics
        self._recent_limit = recent_limit
        self._state: InternalState | None = None
        self._started = False
        self._paused = False
        self._dirty = False
        self._recent: tuple[ActivityLogEntry, ...] = ()
        self._window_position: tuple[int, int] | None = None

    @property
    def is_started(self) -> bool:
        return self._started

    @property
    def current(self) -> InternalState:
        if not self._started or self._state is None:
            raise RuntimeError("状态服务尚未启动")
        return self._state

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def dirty(self) -> bool:
        return self._dirty

    @property
    def recent_experiences(self) -> tuple[ActivityLogEntry, ...]:
        return self._recent

    @property
    def window_position(self) -> tuple[int, int] | None:
        return self._window_position

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _record(
        self, kind: str, message: str, metadata: Mapping[str, Any] | None = None
    ) -> ActivityLogEntry:
        state = self.current
        entry = self._store.append_event(
            occurred_at=self._now(),
            kind=kind,
            message=message,
            activity=state.activity.value,
            metadata=metadata,
        )
        self._recent = (entry, *self._recent)[: self._recent_limit]
        return entry

    def start(self) -> InternalState:
        if self._started:
            return self.current
        now = self._now()
        loaded = self._store.load_state()
        if loaded is None:
            state = InternalState(updated_at=now)
            self._store.save_state(state)
            self._state = state
        else:
            # 应用关闭期间不补算精力/好奇心；只把演化时钟重新锚定到启动时刻。
            state = replace(loaded, updated_at=now)
            self._state = state
            self._store.save_state(state)
        self._dirty = False
        self._paused = False
        self._started = True
        self._window_position = self._store.load_window_position()
        self._recent = tuple(self._store.recent_events(self._recent_limit))
        if loaded is None:
            self._record(
                "state_initialized",
                "第一次启动：初始化内部状态",
                {"energy": state.energy, "curiosity": state.curiosity},
            )
        self._record(
            "app_started",
            f"启动并恢复状态：{describe_state(state)}",
            {"revision": state.revision, "restored": loaded is not None},
        )
        return state

    def tick(self, now: datetime | None = None) -> InternalState:
        state = self.current
        if self._paused:
            return state
        moment = self._now(now)
        elapsed = (moment - state.updated_at).total_seconds()
        if elapsed <= 0:
            return state
        updated = advance_state(
            state, elapsed, now=moment, dynamics=self._dynamics
        )
        self._state = updated
        self._dirty = True
        return updated

    def flush(self) -> bool:
        state = self.current
        if not self._dirty:
            return False
        self._store.save_state(state)
        self._dirty = False
        return True

    def set_activity(
        self,
        activity: Activity,
        *,
        reason: str = "手动预览",
        source: str = "manual",
        metadata: Mapping[str, Any] | None = None,
        record_kind: str | None = "behavior_started",
        force_record: bool = False,
    ) -> InternalState:
        """切换显示活动。

        ``record_kind`` 控制自主切换时写入的事件类型：默认记一条
        ``behavior_started``；传 ``None`` 表示这次只是内部显示变化（例如进入
        "正在考虑"），不产生"开始行为"的事件，避免污染决策历史。
        ``force_record`` 用于"显示活动没变、但确实是新开始了一个行为"的情况
        （例如考虑结束后接着做同样是"思考"的活动），保证决策历史不丢一条。
        """

        if not isinstance(activity, Activity):
            raise TypeError("activity 必须是 Activity")
        if source not in {"manual", "autonomy"}:
            raise ValueError("source 只能是 manual 或 autonomy")
        state = self.current
        moment = self._now()
        resumed_from_pause = False
        if self._paused:
            if source == "autonomy":
                raise RuntimeError("暂停期间不能由自主引擎切换活动")
            self._paused = False
            resumed_from_pause = True
            state = replace(state, updated_at=moment)
            self._state = state
            self._record("resumed", "继续动画与状态时间（切换活动时自动恢复）")
        else:
            elapsed = (moment - state.updated_at).total_seconds()
            if elapsed > 0:
                state = advance_state(
                    state, elapsed, now=moment, dynamics=self._dynamics
                )
                self._state = state
        previous = state.activity
        if activity is previous:
            if source == "autonomy" and record_kind is not None and force_record:
                forced_metadata = dict(metadata or {})
                forced_metadata.update(
                    {
                        "from": previous.value,
                        "to": activity.value,
                        "reason": reason,
                        "source": "autonomy",
                        "same_activity": True,
                    }
                )
                self._record(
                    record_kind,
                    f"开始自主行为：{ACTIVITY_LABELS[activity.value]}（{reason}）",
                    forced_metadata,
                )
            if resumed_from_pause:
                self._store.save_state(self._state)
                self._dirty = False
            else:
                self.flush()
            return state
        updated = replace(
            state, activity=activity, updated_at=moment, revision=state.revision + 1
        )
        self._state = updated
        self._store.save_state(updated)
        self._dirty = False
        if source == "autonomy":
            event_metadata = dict(metadata or {})
            event_metadata.update(
                {
                    "from": previous.value,
                    "to": activity.value,
                    "reason": reason,
                    "source": "autonomy",
                }
            )
            if record_kind is not None:
                self._record(
                    record_kind,
                    f"开始自主行为：{ACTIVITY_LABELS[activity.value]}（{reason}）",
                    event_metadata,
                )
        else:
            self._record(
                "activity_changed",
                f"手动切换活动：{ACTIVITY_LABELS[previous.value]} → "
                f"{ACTIVITY_LABELS[activity.value]}（{reason}）",
                {"from": previous.value, "to": activity.value, "reason": reason},
            )
        return updated

    def set_goal_context(
        self, current_goal: str | None, plan: tuple[str, ...]
    ) -> InternalState:
        """由应用层/自主层同步当前目标与剩余计划，不把它当作手动活动。"""

        state = self.current
        if current_goal == state.current_goal and plan == state.plan:
            return state
        moment = self._now()
        updated = replace(
            state,
            current_goal=current_goal,
            plan=tuple(plan),
            updated_at=moment,
            revision=state.revision + 1,
        )
        self._store.save_state(updated)
        self._state = updated
        self._dirty = False
        return updated

    def apply_experience(
        self,
        *,
        energy_delta: float = 0.0,
        curiosity_delta: float = 0.0,
        interest_deltas: Mapping[str, float] | None = None,
        social_delta: float = 0.0,
        focus_delta: float = 0.0,
        mood_delta: float = 0.0,
    ) -> InternalState:
        """把完成行为带来的满足/兴趣变化写入快照；所有值都有界。"""

        for label, value in (
            ("energy_delta", energy_delta),
            ("curiosity_delta", curiosity_delta),
            ("social_delta", social_delta),
            ("focus_delta", focus_delta),
            ("mood_delta", mood_delta),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{label} 必须是数字")
            if not math.isfinite(value):
                raise ValueError(f"{label} 必须是有限数字")
        state = self.current
        moment = self._now()
        energy = round(min(100.0, max(0.0, state.energy + float(energy_delta))), 4)
        curiosity = round(min(100.0, max(0.0, state.curiosity + float(curiosity_delta))), 4)
        social = round(min(100.0, max(0.0, state.social + float(social_delta))), 4)
        focus = round(min(100.0, max(0.0, state.focus + float(focus_delta))), 4)
        mood_pressure = round(
            min(1.0, max(-1.0, state.mood_pressure + float(mood_delta))), 4
        )
        existing = dict(state.interests)
        changed = (
            energy != state.energy
            or curiosity != state.curiosity
            or social != state.social
            or focus != state.focus
            or mood_pressure != state.mood_pressure
        )
        for name, delta in (interest_deltas or {}).items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("兴趣名称不能为空")
            if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not math.isfinite(delta):
                raise ValueError("兴趣变化必须是有限数字")
            before = existing.get(name, 0.5)
            after = round(min(1.0, max(0.0, before + float(delta))), 4)
            if after != before:
                existing[name] = after
                changed = True
        if not changed:
            return state
        ordered = tuple((name, existing[name]) for name in dict(state.interests))
        for name, affinity in existing.items():
            if name not in dict(state.interests):
                ordered += ((name, affinity),)
        updated = replace(
            state,
            energy=energy,
            curiosity=curiosity,
            social=social,
            focus=focus,
            mood_pressure=mood_pressure,
            interests=ordered,
            updated_at=moment,
            revision=state.revision + 1,
        )
        self._store.save_state(updated)
        self._state = updated
        self._dirty = False
        return updated

    def recent_history(self, limit: int = 30) -> tuple[ActivityLogEntry, ...]:
        self.current
        return tuple(self._store.recent_events(limit))

    def recent_events_by_kinds(
        self, kinds: Sequence[str], limit: int = 80
    ) -> tuple[ActivityLogEntry, ...]:
        """按类型取最近日志；旧假仓储没有按类型查询时退回近期日志过滤。"""

        self.current
        loader = getattr(self._store, "recent_events_by_kinds", None)
        if callable(loader):
            return tuple(loader(kinds, limit=limit))
        return tuple(
            event for event in self._store.recent_events(500) if event.kind in kinds
        )[:limit]

    def events_after(self, after_id: int, *, limit: int = 500) -> tuple[ActivityLogEntry, ...]:
        """按编号从旧到新读取日志，供长期记忆提炼；不会改变当前状态。"""

        self.current
        return tuple(self._store.events_after(after_id, limit=limit))

    def events_between(
        self, start: datetime, end: datetime, *, limit: int = 2000
    ) -> tuple[ActivityLogEntry, ...]:
        """读取一个时间段内的原始日志，供每日自述统计；不会改变当前状态。"""

        self.current
        return tuple(self._store.events_between(start, end, limit=limit))

    def load_self_day(self, day: date) -> SelfDay | None:
        """读取某一天的自述；没有写过返回 None。"""

        self.current
        return self._store.load_self_day(day)

    def save_self_day(self, day: SelfDay) -> SelfDay:
        """写入一天的自述；同一天重复写入会覆盖。"""

        self.current
        return self._store.save_self_day(day)

    def recent_self_days(self, limit: int = 7) -> tuple[SelfDay, ...]:
        """按日期倒序取最近几天的自述。"""

        self.current
        return tuple(self._store.recent_self_days(limit))

    def archive_events_before(
        self, cutoff: datetime, *, now: datetime | None = None
    ) -> int:
        """把早于 cutoff 的原始日志折叠成（日, 类型）计数并删除原文，返回删除条数。"""

        self.current
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("cutoff 必须带时区")
        return int(self._store.rollup_events_before(cutoff, now=self._now(now)))

    def archived_log_totals(self) -> tuple[int, int]:
        """返回（已归档条数, 已归档天数）。"""

        self.current
        return self._store.archived_totals()

    def toggle_pause(self, now: datetime | None = None) -> bool:
        state = self.current
        moment = self._now(now)
        if not self._paused:
            self.tick(moment)
            self.flush()
            self._paused = True
            self._record("paused", "已暂停动画与状态时间")
        else:
            self._state = replace(state, updated_at=moment)
            self._paused = False
            self._store.save_state(self._state)
            self._dirty = False
            self._record("resumed", "已继续动画与状态时间")
        return self._paused

    def save_window_position(
        self, x: int, y: int, *, record: bool = True
    ) -> None:
        if (
            isinstance(x, bool)
            or isinstance(y, bool)
            or not isinstance(x, int)
            or not isinstance(y, int)
        ):
            raise TypeError("窗口坐标必须是整数")
        self.current
        self._store.save_window_position(x, y, self._now())
        self._window_position = (x, y)
        if record:
            self._record("pet_moved", f"宠物移动到 ({x}, {y})", {"x": x, "y": y})

    def record_event(
        self, kind: str, message: str, metadata: Mapping[str, Any] | None = None
    ) -> ActivityLogEntry:
        self.current
        return self._record(kind, message, metadata)

    def close(self) -> None:
        if not self._started:
            return
        self.flush()
        self._started = False
        self._paused = False
        self._store.close()
