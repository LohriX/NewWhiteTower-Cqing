from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from project_pet.application.runtime import PetRuntime
from project_pet.environment.world import ScreenRect, normalize_window_position
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService


def test_normalize_window_position_supports_negative_monitor_coordinates() -> None:
    screens = (
        ScreenRect(0, 0, 2560, 1440),
        ScreenRect(-1920, 180, 1920, 1080),
        ScreenRect(3000, 0, 1920, 1080),
    )
    # 完整落在副屏（负坐标）时保留用户位置。
    assert normalize_window_position(-1800, 300, 160, 160, screens) == (-1800, 300)
    # 左侧有 100px 越界：留在重叠最多的负坐标副屏并夹回安全边距。
    assert normalize_window_position(-2020, 300, 160, 160, screens, margin=16) == (-1904, 300)
    # 主屏右侧溢出：夹回主屏，而不是误移到其他屏。
    assert normalize_window_position(2500, 600, 160, 160, screens, margin=16) == (2384, 600)
    # 完全离开所有屏幕：放到第一块屏幕右下角（Qt 首屏）留 48px。
    assert normalize_window_position(99999, 99999, 160, 160, screens) == (2352, 1232)
    assert normalize_window_position(-99999, -99999, 160, 160, screens) == (2352, 1232)
    # 无屏幕快照不丢位置；异常参数显式失败。
    assert normalize_window_position(-10, 20, 160, 160, ()) == (-10, 20)
    with pytest.raises(TypeError):
        normalize_window_position(True, 0, 160, 160, screens)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        normalize_window_position(0, 0, 0, 160, screens)
    with pytest.raises(ValueError):
        normalize_window_position(0, 0, 160, 160, screens, margin=-1)


def test_runtime_clamps_offscreen_window_and_persists_new_position(
    qapp: QApplication, tmp_path: Path
) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    initial = state.start()
    memory = MemoryService(state, store.memory)
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value
    )
    runtime = PetRuntime(
        qapp,
        window,
        state,
        autonomy=None,
        memory=memory,
        cognition=None,
    )
    window.move(-100_000, -100_000)
    assert runtime.motion.ensure_window_visible() is True
    new_position = (window.x(), window.y())
    assert state.window_position == new_position
    screen = qapp.primaryScreen()
    assert screen is not None
    area = screen.availableGeometry()
    assert area.contains(QRect(new_position[0], new_position[1], window.width(), window.height()))
    assert new_position != (-100_000, -100_000)
    # 已在可见屏幕内时是无副作用的幂等操作。
    assert runtime.motion.ensure_window_visible() is False
    runtime.motion.display_check_timer.stop()
    window.close()
    w = PetWindow(load_animation_set(asset_dir), asset_dir)
    w.show()
    assert w.width() == 160 and w.height() == 160
    w.close()
    store.close()
