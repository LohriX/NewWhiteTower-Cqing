"""内部状态、活动与活动日志的数据模型。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any


class Activity(StrEnum):
    """宠物的当前活动；由自主行为映射，同时决定显示的动画状态。"""

    IDLE = "idle"
    WALK = "walk"
    SLEEP = "sleep"
    THINK = "think"
    WORK = "work"
    HAPPY = "happy"
    CONFUSED = "confused"


class Mood(StrEnum):
    """由活动、精力和好奇心推导出的情绪，不单独随意设置。"""

    CALM = "calm"
    CHEERFUL = "cheerful"
    TIRED = "tired"
    CURIOUS = "curious"
    FOCUSED = "focused"
    CONFUSED = "confused"


ACTIVITY_LABELS: dict[str, str] = {
    Activity.IDLE.value: "待机",
    Activity.WALK.value: "走动",
    Activity.SLEEP.value: "睡觉",
    Activity.THINK.value: "思考",
    Activity.WORK.value: "工作",
    Activity.HAPPY.value: "开心",
    Activity.CONFUSED.value: "困惑",
}

MOOD_LABELS: dict[str, str] = {
    Mood.CALM.value: "平静",
    Mood.CHEERFUL.value: "愉快",
    Mood.TIRED.value: "疲倦",
    Mood.CURIOUS.value: "好奇",
    Mood.FOCUSED.value: "专注",
    Mood.CONFUSED.value: "困惑",
}

DEFAULT_INTERESTS: tuple[tuple[str, float], ...] = (
    ("探索新事物", 0.65),
    ("整理收藏", 0.55),
    ("观察四周", 0.45),
)

# 屏幕被划分成的五个可探索区域；环境层、自主层与记忆回响共用同一套名字。
ZONE_NAMES: tuple[str, ...] = ("左上", "右上", "左下", "右下", "中间")


def derive_mood(activity: Activity, energy: float, curiosity: float) -> Mood:
    if activity is Activity.SLEEP:
        return Mood.TIRED
    if activity is Activity.HAPPY:
        return Mood.CHEERFUL
    if activity is Activity.CONFUSED:
        return Mood.CONFUSED
    if activity is Activity.WORK:
        return Mood.FOCUSED
    if energy < 25.0:
        return Mood.TIRED
    if activity is Activity.THINK or curiosity >= 65.0:
        return Mood.CURIOUS
    return Mood.CALM


def derive_mood_extended(
    activity: Activity, energy: float, curiosity: float, *, focus: float, pressure: float = 0.0
) -> Mood:
    """在基础心情之上补两条：注意力被耗尽时先"困惑"；情绪惯性让心情留在最近一段经历里。"""

    if activity is not Activity.SLEEP and activity is not Activity.HAPPY and focus < 20.0:
        return Mood.CONFUSED
    if activity is not Activity.SLEEP:
        if pressure >= 0.45 and energy >= 20.0:
            return Mood.CHEERFUL
        if pressure <= -0.45:
            return Mood.TIRED
    return derive_mood(activity, energy, curiosity)


@dataclass(frozen=True)
class InternalState:
    """可持久化的宠物快照。

    ``mood`` 是推导属性；``recent_experiences`` 来自活动日志的最近条目，
    二者都不在快照中重复保存，避免同一事实出现多个互相矛盾的副本。
    """

    activity: Activity = Activity.IDLE
    energy: float = 80.0
    curiosity: float = 55.0
    interests: tuple[tuple[str, float], ...] = DEFAULT_INTERESTS
    current_goal: str | None = None
    plan: tuple[str, ...] = ()
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    revision: int = 0
    # 阶段 9 扩维：社交需要（0 满足 / 100 很想有人陪）与注意力完整度（0 涣散 / 100 专注）。
    social: float = 50.0
    focus: float = 50.0
    # 情绪惯性（-1 低落 / +1 愉快）：由行为结果累积、逐步衰减，不让心情一算就归零。
    mood_pressure: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.activity, Activity):
            raise TypeError("activity 必须是 Activity")
        for label, value in (
            ("energy", self.energy),
            ("curiosity", self.curiosity),
            ("social", self.social),
            ("focus", self.focus),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{label} 必须是数字")
            if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 100.0:
                raise ValueError(f"{label} 必须是 0 到 100 之间的有限数字")
        if not isinstance(self.interests, tuple):
            raise TypeError("interests 必须是 (名称, 兴趣度) 元组")
        names: set[str] = set()
        for item in self.interests:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("每个兴趣必须是 (名称, 兴趣度) 二元组")
            name, affinity = item
            if not isinstance(name, str) or not name.strip():
                raise ValueError("兴趣名称必须是非空字符串")
            if name in names:
                raise ValueError(f"兴趣名称重复：{name}")
            names.add(name)
            if isinstance(affinity, bool) or not isinstance(affinity, (int, float)):
                raise TypeError("兴趣度必须是数字")
            if not math.isfinite(float(affinity)) or not 0.0 <= float(affinity) <= 1.0:
                raise ValueError("兴趣度必须是 0 到 1 之间的有限数字")
        if self.current_goal is not None and (
            not isinstance(self.current_goal, str) or not self.current_goal.strip()
        ):
            raise ValueError("current_goal 必须是 None 或非空字符串")
        if not isinstance(self.plan, tuple) or any(
            not isinstance(step, str) or not step.strip() for step in self.plan
        ):
            raise ValueError("plan 必须是由非空字符串组成的元组")
        if self.updated_at.tzinfo is None or self.updated_at.utcoffset() is None:
            raise ValueError("updated_at 必须带时区")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise TypeError("revision 必须是整数")
        if self.revision < 0:
            raise ValueError("revision 不能为负")
        if isinstance(self.mood_pressure, bool) or not isinstance(
            self.mood_pressure, (int, float)
        ):
            raise TypeError("mood_pressure 必须是数字")
        if (
            not math.isfinite(float(self.mood_pressure))
            or not -1.0 <= float(self.mood_pressure) <= 1.0
        ):
            raise ValueError("mood_pressure 必须是 -1 到 1 之间的有限数字")

    @property
    def mood(self) -> Mood:
        return derive_mood_extended(
            self.activity,
            float(self.energy),
            float(self.curiosity),
            focus=float(self.focus),
            pressure=float(self.mood_pressure),
        )

    @property
    def interest_map(self) -> dict[str, float]:
        return {name: float(affinity) for name, affinity in self.interests}


@dataclass(frozen=True)
class ActivityLogEntry:
    id: int
    occurred_at: datetime
    kind: str
    message: str
    activity: Activity
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SelfDay:
    """一天的自述：只把当天确实发生过的事压成一句话，不做预测也不编造。

    ``day`` 是本机自然日，``mood`` 用 ``Mood`` 的值，``highlights`` 是当天最值得
    记住的一两件事（例如完成的目标），供聊天上下文与观察窗引用。
    """

    day: date
    summary: str
    mood: str
    highlights: tuple[str, ...] = ()
    behavior_count: int = 0
    goal_completed: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not isinstance(self.day, date) or isinstance(self.day, datetime):
            raise TypeError("day 必须是 date")
        if not isinstance(self.summary, str) or not self.summary.strip():
            raise ValueError("summary 必须是非空字符串")
        if len(self.summary) > 400:
            raise ValueError("summary 不能超过 400 个字符")
        if self.mood not in MOOD_LABELS:
            raise ValueError(f"mood 必须是 {sorted(MOOD_LABELS)} 之一")
        if not isinstance(self.highlights, tuple):
            raise TypeError("highlights 必须是字符串元组")
        if any(not isinstance(item, str) or not item.strip() for item in self.highlights):
            raise ValueError("highlights 里必须都是非空字符串")
        for label, value in (
            ("behavior_count", self.behavior_count),
            ("goal_completed", self.goal_completed),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        if self.created_at.tzinfo is None or self.created_at.utcoffset() is None:
            raise ValueError("created_at 必须带时区")


@dataclass(frozen=True)
class MemoryEcho:
    """长期记忆对当下决策的回响：只给有界的小幅修正，不直接决定行为。

    ``behavior_bias`` 以行为值为键（如 ``"explore"``），``zone_bias`` 以区域名为键
    （如 ``"右下"``），两者都在 -1 到 1 之间；没有记忆时不产生任何影响。
    """

    behavior_bias: Mapping[str, float] = field(default_factory=dict)
    zone_bias: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for label, mapping in (
            ("behavior_bias", self.behavior_bias),
            ("zone_bias", self.zone_bias),
        ):
            if not isinstance(mapping, Mapping):
                raise TypeError(f"{label} 必须是映射")
            for key, value in mapping.items():
                if not isinstance(key, str) or not key.strip():
                    raise ValueError(f"{label} 的键必须是非空字符串")
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                    or not -1.0 <= float(value) <= 1.0
                ):
                    raise ValueError(f"{label}[{key}] 必须是 -1 到 1 之间的有限数字")

    def for_behavior(self, value: str) -> float:
        return float(self.behavior_bias.get(value, 0.0))

    def for_zone(self, zone: str) -> float:
        return float(self.zone_bias.get(zone, 0.0))


def describe_state(state: InternalState, *, paused: bool = False) -> str:
    """用于界面提示和日志的一行摘要。"""

    text = (
        f"精力 {state.energy:.0f}/100 · 好奇心 {state.curiosity:.0f}/100 · "
        f"社交 {state.social:.0f}/100 · 专注 {state.focus:.0f}/100 · "
        f"心情 {MOOD_LABELS[state.mood.value]} · 活动 {ACTIVITY_LABELS[state.activity.value]}"
    )
    return f"{text} · 已暂停" if paused else text


@dataclass(frozen=True)
class UserSignal:
    """宠物对"你现在在干什么"的粗粒度理解；只用于自主决策，不含任何原始标题。

    ``kind`` 由 ``environment.activity`` 产出（coding/browsing/video…），这里刻意
    只当作不透明字符串保存，避免领域层反过来依赖感知层的枚举。
    """

    kind: str
    label: str
    minutes: float = 0.0
    streak_minutes: float = 0.0
    present: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise ValueError("kind 必须是非空字符串")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("label 必须是非空字符串")
        for name in ("minutes", "streak_minutes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{name} 必须是数字")
            if not math.isfinite(float(value)) or float(value) < 0:
                raise ValueError(f"{name} 必须是大于等于 0 的有限数字")
        if not isinstance(self.present, bool):
            raise TypeError("present 必须是布尔值")

    @property
    def focused_minutes(self) -> float:
        """当前这一段做了多久；取当前时长与今日累计里较大的一个。"""

        return max(float(self.minutes), float(self.streak_minutes))
