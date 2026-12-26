"""内部状态如何随活动与时间变化。

这里只实现可观察、可测试的低层规则：精力与好奇心按活动速率演化，
并始终限制在 0–100。行为选择由 ``autonomy`` 层的本地循环负责。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from project_pet.domain.models import Activity, InternalState


def _energy_rates() -> dict[Activity, float]:
    return {
        Activity.IDLE: -0.5,
        Activity.WALK: -1.4,
        Activity.SLEEP: 4.0,
        Activity.THINK: -0.6,
        Activity.WORK: -1.0,
        Activity.HAPPY: -0.4,
        Activity.CONFUSED: -0.4,
    }


def _curiosity_rates() -> dict[Activity, float]:
    return {
        Activity.IDLE: 0.8,
        Activity.WALK: 1.4,
        Activity.SLEEP: -0.6,
        Activity.THINK: 1.2,
        Activity.WORK: -0.8,
        Activity.HAPPY: -0.3,
        Activity.CONFUSED: 0.6,
    }


def _social_rates() -> dict[Activity, float]:
    """社交需要：独处时缓慢累积，被看见、开心或睡着时回落。"""

    return {
        Activity.IDLE: 0.7,
        Activity.WALK: 0.3,
        Activity.SLEEP: -0.2,
        Activity.THINK: 0.4,
        Activity.WORK: 0.1,
        Activity.HAPPY: -0.6,
        Activity.CONFUSED: 0.5,
    }


def _focus_rates() -> dict[Activity, float]:
    """注意力完整度：睡着与休息恢复，困惑与走动消耗。"""

    return {
        Activity.IDLE: 0.4,
        Activity.WALK: -0.3,
        Activity.SLEEP: 2.5,
        Activity.THINK: 0.8,
        Activity.WORK: 1.2,
        Activity.HAPPY: 0.2,
        Activity.CONFUSED: -1.2,
    }


@dataclass(frozen=True)
class StateDynamics:
    """每分钟变化量；``max_elapsed_seconds`` 防止睡眠唤醒或卡顿造成突变。"""

    energy_rates: Mapping[Activity, float] = field(default_factory=_energy_rates)
    curiosity_rates: Mapping[Activity, float] = field(default_factory=_curiosity_rates)
    social_rates: Mapping[Activity, float] = field(default_factory=_social_rates)
    focus_rates: Mapping[Activity, float] = field(default_factory=_focus_rates)
    max_elapsed_seconds: float = 300.0

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_elapsed_seconds, bool)
            or not math.isfinite(self.max_elapsed_seconds)
            or self.max_elapsed_seconds <= 0
        ):
            raise ValueError("max_elapsed_seconds 必须是大于 0 的有限数字")
        for rates in (
            self.energy_rates,
            self.curiosity_rates,
            self.social_rates,
            self.focus_rates,
        ):
            for activity in Activity:
                value = rates.get(activity)
                if value is None or isinstance(value, bool) or not math.isfinite(value):
                    raise ValueError(f"活动 {activity.value} 缺少有效的每分钟变化速率")


DEFAULT_DYNAMICS = StateDynamics()


def advance_state(
    state: InternalState,
    elapsed_seconds: float,
    *,
    now: datetime,
    dynamics: StateDynamics = DEFAULT_DYNAMICS,
) -> InternalState:
    """按当前活动推进指定时间；返回新的不可变快照，不修改传入对象。"""

    if isinstance(elapsed_seconds, bool) or not isinstance(elapsed_seconds, (int, float)):
        raise TypeError("elapsed_seconds 必须是数字")
    if not math.isfinite(elapsed_seconds) or elapsed_seconds < 0:
        raise ValueError("elapsed_seconds 必须是大于等于 0 的有限数字")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    applied = min(float(elapsed_seconds), dynamics.max_elapsed_seconds)
    minutes = applied / 60.0
    energy = state.energy + dynamics.energy_rates[state.activity] * minutes
    curiosity = state.curiosity + dynamics.curiosity_rates[state.activity] * minutes
    social = state.social + dynamics.social_rates[state.activity] * minutes
    focus = state.focus + dynamics.focus_rates[state.activity] * minutes
    return replace(
        state,
        energy=round(min(100.0, max(0.0, energy)), 4),
        curiosity=round(min(100.0, max(0.0, curiosity)), 4),
        social=round(min(100.0, max(0.0, social)), 4),
        focus=round(min(100.0, max(0.0, focus)), 4),
        updated_at=now.astimezone(timezone.utc),
        revision=state.revision + 1,
    )
