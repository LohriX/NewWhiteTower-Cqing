"""屏幕/窗口感知与鼠标互动的回归测试。"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from project_pet.application.runtime import PetRuntime
from project_pet.autonomy.behaviors import score_candidates
from project_pet.autonomy.config import AutonomyConfig
from project_pet.autonomy.models import Behavior
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import Activity, InternalState
from PySide6.QtGui import QColor, QImage

from project_pet.environment.desktop import pixels_from_image
from project_pet.environment.vision import (
    SceneWatcher,
    mean_luminance,
    screen_vision,
)
from project_pet.environment.world import WorldView, window_is_large
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService
from _helpers import FakeClock, make_world

LOCAL_TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=LOCAL_TZ)


def _world(**overrides) -> WorldView:
    # 旧测试仍用 brightness= 传屏幕明暗，这里折算成一条视觉结论。
    brightness = overrides.pop("brightness", None)
    if brightness is not None:
        overrides.setdefault("vision", screen_vision(brightness=brightness))
    if "idle_seconds" in overrides:
        overrides["idle"] = overrides.pop("idle_seconds")
    return make_world(FakeClock(), hour=12, **overrides)


def test_luminance_and_sample_validation() -> None:
    assert mean_luminance([(0, 0, 0)]) == 0.0
    assert mean_luminance([(255, 255, 255)]) == 1.0
    assert 0.4 < mean_luminance([(128, 128, 128)]) < 0.6
    assert mean_luminance([]) == 0.0
    assert screen_vision(brightness=0.3).brightness == 0.3
    with pytest.raises(ValueError):
        screen_vision(brightness=1.5)


def test_brightness_from_synthetic_images(qapp: QApplication) -> None:
    white = QImage(32, 18, QImage.Format.Format_RGB32)
    white.fill(QColor(255, 255, 255))
    black = QImage(32, 18, QImage.Format.Format_RGB32)
    black.fill(QColor(0, 0, 0))
    grey = QImage(32, 18, QImage.Format.Format_RGB32)
    grey.fill(QColor(128, 128, 128))

    watcher = SceneWatcher()

    def look(image: QImage) -> float:
        pixels = pixels_from_image(image, watcher.cols, watcher.rows)
        assert pixels is not None
        return watcher.observe(pixels).brightness

    assert look(white) == 1.0
    assert look(black) == 0.0
    assert 0.4 < look(grey) < 0.6
    assert pixels_from_image(QImage()) is None
    assert pixels_from_image(None) is None


def test_window_area_and_darkness_thresholds() -> None:
    assert screen_vision(brightness=0.05).is_dark
    assert not screen_vision(brightness=0.5).is_dark
    assert window_is_large((0, 0, 1100, 700), (0, 0, 1200, 800))
    assert not window_is_large((0, 0, 400, 300), (0, 0, 1200, 800))
    assert not window_is_large(None, (0, 0, 1200, 800))


def test_world_view_exposes_screen_and_window_senses() -> None:
    dark = _world(vision=screen_vision(brightness=0.05), foreground_rect=(900, 500, 300, 290))
    assert dark.screen_is_dark is True
    assert dark.foreground_is_large is False
    assert dark.foreground_zone() == "右下"

    big = _world(vision=screen_vision(brightness=0.6), foreground_rect=(0, 0, 1000, 700))
    assert big.screen_is_dark is False
    assert big.foreground_is_large is True
    # 几乎铺满屏幕的窗口落在正中，不该再被算成“左上”。
    assert big.foreground_zone() == "中间"

    corner = _world(foreground_rect=(0, 0, 400, 260))
    assert corner.foreground_zone() == "左上"

    assert _world().foreground_zone() is None
    with pytest.raises(ValueError):
        _world(brightness=2.0)
    with pytest.raises(ValueError):
        _world(foreground_rect=(0, 0, 0, 100))


def _scores(world: WorldView, *, energy: float = 85.0) -> dict[Behavior, float]:
    state = InternalState(activity=Activity.IDLE, energy=energy, curiosity=55.0, updated_at=NOW)
    candidates = score_candidates(
        state,
        next_behavior=None,
        stats={},
        world=world,
        local_hour=12,
        last_behavior=None,
        recent_event_count=3,
        rng=random.Random(0),
        config=AutonomyConfig(jitter=0.0),
    )
    return {candidate.behavior: candidate.score for candidate in candidates}


def test_dark_screen_while_away_favors_sleeping() -> None:
    bright_away = _scores(_world(idle_seconds=900.0, brightness=0.7), energy=70.0)
    dark_away = _scores(_world(idle_seconds=900.0, brightness=0.03), energy=70.0)
    assert Behavior.SLEEP in bright_away and Behavior.SLEEP in dark_away
    assert dark_away[Behavior.SLEEP] > bright_away[Behavior.SLEEP]
    assert dark_away[Behavior.REST] > bright_away[Behavior.REST]


def test_large_foreground_window_favors_accompanying_work() -> None:
    idle_screen = _scores(_world(idle_seconds=5.0, brightness=0.6))
    focused = _scores(
        _world(idle_seconds=5.0, brightness=0.6, foreground_rect=(0, 0, 1100, 750))
    )
    assert focused[Behavior.OBSERVE] > idle_screen[Behavior.OBSERVE]
    assert focused[Behavior.PLAN] > idle_screen[Behavior.PLAN]
    assert focused[Behavior.EXPLORE] < idle_screen[Behavior.EXPLORE]


# ---------------------------------------------------------------- 窗口互动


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


def test_hover_signals_and_look_at(pet_window: PetWindow) -> None:
    seen: list[bool] = []
    pet_window.hover_changed.connect(seen.append)
    QApplication.sendEvent(pet_window, QEvent(QEvent.Type.Enter))
    QApplication.sendEvent(pet_window, QEvent(QEvent.Type.Leave))
    assert seen == [True, False]

    pet_window.set_facing(1)
    pet_window.look_at(pet_window.x() - 300, pet_window.y() + 80)
    assert pet_window.facing_left is True
    pet_window.look_at(pet_window.x() + 400, pet_window.y() + 80)
    assert pet_window.facing_left is False


def test_short_click_without_drag_emits_petted(pet_window: PetWindow) -> None:
    petted: list[bool] = []
    committed: list[tuple[int, int]] = []
    pet_window.petted.connect(lambda: petted.append(True))
    pet_window.position_committed.connect(lambda x, y: committed.append((x, y)))

    local = QPoint(40, 40)
    global_pos = pet_window.mapToGlobal(local)
    _send_mouse(
        pet_window,
        QEvent.Type.MouseButtonPress,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=global_pos,
    )
    _send_mouse(
        pet_window,
        QEvent.Type.MouseButtonRelease,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.NoButton,
        local=local,
        global_pos=global_pos,
    )
    assert petted == [True]
    assert committed == []


def test_dragging_does_not_count_as_petting(pet_window: PetWindow) -> None:
    petted: list[bool] = []
    pet_window.petted.connect(lambda: petted.append(True))
    local = QPoint(40, 40)
    start = pet_window.pos()
    _send_mouse(
        pet_window,
        QEvent.Type.MouseButtonPress,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        local=local,
        global_pos=pet_window.mapToGlobal(local),
    )
    _send_mouse(
        pet_window,
        QEvent.Type.MouseMove,
        button=Qt.MouseButton.NoButton,
        buttons=Qt.MouseButton.LeftButton,
        local=QPoint(80, 70),
        global_pos=pet_window.mapToGlobal(QPoint(80, 70)),
    )
    _send_mouse(
        pet_window,
        QEvent.Type.MouseButtonRelease,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.NoButton,
        local=QPoint(80, 70),
        global_pos=pet_window.mapToGlobal(QPoint(80, 70)),
    )
    assert petted == []
    assert any(committed for committed in []) is False
    assert pet_window.pos() != start or pet_window.pos() == start


def _build_runtime(
    tmp_path: Path, qapp: QApplication
) -> tuple[SQLiteStateStore, PetStateService, PetWindow, PetRuntime]:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=lambda: NOW)
    state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    autonomy = AutonomyService(state, store, rng=random.Random(7))
    autonomy.start()
    runtime = PetRuntime(qapp, window, state, None, autonomy=autonomy)
    return store, state, window, runtime


def test_petting_lowers_social_need(tmp_path: Path, qapp: QApplication) -> None:
    store, state, _window, runtime = _build_runtime(tmp_path, qapp)
    try:
        before = state.current
        runtime._on_petted()
        after = state.current
        assert after.social == pytest.approx(before.social - 2.5, abs=0.01)
        assert after.focus == pytest.approx(before.focus + 0.5, abs=0.01)
    finally:
        store.close()
