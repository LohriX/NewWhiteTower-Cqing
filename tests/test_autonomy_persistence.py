from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from project_pet.autonomy.models import (
    ActiveBehavior,
    Behavior,
    BehaviorStat,
    Goal,
    GoalStatus,
    PlanStep,
)
from project_pet.infrastructure.db import MIGRATIONS
from project_pet.infrastructure.repositories import SQLiteStateStore

NOW = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)


def _goal(plan: tuple[PlanStep, ...] = ()) -> Goal:
    return Goal(
        id=1,
        title="测试目标",
        description="为了验证计划生命周期",
        template="test",
        source="self",
        priority=0.7,
        status=GoalStatus.ACTIVE,
        plan=plan or (
            PlanStep("先看看", Behavior.OBSERVE),
            PlanStep("再走走", Behavior.EXPLORE),
        ),
        created_at=NOW,
        updated_at=NOW,
    )


def test_goal_steps_must_complete_in_order_and_progress_is_derived() -> None:
    goal = _goal()
    assert goal.progress == 0.0
    assert goal.next_step_index == 0
    assert goal.pending_plan == ("先看看", "再走走")
    assert goal.completed_at is None

    first = goal.complete_step(0, NOW + timedelta(seconds=8))
    assert first.status is GoalStatus.ACTIVE
    assert first.progress == 0.5
    assert first.next_step_index == 1
    assert first.pending_plan == ("再走走",)
    assert first.created_at == NOW
    assert goal.progress == 0.0  # 原快照不被修改

    with pytest.raises(ValueError):
        first.complete_step(0, NOW + timedelta(seconds=9))
    with pytest.raises(ValueError):
        goal.complete_step(1, NOW + timedelta(seconds=9))

    finished = first.complete_step(1, NOW + timedelta(seconds=20))
    assert finished.status is GoalStatus.COMPLETED
    assert finished.progress == 1.0
    assert finished.next_step is None
    assert finished.completed_at == NOW + timedelta(seconds=20)
    with pytest.raises(ValueError):
        finished.complete_step(1, NOW + timedelta(seconds=21))


def test_goal_rejects_out_of_order_plan_and_invalid_status_fields() -> None:
    with pytest.raises(ValueError, match="按顺序"):
        _goal(
            (
                PlanStep("还没有完成", Behavior.OBSERVE),
                PlanStep("却标记完成", Behavior.REVIEW, completed=True),
            )
        )
    goal = _goal()
    with pytest.raises(ValueError):
        Goal(
            id=1, title="x", description="", template="test", source="self",
            priority=0.5, status=GoalStatus.COMPLETED, plan=goal.plan,
            created_at=NOW, updated_at=NOW, completed_at=None,
        )
    with pytest.raises(ValueError, match="priority"):
        Goal(
            id=1, title="x", description="", template="test", source="self",
            priority=1.5, status=GoalStatus.ACTIVE, plan=goal.plan,
            created_at=NOW, updated_at=NOW,
        )
    abandoned = goal.abandon(NOW + timedelta(seconds=3))
    assert abandoned.status is GoalStatus.ABANDONED
    assert abandoned.completed_at is None
    with pytest.raises(ValueError):
        abandoned.abandon(NOW)


def test_behavior_stats_learn_gradually_and_bias_stays_bounded() -> None:
    stat = BehaviorStat(Behavior.EXPLORE)
    assert stat.bias == 0.0
    for index in range(100):
        stat = stat.with_outcome(
            completed=True, reward=1.0, now=NOW + timedelta(seconds=index), learning_rate=0.35
        )
    assert stat.attempts == stat.successes == 100
    assert stat.avg_reward > 0.99
    assert 0.0 < stat.bias <= 0.22
    assert stat.bias == pytest.approx(0.22, abs=1e-4)

    interrupted = stat.with_outcome(
        completed=False, reward=-1.0, now=NOW + timedelta(seconds=101), learning_rate=0.35
    )
    assert interrupted.attempts == 101 and interrupted.successes == 100
    assert interrupted.avg_reward < stat.avg_reward
    for index in range(100):
        interrupted = interrupted.with_outcome(
            completed=False, reward=-1.0, now=NOW + timedelta(seconds=200 + index), learning_rate=0.35
        )
    assert interrupted.bias == pytest.approx(-0.22, abs=1e-4)
    assert -0.22 <= interrupted.bias <= 0.22
    with pytest.raises(ValueError):
        stat.with_outcome(completed=True, reward=1.1, now=NOW, learning_rate=0.35)
    with pytest.raises(ValueError):
        BehaviorStat(Behavior.REST, attempts=1, successes=2)

    late = BehaviorStat(Behavior.OBSERVE).with_outcome(
        completed=True, reward=0.5, now=NOW, learning_rate=0.5
    )
    assert late.last_occurred_at == NOW
    assert late.avg_reward == pytest.approx(0.25)
    assert late.bias == pytest.approx(0.055)


