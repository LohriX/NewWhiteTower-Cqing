"""自主行为的可调参数；时间与阈值集中在这里，便于测试和后续调参。"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class AutonomyConfig:
    """自主循环的可调参数。

    默认值刻意按"活物"的时间尺度选择：一次行为以分钟计，而不是几秒钟。
    单元测试和冒烟脚本需要快速推进时，应显式传入更短的时长，不要依赖默认值。
    """

    rest_seconds: float = 40.0
    explore_seconds: float = 150.0
    observe_seconds: float = 55.0
    review_seconds: float = 60.0
    plan_seconds: float = 110.0
    celebrate_seconds: float = 18.0
    reconsider_seconds: float = 22.0
    check_user_seconds: float = 26.0
    tidy_seconds: float = 75.0
    create_seconds: float = 95.0
    study_seconds: float = 85.0
    play_seconds: float = 50.0
    remember_seconds: float = 65.0
    sleep_min_seconds: float = 240.0
    sleep_max_seconds: float = 3600.0
    sleep_target_day: float = 65.0
    sleep_target_night: float = 86.0
    sleep_charge_per_minute: float = 4.0
    max_elapsed_seconds: float = 300.0
    jitter: float = 0.025
    duration_jitter: float = 0.12
    goal_bonus: float = 0.68
    repeat_penalty: float = 0.10
    fallback_threshold: float = 0.15
    night_start_hour: int = 22
    night_end_hour: int = 7
    night_sleep_below_energy: float = 82.0
    learning_rate: float = 0.35
    interrupt_reward: float = -0.25
    misstep_chance: float = 0.12
    misstep_reward: float = -0.22
    goal_failure_limit: int = 2
    hesitation_chance: float = 0.15
    away_after_seconds: float = 300.0
    # 阶段 14：决策要花时间。分差越小想得越久，极小时可能改主意。
    deliberation_base_seconds: float = 1.6
    deliberation_extra_seconds: float = 3.4
    deliberation_close_margin: float = 0.22
    second_guess_chance: float = 0.22
    # 意图（未完成的事）：权重上限与存活时间，条数上限为 0 表示关闭。
    intent_bonus: float = 0.30
    intent_ttl_minutes: float = 45.0
    max_intents: int = 3
    # 关切：你连续专注多久它才过来看一眼，以及两次之间至少隔多久。
    care_min_minutes: float = 45.0
    care_cooldown_minutes: float = 90.0

    def __post_init__(self) -> None:
        # 用一张小表代替七段重复的“排除 bool + isfinite + 区间”校验；新增参数
        # 只需在对应分组里加一个名字，不会再漏掉某一项或复制一套报错逻辑。
        positive = (
            "rest_seconds", "explore_seconds", "observe_seconds", "review_seconds",
            "plan_seconds", "celebrate_seconds", "reconsider_seconds",
            "check_user_seconds", "tidy_seconds", "create_seconds",
            "study_seconds", "play_seconds", "remember_seconds",
            "sleep_min_seconds", "sleep_max_seconds",
            "sleep_charge_per_minute", "max_elapsed_seconds", "goal_bonus",
            "repeat_penalty", "away_after_seconds", "deliberation_close_margin",
            "intent_ttl_minutes", "care_min_minutes", "care_cooldown_minutes",
        )
        non_negative = (
            "jitter", "fallback_threshold", "duration_jitter", "misstep_chance",
            "hesitation_chance", "deliberation_base_seconds",
            "deliberation_extra_seconds", "intent_bonus", "second_guess_chance",
        )
        unit = ("duration_jitter", "misstep_chance", "hesitation_chance", "second_guess_chance")
        signed_unit = ("misstep_reward", "interrupt_reward")
        for name in positive:
            self._number(name, low=0.0, open_low=True)
        for name in non_negative:
            self._number(name, low=0.0)
        for name in unit:
            self._number(name, low=0.0, high=1.0)
        for name in signed_unit:
            self._number(name, low=-1.0, high=1.0)
        self._number("learning_rate", low=0.0, high=1.0, open_low=True)
        for name in ("sleep_target_day", "sleep_target_night", "night_sleep_below_energy"):
            self._number(name, low=0.0, high=100.0)
        for name in ("night_start_hour", "night_end_hour"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 24:
                raise ValueError(f"{name} 必须是 0 到 23 的整数")
        if self.sleep_min_seconds > self.sleep_max_seconds:
            raise ValueError("sleep_min_seconds 不能大于 sleep_max_seconds")
        self._integer("goal_failure_limit", low=1)
        self._integer("max_intents", low=0, high=12)

    def _number(
        self,
        name: str,
        *,
        low: float,
        high: float | None = None,
        open_low: bool = False,
    ) -> None:
        value = getattr(self, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} 必须是有限数字")
        if value < low or (open_low and value == low) or (high is not None and value > high):
            raise ValueError(f"{name} 超出允许范围")

    def _integer(self, name: str, *, low: int, high: int | None = None) -> None:
        value = getattr(self, name)
        if isinstance(value, bool) or not isinstance(value, int) or value < low or (high is not None and value > high):
            raise ValueError(f"{name} 必须是整数并在允许范围内")


DEFAULT_CONFIG = AutonomyConfig()

# 测试与冒烟使用的快速节奏：把行为压回秒级，并关闭随机失败/迟疑，
# 让断言可重复。产品默认值见上面的 AutonomyConfig。
FAST_CONFIG = AutonomyConfig(
    rest_seconds=7.0,
    explore_seconds=18.0,
    observe_seconds=8.0,
    review_seconds=8.0,
    plan_seconds=12.0,
    celebrate_seconds=5.0,
    reconsider_seconds=5.0,
    check_user_seconds=8.0,
    tidy_seconds=9.0,
    create_seconds=12.0,
    study_seconds=11.0,
    play_seconds=8.0,
    remember_seconds=9.0,
    sleep_min_seconds=30.0,
    sleep_max_seconds=180.0,
    duration_jitter=0.0,
    misstep_chance=0.0,
    hesitation_chance=0.0,
    # 测试不等待"考虑"：延迟为 0 时同一拍就提交，行为与阶段 13 完全一致。
    deliberation_base_seconds=0.0,
    deliberation_extra_seconds=0.0,
    second_guess_chance=0.0,
    intent_bonus=0.0,
    max_intents=0,
    care_min_minutes=1.0,
    care_cooldown_minutes=1.0,
)


def is_night_hour(hour: int, config: AutonomyConfig = DEFAULT_CONFIG) -> bool:
    if isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour < 24:
        raise ValueError("hour 必须是 0 到 23 的整数")
    start, end = config.night_start_hour, config.night_end_hour
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end
