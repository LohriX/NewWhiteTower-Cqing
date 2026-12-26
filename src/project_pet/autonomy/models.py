"""目标、计划、行为记录与学习统计的领域模型。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import StrEnum
from typing import ClassVar, Self

from project_pet.domain.validation import ensure_aware, optional_aware


class Behavior(StrEnum):
    """宠物可以自主执行的行为；一个行为会对应一个动画活动和动作结果。"""

    REST = "rest"
    SLEEP = "sleep"
    OBSERVE = "observe"
    EXPLORE = "explore"
    REVIEW = "review"
    PLAN = "plan"
    CELEBRATE = "celebrate"
    RECONSIDER = "reconsider"
    # 阶段 14：留意你在做什么（基于用户活动信号，不是随机张望）。
    CHECK_USER = "check_user"
    # 阶段 22：更细的日常动作，让候选不总是“观察、探索、回顾、计划”四件事。
    TIDY = "tidy"
    CREATE = "create"
    STUDY = "study"
    WEB_SEARCH = "web_search"
    PLAY = "play"
    REMEMBER = "remember"


class IntentKind(StrEnum):
    """念头（意图）的种类：没做完的事，以及想去看一眼你。"""

    FINISH_BEHAVIOR = "finish_behavior"
    CHECK_USER = "check_user"


INTENT_KIND_LABELS: dict[str, str] = {
    IntentKind.FINISH_BEHAVIOR.value: "没做完的事",
    IntentKind.CHECK_USER.value: "想去看看你",
}


class GoalStatus(StrEnum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class BehaviorPhase(StrEnum):
    """行为内部阶段：出发、进行中、收尾。

    它由已用时间推导，不单独持久化，避免和 ``remaining_seconds`` 出现两份真相。
    """

    APPROACH = "approach"
    ACTIVE = "active"
    WRAP_UP = "wrap_up"


PHASE_LABELS: dict[str, str] = {
    BehaviorPhase.APPROACH.value: "出发",
    BehaviorPhase.ACTIVE.value: "进行中",
    BehaviorPhase.WRAP_UP.value: "收尾",
}

# 三类目标模板的显示名；记忆侧与观察窗共用，避免两处文案各自漂移。
GOAL_TEMPLATE_LABELS: dict[str, str] = {
    "explore": "探索新角落",
    "reflect": "回顾与计划",
    "recharge": "恢复休息",
    "tidy": "收拾身边",
    "create": "做点小东西",
    "study": "研究好奇的事",
    "play": "自己玩一会儿",
    "remember": "翻翻旧记忆",
    "custom": "自己琢磨的新目标",
}

# 情境化学习的学习桶：昼夜 × 在场 × 工作日/周末 × 前台用途。
# 组合总数 32，看起来多，但每个桶都要累积 4 次证据才完全生效，稀疏桶自然不参与。
CONTEXT_KINDS: tuple[str, ...] = ("work", "browser", "media", "other")

CONTEXT_BUCKETS: tuple[str, ...] = tuple(
    f"{period}:{presence}:{daytype}:{kind}"
    for period in ("day", "night")
    for presence in ("present", "away")
    for daytype in ("weekday", "weekend")
    for kind in CONTEXT_KINDS
)

# 按时段学习位置偏好的四个时段。
HOUR_BUCKETS: tuple[str, ...] = ("深夜", "上午", "下午", "晚上")

_FOREGROUND_KIND_MAP: dict[str, str] = {
    "pet": "other",
    "desktop": "other",
    "editor": "work",
    "browser": "browser",
    "media": "media",
    "chat": "work",
    "other": "other",
}

_PERIOD_LABELS = {"day": "白天", "night": "夜里"}
_PRESENCE_LABELS = {"present": "你在", "away": "你离开"}
_DAYTYPE_LABELS = {"weekday": "工作日", "weekend": "周末"}
_KIND_LABELS = {
    "work": "办公或沟通",
    "browser": "浏览器",
    "media": "影音",
    "other": "其他",
}


def foreground_context_kind(kind: str | None) -> str:
    """把在场感知的前台类别压成学习桶里的四类。"""

    return _FOREGROUND_KIND_MAP.get(kind or "other", "other")


def context_bucket(
    *, night: bool, user_away: bool, weekend: bool = False, foreground_kind: str | None = None
) -> str:
    """把当下的时间、在场情况与前台用途压成一个固定的学习桶。"""

    return ":".join(
        (
            "night" if night else "day",
            "away" if user_away else "present",
            "weekend" if weekend else "weekday",
            foreground_context_kind(foreground_kind),
        )
    )


def context_bucket_label(bucket: str) -> str:
    """把桶名翻译成界面用的中文标签；无法识别时原样返回。"""

    parts = bucket.split(":")
    if len(parts) != 4:
        return bucket
    period, presence, daytype, kind = parts
    if period not in _PERIOD_LABELS or presence not in _PRESENCE_LABELS:
        return bucket
    return " · ".join(
        (
            _PERIOD_LABELS[period],
            _PRESENCE_LABELS[presence],
            _DAYTYPE_LABELS.get(daytype, daytype),
            _KIND_LABELS.get(kind, kind),
        )
    )


def hour_bucket(hour: int) -> str:
    if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour < 24:
        raise ValueError("hour 必须是 0 到 23 的整数")
    if hour < 6:
        return "深夜"
    if hour < 12:
        return "上午"
    if hour < 18:
        return "下午"
    return "晚上"


def _blend_average(current: float, reward: float, learning_rate: float) -> float:
    """指数滑动平均；所有学习型统计共用同一个公式，避免两处实现漂移。"""

    average = float(current) + learning_rate * (float(reward) - float(current))
    return round(min(1.0, max(-1.0, average)), 6)


@dataclass(frozen=True)
class PlanStep:
    title: str
    behavior: Behavior
    completed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("计划步骤标题不能为空")
        if not isinstance(self.behavior, Behavior):
            raise TypeError("计划步骤的行为必须是 Behavior")
        if not isinstance(self.completed, bool):
            raise TypeError("计划步骤 completed 必须是布尔值")


@dataclass(frozen=True)
class Goal:
    """有明确步骤的个人目标；进度由已完成步骤数推导，不另存一份。"""

    id: int
    title: str
    description: str
    template: str
    source: str
    priority: float
    status: GoalStatus
    plan: tuple[PlanStep, ...]
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id <= 0:
            raise ValueError("目标 id 必须是正整数")
        for label, value in (("title", self.title), ("template", self.template), ("source", self.source)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"目标 {label} 不能为空")
        if not isinstance(self.description, str):
            raise TypeError("目标 description 必须是字符串")
        if not isinstance(self.status, GoalStatus):
            raise TypeError("目标 status 必须是 GoalStatus")
        if isinstance(self.priority, bool) or not math.isfinite(float(self.priority)) or not 0 <= float(self.priority) <= 1:
            raise ValueError("目标 priority 必须是 0 到 1 的有限数字")
        if not isinstance(self.plan, tuple) or not self.plan or any(
            not isinstance(step, PlanStep) for step in self.plan
        ):
            raise ValueError("目标 plan 必须是非空的 PlanStep 元组")
        pending_seen = False
        for step in self.plan:
            if not step.completed:
                pending_seen = True
            elif pending_seen:
                raise ValueError("计划步骤必须按顺序完成")
        for label, value in (("created_at", self.created_at), ("updated_at", self.updated_at)):
            ensure_aware(value, f"目标 {label}")
        optional_aware(self.completed_at, "目标 completed_at")
        if self.status is GoalStatus.COMPLETED and self.completed_at is None:
            raise ValueError("已完成的目标必须有 completed_at")
        if self.status is GoalStatus.ACTIVE and self.completed_at is not None:
            raise ValueError("进行中的目标不能有 completed_at")

    @property
    def next_step_index(self) -> int | None:
        for index, step in enumerate(self.plan):
            if not step.completed:
                return index
        return None

    @property
    def next_step(self) -> PlanStep | None:
        index = self.next_step_index
        return None if index is None else self.plan[index]

    @property
    def progress(self) -> float:
        return sum(step.completed for step in self.plan) / len(self.plan)

    @property
    def pending_plan(self) -> tuple[str, ...]:
        return tuple(step.title for step in self.plan if not step.completed)

    def complete_step(self, index: int, now: datetime) -> Goal:
        if self.status is not GoalStatus.ACTIVE:
            raise ValueError("只有进行中的目标可以推进计划")
        if index != self.next_step_index:
            raise ValueError("只能完成当前待办步骤")
        ensure_aware(now, "完成时间")
        plan = list(self.plan)
        plan[index] = replace(plan[index], completed=True)
        finished = all(step.completed for step in plan)
        moment = now.astimezone(timezone.utc)
        return replace(
            self,
            plan=tuple(plan),
            status=GoalStatus.COMPLETED if finished else GoalStatus.ACTIVE,
            updated_at=moment,
            completed_at=moment if finished else None,
        )

    def abandon(self, now: datetime) -> Goal:
        if self.status is not GoalStatus.ACTIVE:
            raise ValueError("只有进行中的目标可以放弃")
        return replace(
            self,
            status=GoalStatus.ABANDONED,
            updated_at=now.astimezone(timezone.utc),
            completed_at=None,
        )


# 三种学习统计（全局行为、情境行为、区域偏好）共用同一套规则：计数只增不减、
# 平均回报有界、样本不足时偏置按置信度打折。规则只写一遍，字段仍按各自语义命名。


def _require_count(value: object, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 必须是非负整数")


def _require_rate(value: object, label: str) -> None:
    if isinstance(value, bool) or not math.isfinite(float(value)) or not -1 <= float(value) <= 1:
        raise ValueError(f"{label} 必须在 -1 到 1 之间")


def _require_learning_rate(value: float) -> None:
    if not 0 < value <= 1:
        raise ValueError("learning_rate 必须在 (0, 1] 内")


def _confidence(attempts: int, samples: float) -> float:
    """样本越多越可信；``samples`` 为 0 表示第一次尝试就按满权重生效。"""

    if samples <= 0:
        return 1.0
    return min(1.0, attempts / samples)


def _bias(avg_reward: float, scale: float, attempts: int, samples: float) -> float:
    """平均回报 × 权重 × 置信度；结果保留 6 位，方便观察窗直接展示。"""

    return round(float(avg_reward) * scale * _confidence(attempts, samples), 6)


@dataclass(frozen=True)
class BehaviorStat:
    """同一行为的历史结果。偏好修正由平均回报推导，始终有界。

    默认字段都是 keyword-only，``BehaviorContextStat`` 才能在自己的位置参数
    （``behavior``、``bucket``）之后继承这套字段。
    """

    behavior: Behavior
    attempts: int = field(default=0, kw_only=True)
    successes: int = field(default=0, kw_only=True)
    avg_reward: float = field(default=0.0, kw_only=True)
    last_occurred_at: datetime | None = field(default=None, kw_only=True)

    # 满置信度时的权重与"需要多少样本才满置信"（0 表示不打折）。
    BIAS_SCALE: ClassVar[float] = 0.22
    CONFIDENCE_SAMPLES: ClassVar[float] = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.behavior, Behavior):
            raise TypeError("behavior 必须是 Behavior")
        self._check_reward_fields()

    def _check_reward_fields(self) -> None:
        _require_count(self.attempts, "attempts")
        _require_count(self.successes, "successes")
        if self.successes > self.attempts:
            raise ValueError("successes 不能大于 attempts")
        _require_rate(self.avg_reward, "avg_reward")
        optional_aware(self.last_occurred_at, "last_occurred_at")

    @property
    def bias(self) -> float:
        return _bias(self.avg_reward, self.BIAS_SCALE, self.attempts, self.CONFIDENCE_SAMPLES)

    def with_outcome(
        self, *, completed: bool, reward: float, now: datetime, learning_rate: float
    ) -> Self:
        """记一次结果：计数 +1、按学习率更新平均回报、刷新最近发生时间。"""

        _require_rate(reward, "reward")
        _require_learning_rate(learning_rate)
        return replace(
            self,
            attempts=self.attempts + 1,
            successes=self.successes + int(completed),
            avg_reward=_blend_average(self.avg_reward, reward, learning_rate),
            last_occurred_at=now.astimezone(timezone.utc),
        )


@dataclass(frozen=True)
class BehaviorContextStat(BehaviorStat):
    """同一行为在特定情境（昼夜 × 在场）下的历史结果。

    情境偏置比全局偏置需要更多证据才生效：前几次尝试按样本数打折，
    避免"某一晚运气好"就永久改变行为倾向。
    """

    bucket: str

    BIAS_SCALE: ClassVar[float] = 0.30
    CONFIDENCE_SAMPLES: ClassVar[float] = 4.0

    def __post_init__(self) -> None:
        if self.bucket not in CONTEXT_BUCKETS:
            raise ValueError(f"bucket 必须是 {CONTEXT_BUCKETS} 之一")
        super().__post_init__()


@dataclass(frozen=True)
class ZonePreference:
    """某个区域在某个时段的历史回报；让"这时候那里值得去"慢慢成立。"""

    zone: str
    hour_bucket: str
    visits: int = 0
    avg_reward: float = 0.0
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.zone, str) or not self.zone.strip():
            raise ValueError("zone 不能为空")
        if self.hour_bucket not in HOUR_BUCKETS:
            raise ValueError(f"hour_bucket 必须是 {HOUR_BUCKETS} 之一")
        _require_count(self.visits, "visits")
        _require_rate(self.avg_reward, "avg_reward")
        optional_aware(self.updated_at, "updated_at")

    @property
    def preference(self) -> float:
        """区域偏好：同样是回报 × 权重 × 置信度，只是叫法不同。"""

        return round(
            max(-1.0, min(1.0, float(self.avg_reward)))
            * _confidence(self.visits, 3.0),
            6,
        )

    def with_visit(
        self, *, reward: float, now: datetime, learning_rate: float
    ) -> Self:
        _require_rate(reward, "reward")
        _require_learning_rate(learning_rate)
        return replace(
            self,
            visits=self.visits + 1,
            avg_reward=_blend_average(self.avg_reward, reward, learning_rate),
            updated_at=now.astimezone(timezone.utc),
        )


@dataclass(frozen=True)
class ActiveBehavior:
    """正在执行的行为；剩余秒数而不是绝对结束时刻用于暂停和重启后续接。"""

    behavior: Behavior
    label: str
    reason: str
    goal_id: int | None
    step_index: int | None
    duration_seconds: float
    remaining_seconds: float
    start_energy: float
    start_curiosity: float
    started_at: datetime
    target_x: int | None = None
    target_y: int | None = None
    target_zone: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.behavior, Behavior):
            raise TypeError("behavior 必须是 Behavior")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("行为 label 不能为空")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("行为 reason 不能为空")
        if (self.goal_id is None) != (self.step_index is None):
            raise ValueError("goal_id 和 step_index 必须同时存在或同时为空")
        if self.goal_id is not None and self.goal_id <= 0:
            raise ValueError("goal_id 必须是正整数")
        if self.step_index is not None and self.step_index < 0:
            raise ValueError("step_index 不能为负")
        for label, value in (
            ("duration_seconds", self.duration_seconds),
            ("remaining_seconds", self.remaining_seconds),
        ):
            if not math.isfinite(float(value)) or float(value) < 0:
                raise ValueError(f"{label} 必须是有限的非负数")
        if self.duration_seconds <= 0:
            raise ValueError("duration_seconds 必须大于 0")
        if self.remaining_seconds > self.duration_seconds + 1e-9:
            raise ValueError("remaining_seconds 不能大于 duration_seconds")
        for label, value in (("start_energy", self.start_energy), ("start_curiosity", self.start_curiosity)):
            if not math.isfinite(float(value)) or not 0 <= float(value) <= 100:
                raise ValueError(f"{label} 必须在 0 到 100 之间")
        ensure_aware(self.started_at, "started_at")
        if (self.target_x is None) != (self.target_y is None):
            raise ValueError("target_x 和 target_y 必须同时存在或同时为空")
        if (self.target_x is None) != (self.target_zone is None):
            raise ValueError("移动目标和区域名必须同时存在或同时为空")
        if self.target_x is not None and (
            isinstance(self.target_x, bool) or not isinstance(self.target_x, int)
            or isinstance(self.target_y, bool) or not isinstance(self.target_y, int)
        ):
            raise ValueError("移动目标必须是整数坐标")

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, self.duration_seconds - self.remaining_seconds)

    @property
    def is_moving(self) -> bool:
        return self.target_x is not None and self.remaining_seconds > 0

    @property
    def phase(self) -> BehaviorPhase:
        """按已用时间比例推导阶段；不写库，重启后由剩余秒数自然还原。"""

        if self.duration_seconds <= 0:
            return BehaviorPhase.WRAP_UP
        ratio = min(1.0, max(0.0, self.elapsed_seconds / self.duration_seconds))
        if ratio >= 0.82:
            return BehaviorPhase.WRAP_UP
        if ratio < 0.12:
            return BehaviorPhase.APPROACH
        return BehaviorPhase.ACTIVE

    @property
    def phase_label(self) -> str:
        return PHASE_LABELS[self.phase.value]


@dataclass(frozen=True)
class Intent:
    """一件"它自己想做的事"：被打断的行为，或想去看你一眼。

    与 ``Goal`` 的区别是刻意做轻：``Goal`` 有步骤、会推进、会被放弃；``Intent``
    只有一个念头和存活时间，满足或过期就消失，用来让"还没做完"跨过行为存活。
    """

    id: int
    kind: IntentKind
    label: str
    behavior: Behavior
    priority: float
    created_at: datetime
    expires_at: datetime
    attempts: int = 0
    zone: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id <= 0:
            raise ValueError("intent id 必须是正整数")
        if not isinstance(self.kind, IntentKind):
            raise TypeError("kind 必须是 IntentKind")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("intent label 不能为空")
        if not isinstance(self.behavior, Behavior):
            raise TypeError("behavior 必须是 Behavior")
        if (
            isinstance(self.priority, bool)
            or not math.isfinite(float(self.priority))
            or not 0.0 <= float(self.priority) <= 1.0
        ):
            raise ValueError("priority 必须在 0 到 1 之间")
        for name in ("created_at", "expires_at"):
            value = getattr(self, name)
            if not isinstance(value, datetime):
                raise TypeError(f"{name} 必须是 datetime")
            ensure_aware(value, name)
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at 必须晚于 created_at")
        if (
            isinstance(self.attempts, bool)
            or not isinstance(self.attempts, int)
            or self.attempts < 0
        ):
            raise ValueError("attempts 必须是非负整数")
        if self.zone is not None and (
            not isinstance(self.zone, str) or not self.zone.strip()
        ):
            raise ValueError("zone 必须是 None 或非空字符串")

    @property
    def kind_label(self) -> str:
        return INTENT_KIND_LABELS.get(self.kind.value, self.kind.value)

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def with_attempt(self) -> "Intent":
        """被消费一次（真的去做了）之后累加尝试次数。"""

        return replace(self, attempts=self.attempts + 1)


@dataclass(frozen=True)
class GoalWish:
    """模型留下的一条“小愿望”，由本地引擎决定要不要真的去做。

    日终反思只填模板键；后台目标灵感可以附带步骤，但每个步骤都必须是已知的
    ``Behavior``，并且由本地规划器重新校验后才会执行。模型不能注入任意动作。
    """

    id: int
    title: str
    description: str
    template: str
    reason: str
    created_at: datetime
    consumed_at: datetime | None = None
    plan: tuple[tuple[Behavior, str], ...] = ()
    project_id: int = 0

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("wish id 必须是非负整数")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("wish title 不能为空")
        if len(self.title) > 60:
            raise ValueError("wish title 不能超过 60 个字符")
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError("wish description 不能为空")
        if len(self.description) > 240:
            raise ValueError("wish description 不能超过 240 个字符")
        if not isinstance(self.template, str) or not self.template.strip():
            raise ValueError("wish template 不能为空")
        if not isinstance(self.reason, str):
            raise TypeError("wish reason 必须是字符串")
        if len(self.reason) > 160:
            raise ValueError("wish reason 不能超过 160 个字符")
        ensure_aware(self.created_at, "wish created_at")
        optional_aware(self.consumed_at, "wish consumed_at")
        if self.consumed_at is not None and self.consumed_at < self.created_at:
            raise ValueError("wish consumed_at 不能早于 created_at")
        if not isinstance(self.plan, tuple):
            raise TypeError("wish plan 必须是元组")
        if len(self.plan) > 5:
            raise ValueError("wish plan 最多 5 步")
        for step in self.plan:
            if not isinstance(step, tuple) or len(step) != 2:
                raise ValueError("wish plan 每步必须是 (Behavior, 标题) 二元组")
            behavior, step_title = step
            if not isinstance(behavior, Behavior):
                raise TypeError("wish plan 的步骤行为必须是 Behavior")
            if (
                not isinstance(step_title, str)
                or not step_title.strip()
                or len(step_title.strip()) > 60
            ):
                raise ValueError("wish plan 的步骤标题必须是 1 到 60 个字符")
        if (
            isinstance(self.project_id, bool)
            or not isinstance(self.project_id, int)
            or self.project_id < 0
        ):
            raise ValueError("wish project_id 必须是非负整数")

    @property
    def consumed(self) -> bool:
        return self.consumed_at is not None


@dataclass(frozen=True)
class ActionIdea:
    """模型此刻想到的一件具体小事；只能映射到本地已知行为。

    它不是新的可执行动作，也不持久化：自主引擎仍按本地评分、冷却与
    行为白名单决定要不要真的去做。标签和理由只用于让候选更具体。
    """

    label: str
    behavior: Behavior
    reason: str
    confidence: float
    created_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.label, str) or not 2 <= len(self.label.strip()) <= 18:
            raise ValueError("行动念头标签必须是 2 到 18 个字符")
        if not isinstance(self.behavior, Behavior):
            raise TypeError("行动念头行为必须是 Behavior")
        if not isinstance(self.reason, str) or not 6 <= len(self.reason.strip()) <= 80:
            raise ValueError("行动念头理由必须是 6 到 80 个字符")
        if (
            isinstance(self.confidence, bool)
            or not isinstance(self.confidence, (int, float))
            or not math.isfinite(float(self.confidence))
            or not 0.0 <= float(self.confidence) <= 1.0
        ):
            raise ValueError("行动念头信心必须在 0 到 1 之间")
        ensure_aware(self.created_at, "行动念头 created_at")
