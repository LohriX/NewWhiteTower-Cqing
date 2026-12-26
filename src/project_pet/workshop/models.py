"""生活工坊的领域模型：兴趣线索、活动、作品与房间收藏。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Mapping

from project_pet.domain.validation import ensure_aware, optional_aware


class ThreadStage(StrEnum):
    """一条兴趣线索当前走到哪一步。"""

    CURIOUS = "curious"
    QUESTIONING = "questioning"
    EXPLORING = "exploring"
    MAKING = "making"
    REVISITING = "revisiting"
    RESTING = "resting"
    COMPLETED = "completed"


THREAD_STAGE_LABELS: dict[str, str] = {
    ThreadStage.CURIOUS.value: "刚发现",
    ThreadStage.QUESTIONING.value: "冒出问题",
    ThreadStage.EXPLORING.value: "正在研究",
    ThreadStage.MAKING.value: "做成作品",
    ThreadStage.REVISITING.value: "回头重访",
    ThreadStage.RESTING.value: "暂时放一放",
    ThreadStage.COMPLETED.value: "这一阶段完成",
}


class ThreadStatus(StrEnum):
    ACTIVE = "active"
    RESTING = "resting"
    COMPLETED = "completed"


THREAD_STATUS_LABELS: dict[str, str] = {
    ThreadStatus.ACTIVE.value: "进行中",
    ThreadStatus.RESTING.value: "歇一歇",
    ThreadStatus.COMPLETED.value: "已完成",
}


class WorkshopKind(StrEnum):
    """一次工坊活动属于哪类生活。"""

    PLAY = "play"
    CREATE = "create"
    STUDY = "study"
    EXPERIMENT = "experiment"
    TIDY = "tidy"
    REVISIT = "revisit"
    WEB_NOTE = "web_note"


WORKSHOP_KIND_LABELS: dict[str, str] = {
    WorkshopKind.PLAY.value: "自己玩",
    WorkshopKind.CREATE.value: "做点东西",
    WorkshopKind.STUDY.value: "研究笔记",
    WorkshopKind.EXPERIMENT.value: "小实验",
    WorkshopKind.TIDY.value: "整理小窝",
    WorkshopKind.REVISIT.value: "回头看看",
    WorkshopKind.WEB_NOTE.value: "网上见闻",
}


class ArtifactKind(StrEnum):
    PIXEL_ART = "pixel_art"
    POEM = "poem"
    STORY = "story"
    KNOWLEDGE_CARD = "knowledge_card"
    CHARACTER = "character"
    MELODY = "melody"
    GAME_RECORD = "game_record"
    EXPERIMENT_REPORT = "experiment_report"
    RESEARCH_NOTE = "research_note"
    REVISIT_NOTE = "revisit_note"


ARTIFACT_KIND_LABELS: dict[str, str] = {
    ArtifactKind.PIXEL_ART.value: "像素画",
    ArtifactKind.POEM.value: "小诗",
    ArtifactKind.STORY.value: "小故事",
    ArtifactKind.KNOWLEDGE_CARD.value: "知识卡",
    ArtifactKind.CHARACTER.value: "角色设定",
    ArtifactKind.MELODY.value: "旋律草稿",
    ArtifactKind.GAME_RECORD.value: "游戏记录",
    ArtifactKind.EXPERIMENT_REPORT.value: "实验报告",
    ArtifactKind.RESEARCH_NOTE.value: "研究笔记",
    ArtifactKind.REVISIT_NOTE.value: "重访笔记",
}


class RoomSlot(StrEnum):
    WALL = "wall"
    SHELF = "shelf"
    DESK = "desk"
    FLOOR = "floor"
    WINDOW = "window"


ROOM_SLOT_LABELS: dict[str, str] = {
    RoomSlot.WALL.value: "墙上",
    RoomSlot.SHELF.value: "书架",
    RoomSlot.DESK.value: "书桌",
    RoomSlot.FLOOR.value: "地板",
    RoomSlot.WINDOW.value: "窗台",
}


def _text(value: object, label: str, *, maximum: int = 4000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 不能为空")
    cleaned = value.strip()
    if len(cleaned) > maximum:
        raise ValueError(f"{label} 不能超过 {maximum} 个字符")
    return cleaned


def _optional_text(value: object, label: str, *, maximum: int = 4000) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{label} 必须是字符串或 None")
    cleaned = value.strip()
    if len(cleaned) > maximum:
        raise ValueError(f"{label} 不能超过 {maximum} 个字符")
    return cleaned or None


def _probability(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} 必须是 0 到 1 之间的数字")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{label} 必须是 0 到 1 之间的数字")
    return round(number, 6)


def _non_negative_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 必须是大于等于 0 的整数")
    return value


def _aware(value: datetime, label: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{label} 必须是 datetime")
    ensure_aware(value, label)


@dataclass(frozen=True)
class InterestThread:
    """一条会持续发展的兴趣线索，而不是一次性的搜索关键词。"""

    title: str
    category: str
    question: str
    id: int = 0
    stage: ThreadStage = ThreadStage.CURIOUS
    status: ThreadStatus = ThreadStatus.ACTIVE
    notes: tuple[str, ...] = ()
    next_question: str = ""
    curiosity: float = 0.65
    familiarity: float = 0.08
    boredom: float = 0.04
    explorations: int = 0
    artifacts: int = 0
    revisits: int = 0
    origin: str = "seed"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_explored_at: datetime | None = None
    last_web_at: datetime | None = None
    revisit_after: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", _text(self.title, "兴趣标题", maximum=80))
        object.__setattr__(self, "category", _text(self.category, "兴趣类别", maximum=40))
        object.__setattr__(self, "question", _text(self.question, "兴趣问题", maximum=240))
        object.__setattr__(self, "next_question", _optional_text(self.next_question, "下一个问题", maximum=240) or "")
        object.__setattr__(self, "origin", _text(self.origin, "兴趣来源", maximum=40))
        _non_negative_int(self.id, "兴趣编号")
        if not isinstance(self.stage, ThreadStage):
            raise TypeError("stage 必须是 ThreadStage")
        if not isinstance(self.status, ThreadStatus):
            raise TypeError("status 必须是 ThreadStatus")
        if not isinstance(self.notes, tuple):
            raise TypeError("notes 必须是字符串元组")
        cleaned_notes = tuple(_text(note, "兴趣笔记", maximum=600) for note in self.notes)
        if len(cleaned_notes) > 60:
            raise ValueError("一条兴趣线索最多保留 60 条笔记")
        object.__setattr__(self, "notes", cleaned_notes)
        object.__setattr__(self, "curiosity", _probability(self.curiosity, "curiosity"))
        object.__setattr__(self, "familiarity", _probability(self.familiarity, "familiarity"))
        object.__setattr__(self, "boredom", _probability(self.boredom, "boredom"))
        _non_negative_int(self.explorations, "explorations")
        _non_negative_int(self.artifacts, "artifacts")
        _non_negative_int(self.revisits, "revisits")
        _aware(self.created_at, "created_at")
        _aware(self.updated_at, "updated_at")
        optional_aware(self.last_explored_at, "last_explored_at")
        optional_aware(self.last_web_at, "last_web_at")
        optional_aware(self.revisit_after, "revisit_after")

    @property
    def stage_label(self) -> str:
        return THREAD_STAGE_LABELS.get(self.stage.value, self.stage.value)

    @property
    def status_label(self) -> str:
        return THREAD_STATUS_LABELS.get(self.status.value, self.status.value)

    def due_for_revisit(self, now: datetime) -> bool:
        _aware(now, "now")
        if self.status is ThreadStatus.ACTIVE:
            return False
        return self.revisit_after is None or self.revisit_after <= now


@dataclass(frozen=True)
class Artifact:
    """工坊里留下的一件具体作品；可以摆进房间，也可以被以后重新翻看。"""

    kind: ArtifactKind
    title: str
    content: str
    id: int = 0
    thread_id: int | None = None
    activity_id: int | None = None
    details: Mapping[str, Any] = field(default_factory=dict)
    in_room: bool = False
    room_slot: RoomSlot | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ArtifactKind):
            raise TypeError("kind 必须是 ArtifactKind")
        object.__setattr__(self, "title", _text(self.title, "作品标题", maximum=120))
        object.__setattr__(self, "content", _text(self.content, "作品内容", maximum=8000))
        _non_negative_int(self.id, "作品编号")
        for label, value in (("thread_id", self.thread_id), ("activity_id", self.activity_id)):
            if value is not None:
                _non_negative_int(value, label)
        if not isinstance(self.details, Mapping):
            raise TypeError("details 必须是映射")
        object.__setattr__(self, "details", dict(self.details))
        if not isinstance(self.in_room, bool):
            raise TypeError("in_room 必须是布尔值")
        if self.room_slot is not None and not isinstance(self.room_slot, RoomSlot):
            raise TypeError("room_slot 必须是 RoomSlot 或 None")
        _aware(self.created_at, "created_at")

    @property
    def kind_label(self) -> str:
        return ARTIFACT_KIND_LABELS.get(self.kind.value, self.kind.value)


@dataclass(frozen=True)
class WorkshopActivity:
    """一次自主活动的经过与结果，供观察窗和后续选择参考。"""

    kind: WorkshopKind
    behavior: str
    title: str
    summary: str
    id: int = 0
    thread_id: int | None = None
    artifact_id: int | None = None
    success: bool = True
    score: float = 0.0
    details: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not isinstance(self.kind, WorkshopKind):
            raise TypeError("kind 必须是 WorkshopKind")
        object.__setattr__(self, "behavior", _text(self.behavior, "行为", maximum=40))
        object.__setattr__(self, "title", _text(self.title, "活动标题", maximum=120))
        object.__setattr__(self, "summary", _text(self.summary, "活动摘要", maximum=1000))
        _non_negative_int(self.id, "活动编号")
        for label, value in (("thread_id", self.thread_id), ("artifact_id", self.artifact_id)):
            if value is not None:
                _non_negative_int(value, label)
        if not isinstance(self.success, bool):
            raise TypeError("success 必须是布尔值")
        if isinstance(self.score, bool) or not isinstance(self.score, (int, float)):
            raise TypeError("score 必须是数字")
        score = float(self.score)
        if not math.isfinite(score) or not 0.0 <= score <= 1.0:
            raise ValueError("score 必须是 0 到 1 之间的数字")
        object.__setattr__(self, "score", round(score, 6))
        if not isinstance(self.details, Mapping):
            raise TypeError("details 必须是映射")
        object.__setattr__(self, "details", dict(self.details))
        _aware(self.created_at, "created_at")

    @property
    def kind_label(self) -> str:
        return WORKSHOP_KIND_LABELS.get(self.kind.value, self.kind.value)


@dataclass(frozen=True)
class RoomItem:
    """房间里的家具、植物、装饰或某件作品的实体陈列。"""

    kind: str
    name: str
    description: str
    slot: RoomSlot
    id: int = 0
    artifact_id: int | None = None
    acquired_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", _text(self.kind, "房间物品类型", maximum=40))
        object.__setattr__(self, "name", _text(self.name, "房间物品名称", maximum=120))
        object.__setattr__(self, "description", _text(self.description, "房间物品说明", maximum=600))
        if not isinstance(self.slot, RoomSlot):
            raise TypeError("slot 必须是 RoomSlot")
        _non_negative_int(self.id, "房间物品编号")
        if self.artifact_id is not None:
            _non_negative_int(self.artifact_id, "artifact_id")
        _aware(self.acquired_at, "acquired_at")

    @property
    def slot_label(self) -> str:
        return ROOM_SLOT_LABELS.get(self.slot.value, self.slot.value)
