"""桌宠的微动作：注视、眨眼、步伐、情绪符号。

这一层刻意不依赖 Qt：所有量都用纯数字（像素、角度、秒）表达，窗口只负责把它们
画出来。这样做有两个好处：微动作的时序可以直接用普通单元测试验证；调参不用起窗口。

约定：输入的时间都是秒，角度都是度，位移都是"素材画布像素"。

呼吸的节奏也在这里：不同心情只改"呼吸快慢/幅度、眨眼间隔、步频与颠簸"，
不改动画素材，也不影响决策。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Protocol

# 注视最多让身体倾斜多少、平移多少：再大就会盖住脚下阴影，显得像在摔倒。
DEFAULT_MAX_SHIFT_PX = 3.0
DEFAULT_MAX_TILT_DEGREES = 5.0

# 眨眼压扁的最大比例：只压 4.5%，再多就变成"点头"而不是"眨一下"。
DEFAULT_BLINK_CLOSE_RATIO = 0.045
DEFAULT_BLINK_DURATION = 0.13

# 默认呼吸：每 1.1 弧度/秒一个周期，上下 1.6 像素。
DEFAULT_BREATH_RATE = 1.1
DEFAULT_BREATH_AMPLITUDE_PX = 1.6


@dataclass(frozen=True)
class BodyTempo:
    """心情对"身体节奏"的影响；只放大/缩小既有微动作，不新增动作。"""

    breath_rate: float = DEFAULT_BREATH_RATE
    breath_amplitude_px: float = DEFAULT_BREATH_AMPLITUDE_PX
    blink_interval_scale: float = 1.0
    step_cadence_scale: float = 1.0
    step_bob_scale: float = 1.0

    def __post_init__(self) -> None:
        for label, value in (
            ("breath_rate", self.breath_rate),
            ("breath_amplitude_px", self.breath_amplitude_px),
            ("blink_interval_scale", self.blink_interval_scale),
            ("step_cadence_scale", self.step_cadence_scale),
            ("step_bob_scale", self.step_bob_scale),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{label} 必须是大于 0 的有限数字")


# 心情 → 身体节奏。数值刻意很轻：看得出来的只是"今天步子快一点/眨眼慢一点"。
MOOD_TEMPOS: dict[str, BodyTempo] = {
    "calm": BodyTempo(),
    "cheerful": BodyTempo(
        breath_rate=1.45,
        breath_amplitude_px=2.1,
        blink_interval_scale=0.85,
        step_cadence_scale=1.18,
        step_bob_scale=1.25,
    ),
    "tired": BodyTempo(
        breath_rate=0.75,
        breath_amplitude_px=1.25,
        blink_interval_scale=1.5,
        step_cadence_scale=0.82,
        step_bob_scale=0.8,
    ),
    "curious": BodyTempo(
        breath_rate=1.2,
        breath_amplitude_px=1.8,
        blink_interval_scale=0.9,
        step_cadence_scale=1.05,
        step_bob_scale=1.1,
    ),
    "focused": BodyTempo(
        breath_rate=0.9,
        breath_amplitude_px=1.35,
        blink_interval_scale=1.15,
        step_cadence_scale=0.95,
        step_bob_scale=0.9,
    ),
    "confused": BodyTempo(
        breath_rate=1.0,
        breath_amplitude_px=1.5,
        blink_interval_scale=1.0,
        step_cadence_scale=0.9,
        step_bob_scale=0.95,
    ),
}


def tempo_for_mood(mood: str | None) -> BodyTempo:
    """心情名 → 身体节奏；未知或缺失一律退回平静，永不让窗口起不来。"""

    if not isinstance(mood, str):
        return MOOD_TEMPOS["calm"]
    return MOOD_TEMPOS.get(mood.strip().lower(), MOOD_TEMPOS["calm"])

class RandomSource(Protocol):
    def uniform(self, low: float, high: float) -> float: ...


@dataclass(frozen=True)
class Pose:
    """一帧的身体姿态，全部相对"静息"位置。"""

    dx: float = 0.0
    dy: float = 0.0
    tilt: float = 0.0
    squash: float = 1.0

    @property
    def is_resting(self) -> bool:
        return (
            abs(self.dx) < 0.05
            and abs(self.dy) < 0.05
            and abs(self.tilt) < 0.05
            and abs(self.squash - 1.0) < 0.005
        )


def _clamp_unit(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(-1.0, min(1.0, float(value)))


def _approach(current: float, target: float, factor: float) -> float:
    """指数逼近一步；``factor`` 已按帧长折算，因此与帧率无关。"""

    return current + (target - current) * factor


class GazeTracker:
    """把"光标在哪个方向"平滑成轻微的身体倾斜与位移。

    目标值是 -1 到 1 的归一化方向，实际幅度由 ``max_shift_px`` / ``max_tilt_degrees``
    收缩——桌宠不应该像被线牵着一样瞬间转头，所以走指数逼近而不是瞬移。
    """

    def __init__(
        self,
        *,
        max_shift_px: float = DEFAULT_MAX_SHIFT_PX,
        max_tilt_degrees: float = DEFAULT_MAX_TILT_DEGREES,
        response_per_second: float = 9.0,
    ) -> None:
        if max_shift_px < 0 or not math.isfinite(max_shift_px):
            raise ValueError("max_shift_px 必须是大于等于 0 的有限数字")
        if max_tilt_degrees < 0 or not math.isfinite(max_tilt_degrees):
            raise ValueError("max_tilt_degrees 必须是大于等于 0 的有限数字")
        if response_per_second <= 0 or not math.isfinite(response_per_second):
            raise ValueError("response_per_second 必须是大于 0 的有限数字")
        self._max_shift = float(max_shift_px)
        self._max_tilt = float(max_tilt_degrees)
        self._response = float(response_per_second)
        self._target_x = 0.0
        self._target_y = 0.0
        self._x = 0.0
        self._y = 0.0

    @property
    def at_rest(self) -> bool:
        return (
            abs(self._x) < 0.02
            and abs(self._y) < 0.02
            and abs(self._target_x) < 0.02
            and abs(self._target_y) < 0.02
        )

    def aim(self, dx: float, dy: float) -> None:
        """``dx`` / ``dy`` 是 -1 到 1 的归一化方向；超出范围会被夹取。"""

        self._target_x = _clamp_unit(dx)
        self._target_y = _clamp_unit(dy)

    def look_away(self) -> None:
        self.aim(0.0, 0.0)

    def advance(self, dt: float) -> tuple[float, float, float]:
        """推进一步，返回 ``(dx, dy, tilt)``。"""

        if not math.isfinite(dt) or dt < 0:
            raise ValueError("注视推进时间必须是大于等于 0 的有限秒数")
        factor = 1.0 - math.exp(-self._response * dt)
        self._x = _approach(self._x, self._target_x, factor)
        self._y = _approach(self._y, self._target_y, factor)
        return (
            self._x * self._max_shift,
            self._y * self._max_shift * 0.45,
            self._x * self._max_tilt,
        )


class BlinkController:
    """随机间隔眨一下眼：返回一个 1.0 附近向下压的缩放系数。"""

    def __init__(
        self,
        *,
        rng: RandomSource | None = None,
        min_seconds: float = 3.0,
        max_seconds: float = 7.5,
        duration: float = DEFAULT_BLINK_DURATION,
        close_ratio: float = DEFAULT_BLINK_CLOSE_RATIO,
    ) -> None:
        if min_seconds <= 0 or max_seconds < min_seconds:
            raise ValueError("眨眼间隔必须满足 0 < min_seconds <= max_seconds")
        if duration <= 0 or not math.isfinite(duration):
            raise ValueError("眨眼时长必须是大于 0 的有限秒数")
        if not 0.0 <= close_ratio <= 0.3:
            raise ValueError("眨眼压缩比例必须在 0 到 0.3 之间")
        self._rng = rng or random.Random()
        self._min = float(min_seconds)
        self._max = float(max_seconds)
        self._base_min = self._min
        self._base_max = self._max
        self._interval_scale = 1.0
        self._duration = float(duration)
        self._close_ratio = float(close_ratio)
        self._remaining = self._next_gap()
        self._progress: float | None = None

    @property
    def blinking(self) -> bool:
        return self._progress is not None

    def _next_gap(self) -> float:
        return self._rng.uniform(self._min, self._max)

    def reset(self) -> None:
        self._remaining = self._next_gap()
        self._progress = None

    def set_interval_scale(self, scale: float) -> None:
        """按心情缩放眨眼间隔；正在眨的那一下不打断，下一次间隔生效。"""

        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("眨眼间隔倍数必须是大于 0 的有限数字")
        if abs(scale - self._interval_scale) < 1e-9:
            return
        self._interval_scale = float(scale)
        self._min = self._base_min * scale
        self._max = self._base_max * scale
        if self._progress is None:
            self._remaining = self._next_gap()

    def advance(self, dt: float) -> float:
        """推进一步，返回垂直缩放系数（1.0 表示睁着眼）。"""

        if not math.isfinite(dt) or dt < 0:
            raise ValueError("眨眼推进时间必须是大于等于 0 的有限秒数")
        if self._progress is None:
            self._remaining -= dt
            if self._remaining > 0:
                return 1.0
            self._progress = 0.0
            dt = -self._remaining
            self._remaining = 0.0
        self._progress += dt
        if self._progress >= self._duration:
            self._progress = None
            self._remaining = self._next_gap()
            return 1.0
        # 半周正弦：睁开 → 闭合 → 睁开，比线性更自然。
        closed = math.sin(math.pi * (self._progress / self._duration))
        return 1.0 - self._close_ratio * closed


class StepRhythm:
    """走路时的上下颠簸与落脚节拍；停步后自动回到静止。"""

    def __init__(
        self,
        *,
        steps_per_second: float = 2.6,
        bob_px: float = 1.5,
        settle_seconds: float = 0.18,
    ) -> None:
        if steps_per_second <= 0 or not math.isfinite(steps_per_second):
            raise ValueError("步频必须是大于 0 的有限数字")
        if bob_px < 0 or not math.isfinite(bob_px):
            raise ValueError("颠簸幅度必须是大于等于 0 的有限数字")
        if settle_seconds < 0 or not math.isfinite(settle_seconds):
            raise ValueError("停步回落时长必须是大于等于 0 的有限数字")
        self._omega = math.tau * float(steps_per_second)
        self._bob_px = float(bob_px)
        self._base_omega = self._omega
        self._base_bob = self._bob_px
        self._settle = float(settle_seconds)
        self._phase = 0.0
        self._weight = 0.0

    @property
    def walking(self) -> bool:
        return self._weight > 0.01

    def set_scale(self, *, cadence_scale: float, bob_scale: float) -> None:
        """按心情缩放步频与颠簸；走路途中改也平滑生效。"""

        for label, value in (("cadence_scale", cadence_scale), ("bob_scale", bob_scale)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{label} 必须是大于 0 的有限数字")
        self._omega = self._base_omega * float(cadence_scale)
        self._bob_px = self._base_bob * float(bob_scale)

    def advance(self, dt: float, *, walking: bool) -> tuple[float, bool]:
        """推进一步，返回 ``(dy, 是否刚落脚)``；``dy`` 为负表示向上。"""

        if not math.isfinite(dt) or dt < 0:
            raise ValueError("步伐推进时间必须是大于等于 0 的有限秒数")
        if walking:
            self._weight = min(1.0, self._weight + dt * 6.0)
        else:
            self._weight = max(
                0.0, self._weight - dt / self._settle if self._settle else 0.0
            )
        if self._weight <= 0.0:
            self._phase = 0.0
            return 0.0, False
        previous = math.sin(self._phase)
        self._phase = (self._phase + self._omega * dt) % math.tau
        current = math.sin(self._phase)
        # 只有落地那一瞬扬尘：sin 由负转正。
        stepped = previous < 0.0 <= current and walking
        return -abs(current) * self._bob_px * self._weight, stepped


@dataclass(frozen=True)
class MotionFrame:
    """一帧的全部身体姿态；窗口只读它，不再自己算时间。"""

    pose: Pose
    stepped: bool
    walking: bool
    # 呼吸带来的上下位移；由心情决定快慢与幅度，窗口直接画。
    breath_px: float = 0.0

    @property
    def resting(self) -> bool:
        return self.pose.is_resting and not self.walking


class BodyMotion:
    """把注视、眨眼、步伐合成一个 ``MotionFrame``，是窗口唯一的微动作入口。"""

    def __init__(
        self,
        *,
        rng: RandomSource | None = None,
        max_shift_px: float = DEFAULT_MAX_SHIFT_PX,
        max_tilt_degrees: float = DEFAULT_MAX_TILT_DEGREES,
    ) -> None:
        self._rng = rng or random.Random()
        self._blink = BlinkController(rng=self._rng)
        self._steps = StepRhythm()
        self._gaze = GazeTracker(
            max_shift_px=max_shift_px, max_tilt_degrees=max_tilt_degrees
        )
        self._landing = 0.0
        self._previous_state: str | None = None
        self._tempo = MOOD_TEMPOS["calm"]
        self._breath_phase = 0.0

    @property
    def gaze(self) -> GazeTracker:
        return self._gaze

    @property
    def blinking(self) -> bool:
        return self._blink.blinking

    def aim_at(self, dx: float, dy: float) -> None:
        self._gaze.aim(dx, dy)

    def look_away(self) -> None:
        self._gaze.look_away()

    def note_state(self, name: str) -> None:
        """状态切换时给一次落地回弹：走动停下、醒来那一下都靠它。"""

        if name != self._previous_state:
            if self._previous_state is not None and name in {"idle", "sleep", "happy"}:
                self._landing = 1.0
            self._previous_state = name

    def set_mood(self, mood: str | None) -> None:
        """换心情时只调整呼吸/眨眼/步伐参数；未知心情退回平静。"""

        tempo = tempo_for_mood(mood)
        if tempo == self._tempo:
            return
        self._tempo = tempo
        self._blink.set_interval_scale(tempo.blink_interval_scale)
        self._steps.set_scale(
            cadence_scale=tempo.step_cadence_scale,
            bob_scale=tempo.step_bob_scale,
        )

    def reset_blink(self) -> None:
        self._blink.reset()

    def advance(self, dt: float, *, state_name: str) -> MotionFrame:
        if not math.isfinite(dt) or dt < 0:
            raise ValueError("微动作推进时间必须是大于等于 0 的有限秒数")
        dx, dy, tilt = self._gaze.advance(dt)
        walking = state_name == "walk"
        step_dy, stepped = self._steps.advance(dt, walking=walking)
        blink_scale = self._blink.advance(dt)
        self._breath_phase = (
            self._breath_phase + dt * self._tempo.breath_rate
        ) % math.tau
        breath_px = math.sin(self._breath_phase) * self._tempo.breath_amplitude_px
        # 落地回弹在 0.16 秒内衰减，幅度很小，只用来"卸力"。
        self._landing = max(0.0, self._landing - dt / 0.16)
        landing_scale = 1.0 - 0.05 * self._landing
        squash = blink_scale * landing_scale
        if state_name == "sleep":
            # 睡着时不眨眼、不颠簸，也不追着光标转头。
            squash = 1.0
            step_dy = 0.0
            stepped = False
            dx, dy, tilt = 0.0, 0.0, 0.0
        return MotionFrame(
            pose=Pose(dx=dx, dy=dy + step_dy, tilt=tilt, squash=squash),
            stepped=stepped,
            walking=walking,
            breath_px=breath_px,
        )
def thinking_dot_alphas(
    elapsed: float, *, count: int = 3, period: float = 1.05
) -> tuple[float, ...]:
    """思考时头顶三个点的亮度：依次点亮，最后一颗亮完一起熄灭。"""

    if count < 1:
        raise ValueError("思考点的数量必须是正整数")
    if period <= 0 or not math.isfinite(period):
        raise ValueError("思考点周期必须是大于 0 的有限秒数")
    if not math.isfinite(elapsed) or elapsed < 0:
        raise ValueError("思考点时间是大于等于 0 的有限秒数")
    cycle = elapsed % period
    slot = period / (count + 1)
    alphas: list[float] = []
    for index in range(count):
        start = slot * index
        if cycle < start:
            alphas.append(0.0)
            continue
        # 点亮后保持，直到本轮结束；点亮用 0.14 秒的过渡，避免硬跳。
        alphas.append(min(1.0, (cycle - start) / 0.14))
    return tuple(alphas)
