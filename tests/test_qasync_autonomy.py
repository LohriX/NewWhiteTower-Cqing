from __future__ import annotations

from pathlib import Path

from project_pet.autonomy.models import Behavior, GoalStatus
from project_pet.domain.models import Activity
from project_pet.infrastructure.repositories import SQLiteStateStore
from tests.process_acceptance import scenario_result


def test_qasync_autonomy_goal_motion_manual_takeover_pause_and_restart() -> None:
    scenario = scenario_result("autonomy")
    full_phase, restored_phase = scenario["phases"]
    assert full_phase["name"] == "full" and restored_phase["name"] == "restored"
    first = full_phase["checks"]
    assert first["first_goal"] == "探索一个新角落"
    assert first["first_behavior"] == "observe"
    movement = first["autonomous_movement"]
    assert movement["from"] == [200, 150]
    assert movement["passed"] != movement["from"]
    assert movement["zone"] in {"左上", "右上", "左下", "右下", "中间"}
    assert movement["target"][0] >= 24 and movement["target"][0] <= 816
    assert movement["target"][1] >= 24 and movement["target"][1] <= 516
    assert first["manual_preview"] == {
        "autonomy_enabled": False,
        "activity_stayed": "happy",
        "animation_continued": True,
    }
    assert first["resumed_behavior"] == "review"
    assert first["drag_interrupt_and_reselect"] is True
    assert first["pause"]["heartbeat_ticks"] >= 4
    assert first["resume"]["behavior"] == "review"
    assert first["resume"]["remaining_after"] < first["resume"]["remaining_before"] - 0.01

    expected = first["expected_restore"]
    assert expected["goal_title"] == "探索一个新角落"
    assert expected["behavior"] == "review"
    db_path = Path(full_phase["db_snapshot"])
    with SQLiteStateStore(db_path) as store:
        saved = store.load_state()
        assert saved is not None
        assert saved.current_goal == "探索一个新角落"
        assert saved.plan == ("回味刚才的发现",)
        goal = store.load_active_goal()
        assert goal is not None and goal.title == saved.current_goal
        assert goal.id == expected["goal_id"]
        assert goal.progress == 2 / 3
        assert len(goal.plan) == 3 and goal.plan[2].completed is False
        active = store.load_active_behavior()
        assert active is not None and active.behavior is Behavior.REVIEW
        assert active.remaining_seconds == expected["remaining"]
        assert active.goal_id == goal.id and active.step_index == 2
        stats = store.load_behavior_stats()
        assert stats[Behavior.OBSERVE].attempts == stats[Behavior.OBSERVE].successes == 1
        assert stats[Behavior.EXPLORE].attempts == stats[Behavior.EXPLORE].successes == 1
        assert stats[Behavior.OBSERVE].bias > 0 and stats[Behavior.EXPLORE].bias > 0
        assert stats[Behavior.REVIEW].attempts == 2 and stats[Behavior.REVIEW].successes == 0
        assert stats[Behavior.REVIEW].avg_reward < 0 and stats[Behavior.REVIEW].bias < 0
        events = store.recent_events(limit=100)
        kinds = [entry.kind for entry in events]
        for required in ("goal_created", "behavior_started", "behavior_completed", "behavior_interrupted", "goal_progress"):
            assert required in kinds, kinds
        assert store.list_goals(limit=10)[0].status is GoalStatus.ACTIVE
        assert [entry.metadata.get("reason") for entry in events if entry.kind == "behavior_interrupted"] == [
            "用户拖动宠物", "手动预览活动"
        ]
        started = [entry for entry in events if entry.kind == "behavior_started"]
        explore_start = next(entry for entry in started if entry.metadata["behavior"] == "explore")
        assert explore_start.metadata["components"]["goal"] == 0.68
        assert explore_start.metadata["score"] > explore_start.metadata["alternatives"][0]["score"]
        assert store.load_window_position() == tuple(expected["position"])

    second = restored_phase["checks"]
    restored = second["restored"]
    assert restored["goal_id"] == expected["goal_id"]
    assert restored["goal_title"] == expected["goal_title"]
    assert restored["behavior"] == "review"
    assert restored["position"] == expected["position"]
    assert restored["remaining"] <= expected["remaining"] + 1e-6
    assert restored["remaining"] >= expected["remaining"] - 0.25
    with SQLiteStateStore(Path(restored_phase["db_snapshot"])) as store:
        stats = store.load_behavior_stats()
        assert stats[Behavior.OBSERVE].attempts == 1
        assert stats[Behavior.REVIEW].attempts == 2
        final_goal = store.list_goals(limit=10)[0]
        assert final_goal.id == expected["goal_id"]
        state = store.load_state()
        assert state is not None and state.activity in {Activity.THINK, Activity.WALK, Activity.IDLE, Activity.HAPPY, Activity.WORK, Activity.SLEEP}
        newest = store.recent_events(limit=10)
        assert newest[0].kind == "app_stopped"
