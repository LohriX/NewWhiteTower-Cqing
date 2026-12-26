from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine, make_world, tick_for

from project_pet.application.inspector import _COMPONENT_LABELS, InspectorService
from project_pet.autonomy.models import Behavior, GoalStatus
from project_pet.domain.models import Activity, InternalState
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.observer_window import event_category
from project_pet.state.service import PetStateService


def test_snapshot_exposes_real_scoring_components_and_chronological_events(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    inspector = InspectorService(state, engine, clock=clock)
    empty = inspector.snapshot()
    assert empty.decision is None and empty.current_goal is None and empty.stats == ()
    assert empty.events[-1].kind == "app_started"

    engine.tick(world=make_world(clock))
    snapshot = inspector.snapshot()
    assert snapshot.paused is False and snapshot.autonomy_enabled is True
    assert snapshot.active_behavior is not None
    assert snapshot.active_behavior.behavior is Behavior.OBSERVE
    assert snapshot.current_goal is not None
    assert snapshot.current_goal.title == "探索一个新角落"
    assert snapshot.current_goal.source_label == "它自己创建"
    assert snapshot.current_goal.status is GoalStatus.ACTIVE
    assert [step.completed for step in snapshot.current_goal.steps] == [False, False, False]
    assert snapshot.stats == ()

    decision = snapshot.decision
    assert decision is not None
    assert decision.behavior == "observe" and decision.label == "观察四周"
    assert decision.score is not None and decision.score > 1.0
    assert decision.goal_title == "探索一个新角落"
    assert decision.planned_seconds == 8.0
    assert "四处张望" in decision.reason
    components = {part.key: part.value for part in decision.components}
    # 分项明细始终覆盖全部因素（含 0 值）；显示层才过滤 0 值，故这里从标签表推导。
    assert list(components) == [key for key, _label in _COMPONENT_LABELS]
    assert components["goal"] == pytest.approx(0.68)
    assert components["learned"] == 0.0
    assert decision.score == pytest.approx(sum(components.values()), abs=0.001)
    assert len(decision.alternatives) == 5
    assert all(alt.score <= decision.score for alt in decision.alternatives)
    assert {alt.behavior for alt in decision.alternatives}.isdisjoint({"observe"})
    assert {alt.label for alt in decision.alternatives} >= {"探索新角落"}
    ids = [entry.id for entry in snapshot.events]
    assert ids == sorted(ids)
    assert snapshot.events[-1].kind == "behavior_started"
    assert snapshot.events[-1].metadata["components"]["goal"] == pytest.approx(0.68)
    store.close()


def test_snapshot_goals_learning_stats_traits_and_flags_follow_engine(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    inspector = InspectorService(state, engine, clock=clock)
    engine.tick(world=make_world(clock))
    first_goal_id = engine.goal.id
    tick_for(engine, clock, 41)

    snapshot = inspector.snapshot()
    assert [goal.id for goal in snapshot.goals] == sorted(
        (goal.id for goal in snapshot.goals), reverse=True
    )
    first = next(goal for goal in snapshot.goals if goal.id == first_goal_id)
    assert first.status is GoalStatus.COMPLETED
    assert first.status_label == "已完成" and first.progress == 1.0
    assert first.completed_at is not None and first.template_label == "探索新角落"
    assert all(step.completed for step in first.steps)
    # 阶段完成的中间态也会出现在目标历史中，进度单调向上且步骤严格按顺序。
    for goal in snapshot.goals:
        assert goal.progress == sum(step.completed for step in goal.steps) / len(goal.steps)
        seen_pending = False
        for step in goal.steps:
            if not step.completed:
                seen_pending = True
            assert not (step.completed and seen_pending)

    stats = {item.behavior: item for item in snapshot.stats}
    assert stats["observe"].attempts == stats["observe"].successes == 1
    assert stats["explore"].attempts == stats["explore"].successes == 1
    assert stats["observe"].avg_reward > 0
    assert stats["observe"].learned_bias == pytest.approx(stats["observe"].avg_reward * 0.22, abs=1e-6)
    assert [item.attempts for item in snapshot.stats] == sorted(
        (item.attempts for item in snapshot.stats), reverse=True
    )
    kinds = {entry.kind for entry in snapshot.events}
    assert {"behavior_started", "behavior_completed", "goal_created", "goal_completed"} <= kinds

    state.toggle_pause(clock.now)
    engine.tick(world=make_world(clock), paused=True)
    paused = inspector.snapshot()
    assert paused.paused is True and paused.active_behavior == snapshot.active_behavior
    manual = inspector.snapshot(autonomy_enabled=False)
    assert manual.paused is True and manual.autonomy_enabled is False
    limited = inspector.snapshot(event_limit=3, goal_limit=1)
    assert len(limited.events) == 3 and len(limited.goals) == 1
    assert limited.events[-1].id == state.recent_history(1)[0].id
    assert limited.events[-1].kind == "paused"
    store.close()


def test_snapshot_without_autonomy_and_validation_are_safe(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    snapshot = InspectorService(state, None, clock=clock).snapshot()
    assert snapshot.autonomy_enabled is False
    assert snapshot.active_behavior is None and snapshot.decision is None
    assert snapshot.current_goal is None and snapshot.goals == () and snapshot.stats == ()
    assert snapshot.events[-1].kind == "app_started"
    with pytest.raises(ValueError, match="event_limit"):
        InspectorService(state, None, clock=clock).snapshot(event_limit=0)
    with pytest.raises(ValueError, match="goal_limit"):
        InspectorService(state, None, clock=clock).snapshot(goal_limit=101)
    with pytest.raises(ValueError, match="带时区"):
        InspectorService(state, None, clock=lambda: datetime(2026, 1, 1)).snapshot()
    store.close()


def test_incremental_refresh_matches_full_snapshot(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    inspector = InspectorService(state, engine, clock=clock)
    inspector.snapshot(event_limit=50)
    for _ in range(6):
        engine.tick(world=make_world(clock))
        clock.advance(1)
    incremental = inspector.snapshot(event_limit=50, incremental=True)
    full = InspectorService(state, engine, clock=clock).snapshot(event_limit=50)
    assert [entry.id for entry in incremental.events] == [entry.id for entry in full.events]
    assert incremental.events == full.events
    store.close()


class _CountingMemory:
    """只数调用次数的假记忆服务，用来确认增量刷新真的省掉了重复查询。"""

    def __init__(self) -> None:
        self.calls = 0

    def overview(self, *, now):
        self.calls += 1
        return None

    def list_scheduled_deletions(self):
        return ()

    def get_retention_policy(self):
        return None

    def list_expired_memories(self, *, policy, now, limit):
        return ()

    def list_memories(self, *, limit):
        return ()


def test_incremental_refresh_reuses_memory_block_until_invalidated(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    memory = _CountingMemory()
    inspector = InspectorService(state, engine, memory=memory, clock=clock)  # type: ignore[arg-type]
    inspector.snapshot(incremental=True)
    assert memory.calls == 1
    clock.advance(1)
    inspector.snapshot(incremental=True)
    assert memory.calls == 1, "时间窗内的增量刷新不应重算记忆块"
    clock.advance(10)
    inspector.snapshot(incremental=True)
    assert memory.calls == 2, "超过时间窗后必须重算"
    inspector.invalidate()
    inspector.snapshot(incremental=True)
    assert memory.calls == 3, "用户操作后必须丢弃缓存"
    inspector.snapshot()
    assert memory.calls == 4, "全量刷新不读缓存"
    store.close()


def test_event_categories_partition_all_log_kinds() -> None:
    examples = [
        "behavior_started",
        "behavior_completed",
        "behavior_interrupted",
        "goal_created",
        "goal_step_completed",
        "goal_completed",
        "goal_abandoned",
        "activity_changed",
        "paused",
        "app_stopped",
        "some_future_kind",
    ]
    categories = [event_category(kind) for kind in examples]
    assert categories[:3] == ["autonomy"] * 3
    assert categories[3:7] == ["goal"] * 4
    assert categories[7:] == ["system"] * 4
