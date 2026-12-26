"""跨层接口。业务层只依赖这些行为，不依赖具体数据库或界面实现。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Protocol

from project_pet.domain.models import ActivityLogEntry, InternalState, SelfDay
from project_pet.environment.activity import ActivitySession
from project_pet.autonomy.models import (
    ActiveBehavior,
    Behavior,
    BehaviorContextStat,
    BehaviorStat,
    Goal,
    GoalStatus,
    Intent,
    PlanStep,
    ZonePreference,
)
from project_pet.cognition.models import (
    ChatMessage,
    MessageKind,
    MessageRole,
    ProactiveState,
    UsageRecord,
    UsageTotals,
)
from project_pet.memory.models import (
    Memory,
    MemoryCursors,
    MemoryDeletionSchedule,
    MemoryDraft,
    MemoryKind,
    MemoryRetentionPolicy,
    MemoryStatus,
)


class StateStore(Protocol):
    def load_state(self) -> InternalState | None: ...

    def save_state(self, state: InternalState) -> None: ...

    def append_event(
        self,
        *,
        occurred_at: datetime,
        kind: str,
        message: str,
        activity: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> ActivityLogEntry: ...

    def recent_events(self, limit: int = 5) -> tuple[ActivityLogEntry, ...]: ...

    def recent_events_by_kinds(
        self, kinds: Sequence[str], limit: int = 80
    ) -> tuple[ActivityLogEntry, ...]: ...

    def rollup_events_before(self, cutoff: datetime, *, now: datetime) -> int: ...

    def archived_totals(self) -> tuple[int, int]: ...

    def events_between(
        self, start: datetime, end: datetime, *, limit: int = 2000
    ) -> tuple[ActivityLogEntry, ...]: ...

    def load_self_day(self, day: date) -> SelfDay | None: ...

    def save_self_day(self, day: SelfDay) -> SelfDay: ...

    def recent_self_days(self, limit: int = 7) -> tuple[SelfDay, ...]: ...

    def load_window_position(self) -> tuple[int, int] | None: ...

    def save_window_position(
        self, x: int, y: int, updated_at: datetime
    ) -> None: ...

    def close(self) -> None: ...


class AutonomyStore(Protocol):
    def list_goals(
        self, *, status: GoalStatus | None = None, limit: int = 50
    ) -> tuple[Goal, ...]: ...

    def load_active_goal(self) -> Goal | None: ...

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
    ) -> Goal: ...

    def save_goal(self, goal: Goal) -> None: ...

    def load_behavior_stats(self) -> dict[Behavior, BehaviorStat]: ...

    def save_behavior_stat(self, stat: BehaviorStat) -> None: ...

    def load_behavior_context_stats(
        self,
    ) -> dict[tuple[Behavior, str], BehaviorContextStat]: ...

    def save_behavior_context_stat(self, stat: BehaviorContextStat) -> None: ...

    def load_zone_preferences(self, hour_bucket: str) -> dict[str, ZonePreference]: ...

    def save_zone_preference(self, preference: ZonePreference) -> None: ...

    def load_active_behavior(self) -> ActiveBehavior | None: ...

    def save_active_behavior(self, active: ActiveBehavior | None) -> None: ...

    def list_intents(self) -> tuple[Intent, ...]: ...

    def save_intent(self, intent: Intent) -> Intent: ...

    def delete_intent(self, intent_id: int) -> bool: ...


class MemoryStore(Protocol):
    def insert_draft(
        self, draft: MemoryDraft, *, created_at: datetime, updated_at: datetime
    ) -> Memory: ...

    def get_memory(self, memory_id: int) -> Memory | None: ...

    def find_active_by_key(self, memory_key: str) -> Memory | None: ...

    def update_memory(self, memory: Memory) -> None: ...

    def supersede_with_new(self, old_id: int, draft: MemoryDraft, *, now: datetime) -> Memory: ...

    def list_memories(
        self, *, status: MemoryStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[Memory, ...]: ...

    def count_memories(self, status: MemoryStatus | None = None) -> int: ...

    def counts_by_kind(self) -> dict[MemoryKind, int]: ...

    def search_active_candidates(self, query: str, *, limit: int = 200) -> tuple[Memory, ...]: ...

    def mark_accessed(self, memory_id: int, *, now: datetime) -> None: ...

    def delete_memory(self, memory_id: int) -> bool: ...

    def save_deletion_schedule(
        self,
        memory_id: int,
        delete_after: datetime,
        *,
        created_at: datetime,
    ) -> MemoryDeletionSchedule: ...

    def get_deletion_schedule(self, memory_id: int) -> MemoryDeletionSchedule | None: ...

    def delete_deletion_schedule(self, memory_id: int) -> bool: ...

    def list_deletion_schedules(
        self, *, due_before: datetime | None = None, limit: int = 200
    ) -> tuple[MemoryDeletionSchedule, ...]: ...

    def get_retention_policy(self) -> MemoryRetentionPolicy: ...

    def save_retention_policy(
        self, policy: MemoryRetentionPolicy, *, now: datetime
    ) -> MemoryRetentionPolicy: ...

    def list_memories_updated_before(
        self, before: datetime, *, kind: MemoryKind, limit: int = 200
    ) -> tuple[Memory, ...]: ...

    def load_cursors(self) -> MemoryCursors: ...

    def save_cursors(self, cursors: MemoryCursors) -> None: ...


class CognitionStore(Protocol):
    """对话、用量账本与主动交流状态；由 SQLite 仓储实现。"""

    def append_message(
        self,
        *,
        role: MessageRole,
        kind: MessageKind,
        content: str,
        created_at: datetime,
        provider: str | None = None,
        model: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        conversation_id: int = 1,
    ) -> ChatMessage: ...

    def list_messages(
        self, *, limit: int = 100, conversation_id: int = 1
    ) -> tuple[ChatMessage, ...]: ...

    def append_usage(
        self,
        *,
        occurred_at: datetime,
        role: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        success: bool,
        failure_kind: str | None,
        latency_ms: float,
    ) -> int: ...

    def usage_between(
        self,
        start: datetime,
        end: datetime,
        *,
        role: str | None = None,
        provider: str | None = None,
    ) -> UsageTotals: ...

    def list_usage(
        self,
        start: datetime,
        end: datetime,
        *,
        limit: int = 10_000,
    ) -> tuple[UsageRecord, ...]: ...

    def load_proactive_state(self) -> ProactiveState: ...

    def save_proactive_state(self, state: ProactiveState) -> None: ...


class UserActivityStore(Protocol):
    """用户活动会话的只读/追加存储；不保存原始窗口标题。"""

    def append_session(self, session: ActivitySession) -> int: ...

    def recent_sessions(self, *, limit: int = 20) -> tuple[ActivitySession, ...]: ...

    def sessions_between(
        self, start: datetime, end: datetime, *, limit: int = 500
    ) -> tuple[ActivitySession, ...]: ...

    def totals_by_kind(self, start: datetime, end: datetime) -> dict[str, float]: ...

    def top_apps_for(
        self, kind: str, start: datetime, end: datetime, *, limit: int = 1
    ) -> tuple[str, ...]: ...

    def prune_before(self, cutoff: datetime) -> int: ...

    def count_sessions(self) -> int: ...
