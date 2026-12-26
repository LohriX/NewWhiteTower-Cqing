"""屏幕与鼠标的只读视觉感知。

这一层只产出数字：屏幕被压成一张 ``cols × rows`` 的亮度网格，算完立刻丢弃，
不保存任何帧；鼠标只记速度、停留时长与来回摆动的程度。所有量都是 0..1 或
像素/秒，因此整层不依赖 Qt，可以直接用普通单元测试覆盖。
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "BUSY_CHANGE",
    "DARK_BRIGHTNESS",
    "GRID_COLS",
    "GRID_ROWS",
    "HOTSPOT_DELTA",
    "SCENE_KINDS",
    "MouseTrail",
    "MouseWatcher",
    "SceneWatcher",
    "ScreenVision",
    "classify_scene",
    "mean_luminance",
    "screen_vision",
]

# 场景类别：暗、满屏文字、会动的影像、其它。
SCENE_KINDS = ("dark", "text", "media", "mixed")

# 低于这个平均亮度视为"屏幕暗下来了"（夜间/待机/全屏视频）。
DARK_BRIGHTNESS = 0.12
# 变化超过这个比例，画面就算"在动"；再高一点算"正忙"。
MEDIA_CHANGE = 0.20
BUSY_CHANGE = 0.25
# 平均饱和度高于此值说明画面有大量色彩；低于 TEXT_COLOR 说明基本是灰白文字。
MEDIA_COLOR = 0.35
TEXT_COLOR = 0.15
TEXT_CHANGE = 0.06
# 单个网格的亮度跳变超过这个值才算"这一块在动"。
HOTSPOT_DELTA = 0.12

GRID_COLS = 64
GRID_ROWS = 36
HOTSPOT_LIMIT = 3

_RED, _GREEN, _BLUE = 0.2126, 0.7152, 0.0722


def _unit(value: object, label: str) -> float:
    """校验一个 0..1 的数字；布尔值单独挡掉，避免 True 被当成 1.0。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} 必须是数字")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{label} 必须在 0 到 1 之间")
    return number


def _luminance(pixel: tuple[int, int, int]) -> float:
    """按 Rec.709 权重把 RGB 折成 0..1 的亮度。"""

    red, green, blue = pixel
    return (_RED * red + _GREEN * green + _BLUE * blue) / 255.0


def _saturation(pixel: tuple[int, int, int]) -> float:
    """HSL 里的饱和度：纯灰为 0，纯色为 1。"""

    red, green, blue = pixel
    high = max(red, green, blue)
    if high <= 0:
        return 0.0
    return (high - min(red, green, blue)) / high


def mean_luminance(pixels: Sequence[tuple[int, int, int]]) -> float:
    """一组像素的平均亮度（0..1）；空列表按全黑处理。"""

    if not pixels:
        return 0.0
    return round(sum(_luminance(pixel) for pixel in pixels) / len(pixels), 4)


def classify_scene(brightness: float, colorfulness: float, change: float) -> str:
    """按亮度、饱和度、变化比例给场景归类；顺序即优先级。"""

    if brightness <= DARK_BRIGHTNESS:
        return "dark"
    if change >= MEDIA_CHANGE or colorfulness >= MEDIA_COLOR:
        return "media"
    if colorfulness <= TEXT_COLOR and change <= TEXT_CHANGE:
        return "text"
    return "mixed"


