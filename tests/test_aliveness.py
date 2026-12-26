"""在场感与微动的回归测试：行为阶段、失败与迟疑、到达切换、在场感知、气泡。"""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from _helpers import START, FakeClock, boot_engine, make_world, tick_for

from project_pet.application.runtime import PetRuntime
from project_pet.autonomy.behaviors import score_candidates
from project_pet.autonomy.config import AutonomyConfig, FAST_CONFIG
from project_pet.autonomy.models import ActiveBehavior, Behavior, BehaviorPhase, GoalStatus
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import Activity, InternalState
from project_pet.environment.world import WorldView
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.lines import MISSTEP_LINES, PRESENCE_LINES
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService


def _active(duration: float, remaining: float) -> ActiveBehavior:
    return ActiveBehavior(
        behavior=Behavior.OBSERVE,
        label="观察四周",
        reason="想看看周围",
        goal_id=None,
        step_index=None,
        duration_seconds=duration,
        remaining_seconds=remaining,
        start_energy=80.0,
        start_curiosity=55.0,
        started_at=START,
    )


def test_behavior_phase_follows_elapsed_ratio() -> None:
    assert _active(100.0, 100.0).phase is BehaviorPhase.APPROACH
    assert _active(100.0, 50.0).phase is BehaviorPhase.ACTIVE
    assert _active(100.0, 5.0).phase is BehaviorPhase.WRAP_UP


def test_misstep_keeps_goal_progress_and_records_failure(tmp_path: Path) -> None:
    clock = FakeClock()
    config = replace(FAST_CONFIG, misstep_chance=1.0)
    store, _state, engine = boot_engine(tmp_path, clock, config=config)
    engine.tick(world=make_world(clock))
    assert engine.active is not None and engine.active.goal_id is not None
    goal_id = engine.goal.id
    tick_for(engine, clock, 10)

    kinds = [entry.kind for entry in store.recent_events(limit=50)]
    assert "behavior_misstep" in kinds
    assert "behavior_completed" not in kinds
    assert engine.goal is not None
    assert engine.goal.id == goal_id and engine.goal.progress == 0.0
    stat = engine.stats[Behavior.OBSERVE]
    assert stat.attempts == 1 and stat.successes == 0 and stat.avg_reward < 0
    store.close()


def test_repeated_missteps_abandon_goal(tmp_path: Path) -> None:
    clock = FakeClock()
    config = replace(FAST_CONFIG, misstep_chance=1.0, goal_failure_limit=2)
    store, _state, engine = boot_engine(tmp_path, clock, config=config)
    engine.tick(world=make_world(clock))
    tick_for(engine, clock, 40)

    states = [goal.status for goal in store.list_goals(limit=50)]
    assert GoalStatus.ABANDONED in states
    kinds = [entry.kind for entry in store.recent_events(limit=200)]
    assert "goal_abandoned" in kinds
    abandoned = next(entry for entry in store.recent_events(limit=200) if entry.kind == "goal_abandoned")
    assert abandoned.metadata["failures"] >= 2
    store.close()


def test_hesitation_reconsiders_before_starting_goal_step(tmp_path: Path) -> None:
    clock = FakeClock()
    config = replace(FAST_CONFIG, hesitation_chance=1.0)
    store, _state, engine = boot_engine(tmp_path, clock, config=config)
    engine.tick(world=make_world(clock))

    assert engine.active is not None
    assert engine.active.behavior is Behavior.RECONSIDER
    assert "整理一下思路" in engine.active.reason
    assert engine.active.goal_id is None

    tick_for(engine, clock, 6)
    assert engine.active is not None and engine.active.goal_id is not None
    store.close()


