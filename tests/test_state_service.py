from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from _helpers import FakeClock
from project_pet.domain.models import Activity, InternalState
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService

START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)


def test_first_start_initializes_and_persists_default_snapshot(tmp_path: Path) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        state = service.start()
        assert state == InternalState(updated_at=START)
        assert service.start() is state
        assert not service.paused and not service.dirty
        assert [entry.kind for entry in service.recent_experiences] == [
            "app_started",
            "state_initialized",
        ]
        assert service.recent_experiences[1].metadata["energy"] == 80.0
        assert store.load_state() == state
        service.close()

    with SQLiteStateStore(tmp_path / "pet.db") as store:
        assert store.recent_events(limit=10)[0].kind == "app_started"
        assert store.recent_events(limit=10)[1].kind == "state_initialized"


def test_tick_changes_memory_then_flush_persists_and_restart_does_not_backfill(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pet.db"
    clock = FakeClock(START)
    with SQLiteStateStore(db_path) as store:
        service = PetStateService(store, clock=clock)
        service.start()
        initial = service.current
        clock.advance(60)
        updated = service.tick()
        assert updated.energy == pytest.approx(79.5)
        assert updated.curiosity == pytest.approx(55.8)
        assert service.dirty
        assert store.load_state() == initial
        assert service.flush() is True
        assert service.flush() is False
        assert store.load_state() == updated
        saved = updated
        service.close()

    clock.advance(4 * 3600)
    with SQLiteStateStore(db_path) as store:
        restored_service = PetStateService(store, clock=clock)
        restored = restored_service.start()
        assert restored.activity is saved.activity
        assert restored.energy == saved.energy
        assert restored.curiosity == saved.curiosity
        assert restored.revision == saved.revision
        assert restored.updated_at == clock.now
        assert restored_service.recent_experiences[0].kind == "app_started"
        assert restored_service.recent_experiences[0].metadata["restored"] is True
        clock.advance(60)
        assert restored_service.tick().energy == pytest.approx(saved.energy - 0.5)
        restored_service.close()


def test_restart_preserves_interests_goal_plan_and_custom_values(tmp_path: Path) -> None:
    db_path = tmp_path / "pet.db"
    custom = InternalState(
        activity=Activity.WORK,
        energy=37.5,
        curiosity=88.25,
        interests=(("画画", 0.8), ("音乐", 0.25)),
        current_goal="完成一幅小画",
        plan=("准备颜色", "画出轮廓"),
        updated_at=START - timedelta(hours=2),
        revision=17,
    )
    with SQLiteStateStore(db_path) as store:
        store.save_state(custom)
        clock = FakeClock(START)
        service = PetStateService(store, clock=clock)
        restored = service.start()
        assert restored.activity is Activity.WORK
        assert (restored.energy, restored.curiosity) == (37.5, 88.25)
        assert restored.interests == custom.interests
        assert restored.current_goal == "完成一幅小画"
        assert restored.plan == ("准备颜色", "画出轮廓")
        assert restored.revision == 17
        assert restored.updated_at == START
        service.close()
    with SQLiteStateStore(db_path) as store:
        reloaded = store.load_state()
        assert reloaded == replace(custom, updated_at=START)


def test_manual_activity_change_persists_immediately_and_is_logged(tmp_path: Path) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        service.start()
        state = service.set_activity(Activity.SLEEP)
        assert state.activity is Activity.SLEEP
        assert state.revision == 1
        assert state.energy == 80.0
        assert not service.dirty
        assert store.load_state() == state
        latest = service.recent_experiences[0]
        assert latest.kind == "activity_changed"
        assert latest.activity is Activity.SLEEP
        assert dict(latest.metadata) == {
            "from": "idle",
            "to": "sleep",
            "reason": "手动预览",
        }
        assert "待机 → 睡觉" in latest.message
        service.close()


def test_pause_freezes_time_and_time_spent_paused_is_not_accrued(tmp_path: Path) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        service.start()
        service.set_activity(Activity.SLEEP)
        clock.advance(60)
        assert service.toggle_pause() is True
        paused = service.current
        assert paused.energy == pytest.approx(84.0)
        assert paused.curiosity == pytest.approx(54.4)
        assert service.recent_experiences[0].kind == "paused"
        clock.advance(600)
        assert service.tick() is paused
        assert not service.flush()
        assert service.current.updated_at == paused.updated_at

        assert service.toggle_pause() is False
        resumed = service.current
        assert resumed.energy == paused.energy
        assert resumed.curiosity == paused.curiosity
        assert resumed.updated_at == clock.now
        assert service.recent_experiences[0].kind == "resumed"
        clock.advance(30)
        advanced = service.tick()
        assert advanced.energy == pytest.approx(86.0)
        assert advanced.curiosity == pytest.approx(54.1)
        service.close()


def test_activity_preview_while_paused_auto_resumes_without_accruing_gap(
    tmp_path: Path,
) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        service.start()
        service.toggle_pause()
        frozen = service.current
        clock.advance(900)
        assert service.tick() is frozen
        state = service.set_activity(Activity.THINK)
        assert not service.paused
        assert state.activity is Activity.THINK
        assert (state.energy, state.curiosity) == (frozen.energy, frozen.curiosity)
        assert state.updated_at == clock.now
        assert [entry.kind for entry in service.recent_experiences[:3]] == [
            "activity_changed",
            "resumed",
            "paused",
        ]
        assert store.load_state() == state
        clock.advance(60)
        assert service.tick().curiosity > state.curiosity
        service.close()


def test_window_position_is_persisted_and_recent_experiences_stay_bounded(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pet.db"
    clock = FakeClock(START)
    with SQLiteStateStore(db_path) as store:
        service = PetStateService(store, clock=clock, recent_limit=3)
        service.start()
        assert service.window_position is None
        service.save_window_position(123, 77)
        assert service.window_position == (123, 77)
        assert store.load_window_position() == (123, 77)
        assert service.recent_experiences[0].kind == "pet_moved"
        assert dict(service.recent_experiences[0].metadata) == {"x": 123, "y": 77}
        service.save_window_position(123, 77, record=False)
        assert len(service.recent_experiences) == 3
        assert [entry.kind for entry in service.recent_experiences] == [
            "pet_moved",
            "app_started",
            "state_initialized",
        ]
        with pytest.raises(TypeError):
            service.save_window_position(True, 4)  # type: ignore[arg-type]
        service.close()

    with SQLiteStateStore(db_path) as store:
        service = PetStateService(store, clock=clock)
        service.start()
        assert service.window_position == (123, 77)
        assert service.recent_experiences[0].kind == "app_started"
        assert len(service.recent_experiences) <= 5
        service.close()


def test_clock_moving_backwards_does_not_rewind_or_accrue_time(tmp_path: Path) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        service.start()
        original = service.current
        clock.advance(-120)
        assert service.tick() is original
        assert not service.dirty
        service.close()


def test_service_rejects_naive_clock_and_invalid_activity(tmp_path: Path) -> None:
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        naive_service = PetStateService(store, clock=lambda: datetime(2026, 1, 1))
        with pytest.raises(ValueError, match="时区"):
            naive_service.start()
        service = PetStateService(store, clock=FakeClock(START))
        with pytest.raises(RuntimeError, match="尚未启动"):
            _ = service.current
        service.start()
        with pytest.raises(TypeError):
            service.set_activity("sleep")  # type: ignore[arg-type]
        service.close()