def test_goals_stats_and_active_behavior_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "pet.db"
    with SQLiteStateStore(db_path) as store:
        created = store.create_goal(
            title="探索一个角落",
            description="测试持久化",
            template="explore",
            source="self",
            priority=0.63,
            plan=[PlanStep("看看", Behavior.OBSERVE), PlanStep("走走", Behavior.EXPLORE)],
            created_at=NOW,
        )
        assert created.id == 1
        assert store.load_active_goal() == created
        progressed = created.complete_step(0, NOW + timedelta(seconds=8))
        store.save_goal(progressed)
        assert store.load_active_goal() == progressed
        assert store.list_goals(status=GoalStatus.ACTIVE) == (progressed,)
        assert store.list_goals(status=GoalStatus.COMPLETED) == ()

        stat = BehaviorStat(Behavior.OBSERVE).with_outcome(
            completed=True, reward=0.5, now=NOW + timedelta(seconds=8), learning_rate=0.35
        )
        store.save_behavior_stat(stat)
        assert store.load_behavior_stats() == {Behavior.OBSERVE: stat}

        active = ActiveBehavior(
            behavior=Behavior.EXPLORE,
            label="探索新角落",
            reason="探索一个最近没去过的位置",
            goal_id=created.id,
            step_index=1,
            duration_seconds=18.0,
            remaining_seconds=11.25,
            start_energy=79.5,
            start_curiosity=48.0,
            started_at=NOW + timedelta(seconds=8),
            target_x=310,
            target_y=220,
            target_zone="右上",
        )
        store.save_active_behavior(active)
        assert store.load_active_behavior() == active
        store.save_active_behavior(None)
        assert store.load_active_behavior() is None

    with SQLiteStateStore(db_path) as reopened:
        assert reopened.load_active_goal() == progressed
        assert reopened.load_behavior_stats() == {Behavior.OBSERVE: stat}
        assert reopened.load_active_behavior() is None
        newest = reopened.list_goals()[0]
        assert newest.plan[0].completed is True and newest.plan[1].completed is False
        assert newest.progress == 0.5
        refreshed = stat.with_outcome(
            completed=False, reward=-0.25, now=NOW + timedelta(seconds=20), learning_rate=0.35
        )
        reopened.save_behavior_stat(refreshed)
        finished = progressed.complete_step(1, NOW + timedelta(seconds=30))
        reopened.save_goal(finished)
        assert reopened.load_active_goal() is None
        assert reopened.list_goals(status=GoalStatus.COMPLETED) == (finished,)
        assert reopened.load_behavior_stats()[Behavior.OBSERVE] == refreshed


def test_phase1_database_upgrades_in_place_without_losing_saved_state(tmp_path: Path) -> None:
    db_path = tmp_path / "pet.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO schema_migrations VALUES (1, 'state_log_and_window', '2026-12-15T12:00:00+00:00')"
    )
    for statement in MIGRATIONS[0].statements:
        connection.execute(statement)
    connection.execute("PRAGMA user_version = 1")
    connection.execute(
        "INSERT INTO pet_state(id, activity, energy, curiosity, interests_json, current_goal, plan_json, updated_at, revision) "
        "VALUES (1, 'happy', 60.0, 58.5, ?, NULL, '[]', ?, 42)",
        ('[["探索新事物", 0.65], ["整理收藏", 0.55], ["观察四周", 0.45]]', NOW.isoformat()),
    )
    connection.execute(
        "INSERT INTO activity_log(occurred_at, kind, message, activity, metadata_json) "
        "VALUES (?, 'app_stopped', '旧版本正常退出', 'happy', '{}')",
        (NOW.isoformat(),),
    )
    connection.commit()
    connection.close()

    with SQLiteStateStore(db_path) as store:
        saved = store.load_state()
        assert saved is not None
        assert saved.activity.value == "happy"
        assert saved.energy == 60.0
        assert saved.revision == 42
        assert store.recent_events(limit=5)[0].message == "旧版本正常退出"
        assert store.list_goals() == ()
        assert store.load_behavior_stats() == {}
        assert store.load_active_behavior() is None

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == max(
            migration.version for migration in MIGRATIONS
        )
        assert [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == [migration.version for migration in MIGRATIONS]
