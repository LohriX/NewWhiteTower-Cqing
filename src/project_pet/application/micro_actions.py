"""微动作：5–15 秒级的张望、伸懒腰、瞄一眼、打哈欠。

设计边界（很重要）：

- 微动作**只改显示动画**，1 秒左右自动复原，不创建自主行为、不改内部状态、
  不写数据库，因此不会和自主循环抢"它在做什么"的决定权；
- 拖动中、赶路中、暂停时不插嘴，避免看起来像抽搐；
- 全部是本节制的随机节拍，不需要任何外部信号，失败也不影响主循环。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class MicroActionTarget(Protocol):
    """微动作需要的最小窗口能力；真实实现是 ``PetWindow``。"""

    def flash_state(self, name: str, *, seconds: float = 1.2) -> None: ...


@dataclass(frozen=True)
class MicroAction:
    """一次微动作：显示状态、持续秒数与随机权重。"""

    key: str
    state: str
    seconds: float
    weight: float
    label: str

    def __post_init__(self) -> None:
        if not self.key or not self.state:
            raise ValueError("key 与 state 不能为空")
        if not 0.2 <= float(self.seconds) <= 4.0:
            raise ValueError("seconds 必须在 0.2 到 4.0 之间")
        if float(self.weight) <= 0:
            raise ValueError("weight 必须大于 0")


MICRO_ACTIONS: tuple[MicroAction, ...] = (
    MicroAction("glance", "think", 1.3, 3.0, "往旁边看了一眼"),
    MicroAction("look_around", "think", 1.0, 2.4, "四处张望一下"),
    MicroAction("stretch", "happy", 1.6, 1.4, "伸了个懒腰"),
    MicroAction("fidget", "confused", 1.0, 1.0, "愣了一下"),
    MicroAction("yawn", "sleep", 1.5, 0.9, "打了个哈欠"),
)

# 两次微动作之间的间隔范围；再密就显得坐立不安了。
MIN_INTERVAL_SECONDS = 6.0
MAX_INTERVAL_SECONDS = 15.0
# 用户明显不在时，微动作换成更"安静"的组合（张望与哈欠）。
AWAY_IDLE_SECONDS = 300.0


class MicroActionController:
    """按随机节拍给宠物安排一点"活着"的小动作。"""

    def __init__(
        self,
        window: MicroActionTarget,
        *,
        rng: random.Random | None = None,
        clock: Callable[[], float] | None = None,
        enabled: Callable[[], bool] | None = None,
        min_interval: float = MIN_INTERVAL_SECONDS,
        max_interval: float = MAX_INTERVAL_SECONDS,
    ) -> None:
        if not 0 < min_interval <= max_interval:
            raise ValueError("微动作间隔必须满足 0 < min_interval <= max_interval")
        self._window = window
        self._rng = rng or random.Random()
        self._clock = clock or time.monotonic
        self._enabled = enabled or (lambda: True)
        self._min_interval = float(min_interval)
        self._max_interval = float(max_interval)
        self._next_at = 0.0
        self.last_action: MicroAction | None = None

    @property
    def next_at(self) -> float:
        return self._next_at

    def _schedule(self, now: float) -> None:
        self._next_at = now + self._rng.uniform(self._min_interval, self._max_interval)

    def _pick(self, *, user_away: bool) -> MicroAction:
        if user_away:
            candidates = tuple(
                action for action in MICRO_ACTIONS
                if action.key in ("look_around", "yawn", "glance")
            )
        else:
            candidates = MICRO_ACTIONS
        total = sum(action.weight for action in candidates)
        roll = self._rng.uniform(0.0, total)
        for action in candidates:
            roll -= action.weight
            if roll <= 0:
                return action
        return candidates[-1]

    def maybe_act(
        self,
        *,
        now: float | None = None,
        paused: bool = False,
        busy: bool = False,
        idle_seconds: float | None = None,
    ) -> MicroAction | None:
        """到点就做一次微动作；不合适时只顺延，不报错。

        ``busy`` 表示宠物此刻正在被拖动或赶路，这时插微动作会看起来像抽搐。
        """

        moment = self._clock() if now is None else float(now)
        if not self._enabled() or paused:
            return None
        if self._next_at <= 0.0:
            # 首次调用只安排节拍，不立刻动，避免启动瞬间就抖一下。
            self._schedule(moment)
            return None
        if moment < self._next_at or busy:
            return None
        self._schedule(moment)
        user_away = idle_seconds is not None and float(idle_seconds) >= AWAY_IDLE_SECONDS
        action = self._pick(user_away=user_away)
        try:
            self._window.flash_state(action.state, seconds=action.seconds)
        except Exception:
            return None
        self.last_action = action
        return action
