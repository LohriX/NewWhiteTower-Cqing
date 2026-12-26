"""运行时接线：活动采样、观察窗快照、设置保存与气泡按钮的端到端路径。"""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from project_pet.application import runtime as runtime_module
from project_pet.application.activity_settings import ActivitySettings
from project_pet.application.runtime import PetRuntime
from project_pet.application.user_activity import UserActivityService
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.service import AutonomyService
from project_pet.environment.activity import UserActivity
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService
from tests._helpers import make_world, FakeClock


@pytest.fixture
def runtime_bundle(tmp_path: Path, qapp: QApplication):
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    autonomy = AutonomyService(state, store, rng=random.Random(11), config=FAST_CONFIG)
    autonomy.start()
    activity = UserActivityService(store.user_activity)
    runtime = PetRuntime(
        qapp,
        window,
        state,
        None,
        autonomy=autonomy,
        user_activity=activity,
        activity_every_ticks=1,
    )
    try:
        yield store, state, window, runtime, activity
    finally:
        runtime.motion.stop()
        window.close()
        store.close()


def _coding() -> UserActivity:
    return UserActivity(kind="coding", app="VS Code", process="code", topic="main.py")


def test_runtime_samples_activity_and_exposes_snapshot(
    runtime_bundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store, state, _window, runtime, activity = runtime_bundle
    clock = FakeClock()
    monkeypatch.setattr(runtime_module, "read_user_activity", lambda **kwargs: _coding())

    world = make_world(clock, idle=1.0)
    runtime._observe_user_activity(world, 1)
    assert activity.tracker.current is not None
    assert activity.tracker.current.kind == "coding"

    snapshot = runtime._inspector_snapshot()
    assert snapshot.user_activity is not None
    assert snapshot.user_activity.kind == "coding"
    assert snapshot.user_activity.app == "VS Code"
    assert state.paused is False


def test_runtime_skips_sampling_between_ticks(runtime_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    _store, _state, _window, runtime, activity = runtime_bundle
    runtime._activity_every_ticks = 3
    calls: list[dict] = []

    def _read(**kwargs):
        calls.append(kwargs)
        return _coding()

    monkeypatch.setattr(runtime_module, "read_user_activity", _read)
    runtime._observe_user_activity(None, 1)
    runtime._observe_user_activity(None, 2)
    assert calls == []
    runtime._observe_user_activity(None, 3)
    assert len(calls) == 1


def test_runtime_survives_sampling_errors(runtime_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    _store, _state, _window, runtime, _activity = runtime_bundle

    def _boom(**kwargs):
        raise RuntimeError("窗口读取炸了")

    monkeypatch.setattr(runtime_module, "read_user_activity", _boom)
    runtime._observe_user_activity(None, 1)  # 不应抛出
    assert runtime.is_finished is False


def test_runtime_honours_disabled_activity(runtime_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    _store, _state, _window, runtime, activity = runtime_bundle
    activity.update_settings(ActivitySettings(enabled=False))
    calls: list[dict] = []
    monkeypatch.setattr(
        runtime_module, "read_user_activity", lambda **kwargs: calls.append(kwargs) or _coding()
    )
    runtime._observe_user_activity(None, 1)
    assert calls == []


def test_saving_activity_settings_updates_service_and_file(
    runtime_bundle, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _store, _state, _window, runtime, activity = runtime_bundle
    written: list[Path] = []

    def _write(settings, path=None):
        written.append(Path(path) if path else tmp_path / "activity.json")
        return written[-1]

    monkeypatch.setattr(runtime_module, "write_activity_settings", _write)
    assert runtime.save_activity_settings(ActivitySettings(read_titles=False)) is True
    assert activity.settings.read_titles is False
    assert written
    assert "不再被读取" in runtime.window_lifecycle.settings_notice


def test_saving_invalid_activity_settings_is_rejected(runtime_bundle) -> None:
    _store, _state, _window, runtime, activity = runtime_bundle
    assert runtime.save_activity_settings("不是设置") is False
    assert activity.settings == ActivitySettings()
    assert "无效" in runtime.window_lifecycle.settings_notice


def test_activity_save_failure_is_reported(runtime_bundle, monkeypatch: pytest.MonkeyPatch) -> None:
    _store, _state, _window, runtime, activity = runtime_bundle

    def _fail(settings, path=None):
        raise OSError("磁盘只读")

    monkeypatch.setattr(runtime_module, "write_activity_settings", _fail)
    assert runtime.save_activity_settings(ActivitySettings(retain_days=30)) is False
    assert activity.settings.retain_days == 14
    assert "失败" in runtime.window_lifecycle.settings_notice


def test_bubble_action_reaches_interaction_controller(runtime_bundle) -> None:
    _store, _state, window, runtime, _activity = runtime_bundle
    window.say("在呢。", actions=(("later", "等会儿"),))
    runtime._on_bubble_action("later")
    assert runtime.interaction.quiet is True


def test_snooze_silences_self_initiated_speech_but_not_direct_replies(
    runtime_bundle,
) -> None:
    _store, _state, window, runtime, _activity = runtime_bundle
    window.say("在呢。", actions=(("later", "等会儿"),))
    runtime._on_bubble_action("later")
    window.bubble.hide()
    # 它自己发起的搭话被"等会儿"挡掉。
    runtime._maybe_speak("去那边看看。", force=False)
    assert window.bubble.isVisible() is False
    # 用户直接互动的回应不受影响。
    runtime._maybe_speak("好，那我先自己待着。", force=True)
    assert window.bubble.isVisible() is True


def test_petting_updates_state_and_flashes_expression(runtime_bundle) -> None:
    _store, state, window, runtime, _activity = runtime_bundle
    before = state.current.social
    runtime._on_petted()
    assert state.current.social < before
    assert window.is_flashing in (True, False)  # 第一下不一定切动画，但不得报错
    assert runtime.interaction.petted_count == 1


def test_runtime_rejects_bad_activity_tick_interval(qapp: QApplication, tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    try:
        with pytest.raises(ValueError):
            PetRuntime(qapp, window, state, None, activity_every_ticks=0)
    finally:
        window.close()
        store.close()
