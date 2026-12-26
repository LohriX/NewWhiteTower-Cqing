"""环境快照与可停放位置计算，不依赖 Qt，便于单元测试。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from project_pet.domain.models import ZONE_NAMES
from project_pet.environment.presence import PRESENCE_KINDS
from project_pet.environment.vision import MouseTrail, ScreenVision

__all__ = [
    "LARGE_WINDOW_RATIO",
    "PRESENCE_KINDS",
    "ZONE_NAMES",
    "ScreenRect",
    "WorldView",
    "choose_exploration_target",
    "normalize_window_position",
    "window_is_large",
    "zone_for_point",
]

# 前台窗口占可用屏幕面积超过这个比例，视为"你在专注用一个大窗口"。
LARGE_WINDOW_RATIO = 0.45
# 区域的唯一来源是 domain.models.ZONE_NAMES：这里只解包，不再另写一份列表。
ZONE_LEFT_TOP, ZONE_RIGHT_TOP, ZONE_LEFT_BOTTOM, ZONE_RIGHT_BOTTOM, ZONE_MIDDLE = ZONE_NAMES

# 每个区域锚点在可停放范围内的位置：0=最小边、1=正中、2=最大边。
_ZONE_SLOTS: dict[str, tuple[int, int]] = {
    ZONE_LEFT_TOP: (0, 0),
    ZONE_RIGHT_TOP: (2, 0),
    ZONE_LEFT_BOTTOM: (0, 2),
    ZONE_RIGHT_BOTTOM: (2, 2),
    ZONE_MIDDLE: (1, 1),
}

# 每个轴按三等分判断“中段”；两个轴都落在中段才算中间区。
_MIDDLE_BAND = 1.0 / 3.0


def _axis_slot(offset: float) -> int:
    """相对位置（0..1）落在三段中的哪一段：0 前段、1 中段、2 后段。"""

    if offset < _MIDDLE_BAND:
        return 0
    if offset > 1.0 - _MIDDLE_BAND:
        return 2
    return 1


def _axis_point(low: int, high: int, slot: int) -> int:
    """按槽位取一条轴上的锚点：0 最小边、1 正中、2 最大边。"""

    if slot == 0:
        return low
    if slot == 2:
        return high
    return low + (high - low) // 2


def zone_for_point(x: int, y: int, bounds: tuple[int, int, int, int]) -> str:
    """把一个屏幕坐标归到探索区域；``bounds`` 为 (min_x, max_x, min_y, max_y)。

    只有两个轴都落在中段才算“中间”，其余仍按中线分象限，正好压中线时归到
    右侧/下半——与阶段 13 之前的行为一致，只是多出了真正可达的中间区。
    """

    min_x, max_x, min_y, max_y = bounds
    span_x = max(1, max_x - min_x)
    span_y = max(1, max_y - min_y)
    offset_x = (x - min_x) / span_x
    offset_y = (y - min_y) / span_y
    if _axis_slot(offset_x) == 1 and _axis_slot(offset_y) == 1:
        return ZONE_MIDDLE
    right = offset_x >= 0.5
    bottom = offset_y >= 0.5
    if bottom:
        return ZONE_RIGHT_BOTTOM if right else ZONE_LEFT_BOTTOM
    return ZONE_RIGHT_TOP if right else ZONE_LEFT_TOP


@dataclass(frozen=True)
class ScreenRect:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (self.x, self.y)):
            raise TypeError("屏幕坐标必须是整数")
        if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (self.width, self.height)):
            raise ValueError("屏幕宽高必须是正整数")


@dataclass(frozen=True)
class WorldView:
    """某一时刻的只读桌面快照。

    除屏幕/坐标/小时外，还可以携带"用户在不在"的粗粒度信号：只有系统空闲
    时长与前台窗口的类别，不含窗口标题、路径或任何内容。
    """

    screen: ScreenRect
    pet_x: int
    pet_y: int
    pet_width: int
    pet_height: int
    cursor_x: int | None = None
    cursor_y: int | None = None
    local_hour: int | None = None
    margin: int = 24
    idle_seconds: float | None = None
    foreground_kind: str | None = None
    vision: ScreenVision | None = None
    pointer: MouseTrail | None = None
    foreground_rect: tuple[int, int, int, int] | None = None

    def __post_init__(self) -> None:
        if self.pet_width <= 0 or self.pet_height <= 0:
            raise ValueError("宠物窗口尺寸必须为正")
        if (self.cursor_x is None) != (self.cursor_y is None):
            raise ValueError("cursor_x 与 cursor_y 必须同时存在或同时为空")
        if self.local_hour is not None and (
            isinstance(self.local_hour, bool) or not isinstance(self.local_hour, int)
            or not 0 <= self.local_hour < 24
        ):
            raise ValueError("local_hour 必须是 0 到 23 的整数")
        if self.margin < 0:
            raise ValueError("margin 不能为负")
        if self.idle_seconds is not None and (
            isinstance(self.idle_seconds, bool)
            or not math.isfinite(float(self.idle_seconds))
            or float(self.idle_seconds) < 0
        ):
            raise ValueError("idle_seconds 必须是大于等于 0 的有限数字")
        if self.foreground_kind is not None and self.foreground_kind not in PRESENCE_KINDS:
            raise ValueError(f"foreground_kind 必须是 {PRESENCE_KINDS} 之一")
        if self.vision is not None and not isinstance(self.vision, ScreenVision):
            raise TypeError("vision 必须是 ScreenVision 或 None")
        if self.pointer is not None and not isinstance(self.pointer, MouseTrail):
            raise TypeError("pointer 必须是 MouseTrail 或 None")
        if self.foreground_rect is not None:
            if len(self.foreground_rect) != 4 or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in self.foreground_rect
            ):
                raise ValueError("foreground_rect 必须是四个整数")
            if self.foreground_rect[2] <= 0 or self.foreground_rect[3] <= 0:
                raise ValueError("foreground_rect 的宽高必须为正")

    @property
    def has_cursor(self) -> bool:
        return self.cursor_x is not None

    @property
    def has_presence(self) -> bool:
        return self.idle_seconds is not None

    def user_away(self, threshold_seconds: float) -> bool:
        """空闲超过阈值视为用户离开了桌面；没有在场数据时保守地当作在场。"""

        if self.idle_seconds is None:
            return False
        return float(self.idle_seconds) >= float(threshold_seconds)

    @property
    def screen_is_dark(self) -> bool:
        """屏幕平均亮度低于阈值（夜间、全屏视频或待机）。"""

        return self.vision is not None and self.vision.is_dark

    @property
    def brightness(self) -> float | None:
        """屏幕平均亮度；没有视觉采样时为 None。"""

        return None if self.vision is None else self.vision.brightness

    @property
    def screen_is_busy(self) -> bool:
        """屏幕上正有东西在明显变化（视频、游戏、滚动页面）。"""

        return self.vision is not None and self.vision.is_busy

    def screen_focus_point(self) -> tuple[int, int] | None:
        """屏幕最活跃的位置（全屏像素坐标）；没有热点时返回 None。"""

        if self.vision is None:
            return None
        point = self.vision.hotspot_point(self.screen.width, self.screen.height)
        if point is None:
            return None
        return self.screen.x + point[0], self.screen.y + point[1]

    @property
    def foreground_is_large(self) -> bool:
        """前台窗口是否占据了大部分屏幕（说明你在专注用某个大窗口）。"""

        return window_is_large(
            self.foreground_rect,
            (self.screen.x, self.screen.y, self.screen.width, self.screen.height),
        )

    def foreground_zone(self) -> str | None:
        """前台窗口中心点落在哪个探索区域；没有窗口信息时返回 None。"""

        rect = self.foreground_rect
        if rect is None:
            return None
        screen = self.screen
        return zone_for_point(
            rect[0] + rect[2] // 2,
            rect[1] + rect[3] // 2,
            (screen.x, screen.x + screen.width, screen.y, screen.y + screen.height),
        )

    def movement_bounds(self) -> tuple[int, int, int, int]:
        """返回窗口左上角可停放的 (min_x, max_x, min_y, max_y)。"""

        max_x = max(self.screen.x, self.screen.x + self.screen.width - self.pet_width - self.margin)
        max_y = max(self.screen.y + self.margin, self.screen.y + self.screen.height - self.pet_height - self.margin)
        min_x = self.screen.x + self.margin
        min_y = self.screen.y + self.margin
        if min_x > max_x:
            min_x = max_x = self.screen.x
        if min_y > max_y:
            min_y = max_y = self.screen.y
        return min_x, max_x, min_y, max_y

    @property
    def can_explore(self) -> bool:
        min_x, max_x, min_y, max_y = self.movement_bounds()
        return max_x - min_x >= 80 or max_y - min_y >= 60

    def clamp_position(self, x: int, y: int) -> tuple[int, int]:
        min_x, max_x, min_y, max_y = self.movement_bounds()
        return min(max_x, max(min_x, int(x))), min(max_y, max(min_y, int(y)))


def _rect_contains(rect: ScreenRect, x: int, y: int, width: int, height: int) -> bool:
    return (
        x >= rect.x
        and y >= rect.y
        and x + width <= rect.x + rect.width
        and y + height <= rect.y + rect.height
    )


def window_is_large(
    rect: tuple[int, int, int, int] | None, screen: tuple[int, int, int, int]
) -> bool:
    """前台窗口面积占屏幕面积的比例是否超过阈值。"""

    if rect is None:
        return False
    _x, _y, width, height = rect
    _sx, _sy, screen_width, screen_height = screen
    if width <= 0 or height <= 0 or screen_width <= 0 or screen_height <= 0:
        return False
    return width * height >= LARGE_WINDOW_RATIO * screen_width * screen_height


def _overlap_area(rect: ScreenRect, x: int, y: int, width: int, height: int) -> int:
    left = max(rect.x, x)
    top = max(rect.y, y)
    right = min(rect.x + rect.width, x + width)
    bottom = min(rect.y + rect.height, y + height)
    return max(0, right - left) * max(0, bottom - top)


def normalize_window_position(
    x: int,
    y: int,
    width: int,
    height: int,
    screens: Sequence[ScreenRect],
    *,
    margin: int = 16,
    fallback_margin: int = 48,
) -> tuple[int, int]:
    """把窗口左上角调整到可见屏幕内，纯函数支持负坐标的多显示器布局。

    - 已完整落在任一可用屏幕内：原样返回，不改变用户摆放；
    - 部分露出：留在重叠面积最大的屏幕并夹回该屏幕内；
    - 完全不可见：放到第一块屏幕（Qt 约定为首选/主屏）右下角。
    """

    if any(isinstance(value, bool) or not isinstance(value, int) for value in (x, y)):
        raise TypeError("窗口坐标必须是整数")
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value <= 0
        for value in (width, height)
    ):
        raise ValueError("窗口宽高必须是正整数")
    if not screens:
        return int(x), int(y)
    if margin < 0 or fallback_margin < 0:
        raise ValueError("边距不能为负")
    if any(_rect_contains(screen, x, y, width, height) for screen in screens):
        return int(x), int(y)

    best_screen = max(screens, key=lambda screen: _overlap_area(screen, x, y, width, height))
    overlap = _overlap_area(best_screen, x, y, width, height)
    if overlap == 0:
        screen = screens[0]
        safe_x = screen.x + screen.width - width - fallback_margin
        safe_y = screen.y + screen.height - height - fallback_margin
        return (
            min(max(screen.x, safe_x), max(screen.x, screen.x + screen.width - width)),
            min(max(screen.y, safe_y), max(screen.y, screen.y + screen.height - height)),
        )

    if width + margin * 2 <= best_screen.width:
        min_x = best_screen.x + margin
        max_x = best_screen.x + best_screen.width - width - margin
    else:
        min_x = max_x = best_screen.x + max(0, (best_screen.width - width) // 2)
    if height + margin * 2 <= best_screen.height:
        min_y = best_screen.y + margin
        max_y = best_screen.y + best_screen.height - height - margin
    else:
        min_y = max_y = best_screen.y + max(0, (best_screen.height - height) // 2)
    return min(max_x, max(min_x, int(x))), min(max_y, max(min_y, int(y)))


def choose_exploration_target(
    world: WorldView,
    *,
    recent_zones: tuple[str | None, ...],
    rng,
    random_fraction: bool = True,
    preferences: Mapping[str, float] | None = None,
    focus_zone: str | None = None,
) -> tuple[int, int, str]:
    """优先去最久没去过的区域，并叠加"这个时段该区域是否值得去"的偏好。

    ``preferences`` 以区域名为键、-1..1 为值；没有偏好时等价于纯新鲜度选择。
    ``focus_zone`` 是屏幕上正有动静的那一区，会额外加点权重——它想凑过去看。
    """

    if not world.can_explore:
        raise ValueError("当前屏幕可用范围太小，无法探索")
    min_x, max_x, min_y, max_y = world.movement_bounds()
    anchors = {
        zone: (
            _axis_point(min_x, max_x, slot_x),
            _axis_point(min_y, max_y, slot_y),
        )
        for zone, (slot_x, slot_y) in _ZONE_SLOTS.items()
    }
    last_seen = {zone: -1.0 for zone in ZONE_NAMES}
    total = max(1, len(recent_zones))
    for index, zone in enumerate(recent_zones):
        if zone in last_seen:
            # recent_zones 最新在前；索引越小越新。
            last_seen[zone] = max(last_seen[zone], (total - index) / total)
    favoured = preferences or {}
    candidates: list[tuple[float, str]] = []
    for zone in ZONE_NAMES:
        novelty = 1.0 - last_seen[zone]
        preference = max(-1.0, min(1.0, float(favoured.get(zone, 0.0))))
        jitter = rng.uniform(-0.05, 0.05) if random_fraction else 0.0
        curious = 0.18 if focus_zone is not None and zone == focus_zone else 0.0
        score = novelty * 0.72 + preference * 0.28 + curious + jitter
        candidates.append((score, zone))
    candidates.sort(key=lambda item: (-item[0], ZONE_NAMES.index(item[1])))
    zone = candidates[0][1]
    anchor_x, anchor_y = anchors[zone]
    span_x = max(1, int((max_x - min_x) * 0.15))
    span_y = max(1, int((max_y - min_y) * 0.15))
    if random_fraction:
        x = anchor_x + rng.randint(-span_x, span_x)
        y = anchor_y + rng.randint(-span_y, span_y)
    else:
        x, y = anchor_x, anchor_y
    x, y = world.clamp_position(x, y)
    return int(x), int(y), zone
