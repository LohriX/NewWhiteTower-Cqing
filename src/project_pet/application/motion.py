"""宠物在桌面上的自主移动与可见位置维护：帧定时器、步进计算、到达结算，
以及屏幕拔插 / 分辨率 / DPI 变化后的窗口回位。"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from project_pet.autonomy.service import AutonomyService
from project_pet.environment.world import ScreenRect, normalize_window_position
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService

# 沿用运行时的日志通道：日志文件格式（tools/soak_watch.py 的正则）保持不变。
logger = logging.getLogger("project_pet.application.runtime")


class PetMotionController:
    """把自主引擎给出的 ``motion_target`` 翻译成窗口位移，并在显示器变化后回位。

    运行时只负责在心跳、暂停/继续、显示/隐藏、拖动结束等时刻调用
    :meth:`sync`，告诉控制器"现在能不能动"；控制器自己持有 ``QTimer``、
    速度与每帧时长，不读写状态存储，也不发布状态。到达目标时它调用注入的
    ``on_arrived`` 回调，由运行时结算自主步骤并发布动画/状态。

    显示器监听（``screenAdded``/``screenRemoved``/几何与 DPI 信号）也收在
    这里：变化后延迟一拍调用 :meth:`ensure_window_visible` 把窗口夹回可见
    区域，并通过注入的 ``resync`` 回调让运行时重新同步移动状态。
    """

    def __init__(
        self,
        app: QApplication,
        window: PetWindow,
        autonomy: AutonomyService | None = None,
        *,
        interval_ms: int = 40,
        speed_px_per_second: float = 90.0,
        on_arrived: Callable[[], None] | None = None,
        state: PetStateService | None = None,
        is_autonomy_enabled: Callable[[], bool] | None = None,
        resync: Callable[[], None] | None = None,
    ) -> None:
        self.app = app
        self.window = window
        self.autonomy = autonomy
        self.state = state
        self._is_autonomy_enabled = is_autonomy_enabled
        self._resync = resync
        self._on_arrived = on_arrived
        self._frame_seconds = interval_ms / 1000.0
        self._speed = float(speed_px_per_second)
        # 这几个开关由 sync() 更新；handle_frame() 只读它们，避免移动控制器
        # 反过来依赖状态服务。
        self._enabled = True
        self._paused = False
        self._started = False
        self._finished = False
        self.timer = QTimer(app)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.handle_frame)
        # 显示器变化后合并成一次检查，避免多屏同时发信号时连续回位。
        self.display_check_timer = QTimer(app)
        self.display_check_timer.setSingleShot(True)
        self.display_check_timer.setInterval(150)
        self.display_check_timer.timeout.connect(self.ensure_window_visible)
        self._watched_screen_ids: set[int] = set()
        self._watch_display_environment()

    @property
    def frame_seconds(self) -> float:
        return self._frame_seconds

    @property
    def speed_px_per_second(self) -> float:
        return self._speed

    def sync(
        self,
        *,
        enabled: bool,
        paused: bool,
        started: bool,
        finished: bool = False,
        autonomy: AutonomyService | None = None,
        window: PetWindow | None = None,
    ) -> None:
        """按当前运行状态启动或停止帧定时器。

        判断条件与拆分前的 ``_sync_motion_timer`` 完全一致：没有自主引擎、
        自主活动被暂停、正在退出、状态未开始、用户暂停、窗口隐藏，或者
        当前没有移动目标时，定时器保持停止。
        """

        if autonomy is not None:
            self.autonomy = autonomy
        if window is not None:
            self.window = window
        self._enabled = bool(enabled)
        self._paused = bool(paused)
        self._started = bool(started)
        self._finished = bool(finished)
        moving = (
            self.autonomy is not None
            and self._enabled
            and not self._finished
            and self._started
            and not self._paused
            and self.window.isVisible()
            and self.autonomy.motion_target is not None
        )
        # 赶路时朝向由行进方向决定；继续跟光标会让它在光标位于身后时每帧翻面。
        self.window.set_gaze_following(not moving)
        if (
            self.autonomy is None
            or not self._enabled
            or self._finished
            or not self._started
            or self._paused
            or not self.window.isVisible()
            or self.autonomy.motion_target is None
        ):
            if self.timer.isActive():
                self.timer.stop()
            return
        if not self.timer.isActive():
            self.timer.start()

    def handle_frame(self) -> None:
        """``QTimer`` 槽：朝 ``motion_target`` 走一帧，到达后交给回调。"""

        if (
            self.autonomy is None
            or not self._enabled
            or self._finished
            or self._paused
            or not self.window.isVisible()
            or self.window.is_dragging
        ):
            return
        target = self.autonomy.motion_target
        if target is None:
            self.timer.stop()
            self.window.set_gaze_following(True)
            return
        self.window.set_gaze_following(False)
        x, y = self.window.x(), self.window.y()
        dx, dy = target[0] - x, target[1] - y
        distance = math.hypot(dx, dy)
        if distance <= 0.5:
            self.timer.stop()
            self.window.set_gaze_following(True)
            self._arrived()
            return
        if dx != 0:
            self.window.set_facing(-1 if dx < 0 else 1)
        step = max(1.0, self._speed * self._frame_seconds)
        if distance <= step:
            self.window.move(target[0], target[1])
            self.timer.stop()
            self.window.set_gaze_following(True)
            self._arrived()
            return
        nx = x + round(dx / distance * step)
        ny = y + round(dy / distance * step)
        if (nx, ny) != (x, y):
            self.window.move(nx, ny)

    def stop(self) -> None:
        """退出或长时间不需要移动时停掉帧定时器与显示器检查。"""

        self.timer.stop()
        self.display_check_timer.stop()

    def _arrived(self) -> None:
        if self._on_arrived is not None:
            self._on_arrived()

    # ---------------------------------------------------------------- 显示器与可见位置

    def _watch_display_environment(self) -> None:
        """只监听 Qt 屏幕几何/DPI 信号；不截屏、不读取其他窗口或键盘。"""

        screen_added = getattr(self.app, "screenAdded", None)
        if screen_added is not None:
            screen_added.connect(self._on_screen_added)
        screen_removed = getattr(self.app, "screenRemoved", None)
        if screen_removed is not None:
            screen_removed.connect(self._on_screen_removed)
        primary_changed = getattr(self.app, "primaryScreenChanged", None)
        if primary_changed is not None:
            primary_changed.connect(self._on_display_topology_changed)
        for screen in self.app.screens():
            self._watch_screen(screen)

    def _watch_screen(self, screen: object) -> None:
        key = id(screen)
        if key in self._watched_screen_ids:
            return
        for name in (
            "availableGeometryChanged",
            "geometryChanged",
            "logicalDotsPerInchChanged",
            "physicalDotsPerInchChanged",
        ):
            signal = getattr(screen, name, None)
            if signal is not None:
                signal.connect(self._on_display_metrics_changed)
        self._watched_screen_ids.add(key)

    def _on_screen_added(self, screen: object) -> None:
        self._watch_screen(screen)
        self.display_check_timer.start()

    def _on_screen_removed(self, screen: object) -> None:
        # 释放该屏幕包装对象的 id，防止未来新屏幕复用 id 时被误认为已监听。
        self._watched_screen_ids.discard(id(screen))
        self.display_check_timer.start()

    def _on_display_topology_changed(self, *_args: object) -> None:
        self.display_check_timer.start()

    def _on_display_metrics_changed(self, *_args: object) -> None:
        self.display_check_timer.start()

    def _autonomy_active(self) -> bool:
        if self.autonomy is None:
            return False
        if self._is_autonomy_enabled is None:
            return True
        return bool(self._is_autonomy_enabled())

    def ensure_window_visible(self) -> bool:
        """屏幕拔插、分辨率或 DPI 变化后，把宠物移回可见区域并持久化位置。"""

        try:
            rects = tuple(
                ScreenRect(
                    screen.availableGeometry().x(),
                    screen.availableGeometry().y(),
                    screen.availableGeometry().width(),
                    screen.availableGeometry().height(),
                )
                for screen in self.app.screens()
            )
            if not rects:
                return False
            old_x, old_y = self.window.x(), self.window.y()
            new_x, new_y = normalize_window_position(
                old_x,
                old_y,
                self.window.width(),
                self.window.height(),
                rects,
                margin=16,
                fallback_margin=48,
            )
            if (new_x, new_y) == (old_x, old_y):
                return False
            self.window.move(new_x, new_y)
            if self.state is not None and self.state.is_started:
                try:
                    self.state.save_window_position(new_x, new_y, record=False)
                except Exception:
                    logger.exception("保存显示器变化后的窗口位置失败；仍继续运行")
            if self.autonomy is not None and self._autonomy_active():
                self.autonomy.interrupt_active("显示器或 DPI 变化")
            if self._resync is not None:
                self._resync()
            logger.info(
                "显示器布局或 DPI 变化：窗口从 (%d, %d) 调整到可见位置 (%d, %d)",
                old_x,
                old_y,
                new_x,
                new_y,
            )
            return True
        except Exception:
            logger.exception("检查窗口可见位置失败；桌宠继续运行")
            return False
