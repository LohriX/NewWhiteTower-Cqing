"""上网的心情闸门：额度只是上限，想不想看由当下状态决定。"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from project_pet.domain.models import Activity, InternalState, Mood
from project_pet.state.service import utc_now

_MOOD_DELTA: dict[Mood, float] = {
    Mood.CURIOUS: 0.18,
    Mood.CHEERFUL: 0.12,
    Mood.CALM: 0.03,
    Mood.FOCUSED: -0.08,
    Mood.CONFUSED: -0.16,
    Mood.TIRED: -0.28,
}


def _affect_bonus(affect: object | None) -> float:
    """把核心情绪压成一个小幅、对称的出发倾向；读不到时按中性处理。"""

    if affect is None:
        return 0.0
    valence: object = getattr(affect, "valence", None)
    security: object = getattr(affect, "security", None)
    if valence is None and isinstance(affect, (tuple, list)) and len(affect) >= 3:
        valence, security = affect[0], affect[2]
    if (
        isinstance(valence, bool)
        or not isinstance(valence, (int, float))
        or isinstance(security, bool)
        or not isinstance(security, (int, float))
    ):
        return 0.0
    bonus = float(valence) * 0.12 + (float(security) - 0.5) * 0.10
    return max(-0.18, min(0.18, bonus))


def web_desire(state: InternalState, affect: object | None = None) -> float:
    """返回此刻想上网看看的概率（0–1）。不强制用完任何额度。"""

    if state.activity is Activity.SLEEP or float(state.energy) < 20.0:
        return 0.0
    pressure = max(-1.0, min(1.0, float(state.mood_pressure)))
    base = (
        0.20
        + 0.30 * (float(state.curiosity) / 100.0)
        + 0.15 * (float(state.energy) / 100.0)
        + 0.12 * ((pressure + 1.0) / 2.0)
        - 0.06 * (float(state.focus) / 100.0)
    )
    return round(
        max(
            0.05,
            min(
                0.95,
                base + _MOOD_DELTA.get(state.mood, 0.0) + _affect_bonus(affect),
            ),
        ),
        4,
    )


class WebMoodGate:
    """在冷却到点后，按心情决定是否出发；没心情就隔一阵再想，不累积欠账。"""

    def __init__(
        self,
        state_provider: Callable[[], InternalState],
        *,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
        affect_provider: Callable[[], object] | None = None,
    ) -> None:
        self._state_provider = state_provider
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._affect_provider = affect_provider
        self._blocked_until: dict[str, datetime] = {}

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("上网心情闸门的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def allows(self, line: str) -> bool:
        """``line`` 为 reading（订阅阅读）或 search（固定搜索）。"""

        moment = self._now()
        blocked_until = self._blocked_until.get(line)
        if blocked_until is not None and moment < blocked_until:
            return False
        try:
            state = self._state_provider()
            if not isinstance(state, InternalState):
                raise TypeError("状态必须是 InternalState")
        except Exception:
            # 状态读不到时不给网络任务额外自由，过一会儿再判断。
            self._blocked_until[line] = moment + timedelta(minutes=10)
            return False
        affect: object | None = None
        if self._affect_provider is not None:
            try:
                affect = self._affect_provider()
            except Exception:
                affect = None
        chance = web_desire(state, affect)
        if chance > 0.0 and self._rng.random() < chance:
            self._blocked_until.pop(line, None)
            return True
        self._blocked_until[line] = moment + timedelta(
            minutes=self._retry_minutes(line, chance)
        )
        return False

    def _retry_minutes(self, line: str, chance: float) -> float:
        if chance <= 0.0:
            low, high = (30.0, 45.0) if line == "search" else (20.0, 35.0)
        elif chance < 0.25:
            low, high = (18.0, 30.0) if line == "search" else (10.0, 20.0)
        else:
            low, high = (8.0, 18.0) if line == "search" else (4.0, 10.0)
        return math.floor(self._rng.uniform(low, high) * 10.0) / 10.0