def test_arrival_switches_walk_activity_to_thinking(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    engine.tick(world=make_world(clock))
    engine._start_forced(Behavior.EXPLORE, "去那边看看", clock(), make_world(clock))
    assert state.current.activity is Activity.WALK

    assert engine.mark_arrived() is True
    assert state.current.activity is Activity.THINK
    assert engine.mark_arrived() is False
    store.close()


def _presence_world(*, idle: float, kind: str = "other") -> WorldView:
    return make_world(FakeClock(), idle=idle, kind=kind)


def _scores(state: InternalState, world: WorldView) -> dict[Behavior, float]:
    candidates = score_candidates(
        state,
        next_behavior=None,
        stats={},
        world=world,
        local_hour=12,
        last_behavior=None,
        recent_event_count=3,
        rng=random.Random(0),
        config=AutonomyConfig(jitter=0.0, duration_jitter=0.0),
    )
    return {candidate.behavior: candidate.score for candidate in candidates}


def test_user_away_favors_sleep_and_quieter_behaviors() -> None:
    state = InternalState(energy=80.0, curiosity=55.0, updated_at=START)
    present = _scores(state, _presence_world(idle=5.0))
    away = _scores(state, _presence_world(idle=900.0))

    assert Behavior.SLEEP not in present
    assert Behavior.SLEEP in away
    assert away[Behavior.OBSERVE] < present[Behavior.OBSERVE]


def test_foreground_pet_boosts_observing() -> None:
    state = InternalState(energy=80.0, curiosity=55.0, updated_at=START)
    watched = _scores(state, _presence_world(idle=3.0, kind="pet"))
    elsewhere = _scores(state, _presence_world(idle=3.0, kind="editor"))

    assert watched[Behavior.OBSERVE] > elsewhere[Behavior.OBSERVE]
    assert watched[Behavior.REST] == pytest.approx(elsewhere[Behavior.REST])


def test_window_mirrors_frames_only_when_facing_right(pet_window: PetWindow) -> None:
    # 素材原图是朝左画的：朝左用原图，朝右才镜像。这条假设一旦反了，桌宠就会"背对"光标。
    state_name, frame_index = pet_window.state_name, pet_window.frame_index
    assert pet_window.facing_left is False
    assert pet_window._active_pixmap() is pet_window._pixmaps_mirrored[state_name][frame_index]

    pet_window.set_facing(-1)
    assert pet_window.facing_left is True
    assert pet_window._active_pixmap() is pet_window._pixmaps[state_name][frame_index]

    pet_window.set_facing(1)
    assert pet_window._active_pixmap() is pet_window._pixmaps_mirrored[state_name][frame_index]


def test_window_says_through_bubble(pet_window: PetWindow) -> None:
    assert pet_window.bubble.isVisible() is False
    pet_window.say("去那边看看。")
    assert pet_window.bubble.text == "去那边看看。"
    assert pet_window.bubble.isVisible() is True


def _build_runtime(
    tmp_path: Path, qapp: QApplication, *, config: AutonomyConfig = FAST_CONFIG
) -> tuple[SQLiteStateStore, PetStateService, PetWindow, PetRuntime]:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    autonomy = AutonomyService(
        state, store, rng=random.Random(7), config=config
    )
    autonomy.start()
    runtime = PetRuntime(qapp, window, state, None, autonomy=autonomy)
    return store, state, window, runtime


def test_user_return_speaks_and_records_event(tmp_path: Path, qapp: QApplication) -> None:
    store, state, window, runtime = _build_runtime(tmp_path, qapp)
    try:
        runtime._track_presence(_presence_world(idle=900.0))
        assert runtime._user_away is True
        runtime._track_presence(_presence_world(idle=2.0))
        assert runtime._user_away is False
        assert window.bubble.text in PRESENCE_LINES
        kinds = [entry.kind for entry in state.recent_history(10)]
        assert "user_returned" in kinds
    finally:
        store.close()


def test_misstep_outcome_is_spoken(tmp_path: Path, qapp: QApplication) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    autonomy = AutonomyService(
        state,
        store,
        clock=clock,
        rng=random.Random(5),
        config=replace(FAST_CONFIG, misstep_chance=1.0),
    )
    autonomy.start()
    runtime = PetRuntime(qapp, window, state, None, autonomy=autonomy)
    try:
        for _ in range(12):
            clock.advance(1)
            autonomy.tick(world=make_world(clock))
        runtime._watch_activity_lines()
        assert window.bubble.text in MISSTEP_LINES
    finally:
        store.close()
