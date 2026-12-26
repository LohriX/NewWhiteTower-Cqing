"""「自我」层的持久对象与统一只读上下文。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from project_pet.domain.models import InternalState

TRAIT_AXES: tuple[str, ...] = (
    "curiosity",
    "affinity",
    "playfulness",
    "orderliness",
    "resilience",
)

AXIS_LABELS: dict[str, str] = {
    "curiosity": "好奇探索",
    "affinity": "亲近社交",
    "playfulness": "玩心创造",
    "orderliness": "条理秩序",
    "resilience": "韧性坚持",
}

_PROJECT_STATUSES = frozenset({"active", "paused", "completed", "abandoned"})
_BELIEF_STATUSES = frozenset({"active", "retired"})
_QUESTION_STATUSES = frozenset({"open", "exploring", "answered", "retired"})


def _aware(value: datetime, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} 必须是带时区的时间")
    return value.astimezone(timezone.utc)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


@dataclass(frozen=True)
class CoreAffect:
    """有惯性的情绪底色：愉悦—低落、唤醒程度、安稳感。"""

    valence: float = 0.0
    arousal: float = 0.45
    security: float = 0.55
    label: str = "平静"
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        for label, value, low, high in (
            ("valence", self.valence, -1.0, 1.0),
            ("arousal", self.arousal, 0.0, 1.0),
            ("security", self.security, 0.0, 1.0),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or not low <= float(value) <= high
            ):
                raise ValueError(f"{label} 必须在 {low:g} 到 {high:g} 之间")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("情绪标签不能为空")
        _aware(self.updated_at, "情绪时间")

    def summary_line(self) -> str:
        return (
            f"{self.label} · 愉悦 {self.valence:+.2f} · 唤醒 {self.arousal:.2f} "
            f"· 安稳 {self.security:.2f}"
        )

    def prompt_line(self) -> str:
        return (
            f"情绪底色「{self.label}」（愉悦 {self.valence:+.2f}，"
            f"唤醒 {self.arousal:.2f}，安稳 {self.security:.2f}）"
        )


@dataclass(frozen=True)
class SelfOperational:
    """自我层的低频游标与独处元数据；不是另一套人格分。"""

    valence: float = 0.0
    arousal: float = 0.45
    security: float = 0.55
    last_solitude_at: datetime | None = None
    solitude_day: str = ""
    solitude_count: int = 0
    open_question: str | None = None
    last_thought: str | None = None
    last_relationship_message_id: int = 0
    last_observed_event_id: int = 0
    last_chapter_day: str = ""
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        for label, value, low, high in (
            ("valence", self.valence, -1.0, 1.0),
            ("arousal", self.arousal, 0.0, 1.0),
            ("security", self.security, 0.0, 1.0),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or not low <= float(value) <= high
            ):
                raise ValueError(f"{label} 必须在 {low:g} 到 {high:g} 之间")
        for label, value in (
            ("solitude_count", self.solitude_count),
            ("last_relationship_message_id", self.last_relationship_message_id),
            ("last_observed_event_id", self.last_observed_event_id),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        for label, value in (
            ("solitude_day", self.solitude_day),
            ("last_chapter_day", self.last_chapter_day),
        ):
            if not isinstance(value, str):
                raise TypeError(f"{label} 必须是字符串")
        for label, value in (
            ("open_question", self.open_question),
            ("last_thought", self.last_thought),
        ):
            if value is not None and not isinstance(value, str):
                raise TypeError(f"{label} 必须是字符串或 None")
        _aware(self.updated_at, "自我状态更新时间")
        if self.last_solitude_at is not None:
            _aware(self.last_solitude_at, "独处时间")


@dataclass(frozen=True)
class CoreProject:
    """跨越多个小目标的长期项目；进度只由已完成的里程碑推导。"""

    id: int
    title: str
    description: str
    why: str
    milestones: tuple[str, ...]
    progress: int
    status: str
    priority: float
    origin: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("project id 必须是非负整数")
        if not isinstance(self.title, str) or not 1 <= len(self.title.strip()) <= 40:
            raise ValueError("项目标题必须是 1 到 40 个字符")
        if not isinstance(self.description, str) or len(self.description.strip()) > 240:
            raise ValueError("项目描述不能超过 240 个字符")
        if not isinstance(self.why, str) or len(self.why.strip()) > 160:
            raise ValueError("项目理由不能超过 160 个字符")
        if (
            not isinstance(self.milestones, tuple)
            or not 1 <= len(self.milestones) <= 8
            or any(not isinstance(item, str) or not 1 <= len(item.strip()) <= 60 for item in self.milestones)
        ):
            raise ValueError("项目里程碑必须是 1 到 8 条短文字")
        if isinstance(self.progress, bool) or not isinstance(self.progress, int) or not 0 <= self.progress <= len(self.milestones):
            raise ValueError("项目进度超出里程碑范围")
        if self.status not in _PROJECT_STATUSES:
            raise ValueError("未知的项目状态")
        if isinstance(self.priority, bool) or not isinstance(self.priority, (int, float)) or not 0.0 <= float(self.priority) <= 1.0:
            raise ValueError("项目优先级必须在 0 到 1 之间")
        if self.origin not in {"seed", "model", "user"}:
            raise ValueError("未知的项目来源")
        _aware(self.created_at, "项目创建时间")
        _aware(self.updated_at, "项目更新时间")
        if self.completed_at is not None:
            _aware(self.completed_at, "项目完成时间")
        if (self.status == "completed") != (self.completed_at is not None):
            raise ValueError("项目完成时间与状态不一致")

    @property
    def next_milestone(self) -> str | None:
        if self.status != "active" or self.progress >= len(self.milestones):
            return None
        return self.milestones[self.progress]

    @property
    def progress_ratio(self) -> float:
        return self.progress / len(self.milestones) if self.milestones else 0.0

    def prompt_line(self) -> str:
        next_step = self.next_milestone or "这件事已经完成"
        return (
            f"长期项目 #{self.id}「{self.title}」：{self.description}"
            f"（进度 {self.progress}/{len(self.milestones)}，下一步：{next_step}）"
        )


@dataclass(frozen=True)
class SelfBelief:
    """一条可能被以后经历修正的自我看法，而不是固定标签。"""

    id: int
    statement: str
    axis: str
    confidence: float
    evidence_count: int
    status: str
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("belief id 必须是非负整数")
        if not isinstance(self.statement, str) or not 1 <= len(self.statement.strip()) <= 80:
            raise ValueError("自我看法必须是 1 到 80 个字符")
        if self.axis not in TRAIT_AXES:
            raise ValueError("未知的成长轴")
        if isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float)) or not 0.2 <= float(self.confidence) <= 0.95:
            raise ValueError("信念把信心限制在 0.2 到 0.95 之间")
        if isinstance(self.evidence_count, bool) or not isinstance(self.evidence_count, int) or self.evidence_count < 1:
            raise ValueError("证据数必须是正整数")
        if self.status not in _BELIEF_STATUSES:
            raise ValueError("未知的信念状态")
        _aware(self.created_at, "信念创建时间")
        _aware(self.updated_at, "信念更新时间")

    def line(self) -> str:
        return f"{self.statement}（{AXIS_LABELS[self.axis]}，信心 {round(self.confidence * 100)}%，证据 {self.evidence_count} 次）"


@dataclass(frozen=True)
class LifeChapter:
    """按日写下的自传章节；只总结有来源的真实事件，并保留引用编号。"""

    id: int
    day: date
    title: str
    summary: str
    citations: tuple[int, ...]
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("chapter id 必须是非负整数")
        if not isinstance(self.day, date):
            raise ValueError("章节日期必须是 date")
        if not isinstance(self.title, str) or not 1 <= len(self.title.strip()) <= 60:
            raise ValueError("章节标题必须是 1 到 60 个字符")
        if not isinstance(self.summary, str) or not 1 <= len(self.summary.strip()) <= 400:
            raise ValueError("章节摘要必须是 1 到 400 个字符")
        if not isinstance(self.citations, tuple) or any(isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in self.citations):
            raise ValueError("章节引用必须是正整数元组")
        _aware(self.created_at, "章节创建时间")
        _aware(self.updated_at, "章节更新时间")


@dataclass(frozen=True)
class CuriosityQuestion:
    """它自己想知道的问题；固定搜索只读这个问题生成受限查询。"""

    id: int
    question: str
    topic: str
    status: str
    source: str
    created_at: datetime
    explored_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("question id 必须是非负整数")
        if not isinstance(self.question, str) or not 4 <= len(self.question.strip()) <= 120:
            raise ValueError("好奇问题必须是 4 到 120 个字符")
        if not isinstance(self.topic, str) or not 1 <= len(self.topic.strip()) <= 24:
            raise ValueError("好奇主题必须是 1 到 24 个字符")
        if self.status not in _QUESTION_STATUSES:
            raise ValueError("未知的问题状态")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("问题来源不能为空")
        _aware(self.created_at, "问题创建时间")
        if self.explored_at is not None:
            _aware(self.explored_at, "问题探索时间")


@dataclass(frozen=True)
class LifeContext:
    """所有自我相关提示与界面共享的一份只读生命上下文。"""

    captured_at: datetime
    state: InternalState
    affect: CoreAffect
    active_project: CoreProject | None = None
    open_questions: tuple[CuriosityQuestion, ...] = ()
    beliefs: tuple[SelfBelief, ...] = ()
    latest_chapter: LifeChapter | None = None
    last_thought: str | None = None
    open_question: str | None = None
    relationship_memories: tuple[str, ...] = ()
    persona_card: str | None = None

    def __post_init__(self) -> None:
        _aware(self.captured_at, "生命上下文时间")

    def prompt_block(self) -> str:
        state = self.state
        lines = [
            "【此刻的自我（本机事实，只作背景，不必逐条复述）】",
            (
                f"- {self.affect.prompt_line()}；精力 {state.energy:.0f}/100、"
                f"好奇 {state.curiosity:.0f}/100、社交 {state.social:.0f}/100、"
                f"专注 {state.focus:.0f}/100。"
            ),
        ]
        if self.persona_card:
            lines.append(f"- 性格起点：{_clip(self.persona_card, 180)}")
        if self.active_project is not None:
            project = self.active_project
            lines.append(
                f"- {project.prompt_line()}；为什么：{_clip(project.why or '还没有写下理由', 90)}。"
            )
        if self.beliefs:
            lines.append(
                "- 我对自己的一些看法（可能被以后经历修正）："
                + "；".join(
                    f"{_clip(item.statement, 44)}（信心 {round(item.confidence * 100)}%）"
                    for item in self.beliefs[:3]
                )
            )
        if self.latest_chapter is not None:
            lines.append(
                f"- 最近的生活章节《{_clip(self.latest_chapter.title, 24)}》："
                f"{_clip(self.latest_chapter.summary, 150)}"
            )
        if self.last_thought:
            lines.append(f"- 上次独处时想：{_clip(self.last_thought, 100)}")
        if self.open_question:
            lines.append(f"- 还留在心里的问题：{_clip(self.open_question, 90)}")
        if self.open_questions:
            lines.append(
                "- 想去弄明白的事："
                + "；".join(_clip(item.question, 48) for item in self.open_questions[:3])
            )
        if self.relationship_memories:
            lines.append(
                "- 从和你的相处里记住的："
                + "；".join(_clip(item, 48) for item in self.relationship_memories[:3])
            )
        return _clip("\n".join(lines), 1400)