@dataclass(frozen=True)
class ScreenVision:
    """一次屏幕采样的结论：只有统计量，没有任何图像。"""

    brightness: float
    colorfulness: float = 0.0
    change: float = 0.0
    hotspots: tuple[tuple[float, float], ...] = ()
    kind: str = "mixed"

    def __post_init__(self) -> None:
        object.__setattr__(self, "brightness", _unit(self.brightness, "brightness"))
        object.__setattr__(self, "colorfulness", _unit(self.colorfulness, "colorfulness"))
        object.__setattr__(self, "change", _unit(self.change, "change"))
        if self.kind not in SCENE_KINDS:
            raise ValueError(f"kind 必须是 {SCENE_KINDS} 之一")
        spots: list[tuple[float, float]] = []
        for spot in self.hotspots:
            if len(spot) != 2:
                raise ValueError("hotspots 的每一项必须是 (x, y) 二元组")
            spots.append((_unit(spot[0], "hotspot.x"), _unit(spot[1], "hotspot.y")))
        object.__setattr__(self, "hotspots", tuple(spots))

    @property
    def is_dark(self) -> bool:
        return self.brightness <= DARK_BRIGHTNESS

    @property
    def is_busy(self) -> bool:
        """画面在明显变化（视频、游戏、滚动页面）。"""

        return self.change >= BUSY_CHANGE

    def hotspot_point(self, width: int, height: int) -> tuple[int, int] | None:
        """最活跃的那一块落在屏幕上的像素坐标；没有热点时返回 None。"""

        if not self.hotspots:
            return None
        x_ratio, y_ratio = self.hotspots[0]
        return int(x_ratio * max(1, width)), int(y_ratio * max(1, height))

    def describe(self) -> str:
        """给气泡与提示词用的一句话。"""

        if self.kind == "dark":
            return "屏幕暗下来了"
        if self.kind == "media":
            return "屏幕上正放着会动的画面" if self.is_busy else "屏幕上有一大片色彩"
        if self.kind == "text":
            return "屏幕上是密密麻麻的文字"
        return "屏幕上开着普通的窗口"


def screen_vision(
    *,
    brightness: float,
    colorfulness: float = 0.0,
    change: float = 0.0,
    hotspots: Sequence[tuple[float, float]] = (),
    kind: str | None = None,
) -> ScreenVision:
    """构造一条视觉结论；``kind`` 省略时按三个数值自动归类。"""

    value = _unit(brightness, "brightness")
    colour = _unit(colorfulness, "colorfulness")
    delta = _unit(change, "change")
    return ScreenVision(
        brightness=value,
        colorfulness=colour,
        change=delta,
        hotspots=tuple((float(x), float(y)) for x, y in hotspots),
        kind=kind or classify_scene(value, colour, delta),
    )


@dataclass(frozen=True)
class MouseTrail:
    """光标这一小段时间的动向；速度单位是像素/秒。"""

    speed: float
    moving: bool
    dwell_seconds: float
    direction: float | None = None
    jitter: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.speed, bool) or not isinstance(self.speed, (int, float)):
            raise TypeError("speed 必须是数字")
        if not math.isfinite(float(self.speed)) or float(self.speed) < 0:
            raise ValueError("speed 必须是大于等于 0 的有限数字")
        if float(self.dwell_seconds) < 0:
            raise ValueError("dwell_seconds 不能为负")
        if self.direction is not None and not 0.0 <= float(self.direction) < 360.0:
            raise ValueError("direction 必须在 0 到 360 度之间")
        _unit(self.jitter, "jitter")

    def describe(self) -> str:
        """给气泡与提示词用的一句话。"""

        if self.jitter >= 0.6:
            return "你在屏幕上反复来回"
        if self.speed >= 900.0:
            return "你的鼠标动得很快"
        if self.moving:
            return "你在轻轻移动鼠标"
        if self.dwell_seconds >= 6.0:
            return "光标停在原处，大概在看东西"
        return "鼠标很安静"


