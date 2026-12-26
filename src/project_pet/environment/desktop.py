"""Qt 桌面传感器：把屏幕、鼠标、在场信号合成一次 ``WorldView``。

不保存截图、不录键盘、不读窗口内容：屏幕只压成 64×36 的亮度网格算统计量，
网格随即丢弃；鼠标只记速度、停留与方向。前台窗口只取矩形与类别。
"""

from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QTime, Qt
from PySide6.QtGui import QCursor, QImage
from PySide6.QtWidgets import QApplication

from project_pet.environment.presence import read_foreground_rect, sample_presence
from project_pet.environment.vision import (
    GRID_COLS,
    GRID_ROWS,
    MouseTrail,
    MouseWatcher,
    SceneWatcher,
    ScreenVision,
)
from project_pet.environment.world import ScreenRect, WorldView
from project_pet.presentation.pet_window import PetWindow

# 抓一次屏幕比读窗口矩形贵得多，因此屏幕结论缓存一小段时间；鼠标每拍都更新。
SCREEN_TTL_SECONDS = 1.2


def pixels_from_image(image: QImage, cols: int = GRID_COLS, rows: int = GRID_ROWS):
    """把任意 QImage 压成 cols×rows 后取 RGB；失败返回 None。"""

    try:
        if image is None or image.isNull():
            return None
        small = image.scaled(
            cols,
            rows,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixels: list[tuple[int, int, int]] = []
        for y in range(small.height()):
            for x in range(small.width()):
                colour = small.pixelColor(x, y)
                pixels.append((colour.red(), colour.green(), colour.blue()))
        return pixels
    except Exception:
        return None


def sample_pixels(app) -> list[tuple[int, int, int]] | None:
    """抓一张屏幕缩略图并压成像素网格；任何失败都返回 None，不抛异常。"""

    try:
        screen = app.primaryScreen()
        if screen is None:
            return None
        pixmap = screen.grabWindow(0)
        if pixmap.isNull():
            return None
        return pixels_from_image(pixmap.toImage())
    except Exception:
        return None


class DesktopSensor:
    """持有视觉与鼠标的采样状态，按需给出 ``WorldView``。

    做成对象而不是模块级缓存，是为了让测试能各自持有一份状态、互不串味。
    """

    def __init__(
        self,
        *,
        screen_interval: float = SCREEN_TTL_SECONDS,
        cols: int = GRID_COLS,
        rows: int = GRID_ROWS,
    ) -> None:
        if screen_interval < 0:
            raise ValueError("屏幕采样间隔不能为负")
        self._interval = float(screen_interval)
        self._scenes = SceneWatcher(cols=cols, rows=rows)
        self._mouse = MouseWatcher()
        self._vision: ScreenVision | None = None
        self._vision_at = 0.0
        self._pointer_at: float | None = None

    @property
    def vision(self) -> ScreenVision | None:
        return self._vision

    @property
    def pointer(self) -> MouseTrail | None:
        return self._mouse.trail

    def look(self, app: QApplication, *, force: bool = False) -> ScreenVision | None:
        """必要时重新看一眼屏幕；间隔未到就复用上一次结论。"""

        now = time.monotonic()
        if not force and self._vision is not None and now - self._vision_at < self._interval:
            return self._vision
        pixels = sample_pixels(app)
        self._vision_at = now
        if pixels is not None:
            self._vision = self._scenes.observe(pixels)
        return self._vision

    def poll_pointer(self, point: QPoint | None = None) -> MouseTrail:
        """按调用时刻推进鼠标轨迹；供窗口的高频节拍反复调用。"""

        now = time.monotonic()
        gap = 0.0 if self._pointer_at is None else max(0.0, now - self._pointer_at)
        self._pointer_at = now
        position = QCursor.pos() if point is None else point
        return self._mouse.advance(gap, position.x(), position.y())

    def capture(self, app: QApplication, window: PetWindow) -> WorldView:
        """合成一次完整的桌面快照。"""

        center = window.frameGeometry().center()
        screen = app.screenAt(center) or app.primaryScreen()
        if screen is None:
            raise RuntimeError("当前没有可用的桌面屏幕")
        area = screen.availableGeometry()
        cursor = QCursor.pos()
        presence = sample_presence()
        pointer = self.poll_pointer(cursor)
        return WorldView(
            screen=ScreenRect(area.x(), area.y(), area.width(), area.height()),
            pet_x=window.x(),
            pet_y=window.y(),
            pet_width=window.width(),
            pet_height=window.height(),
            cursor_x=cursor.x(),
            cursor_y=cursor.y(),
            local_hour=QTime.currentTime().hour(),
            idle_seconds=None if presence is None else presence.idle_seconds,
            foreground_kind=None if presence is None else presence.foreground_kind,
            vision=self.look(app),
            pointer=pointer,
            foreground_rect=read_foreground_rect(),
        )
