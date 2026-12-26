"""透明、无边框的宠物窗口：只负责显示、拖动和发出用户意图。"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QHideEvent,
    QIcon,
    QMouseEvent,
    QPainter,
    QPixmap,
    QScreen,
    QShowEvent,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from project_pet.domain.models import ACTIVITY_LABELS
from project_pet.presentation.animation import (
    AnimationError,
    FrameAnimator,
    PetAnimationSet,
)
from project_pet.presentation.bubble import SpeechBubble
from project_pet.presentation.liveliness import (
    BodyMotion,
    MotionFrame,
    Pose,
    thinking_dot_alphas,
)
from project_pet.presentation.quick_menu import QuickMenu, export_action_aliases
from project_pet.release_notes import CURRENT_STAGE

logger = logging.getLogger(__name__)

# 素材原图是朝左画的：只有朝右时才需要镜像。换素材导致朝向不同，只改这一处。
_NATIVE_FACING_LEFT = True

# 光标进入这个半径才值得转头看：桌宠不再被屏幕另一头的鼠标强行拽着走。
GAZE_FOLLOW_RADIUS_PX = 520.0

# 朝向切换的迟滞：光标停在正中附近时不要来回翻面。
FACING_SWITCH_RATIO = 0.18

# 拖动时最多每 12ms 应用一次窗口位移；鼠标事件比屏幕刷新快时，
# 多余的中间位置只会增加半透明窗口的重绘次数。
DRAG_MOVE_INTERVAL_MS = 12


def mirror_for(facing_left: bool) -> bool:
    """朝向与素材原图不一致时才镜像；注视与行走共用这一条判定。"""

    return bool(facing_left) != _NATIVE_FACING_LEFT


def calculate_drag_position(drag_offset: QPoint, global_cursor: QPoint) -> QPoint:
    """根据按下时的偏移和当前全局鼠标位置计算窗口左上角。"""

    return global_cursor - drag_offset


class PetWindow(QWidget):
    """显示当前活动对应的动画；真正的状态修改由应用层完成。"""

    quit_requested = Signal()
    visibility_changed = Signal(bool)
    activity_requested = Signal(str)
    pause_requested = Signal()
    autonomy_toggle_requested = Signal()
    chat_requested = Signal()
    inspector_requested = Signal()
    settings_requested = Signal()
    shortcut_requested = Signal()
    changelog_requested = Signal()
    position_committed = Signal(int, int)
    hover_changed = Signal(bool)
    petted = Signal()
    companion_action_requested = Signal(str)
    bubble_action_requested = Signal(str)
    drag_started = Signal()
    drag_finished = Signal()

    def __init__(
        self,
        animation_set: PetAnimationSet,
        asset_dir: Path | str,
        *,
        initial_state: str = "idle",
        paused: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._animation_set = animation_set
        self._preview_order = tuple(
            name for name in ACTIVITY_LABELS if name in animation_set.states
        ) + tuple(name for name in animation_set.states if name not in ACTIVITY_LABELS)
        self._animator = FrameAnimator(animation_set, initial_state=initial_state)
        self._pixmaps = self._load_pixmaps(Path(asset_dir))
        # 镜像帧只准备一份，避免每帧重复做几何变换。
        self._pixmaps_mirrored = {
            name: [pixmap.transformed(QTransform().scale(-1, 1)) for pixmap in frames]
            for name, frames in self._pixmaps.items()
        }
        self._facing_left = False
        # 微动作：注视、眨眼、步伐都不依赖 Qt，窗口只负责画出来。
        self._motion = BodyMotion()
        self._motion_frame = MotionFrame(pose=Pose(), stepped=False, walking=False)
        # 系统音频节拍：只保留音量/低频/是否有拍，不保存波形。
        self._music_active = False
        self._music_level = 0.0
        self._music_bass = 0.0
        self._music_beat = False
        self._music_phase = 0.0
        self._music_impulse = 0.0
        self._think_elapsed = 0.0
        # 两个可选探针：光标供注视用，指针轨迹供鼠标感知用；都没接时微动作照常跑。
        self._cursor_source: Callable[[], QPoint] | None = None
        self._pointer_probe: Callable[[], object] | None = None
        # 临时把注视固定在某个点（比如你刚切了窗口，它抬头看过去）；第二个数是剩余秒数。
        self._gaze_hold: tuple[QPoint, float] | None = None
        self._gaze_following = True
        # 赶路/拖动时朝向只由行进方向决定；固定注视可以歪头，但不能翻面。
        self._facing_locked = False
        self._atmosphere_elapsed = QElapsedTimer()
        self._status_text = ""
        self._paused = False
        self._autonomy_enabled = True

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(animation_set.width, animation_set.height)
        self.setWindowTitle(f"Project Pet · {CURRENT_STAGE}")

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_frame_tick)
        self._elapsed_timer = QElapsedTimer()
        self._drag_offset: QPoint | None = None
        self._drag_origin = QPoint()
        self._drag_pending: QPoint | None = None
        self._drag_last_move = QElapsedTimer()
        self._press_local = QPoint()
        self._press_timer = QElapsedTimer()
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        # 大气层定时器只负责呼吸、阴影与小 z 这类"微动"；动画帧仍走自己的节奏。
        self._atmosphere_timer = QTimer(self)
        self._atmosphere_timer.setInterval(70)
        self._atmosphere_timer.timeout.connect(self._on_atmosphere_tick)
        self._bubble = SpeechBubble(max_width=max(180, self.width() + 90))
        self._bubble.action_triggered.connect(self.bubble_action_requested)
        # 即时表情：临时切一个动画状态，到点自动回到原本的状态。
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._end_flash_state)
        self._flash_restore_to: str | None = None
        self._build_context_menu()
        self.set_paused(paused)

    @property
    def state_name(self) -> str:
        return self._animator.state_name

    @property
    def frame_index(self) -> int:
        return self._animator.frame_index

    @property
    def preview_state_names(self) -> tuple[str, ...]:
        return self._preview_order

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def is_dragging(self) -> bool:
        return self._drag_offset is not None

    @property
    def context_menu(self) -> QuickMenu:
        return self._context_menu

    def current_pixmap(self) -> QPixmap:
        return self._pixmaps[self.state_name][self.frame_index]

    @property
    def facing_left(self) -> bool:
        return self._facing_left

    @property
    def bubble(self) -> SpeechBubble:
        return self._bubble

    @property
    def pose(self) -> Pose:
        """当前身体姿态（注视位移、眨眼/落地压扁）。"""

        return self._motion_frame.pose

    @property
    def think_alphas(self) -> tuple[float, ...]:
        return thinking_dot_alphas(self._think_elapsed)

    def set_cursor_source(self, source: Callable[[], QPoint] | None) -> None:
        """让微动作自己按固定节奏读光标；传 None 表示只接受显式 ``look_at``。"""

        self._cursor_source = source

    def set_gaze_following(self, enabled: bool) -> None:
        """赶路或拖动时暂停跟随光标，避免身体朝移动反方向来回翻。

        关闭时只把视线收回正前方，不改变当前朝向；朝向由移动控制器按
        实际行进方向决定，停下后运行时再恢复跟随。
        """

        enabled = bool(enabled)
        self._gaze_following = enabled
        self._facing_locked = not enabled
        if not enabled:
            # 一旦开始赶路/拖动，就放掉之前的固定注视，避免它一边走一边回头。
            self._gaze_hold = None
            self._motion.look_away()

    @property
    def gaze_following(self) -> bool:
        return self._gaze_following

    def set_pointer_probe(self, probe: Callable[[], object] | None) -> None:
        """每个微动作节拍回调一次，用来采样鼠标轨迹（返回值忽略）。"""

        self._pointer_probe = probe

    def set_music_pulse(
        self,
        *,
        level: float,
        bass: float,
        beat: bool,
        active: bool,
    ) -> None:
        """接收系统音频结论；只把它变成身体律动，不修改真实活动。"""

        values: list[float] = []
        for value in (level, bass):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return
            number = float(value)
            if not math.isfinite(number):
                return
            values.append(max(0.0, min(1.0, number)))
        self._music_level, self._music_bass = values
        self._music_beat = bool(beat)
        self._music_active = bool(active)
        if not self._music_active:
            self._music_impulse = 0.0
            return
        if self._music_beat:
            self._music_impulse = 1.0

    @property
    def music_active(self) -> bool:
        return self._music_active

    def advance_liveliness(self, seconds: float) -> None:
        """推进微动作。桌面运行时由大气层定时器调用，测试与离屏渲染直接调。"""

        dt = float(seconds)
        if not math.isfinite(dt) or dt < 0:
            raise ValueError("微动作推进时间必须是大于等于 0 的有限秒数")
        if self._paused:
            return
        if self._pointer_probe is not None:
            self._pointer_probe()
        if self._gaze_hold is not None:
            held_point, remaining = self._gaze_hold
            remaining -= dt
            if remaining <= 0.0:
                self._gaze_hold = None
            else:
                self._gaze_hold = (held_point, remaining)
                self._aim_from_point(held_point)
        elif (
            self._drag_offset is None
            and self._gaze_following
            and self._cursor_source is not None
        ):
            point = self._cursor_source()
            if isinstance(point, QPoint):
                self._aim_from_point(point, soft=True)
        self._motion_frame = self._motion.advance(dt, state_name=self.state_name)
        if (
            self._music_active
            and self.state_name != "sleep"
            and not self.is_dragging
            and self._music_level > 0.0
        ):
            self._music_phase = (
                self._music_phase + dt * (2.6 + 4.4 * self._music_bass)
            ) % (math.pi * 2.0)
            self._music_impulse = max(0.0, self._music_impulse - dt / 0.28)
            sway = math.sin(self._music_phase) * (1.2 + 2.4 * self._music_bass)
            sway *= self._music_level
            bounce = self._music_impulse * (1.0 + 2.6 * self._music_level)
            pose = self._motion_frame.pose
            self._motion_frame = MotionFrame(
                pose=Pose(
                    dx=pose.dx + sway,
                    dy=pose.dy - bounce,
                    tilt=pose.tilt + sway * 0.85,
                    squash=pose.squash
                    * (1.0 - 0.035 * self._music_impulse * self._music_level),
                ),
                stepped=self._motion_frame.stepped,
                walking=self._motion_frame.walking,
            )
        if self.state_name == "think":
            self._think_elapsed += dt
        else:
            self._think_elapsed = 0.0

    def set_facing(self, direction: int) -> None:
        """direction < 0 表示朝左；只在真正改变朝向时重绘。"""

        left = int(direction) < 0
        if left != self._facing_left:
            self._facing_left = left
            self.update()

    def say(
        self,
        text: str,
        *,
        seconds: float = 4.2,
        actions: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        """在宠物旁显示一句话，可附带快捷按钮；桌面上唯一"它在说话"的地方。"""

        self._bubble.say(text, seconds=seconds, actions=actions)
        self._bubble.follow(self.frameGeometry())

    def flash_state(self, name: str, *, seconds: float = 1.2) -> None:
        """临时显示另一个动画状态（摸头、被拎起来等即时反应）。

        只改显示，不改内部状态、不动自主开关；到点自动恢复。这一点和
        ``set_activity_state``（跟随真实状态）刻意分开。
        """

        if not name or name not in self._pixmaps:
            return
        if self._flash_restore_to is not None:
            self._flash_timer.stop()
            self._flash_restore_to = None
        restore_to = self.state_name
        if restore_to == name:
            return
        self._flash_restore_to = restore_to
        self._animator.set_state(name)
        self._motion.note_state(name)
        self.update()
        self._resume_animation()
        self._flash_timer.start(int(max(0.2, float(seconds)) * 1000))

    @property
    def is_flashing(self) -> bool:
        return self._flash_restore_to is not None

    def _end_flash_state(self) -> None:
        restore_to = self._flash_restore_to
        self._flash_restore_to = None
        if restore_to is None:
            return
        self._animator.set_state(restore_to)
        self._motion.note_state(restore_to)
        self.update()
        self._resume_animation()

    def _active_pixmap(self) -> QPixmap:
        frames = (
            self._pixmaps_mirrored if mirror_for(self._facing_left) else self._pixmaps
        )[self.state_name]
        return frames[self.frame_index]

    def _on_atmosphere_tick(self) -> None:
        if self._drag_offset is not None:
            return
        # 用真实经过时间推进，而不是假定定时器每次都准：被打断后不会突然抽一下。
        dt = 0.07
        if self._atmosphere_elapsed.isValid():
            dt = min(0.25, max(0.0, self._atmosphere_elapsed.restart() / 1000.0))
        else:
            self._atmosphere_elapsed.start()
        self.advance_liveliness(dt)
        self.update()

    def _breath_offset(self) -> float:
        if self._paused or self.state_name == "sleep":
            return 0.0
        return self._motion_frame.breath_px

    def set_mood(self, mood: str) -> None:
        """心情只改呼吸/眨眼/步伐节奏，不影响状态机与决策。"""

        self._motion.set_mood(mood)

    def _paint_ground_shadow(self, painter: QPainter) -> None:
        lift = max(0.0, self._breath_offset())
        width = self.width() * (0.40 + 0.02 * (1.0 - lift / 1.6))
        if self.state_name == "sleep":
            width = self.width() * 0.46
        height = 7.0
        center_x = self.width() / 2.0
        center_y = self.height() - 12.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 28, 40, 40 if self.state_name != "sleep" else 30))
        painter.drawEllipse(
            QRect(
                round(center_x - width / 2),
                round(center_y - height / 2),
                round(width),
                round(height),
            )
        )

    def tray_icon(self) -> QIcon:
        return QIcon(self.current_pixmap())

    def _build_context_menu(self) -> None:
        menu = QuickMenu(
            self,
            avatar=self.tray_icon(),
            activities=self._preview_order,
            initial_activity=self.state_name,
        )
        for source, target in (
            (menu.chat_requested, self.chat_requested),
            (menu.activity_requested, self.activity_requested),
            (menu.companion_action_requested, self.companion_action_requested),
            (menu.pause_requested, self.pause_requested),
            (menu.autonomy_toggle_requested, self.autonomy_toggle_requested),
            (menu.inspector_requested, self.inspector_requested),
            (menu.settings_requested, self.settings_requested),
            (menu.changelog_requested, self.changelog_requested),
            (menu.shortcut_requested, self.shortcut_requested),
            (menu.quit_requested, self.quit_requested),
        ):
            source.connect(target.emit)
        self._menu = menu
        self._context_menu = menu
        export_action_aliases(self, menu)

    def set_focus_active(self, active: bool) -> None:
        """陪伴专注期间启用“结束陪伴专注”，退出或结束后禁用。"""

        self._menu.set_focus_active(bool(active))

    def _load_pixmaps(self, asset_dir: Path) -> dict[str, list[QPixmap]]:
        if not asset_dir.is_dir():
            raise AnimationError(f"素材目录不存在：{asset_dir}")
        expected = self._animation_set.width, self._animation_set.height
        loaded: dict[str, list[QPixmap]] = {}
        for state_name, state in self._animation_set.states.items():
            state_pixmaps: list[QPixmap] = []
            for frame_path in state.frames:
                pixmap = QPixmap(str(frame_path))
                if pixmap.isNull():
                    raise AnimationError(f"无法解码 PNG：{frame_path}")
                if (pixmap.width(), pixmap.height()) != expected:
                    raise AnimationError(
                        f"{frame_path.name} 的尺寸是 {pixmap.width()}×{pixmap.height()}，"
                        f"但清单要求 {expected[0]}×{expected[1]}"
                    )
                state_pixmaps.append(pixmap)
            loaded[state_name] = state_pixmaps
        return loaded

    def _update_tooltip(self) -> None:
        label = ACTIVITY_LABELS.get(self.state_name, self.state_name)
        status = self._status_text or f"当前活动：{label}（{self.state_name}）"
        if self._paused and "已暂停" not in status:
            status = f"{status} · 已暂停"
        if not self._autonomy_enabled and "自主活动已暂停" not in status:
            status = f"{status} · 自主活动已暂停"
        self.setToolTip(
            f"Project Pet · {CURRENT_STAGE}\n"
            "左键拖动 · 双击待机/走动 · 右键菜单\n"
            f"{status}"
        )

    def set_chat_unread(self, count: int) -> None:
        self._menu.set_chat_unread(count)

    def set_status_text(self, text: str) -> None:
        self._status_text = text
        self._menu.set_status_text(text)
        self._update_tooltip()

    def set_activity_state(self, name: str) -> None:
        """只切换显示状态；调用者负责先更新内部状态。"""

        # 真实状态变化优先：正在做的即时表情立刻让位，避免被定时器抢回去。
        if self._flash_restore_to is not None:
            self._flash_timer.stop()
            self._flash_restore_to = None
        self._animator.set_state(name)
        self._motion.note_state(name)
        self._menu.set_activity(name)
        self._update_tooltip()
        self.update()
        self._resume_animation()
        logger.info("动画切换为 %s（%s）", ACTIVITY_LABELS.get(name, name), name)

    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        self._paused = paused
        self._menu.set_paused(paused)
        self._update_tooltip()
        if paused:
            self._timer.stop()
            self._atmosphere_timer.stop()
        else:
            self._resume_animation(atmosphere=True)

    def set_autonomy_enabled(self, enabled: bool) -> None:
        self._autonomy_enabled = bool(enabled)
        self._menu.set_autonomy_enabled(self._autonomy_enabled)
        self._update_tooltip()

    def place_on_screen(self, screen: QScreen, *, margin: int = 48) -> None:
        area = screen.availableGeometry()
        x = area.x() + area.width() - self.width() - margin
        y = area.y() + area.height() - self.height() - margin
        self.move(max(area.x(), x), max(area.y(), y))

    def restore_position(
        self, saved_position: tuple[int, int], screens: Sequence[QScreen]
    ) -> bool:
        """完整落在某个可用屏幕才恢复；屏幕变化或越界时交给调用者回退。"""

        probe = QRect(saved_position[0], saved_position[1], self.width(), self.height())
        if any(screen.availableGeometry().contains(probe) for screen in screens):
            self.move(saved_position[0], saved_position[1])
            return True
        return False

    def _schedule_next_frame(self) -> None:
        self._timer.stop()
        if self._paused:
            return
        delay_ms = self._animator.next_frame_delay_ms()
        if delay_ms is not None:
            self._timer.start(max(1, math.ceil(delay_ms)))

    def _resume_animation(self, *, atmosphere: bool = False) -> None:
        """可见且未暂停时重新接上帧计时；移动结束后才需要同时恢复大气层微动。"""

        if self._paused or not self.isVisible():
            return
        self._elapsed_timer.restart()
        self._schedule_next_frame()
        if atmosphere:
            self._atmosphere_timer.start()

    def _on_frame_tick(self) -> None:
        if self._paused or self._drag_offset is not None:
            return
        elapsed_ms = self._elapsed_timer.restart()
        changed = self._animator.advance(max(0, elapsed_ms) / 1000.0)
        if changed:
            self.update()
        self._schedule_next_frame()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._elapsed_timer.start()
        self._atmosphere_elapsed.start()
        self._motion.reset_blink()
        if not self._paused:
            self._schedule_next_frame()
            self._atmosphere_timer.start()
        self.visibility_changed.emit(True)

    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()
        self._atmosphere_timer.stop()
        self._bubble.hide()
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def moveEvent(self, event: object) -> None:
        super().moveEvent(event)  # type: ignore[arg-type]
        # 拖动与自主移动都会经过这里，气泡因此始终贴着宠物。
        self._bubble.follow(self.frameGeometry())

    def closeEvent(self, event: object) -> None:
        self._atmosphere_timer.stop()
        self._bubble.close()
        super().closeEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        self._paint_ground_shadow(painter)
        self._paint_body(painter)
        self._paint_thinking_dots(painter)
        painter.end()

    def _paint_body(self, painter: QPainter) -> None:
        """把姿态画出来：绕脚下中轴轻微倾斜 + 眨眼/落地时的垂直压扁。"""

        pose = self._motion_frame.pose
        center_x = self.width() / 2.0
        pivot_y = float(self.height()) - 10.0
        painter.save()
        painter.translate(center_x + pose.dx, pivot_y)
        if abs(pose.tilt) > 0.01:
            painter.rotate(pose.tilt)
        if abs(pose.squash - 1.0) > 0.0005:
            painter.scale(1.0, pose.squash)
        painter.translate(-center_x, -pivot_y + self._breath_offset() + pose.dy)
        painter.drawPixmap(0, 0, self._active_pixmap())
        painter.restore()

    def _paint_thinking_dots(self, painter: QPainter) -> None:
        """思考时头顶依次亮起三个点，比只说一句"让我想想"更像在发生。"""

        if self.state_name != "think" or self._paused:
            return
        base_x = self.width() * 0.42
        base_y = self.height() * 0.10
        painter.setFont(QFont("Segoe UI", 13))
        for index, alpha in enumerate(self.think_alphas):
            colour = QColor(124, 142, 166, int(225 * alpha))
            painter.setPen(colour)
            painter.drawText(
                QPointF(base_x + index * 7.5, base_y - index * 1.5), "·"
            )

    def enterEvent(self, event: object) -> None:
        super().enterEvent(event)  # type: ignore[arg-type]
        self.hover_changed.emit(True)

    def leaveEvent(self, event: object) -> None:
        super().leaveEvent(event)  # type: ignore[arg-type]
        self.hover_changed.emit(False)

    def look_at(self, x: int, y: int) -> None:
        """看向屏幕上的某个点：只改面向与身体倾斜，不移动窗口。"""

        self._aim_from_point(QPoint(int(x), int(y)))

    def hold_gaze(self, x: int, y: int, *, seconds: float = 3.5) -> None:
        """把注视固定在某个点一小会儿，到点自动回到跟随光标。

        用于"你换了窗口，它抬头看过去"这类短暂注意；拖动窗口时仍然让位。
        """

        seconds = float(seconds)
        if seconds <= 0.0:
            self._gaze_hold = None
        else:
            self._gaze_hold = (QPoint(int(x), int(y)), seconds)

    @property
    def gaze_held(self) -> bool:
        """是否正处于固定注视中（窗口切换后的短暂注意）。"""

        return self._gaze_hold is not None and self._gaze_hold[1] > 0.0

    def _aim_from_point(self, point: QPoint, *, soft: bool = False) -> None:
        """把屏幕坐标折算成注视方向。

        以头部中心为原点、260/220 像素为满刻度：越远越斜，但幅度有上限，
        所以光标跑到屏幕另一头也不会让桌宠"歪倒"。

        ``soft`` 是光标自动跟随：只有光标靠近时才看，并且需要越过迟滞
        才翻面，避免光标在身体中线附近抖动导致反复镜像。
        """

        center_x = self.x() + self.width() * 0.42
        center_y = self.y() + self.height() * 0.55
        dx = (point.x() - center_x) / 260.0
        dy = (point.y() - center_y) / 220.0
        if soft and math.hypot(point.x() - center_x, point.y() - center_y) > GAZE_FOLLOW_RADIUS_PX:
            self._motion.look_away()
            return
        self._motion.aim_at(dx, dy)
        if self._facing_locked:
            return
        if self._facing_left:
            if dx >= FACING_SWITCH_RATIO:
                self.set_facing(1)
        elif dx <= -FACING_SWITCH_RATIO:
            self.set_facing(-1)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._gaze_hold = None
            self._press_local = event.position().toPoint()
            self._press_timer.start()
            self._drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            self._drag_origin = self.pos()
            self._drag_pending = None
            self._drag_last_move.start()
            self.set_gaze_following(False)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.drag_started.emit()
            # 拖动期间冻结呼吸、眨眼与逐帧动画：窗口位移已经会触发重绘，
            # 再叠加两个定时器只会让拖动更黏。
            self._timer.stop()
            self._atmosphere_timer.stop()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            target = calculate_drag_position(
                self._drag_offset, event.globalPosition().toPoint()
            )
            if not self._drag_last_move.isValid() or (
                self._drag_last_move.elapsed() >= DRAG_MOVE_INTERVAL_MS
            ):
                self._drag_last_move.restart()
                self._drag_pending = None
                self._move_during_drag(target)
            else:
                self._drag_pending = target
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            if self._drag_pending is not None:
                self._move_during_drag(self._drag_pending)
                self._drag_pending = None
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.set_gaze_following(True)
            self._resume_animation(atmosphere=True)
            moved = self.pos() != self._drag_origin
            if moved:
                logger.info("宠物已拖动到 (%d, %d)", self.x(), self.y())
                self.drag_finished.emit()
                self.position_committed.emit(self.x(), self.y())
            else:
                # 没拖动的短按视为摸摸它，由运行时决定怎么回应。
                tapped = (
                    self._press_timer.isValid()
                    and self._press_timer.elapsed() <= 400
                    and (event.position().toPoint() - self._press_local).manhattanLength() <= 3
                )
                if tapped:
                    self.petted.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _move_during_drag(self, target: QPoint) -> None:
        if target != self.pos():
            self.move(target)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            # 双击只负责发出请求；实际是否切换由运行时根据内部状态决定。
            self.activity_requested.emit("walk" if self.state_name == "idle" else "idle")
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self._context_menu.popup(event.globalPos())
        event.accept()