class MouseWatcher:
    """按固定节奏喂光标坐标，得到速度、停留与来回摆动程度。"""

    def __init__(
        self,
        *,
        window_seconds: float = 1.2,
        stop_px: float = 3.0,
        smoothing: float = 0.35,
    ) -> None:
        if window_seconds <= 0 or not math.isfinite(window_seconds):
            raise ValueError("窗口时长必须是大于 0 的有限秒数")
        if stop_px < 0 or not math.isfinite(stop_px):
            raise ValueError("静止阈值必须是大于等于 0 的有限数字")
        if not 0.0 < smoothing <= 1.0:
            raise ValueError("平滑系数必须在 (0, 1] 内")
        self._window = float(window_seconds)
        self._stop_px = float(stop_px)
        self._smoothing = float(smoothing)
        self._x: int | None = None
        self._y: int | None = None
        self._elapsed = 0.0
        self._dwell = 0.0
        self._speed = 0.0
        self._direction: float | None = None
        self._trail: deque[tuple[float, float, float]] = deque()

    @property
    def trail(self) -> MouseTrail:
        return self._trail_value(moving=self._speed > 0.0)

    def _trail_value(self, *, moving: bool) -> MouseTrail:
        return MouseTrail(
            speed=round(self._speed, 3),
            moving=moving,
            dwell_seconds=round(self._dwell, 3),
            direction=self._direction,
            jitter=round(self._jitter(), 4),
        )

    def _jitter(self) -> float:
        """路径长度与首尾距离之比：直线为 0，来回摆动接近 1。"""

        if len(self._trail) < 3:
            return 0.0
        path = 0.0
        previous = self._trail[0]
        for point in list(self._trail)[1:]:
            path += math.hypot(point[1] - previous[1], point[2] - previous[2])
            previous = point
        first, last = self._trail[0], self._trail[-1]
        span = math.hypot(last[1] - first[1], last[2] - first[2])
        if path <= 1e-6:
            return 0.0
        return max(0.0, min(1.0, 1.0 - span / path))

    def advance(self, dt: float, x: int, y: int) -> MouseTrail:
        """推进一步；``dt`` 是距上次调用的秒数。"""

        if not math.isfinite(dt) or dt < 0:
            raise ValueError("鼠标推进时间必须是大于等于 0 的有限秒数")
        if self._x is None or self._y is None or dt <= 0:
            self._x, self._y = int(x), int(y)
            self._trail.clear()
            self._trail.append((0.0, float(x), float(y)))
            return self._trail_value(moving=False)
        dist = math.hypot(x - self._x, y - self._y)
        instant = dist / dt
        self._speed += (instant - self._speed) * self._smoothing
        moving = dist > self._stop_px
        self._dwell = 0.0 if moving else self._dwell + dt
        if moving:
            angle = math.degrees(math.atan2(y - self._y, x - self._x))
            self._direction = round(angle % 360.0, 2)
        self._elapsed += dt
        self._trail.append((self._elapsed, float(x), float(y)))
        while self._trail and self._elapsed - self._trail[0][0] > self._window:
            self._trail.popleft()
        self._x, self._y = int(x), int(y)
        return self._trail_value(moving=moving)


class SceneWatcher:
    """把一张缩略图网格压成 ``ScreenVision``，并与上一张比较出"哪里在动"。"""

    def __init__(
        self,
        *,
        cols: int = GRID_COLS,
        rows: int = GRID_ROWS,
        hotspot_limit: int = HOTSPOT_LIMIT,
    ) -> None:
        if cols < 2 or rows < 2:
            raise ValueError("网格的宽高至少为 2")
        if hotspot_limit < 0:
            raise ValueError("热点数量不能为负")
        self._cols = int(cols)
        self._rows = int(rows)
        self._limit = int(hotspot_limit)
        self._previous: tuple[float, ...] | None = None

    @property
    def cols(self) -> int:
        return self._cols

    @property
    def rows(self) -> int:
        return self._rows

    def reset(self) -> None:
        self._previous = None

    def observe(self, pixels: Sequence[tuple[int, int, int]]) -> ScreenVision:
        """压平的一张网格（行优先）；长度必须等于 ``cols × rows``。"""

        expected = self._cols * self._rows
        if len(pixels) != expected:
            raise ValueError(f"像素数量必须是 {expected}")
        lums = tuple(_luminance(pixel) for pixel in pixels)
        brightness = round(sum(lums) / expected, 4)
        colorfulness = round(
            sum(_saturation(pixel) for pixel in pixels) / expected, 4
        )
        previous = self._previous
        change, spots = 0.0, []
        if previous is not None:
            deltas = [abs(current - before) for current, before in zip(lums, previous)]
            change = round(sum(deltas) / expected, 4)
            spots = self._hotspots(deltas)
        self._previous = lums
        return screen_vision(
            brightness=brightness,
            colorfulness=colorfulness,
            change=change,
            hotspots=spots,
        )

    def _hotspots(self, deltas: Sequence[float]) -> list[tuple[float, float]]:
        if self._limit == 0:
            return []
        ranked = sorted(
            range(len(deltas)), key=lambda index: -deltas[index]
        )[: self._limit]
        spots: list[tuple[float, float]] = []
        for index in ranked:
            if deltas[index] < HOTSPOT_DELTA:
                continue
            row, col = divmod(index, self._cols)
            spots.append(
                (
                    round(col / max(1, self._cols - 1), 4),
                    round(row / max(1, self._rows - 1), 4),
                )
            )
        return spots
