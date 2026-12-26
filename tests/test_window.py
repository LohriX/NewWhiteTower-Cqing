from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from project_pet.domain.models import ACTIVITY_LABELS
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import AnimationError, load_animation_set
from project_pet.presentation.pet_window import (
    FACING_SWITCH_RATIO,
    GAZE_FOLLOW_RADIUS_PX,
    PetWindow,
    calculate_drag_position,
)

ALL_STATES = ("idle", "walk", "sleep", "think", "work", "happy", "confused")


@pytest.fixture
def window(qapp: QApplication) -> PetWindow:
    asset_dir = default_pet_dir()
    widget = PetWindow(load_animation_set(asset_dir), asset_dir)
    yield widget
    widget.close()


def _send_mouse(
    widget: PetWindow,
    event_type: QEvent.Type,
    *,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
    local: QPoint,
    global_pos: QPoint,
) -> None:
    event = QMouseEvent(
        event_type,
        QPointF(local),
        QPointF(global_pos),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def test_window_is_transparent_frameless_tool_with_seven_states(
    window: PetWindow,
) -> None:
    flags = window.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.Tool
    assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert window.size() == QSize(160, 160)
    assert window.state_name == "idle"
    assert window.preview_state_names == ALL_STATES
    assert tuple(window._activity_actions) == ALL_STATES
    assert window.current_pixmap().hasAlphaChannel()
    assert not window.tray_icon().isNull()
    for name in ALL_STATES:
        window.set_activity_state(name)
        assert window.state_name == name
        assert window._activity_actions[name].isChecked()
        assert not window.current_pixmap().isNull()
        assert ACTIVITY_LABELS[name] in window.toolTip()


def test_frame_timer_runs_and_actions_only_request_changes(
    window: PetWindow,
) -> None:
    assert window._animator._state_name == "idle"
    window.show()
    QTest.qWait(250)
    assert window.isVisible()
    assert window.frame_index >= 1

    requests: list[str] = []
    window.activity_requested.connect(requests.append)
    window._activity_actions["walk"].trigger()
    assert requests == ["walk"]
    # 窗口自身不改状态；真实修改由运行时/状态服务确认后调用 set_activity_state。
    assert window.state_name == "idle"

    window.set_activity_state("walk")
    assert window.state_name == "walk"
    assert window.frame_index == 0
    QTest.qWait(220)
    assert window.frame_index >= 1


def test_pause_menu_emits_request_and_set_paused_freezes_frames(
    window: PetWindow,
) -> None:
    pause_requests: list[bool] = []
    window.pause_requested.connect(lambda: pause_requests.append(True))
    window.set_activity_state("happy")
    window.show()
    QTest.qWait(30)
    window._pause_action.trigger()
    assert pause_requests == [True]
    assert not window.paused

    window.set_paused(True)
    assert window.paused
    assert window._pause_action.text() == "继续动画与状态"
    frozen = window.frame_index
    assert not window._timer.isActive()
    QTest.qWait(260)
    assert window.frame_index == frozen
    assert not window._timer.isActive()

    window.set_paused(False)
    assert not window.paused
    assert window._pause_action.text() == "暂停动画与状态"
    QTest.qWait(240)
    assert window.frame_index > frozen
    assert window._timer.isActive()


def test_hide_stops_frame_timer_and_show_resumes(qapp: QApplication, window: PetWindow) -> None:
    events: list[bool] = []
    window.visibility_changed.connect(events.append)
    window.show()
    QTest.qWait(40)
    window.hide()
    QTest.qWait(30)
    assert events == [True, False]
    assert not window._timer.isActive()
    window.show()
    QTest.qWait(30)
    assert window._timer.isActive()
    assert events == [True, False, True]

    window.set_paused(True)
    window.hide()
    window.show()
    QTest.qWait(40)
    assert not window._timer.isActive()


def test_pause_and_quit_actions_emit_and_status_updates_tooltip(
    window: PetWindow,
) -> None:
    paused: list[bool] = []
    quits: list[bool] = []
    window.pause_requested.connect(lambda: paused.append(True))
    window.quit_requested.connect(lambda: quits.append(True))
    window.set_status_text("精力 81/100 · 好奇心 61/100 · 心情 好奇 · 活动 待机")
    assert window._info_action.text().startswith("精力 81/100")
    assert not window._info_action.isEnabled()
    assert "好奇心 61/100" in window.toolTip()

    window.set_paused(True)
    assert "已暂停" in window.toolTip()
    window._pause_action.trigger()
    window._quit_action.trigger()
    assert paused == [True]
    assert quits == [True]


def test_drag_position_uses_initial_click_offset() -> None:
    offset = QPoint(42, 77)
    assert calculate_drag_position(offset, QPoint(500, 600)) == QPoint(458, 523)
    assert calculate_drag_position(QPoint(0, 0), QPoint(-200, 130)) == QPoint(-200, 130)
    assert calculate_drag_position(offset, QPoint(42, 77)) == QPoint(0, 0)


def test_left_drag_moves_window_and_emits_position_only_after_real_move(
    window: PetWindow,
) -> None:
    window.move(220, 180)
    window.show()
    QTest.qWait(20)
    committed: list[tuple[int, int]] = []
    window.position_committed.connect(lambda x, y: committed.append((x, y)))
    start = window.pos()
    local = QPoint(70, 70)
    global_start = window.frameGeometry().topLeft() + local
    delta = QPoint(35, 24)
    _send_mouse(
        window,
        QEvent.Type.MouseButtonPress,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=global_start,
    )
    _send_mouse(
        window,
        QEvent.Type.MouseMove,
        button=Qt.MouseButton.NoButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=global_start + delta,
    )
    _send_mouse(
        window,
        QEvent.Type.MouseButtonRelease,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.NoButton,
        local=local,
        global_pos=global_start + delta,
    )
    assert window.pos() == start + delta
    assert committed == [(start.x() + delta.x(), start.y() + delta.y())]

    # 原地点击（松开位置未变）不应重复提交位置。
    start = window.pos()
    _send_mouse(
        window,
        QEvent.Type.MouseButtonPress,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=window.frameGeometry().topLeft() + local,
    )
    _send_mouse(
        window,
        QEvent.Type.MouseButtonRelease,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.NoButton,
        local=local,
        global_pos=window.frameGeometry().topLeft() + local,
    )
    assert window.pos() == start
    assert len(committed) == 1


def test_gaze_following_can_be_paused_and_soft_follow_ignores_far_cursor(
    window: PetWindow,
) -> None:
    window.move(300, 300)
    window.show()
    QTest.qWait(20)
    window.set_activity_state("idle")
    window.set_facing(1)
    center_x = window.x() + window.width() * 0.42
    window.set_cursor_source(lambda: QPoint(window.x() - 400, window.y() + 60))

    # 关闭跟随后，即使光标在左侧也不会翻面。
    window.set_gaze_following(False)
    window.advance_liveliness(0.05)
    assert window.facing_left is False

    # 软跟随：屏幕另一头的点不拽着它转头。
    window.set_gaze_following(True)
    far = QPoint(
        round(center_x + GAZE_FOLLOW_RADIUS_PX + 80),
        window.y() + 60,
    )
    window.set_cursor_source(lambda: far)
    window.advance_liveliness(0.05)
    assert window.facing_left is False
    assert abs(window.pose.tilt) < 0.1

    # 近处但只刚过中线：迟滞范围内不翻面。
    near = QPoint(round(center_x + 260 * (FACING_SWITCH_RATIO - 0.05)), window.y() + 60)
    window.set_cursor_source(lambda: near)
    window.advance_liveliness(0.05)
    assert window.facing_left is False

    # 明确越过迟滞才翻。
    clear = QPoint(round(center_x + 260 * (FACING_SWITCH_RATIO + 0.1)), window.y() + 60)
    window.set_cursor_source(lambda: clear)
    window.advance_liveliness(0.05)
    assert window.facing_left is False
    window.set_facing(1)
    left = QPoint(round(center_x - 260 * (FACING_SWITCH_RATIO + 0.1)), window.y() + 60)
    window.set_cursor_source(lambda: left)
    window.advance_liveliness(0.05)
    assert window.facing_left is True
    window.set_cursor_source(None)


def test_drag_freezes_atmosphere_and_restores_it(window: PetWindow) -> None:
    window.move(240, 220)
    window.show()
    QTest.qWait(20)
    local = QPoint(70, 70)
    start = window.frameGeometry().topLeft() + local
    _send_mouse(
        window,
        QEvent.Type.MouseButtonPress,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=start,
    )
    assert window.is_dragging is True
    assert window.gaze_following is False
    assert window._atmosphere_timer.isActive() is False
    _send_mouse(
        window,
        QEvent.Type.MouseButtonRelease,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.NoButton,
        local=local,
        global_pos=start,
    )
    assert window.is_dragging is False
    assert window.gaze_following is True
    assert window._atmosphere_timer.isActive() is True


def test_place_on_screen_and_restore_position_validation(
    qapp: QApplication, window: PetWindow
) -> None:
    screen = qapp.primaryScreen()
    assert screen is not None
    area = screen.availableGeometry()
    window.place_on_screen(screen, margin=48)
    expected_x = max(area.x(), area.x() + area.width() - window.width() - 48)
    expected_y = max(area.y(), area.y() + area.height() - window.height() - 48)
    assert window.pos() == QPoint(expected_x, expected_y)
    assert area.contains(window.frameGeometry())

    valid = (area.x() + 10, area.y() + 12)
    assert window.restore_position(valid, [screen]) is True
    assert (window.x(), window.y()) == valid
    assert window.restore_position((-1_000_000, -1_000_000), [screen]) is False
    assert (window.x(), window.y()) == valid
    mostly_offscreen = (area.x() + area.width() - 10, area.y() + 10)
    assert window.restore_position(mostly_offscreen, [screen]) is False
    assert (window.x(), window.y()) == valid
    assert window.restore_position((area.x() + 1, area.y() + 1), []) is False


def test_autonomy_action_emits_and_label_and_tooltip_follow_state(
    window: PetWindow,
) -> None:
    requests: list[bool] = []
    window.autonomy_toggle_requested.connect(lambda: requests.append(True))
    assert window._autonomy_action.text() == "暂停自主活动"
    assert "自主活动已暂停" not in window.toolTip()
    window.set_autonomy_enabled(False)
    assert window._autonomy_action.text() == "恢复自主活动"
    assert "自主活动已暂停" in window.toolTip()
    window._autonomy_action.trigger()
    assert requests == [True]
    window.set_status_text("精力 80/100 · 好奇心 55/100 · 活动 思考 · 正在观察四周")
    assert "正在观察四周" in window.toolTip()
    window.set_autonomy_enabled(True)
    assert window._autonomy_action.text() == "暂停自主活动"
    assert "自主活动已暂停" not in window.toolTip()
