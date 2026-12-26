"""长期记忆、来源、检索结果和有限工作上下文的领域模型。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from project_pet.domain.models import ActivityLogEntry
from project_pet.domain.validation import ensure_aware, optional_aware

MAX_CONTEXT_MEMORIES = 5


class MemoryKind(StrEnum):
    EPISODE = "episode"
    ACTIVITY_SUMMARY = "activity_summary"
    PREFERENCE = "preference"
    FACT = "fact"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"


MEMORY_KIND_LABELS: dict[str, str] = {
    MemoryKind.EPISODE.value: "目标经历",
    MemoryKind.ACTIVITY_SUMMARY.value: "阶段纪要",
    MemoryKind.PREFERENCE.value: "偏好",
    MemoryKind.FACT.value: "事实",
}

MEMORY_SOURCE_LABELS: dict[str, str] = {
    "self": "本机经历",
    "user": "用户表达",
    "system": "系统整理",
}


def _probability(value: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} 必须是数字")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{label} 必须在 0 到 1 之间")
    return number


def _optional_text(value: str | None, label: str) -> None:
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError(f"{label} 必须是非空字符串或 None")


def _event_ids(value: tuple[int, ...]) -> None:
    if not isinstance(value, tuple) or any(
        isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in value
    ):
        raise TypeError("source_event_ids 必须是正整数元组")
    if len(set(value)) != len(value):
        raise ValueError("source_event_ids 不能包含重复事件")


def _bipolar(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} 必须是数字")
    if not math.isfinite(float(value)) or not -1.0 <= float(value) <= 1.0:
        raise ValueError(f"{label} 必须是 -1 到 1 之间的有限数字")


@dataclass(frozen=True)
class MemoryDraft:
    """准备写入长期记忆的候选；由 MemoryService 完成去重、强化或替代。"""

    kind: MemoryKind
    content: str
    memory_key: str
    topic: str | None = None
    subject: str | None = None
    stance: str | None = None
    importance: float = 0.5
    confidence: float = 0.8
    source: str = "self"
    source_detail: str | None = None
    source_event_ids: tuple[int, ...] = ()
    valence: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.kind, MemoryKind):
            raise TypeError("kind 必须是 MemoryKind")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("记忆内容不能为空")
        if len(self.content.strip()) > 4000:
            raise ValueError("单条记忆内容不能超过 4000 个字符")
        if not isinstance(self.memory_key, str) or not self.memory_key.strip():
            raise ValueError("memory_key 不能为空")
        for label, value in (("topic", self.topic), ("subject", self.subject), ("stance", self.stance)):
            _optional_text(value, label)
        _probability(self.importance, "importance")
        _probability(self.confidence, "confidence")
        if self.source not in MEMORY_SOURCE_LABELS:
            raise ValueError("source 只能是 self、user 或 system")
        _optional_text(self.source_detail, "source_detail")
        if self.source_detail is not None and len(self.source_detail) > 80:
            raise ValueError("source_detail 不能超过 80 个字符")
        _event_ids(self.source_event_ids)
        _bipolar(self.valence, "valence")


@dataclass(frozen=True)
class Memory:
    """长期记忆；替代关系与来源事件号使更新可追溯。"""

    id: int
    kind: MemoryKind
    content: str
    memory_key: str
    topic: str | None
    subject: str | None
    stance: str | None
    importance: float
    confidence: float
    source: str
    source_event_ids: tuple[int, ...]
    created_at: datetime
    updated_at: datetime
    last_accessed_at: datetime | None
    access_count: int
    occurrence_count: int
    status: MemoryStatus
    superseded_by: int | None
    supersedes_id: int | None
    valence: float = 0.0
    source_detail: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id <= 0:
            raise ValueError("记忆 id 必须是正整数")
        if not isinstance(self.kind, MemoryKind):
            raise TypeError("kind 必须是 MemoryKind")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("记忆内容不能为空")
        if not isinstance(self.memory_key, str) or not self.memory_key.strip():
            raise ValueError("memory_key 不能为空")
        for label, value in (("topic", self.topic), ("subject", self.subject), ("stance", self.stance)):
            _optional_text(value, label)
        _probability(self.importance, "importance")
        _probability(self.confidence, "confidence")
        if self.source not in MEMORY_SOURCE_LABELS:
            raise ValueError("source 只能是 self、user 或 system")
        _optional_text(self.source_detail, "source_detail")
        if self.source_detail is not None and len(self.source_detail) > 80:
            raise ValueError("source_detail 不能超过 80 个字符")
        _event_ids(self.source_event_ids)
        ensure_aware(self.created_at, "created_at")
        ensure_aware(self.updated_at, "updated_at")
        optional_aware(self.last_accessed_at, "last_accessed_at")
        for label, value in (
            ("access_count", self.access_count),
            ("occurrence_count", self.occurrence_count),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        if self.occurrence_count < 1:
            raise ValueError("occurrence_count 至少为 1")
        if not isinstance(self.status, MemoryStatus):
            raise TypeError("status 必须是 MemoryStatus")
        for label, value in (
            ("superseded_by", self.superseded_by),
            ("supersedes_id", self.supersedes_id),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
            ):
                raise ValueError(f"{label} 必须是正整数或 None")
        if self.status is MemoryStatus.ACTIVE and self.superseded_by is not None:
            raise ValueError("生效中的记忆不能有 superseded_by")
        if self.supersedes_id == self.id or self.superseded_by == self.id:
            raise ValueError("记忆不能替代自己")
        _bipolar(self.valence, "valence")

@dataclass(frozen=True)
class MemoryDeletionSchedule:
    """一条长期记忆的持久化定时删除计划；每条约有且仅有一个计划。"""

    memory_id: int
    delete_after: datetime
    created_at: datetime

    def __post_init__(self) -> None:
        if (
            isinstance(self.memory_id, bool)
            or not isinstance(self.memory_id, int)
            or self.memory_id <= 0
        ):
            raise ValueError("定时删除的 memory_id 必须是正整数")
        ensure_aware(self.delete_after, "delete_after")
        ensure_aware(self.created_at, "created_at")


@dataclass(frozen=True)
class MemoryRetentionPolicy:
    """全局按类型保留天数；0 表示该类型永不按保留期删除，启用时至少一类 > 0。"""

    enabled: bool = False
    episode_days: int = 0
    activity_summary_days: int = 0
    preference_days: int = 0
    fact_days: int = 0
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled 必须是布尔值")
        values = {
            "episode_days": self.episode_days,
            "activity_summary_days": self.activity_summary_days,
            "preference_days": self.preference_days,
            "fact_days": self.fact_days,
        }
        for label, value in values.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= 36_500
            ):
                raise ValueError(f"{label} 必须是 0 到 36500 的整数（0 表示永不按保留期删除）")
        if self.enabled and not any(values.values()):
            raise ValueError("启用记忆保留策略时至少给一个类型设置大于 0 的天数")
        optional_aware(self.updated_at, "updated_at")

    def days_for(self, kind: MemoryKind) -> int:
        if not isinstance(kind, MemoryKind):
            raise TypeError("kind 必须是 MemoryKind")
        return {
            MemoryKind.EPISODE: self.episode_days,
            MemoryKind.ACTIVITY_SUMMARY: self.activity_summary_days,
            MemoryKind.PREFERENCE: self.preference_days,
            MemoryKind.FACT: self.fact_days,
        }[kind]


@dataclass(frozen=True)
class MemoryHit:
    memory: Memory
    score: float
    lexical: float
    importance: float
    recency: float
    context: float


@dataclass(frozen=True)
class WorkingContext:
    """每次认知任务临时组装的小上下文；长期记忆与近期事件都有上限。"""

    query: str
    memories: tuple[MemoryHit, ...]
    recent_events: tuple[ActivityLogEntry, ...]
    current_goal: str | None
    captured_at: datetime

    def __post_init__(self) -> None:
        if len(self.memories) > MAX_CONTEXT_MEMORIES:
            raise ValueError(f"工作上下文最多包含 {MAX_CONTEXT_MEMORIES} 条长期记忆")
        if len(self.recent_events) > 20:
            raise ValueError("工作上下文最多包含 20 条近期事件")
        ensure_aware(self.captured_at, "captured_at")


@dataclass(frozen=True)
class MemoryOverview:
    active_count: int
    superseded_count: int
    counts_by_kind: tuple[tuple[MemoryKind, int], ...]
    last_consolidated_event_id: int
    last_run_at: datetime | None


@dataclass(frozen=True)
class ConsolidationResult:
    goals_extracted: int = 0
    summaries_created: int = 0
    duplicates: int = 0
    events_scanned: int = 0
    goal_cursor: int = 0
    summary_cursor: int = 0

    @property
    def changed(self) -> bool:
        return self.goals_extracted > 0 or self.summaries_created > 0


@dataclass(frozen=True)
class MemoryCursors:
    goal_cursor: int = 0
    summary_cursor: int = 0
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        for label, value in (
            ("goal_cursor", self.goal_cursor),
            ("summary_cursor", self.summary_cursor),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        optional_aware(self.updated_at, "updated_at")
