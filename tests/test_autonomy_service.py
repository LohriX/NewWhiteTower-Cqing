from __future__ import annotations

import random
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from _helpers import LOCAL_TZ, FakeClock, boot_engine, make_world, tick_for

from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.goals import GOAL_TEMPLATES, UserGoalDraft
from project_pet.autonomy.models import Behavior, GoalStatus
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import Activity, InternalState
from project_pet.environment.world import ZONE_NAMES
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService


def test_noon_high_energy_creates_exploration_goal_and_observes_first(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    state_now = engine.tick(world=make_world(clock))
    assert engine.goal is not None
    assert engine.goal.template == "explore"
    assert engine.goal.source == "self" and engine.goal.title == "探索一个新角落"
    assert engine.active is not None
    assert engine.active.behavior is Behavior.OBSERVE
    assert engine.active.goal_id == engine.goal.id
    assert engine.active.step_index == 0
    assert "推进目标" in engine.active.reason
    assert state_now.current_goal == engine.goal.title
    assert state_now.plan == (
        "四处张望，看看附近有什么",
        "走向一个最近没去过的角落",
        "回味刚才的发现",
    )
    assert state_now.activity is Activity.THINK
    assert not state.dirty and store.load_state() == state_now
    events = store.recent_events(limit=10)
    kinds = [entry.kind for entry in events]
    assert "goal_created" in kinds and "behavior_started" in kinds
    start = next(entry for entry in events if entry.kind == "behavior_started")
    assert start.metadata["behavior"] == "observe"
    assert start.metadata["components"]["goal"] == pytest.approx(0.68)
    assert start.metadata["alternatives"]
    store.close()


def test_low_energy_at_noon_creates_rest_goal_sleeps_and_restores_energy(tmp_path: Path) -> None:
    clock = FakeClock()
    initial = InternalState(activity=Activity.IDLE, energy=20.0, curiosity=55.0, updated_at=clock.now)
    store, state, engine = boot_engine(tmp_path, clock, initial=initial)
    engine.tick(world=make_world(clock, hour=12))
    assert engine.goal is not None and engine.goal.template == "recharge"
    assert engine.goal.priority > 0.5
    assert engine.active is not None and engine.active.behavior is Behavior.SLEEP
    assert state.current.activity is Activity.SLEEP
    assert engine.active.duration_seconds == 180.0  # 白天从 20 恢复到 65 需要较久，封顶 3 分钟
    activities = tick_for(engine, clock, 180)
    assert Activity.SLEEP in activities
    assert state.current.energy > 31.0
    assert engine.goal is not None
    assert engine.goal.id == 1 and engine.goal.progress == pytest.approx(1 / 3)
    assert engine.active is not None and engine.active.behavior is Behavior.REST
    assert state.current.activity is Activity.IDLE
    stats = engine.stats
    assert stats[Behavior.SLEEP].successes == 1 and stats[Behavior.SLEEP].bias > 0
    store.close()


def test_goal_completion_celebrates_with_happy_then_creates_next_goal(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    first_id = engine.goal.id
    first_title = engine.goal.title
    observed: list[Behavior] = []
    last_seen: Behavior | None = None
    for _ in range(40):
        clock.advance(1)
        state_now = engine.tick(world=make_world(clock))
        if engine.active is not None and engine.active.behavior is not last_seen:
            observed.append(engine.active.behavior)
            last_seen = engine.active.behavior
        if engine.active is not None and engine.active.behavior is Behavior.CELEBRATE:
            break
    assert observed[:3] == [Behavior.OBSERVE, Behavior.EXPLORE, Behavior.REVIEW]
    assert engine.active is not None and engine.active.behavior is Behavior.CELEBRATE
    assert state.current.activity is Activity.HAPPY
    assert first_title in engine.active.reason
    assert state.current.current_goal is None and state.current.plan == ()
    assert engine.goal is None
    events = store.recent_events(limit=12)
    completed = next(entry for entry in events if entry.kind == "goal_completed")
    assert completed.metadata["goal_id"] == first_id
    kinds = [entry.kind for entry in events]
    assert kinds.index("goal_created") > kinds.index("goal_completed")
    final_step = next(
        entry for entry in events
        if entry.kind == "behavior_completed" and entry.metadata["behavior"] == "review"
    )
    assert final_step.metadata["goal_completed"] is True
    assert final_step.metadata["reward"] > 0.6

    for _ in range(5):
        clock.advance(1)
        engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.behavior is not Behavior.CELEBRATE
    assert engine.goal is not None and engine.goal.id != first_id
    assert engine.goal.status is GoalStatus.ACTIVE
    all_goals = store.list_goals(limit=10)
    assert sum(goal.status is GoalStatus.ACTIVE for goal in all_goals) == 1
    assert any(goal.id == first_id and goal.status is GoalStatus.COMPLETED for goal in all_goals)
    store.close()


def test_observation_completion_satisfies_curiosity_strengthens_interest_and_learns(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.behavior is Behavior.OBSERVE
    goal_id = engine.goal.id
    observations_before = dict(state.current.interests)["观察四周"]
    tick_for(engine, clock, 8)
    assert state.current.curiosity < 54.0  # 过程中略微上升，完成时获得满足感
    assert dict(state.current.interests)["观察四周"] == pytest.approx(observations_before + 0.008, abs=1e-4)
    assert engine.goal is not None and engine.goal.id == goal_id
    assert engine.goal.progress == pytest.approx(1 / 3)
    assert engine.goal.pending_plan == ("走向一个最近没去过的角落", "回味刚才的发现")
    assert state.current.plan == engine.goal.pending_plan
    assert engine.active is not None and engine.active.behavior is Behavior.EXPLORE
    assert engine.active.target_zone in ZONE_NAMES
    stat = engine.stats[Behavior.OBSERVE]
    assert stat.attempts == stat.successes == 1
    assert stat.avg_reward == pytest.approx(0.175) and stat.bias > 0.03
    with SQLiteStateStore(tmp_path / "pet.db") as reopened:
        assert reopened.load_behavior_stats()[Behavior.OBSERVE] == stat
        assert reopened.load_active_goal() == engine.goal
        active = reopened.load_active_behavior()
        assert active is not None and active.behavior is Behavior.EXPLORE
        assert active.target_x is not None and active.target_y is not None
    store.close()


def test_restart_continues_unfinished_behavior_and_goal_without_accruing_downtime(tmp_path: Path) -> None:
    clock = FakeClock()
    db_path = tmp_path / "pet.db"
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    goal_id = engine.goal.id
    first_goal_title = engine.goal.title
    for _ in range(2):
        clock.advance(1)
        engine.tick(world=make_world(clock))
    saved_active = engine.active
    assert saved_active is not None
    assert saved_active.behavior is Behavior.OBSERVE
    assert saved_active.remaining_seconds == pytest.approx(6.0, abs=0.01)
    saved_energy = state.current.energy
    saved_curiosity = state.current.curiosity
    engine.prepare_shutdown()
    state.flush()
    state.close()
    clock.advance(3600)  # 关闭一小时，不应该跳过行为或消耗精力

    store = SQLiteStateStore(db_path)
    state = PetStateService(store, clock=clock)
    restored = state.start()
    assert restored.energy == saved_energy and restored.curiosity == saved_curiosity
    engine = AutonomyService(
        state, store, clock=clock, rng=random.Random(7), config=FAST_CONFIG
    )
    engine.start()
    assert engine.goal is not None and engine.goal.id == goal_id
    assert engine.goal.title == first_goal_title and engine.goal.progress == 0.0
    assert restored.current_goal == first_goal_title
    assert engine.active is not None
    assert engine.active.behavior is Behavior.OBSERVE
    assert engine.active.remaining_seconds == pytest.approx(saved_active.remaining_seconds)
    assert state.current.activity is Activity.THINK
    assert state.current.plan[0] == "四处张望，看看附近有什么"

    clock.advance(1)
    engine.tick(world=make_world(clock))  # 重启第一拍只重建时间锚点，不扣时间
    assert engine.active is not None and engine.active.remaining_seconds == pytest.approx(saved_active.remaining_seconds)
    tick_for(engine, clock, 6)
    assert engine.goal is not None
    assert engine.goal.id == goal_id and engine.goal.progress == pytest.approx(1 / 3)
    assert engine.active is not None and engine.active.behavior is Behavior.EXPLORE
    assert engine.stats[Behavior.OBSERVE].successes == 1
    recent = store.recent_events(limit=20)
    assert "goal_progress" in [event.kind for event in recent]
    store.close()


def test_pause_freezes_remaining_time_and_manual_preview_interrupts_with_mild_negative_feedback(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    for _ in range(3):
        clock.advance(1)
        engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.remaining_seconds == pytest.approx(5.0, abs=0.01)
    frozen_remaining = engine.active.remaining_seconds
    assert state.toggle_pause() is True
    engine.tick(world=make_world(clock), paused=True)
    engine.flush()
    clock.advance(120)
    for _ in range(3):
        paused_state = engine.tick(world=make_world(clock), paused=True)
    assert state.current.energy == paused_state.energy
    assert engine.active is not None and engine.active.remaining_seconds == pytest.approx(frozen_remaining)
    assert state.toggle_pause() is False
    engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.remaining_seconds == pytest.approx(frozen_remaining)
    for _ in range(2):
        clock.advance(1)
        engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.remaining_seconds == pytest.approx(frozen_remaining - 2, abs=0.01)

    assert engine.interrupt_active("手动预览活动") is True
    assert engine.active is None
    assert engine.interrupt_active("再次打断") is False
    stat = engine.stats[Behavior.OBSERVE]
    assert stat.attempts == 1 and stat.successes == 0
    assert stat.avg_reward == pytest.approx(-0.0875)
    assert stat.bias == pytest.approx(-0.01925)
    assert stat.bias >= -0.22
    state.set_activity(Activity.HAPPY, reason="手动预览")
    assert state.current.activity is Activity.HAPPY
    latest = store.recent_events(limit=3)
    interrupted = next(entry for entry in latest if entry.kind == "behavior_interrupted")
    assert interrupted.metadata["reason"] == "手动预览活动"
    assert interrupted.metadata["reward"] == pytest.approx(-0.25)
    assert interrupted.metadata["elapsed_seconds"] == pytest.approx(5.0, abs=0.01)
    assert engine.goal is not None and engine.goal.progress == 0.0

    clock.advance(1)
    engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.behavior is Behavior.OBSERVE
    assert engine.stats[Behavior.OBSERVE].bias == pytest.approx(-0.01925)
    store.close()


def test_no_eligible_behavior_falls_back_to_confused_then_idle_without_looping_confused(tmp_path: Path) -> None:
    clock = FakeClock()
    config = replace(FAST_CONFIG, fallback_threshold=10.0, jitter=0.0)
    store, state, engine = boot_engine(tmp_path, clock, config=config)
    engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.behavior is Behavior.RECONSIDER
    assert state.current.activity is Activity.CONFUSED
    assert "没有足够想做的事" in engine.active.reason
    tick_for(engine, clock, 5)
    assert engine.active is not None and engine.active.behavior is Behavior.REST
    assert state.current.activity is Activity.IDLE
    tick_for(engine, clock, 7)
    assert engine.active is not None and engine.active.behavior is Behavior.RECONSIDER
    assert state.current.activity is Activity.CONFUSED
    tick_for(engine, clock, 5)
    stats = engine.stats
    assert stats[Behavior.RECONSIDER].attempts == 2
    assert stats[Behavior.RECONSIDER].bias < 0
    assert stats[Behavior.REST].successes == 1 and stats[Behavior.REST].bias > 0
    store.close()


def test_successive_explorations_choose_unvisited_zones_first(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    # 目标模板变多以后，等待自然连续探索会受其它目标影响；这里直接驱动同一行为，
    # 只验证“区域选择先去没去过的”这条规则本身，不再依赖目标抽签。
    for _ in range(7):
        engine._start_forced(Behavior.EXPLORE, "去那边看看", clock(), make_world(clock))
        tick_for(engine, clock, 25)
    world = make_world(clock)
    events = store.recent_events(limit=20000)
    started = [
        entry.metadata for entry in reversed(events)
        if entry.kind == "behavior_started" and entry.metadata.get("behavior") == "explore"
    ]
    assert len(started) >= 6
    zones = [item["target"]["zone"] for item in started[:6]]
    assert len(set(zones[:5])) == 5
    assert zones[5] == zones[0]
    min_x, max_x, min_y, max_y = world.movement_bounds()
    for item in started:
        target = item["target"]
        assert min_x <= target["x"] <= max_x
        assert min_y <= target["y"] <= max_y
    store.close()


def test_simulated_full_day_runs_locally_with_goals_variation_and_bounded_learning(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 15, 8, 0, 0, tzinfo=LOCAL_TZ))
    store, state, engine = boot_engine(tmp_path, clock, rng_seed=20261215)
    # 加速日模拟使用较大步长：每个行为仍按真实状态速率结算，只是采样更粗。
    # 这样 24 小时能覆盖很多目标生命周期，同时不会给测试制造上万次磁盘提交。
    step = 30
    for _ in range(24 * 3600 // step):
        clock.advance(step)
        world = make_world(clock)
        current = engine.tick(world=world)
        assert 0.0 <= current.energy <= 100.0
        assert 0.0 <= current.curiosity <= 100.0
    assert clock.now == datetime(2026, 12, 16, 8, 0, 0, tzinfo=LOCAL_TZ)

    goals = store.list_goals(limit=100000)
    completed_goals = [goal for goal in goals if goal.status is GoalStatus.COMPLETED]
    active_goals = [goal for goal in goals if goal.status is GoalStatus.ACTIVE]
    assert len(completed_goals) >= 20
    assert len(active_goals) <= 1
    for goal in goals:
        assert goal.source == "self"
        assert goal.template in GOAL_TEMPLATES
        assert [step.behavior for step in goal.plan] == [
            behavior for behavior, _title in GOAL_TEMPLATES[goal.template].steps
        ]
        if goal.status is GoalStatus.COMPLETED:
            assert goal.progress == 1.0 and goal.completed_at is not None
            assert all(step.completed for step in goal.plan)
        if goal.status is GoalStatus.ACTIVE:
            assert 0.0 <= goal.progress < 1.0

    stats = engine.stats
    assert all(0.0 <= stat.attempts <= 100000 for stat in stats.values())
    assert all(stat.successes <= stat.attempts for stat in stats.values())
    assert all(-0.220001 <= stat.bias <= 0.220001 for stat in stats.values())
    events = store.recent_events(limit=60000)
    completed_behaviors = {
        entry.metadata["behavior"] for entry in events if entry.kind == "behavior_completed"
    }
    activity_set = {BEHAVIORS[Behavior(name)].activity.value for name in completed_behaviors}
    assert {"sleep", "think", "work", "walk", "idle", "happy"} <= activity_set
    assert {"sleep", "observe", "explore", "review", "plan", "rest", "celebrate"} <= completed_behaviors
    reward_events = [entry for entry in events if entry.kind in {"behavior_completed", "behavior_interrupted"}]
    assert all(-1.0 <= float(entry.metadata["reward"]) <= 1.0 for entry in reward_events)
    assert any(stat.avg_reward > 0 for stat in stats.values())
    # 目标是按顺序一步步完成，而不是一次性把进度设为 100%。
    progress_events = [entry for entry in events if entry.kind == "goal_progress"]
    assert progress_events and all(entry.metadata["progress"] < 1.0 for entry in progress_events)
    assert len(state.recent_history(8)) == 8
    assert state.current.current_goal == (engine.goal.title if engine.goal is not None else None)
    engine.flush()
    assert store.load_active_goal() == engine.goal
    assert store.load_active_behavior() == engine.active
    store.close()


def test_user_custom_goal_uses_fixed_template_and_rejects_unsafe_plans(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)

    goal = engine.create_user_goal(
        UserGoalDraft(
            title="今晚整理一下书架",
            description="先把最近常看的书归位，再给自己留一点发呆时间。",
            template="reflect",
            priority=0.8,
        )
    )
    assert goal.title == "今晚整理一下书架"
    assert goal.description.startswith("先把最近常看的书归位")
    assert goal.template == "reflect" and goal.source == "user"
    assert [step.behavior for step in goal.plan] == [
        behavior for behavior, _title in GOAL_TEMPLATES["reflect"].steps
    ]
    assert engine.goal == goal
    assert state.current.current_goal == "今晚整理一下书架"
    event = next(
        entry for entry in store.recent_events(limit=10) if entry.kind == "goal_created"
    )
    assert event.metadata["source"] == "user_editor"
    assert event.metadata["template"] == "reflect"
    assert "今晚整理一下书架" in event.message

    # 已有进行中目标时不能插队，也不能绕过模板/输入边界。
    with pytest.raises(ValueError):
        engine.create_user_goal(UserGoalDraft("第二个目标", "", "explore", 0.5))
    with pytest.raises(TypeError):
        engine.create_user_goal("not-a-draft")  # type: ignore[arg-type]
    second_dir = tmp_path / "second"
    second_dir.mkdir()
    store2, state2, engine2 = boot_engine(second_dir, clock)
    with pytest.raises(ValueError):
        engine2._create_goal_from_template(
            title="越权计划",
            description="",
            template="shell_execute",
            priority=0.5,
            event_prefix="测试：",
            metadata={},
            log_label="测试",
            now=None,
        )
    with pytest.raises(ValueError):
        engine2._create_goal_from_template(
            title="x" * 61,
            description="",
            template="explore",
            priority=0.5,
            event_prefix="测试：",
            metadata={},
            log_label="测试",
            now=None,
        )
    store2.close()
    store.close()
