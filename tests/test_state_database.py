from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from project_pet.domain.models import Activity, InternalState
from project_pet.infrastructure.db import MIGRATIONS
from project_pet.infrastructure.repositories import SQLiteStateStore

NOW = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
# 迁移版本清单从 MIGRATIONS 派生，新增迁移不必再手改断言。
LATEST_VERSION = max(migration.version for migration in MIGRATIONS)
MIGRATION_VERSIONS = [migration.version for migration in MIGRATIONS]


def test_fresh_database_migrates_once_and_has_expected_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "state" / "pet.db"
    store = SQLiteStateStore(db_path)
    assert store.load_state() is None
    assert store.recent_events() == ()
    assert store.load_window_position() is None
    store.close()

    with sqlite3.connect(db_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION
        versions = [
            row[0]
            for row in connection.execute("SELECT version FROM schema_migrations")
        ]
        assert versions == MIGRATION_VERSIONS
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {
            "pet_state", "activity_log", "ui_window_state",
            "goals", "behavior_stats", "autonomy_state",
            "memories", "memory_fts", "memory_state",
            "chat_messages", "llm_usage", "proactive_state",
            "memory_deletion_schedules", "memory_retention_policy",
            "user_activity_sessions",
            "goal_wishes",
        } <= tables

    with SQLiteStateStore(db_path) as reopened:
        assert reopened.load_state() is None
        assert reopened.recent_events() == ()


def test_snapshot_round_trip_preserves_all_fields_and_upserts(tmp_path: Path) -> None:
    db_path = tmp_path / "pet.db"
    state = InternalState(
        activity=Activity.THINK,
        energy=42.5,
        curiosity=71.25,
        interests=(("画画", 0.8), ("音乐", 0.3)),
        current_goal="整理收藏角落",
        plan=("整理贝壳", "记录发现"),
        updated_at=NOW,
        revision=9,
    )
    with SQLiteStateStore(db_path) as store:
        store.save_state(state)
        assert store.load_state() == state

        changed = InternalState(
            activity=Activity.SLEEP,
            energy=60.0,
            curiosity=66.0,
            interests=state.interests,
            current_goal=state.current_goal,
            plan=state.plan,
            updated_at=NOW + timedelta(minutes=3),
            revision=10,
        )
        store.save_state(changed)
        assert store.load_state() == changed
        assert store._connection.execute("SELECT COUNT(*) FROM pet_state").fetchone()[0] == 1

    with SQLiteStateStore(db_path) as reopened:
        assert reopened.load_state() == changed


def test_activity_log_is_append_only_and_newest_first(tmp_path: Path) -> None:
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        first = store.append_event(
            occurred_at=NOW,
            kind="state_initialized",
            message="初始化",
            activity="idle",
        )
        second = store.append_event(
            occurred_at=NOW + timedelta(seconds=1),
            kind="pet_moved",
            message="移动到 (10, 20)",
            activity="walk",
            metadata={"x": 10, "y": 20, "note": "贝壳"},
        )
        third = store.append_event(
            occurred_at=NOW + timedelta(seconds=2),
            kind="paused",
            message="暂停",
            activity="sleep",
        )
        assert (first.id, second.id, third.id) == (1, 2, 3)
        newest = store.recent_events(limit=2)
        assert [entry.id for entry in newest] == [3, 2]
        assert newest[1] == second
        assert dict(newest[1].metadata) == {"x": 10, "y": 20, "note": "贝壳"}
        assert len(store.recent_events(limit=10)) == 3
        assert store.recent_events(limit=0) == ()
        with pytest.raises(ValueError):
            store.recent_events(limit=-1)
        with pytest.raises(ValueError):
            store.append_event(
                occurred_at=NOW,
                kind="bad",
                message="不可能的状态",
                activity="fly",
            )
        assert len(store.recent_events(limit=10)) == 3


def test_window_position_round_trip_upsert_and_validation(tmp_path: Path) -> None:
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        store.save_window_position(121, -44, NOW)
        assert store.load_window_position() == (121, -44)
        store.save_window_position(130, 90, NOW + timedelta(seconds=1))
        assert store.load_window_position() == (130, 90)
        with pytest.raises(TypeError):
            store.save_window_position(True, 90, NOW)  # type: ignore[arg-type]
    with SQLiteStateStore(tmp_path / "pet.db") as reopened:
        assert reopened.load_window_position() == (130, 90)


def test_database_checks_reject_out_of_range_raw_values(tmp_path: Path) -> None:
    db_path = tmp_path / "pet.db"
    with SQLiteStateStore(db_path) as store:
        store.save_state(InternalState(updated_at=NOW))
    with sqlite3.connect(db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE pet_state SET energy = 101 WHERE id = 1")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE pet_state SET activity = 'fly' WHERE id = 1")
