from __future__ import annotations

from pathlib import Path

from project_pet.domain.models import Activity
from project_pet.infrastructure.repositories import SQLiteStateStore
from tests.process_acceptance import scenario_result


def test_qasync_sqlite_runtime_pause_position_exit_and_restart() -> None:
    scenario = scenario_result("qasync")
    full_phase, restored_phase = scenario["phases"]
    assert full_phase["name"] == "full" and restored_phase["name"] == "restored"
    first = full_phase["checks"]
    assert first["mode"] == "full"
    assert first["initial_activity"] == "idle"
    assert first["idle_frame_advanced_to"] >= 1
    assert first["activity_while_paused"] == "happy"
    assert first["sleep_energy_after"] > first["sleep_energy_before"] + 0.015
    assert first["paused_energy_unchanged"] is True
    assert first["paused_frame_unchanged"] is True
    assert first["heartbeat_ticks_since_pause"] >= 3
    assert first["heartbeat_ticks_while_hidden"] >= 3
    assert first["visible_again"] is True
    assert first["saved_position"] == [120, 110]
    assert first["window_hidden_after_quit"] is True

    db_path = Path(full_phase["db_snapshot"])
    with SQLiteStateStore(db_path) as store:
        saved = store.load_state()
        assert saved is not None
        assert saved.activity is Activity.HAPPY
        assert saved.current_goal is None and saved.plan == ()
        assert store.load_window_position() == (120, 110)
        events = store.recent_events(limit=50)
        kinds = [entry.kind for entry in events]
        assert kinds[0] == "app_stopped"
        for required in (
            "state_initialized",
            "app_started",
            "activity_changed",
            "paused",
            "resumed",
            "pet_moved",
        ):
            assert required in kinds, kinds
        assert kinds.index("resumed") < kinds.index("paused")
        activity_changes = [e for e in events if e.kind == "activity_changed"]
        assert [entry.activity.value for entry in activity_changes[:2]] == [
            "happy",
            "sleep",
        ]

    second = restored_phase["checks"]
    assert second["mode"] == "restored"
    assert second["restored_activity"] == "happy"
    assert second["restored_energy"] == saved.energy
    assert second["restored_position"] == [120, 110]
    assert second["activity_after_restore"] == "idle"
    assert second["frame_after_restore"] >= 1
    assert second["heartbeat_stopped_at"] >= 1

    with SQLiteStateStore(Path(restored_phase["db_snapshot"])) as store:
        final = store.load_state()
        assert final is not None and final.activity is Activity.IDLE
        newest = store.recent_events(limit=4)
        assert newest[0].kind == "app_stopped"
        assert newest[1].kind == "activity_changed"
        assert newest[2].kind == "app_started"
        assert newest[2].metadata["restored"] is True
        assert newest[3].kind == "app_stopped"
