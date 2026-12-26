"""内在世界与学习的回归测试：社交/专注、情境学习、记忆回响、时段位置偏好。"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from _helpers import START, FakeClock, boot_engine, make_world, tick_for

from project_pet.autonomy.behaviors import score_candidates
from project_pet.autonomy.config import AutonomyConfig, FAST_CONFIG
from project_pet.autonomy.models import (
    CONTEXT_BUCKETS,
    Behavior,
    BehaviorContextStat,
    ZonePreference,
    context_bucket,
    context_bucket_label,
    foreground_context_kind,
    hour_bucket,
)
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import Activity, InternalState, MemoryEcho
from project_pet.environment.world import ZONE_NAMES, choose_exploration_target
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryStatus
from project_pet.memory.service import MemoryService
from project_pet.state.rules import advance_state
from project_pet.state.service import PetStateService


def test_social_and_focus_move_with_activity_and_stay_bounded() -> None:
    idle = InternalState(activity=Activity.IDLE, energy=80.0, updated_at=START)
    after_idle = advance_state(idle, 600, now=START)
    assert after_idle.social > idle.social
    assert after_idle.energy < idle.energy

    sleeping = InternalState(activity=Activity.SLEEP, focus=20.0, updated_at=START)
    after_sleep = advance_state(sleeping, 600, now=START)
    assert after_sleep.focus > sleeping.focus
    assert 0.0 <= after_sleep.focus <= 100.0

    capped = advance_state(
        InternalState(activity=Activity.SLEEP, focus=99.0, updated_at=START),
        3600,
        now=START,
    )
    assert capped.focus == 100.0


def test_apply_experience_updates_and_persists_social_and_focus(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, _engine = boot_engine(tmp_path, clock, rng_seed=11)
    state.apply_experience(social_delta=4.0, focus_delta=-6.0)
    saved = store.load_state()
    assert saved is not None
    assert saved.social == pytest.approx(54.0)
    assert saved.focus == pytest.approx(44.0)
    store.close()


def test_context_buckets_and_hour_buckets_are_stable() -> None:
    assert context_bucket(night=False, user_away=False) == "day:present:weekday:other"
    assert (
        context_bucket(
            night=True, user_away=True, weekend=True, foreground_kind="editor"
        )
        == "night:away:weekend:work"
    )
    assert foreground_context_kind("browser") == "browser"
    assert foreground_context_kind(None) == "other"
    assert context_bucket_label("day:present:weekday:other") == "白天 · 你在 · 工作日 · 其他"
    assert context_bucket_label("night:away:weekend:media") == "夜里 · 你离开 · 周末 · 影音"
    assert context_bucket_label("weird") == "weird"
    assert len(CONTEXT_BUCKETS) == 32 and len(set(CONTEXT_BUCKETS)) == 32
    assert [hour_bucket(h) for h in (2, 9, 15, 21)] == ["深夜", "上午", "下午", "晚上"]
    with pytest.raises(ValueError):
        hour_bucket(24)


def test_context_stat_needs_evidence_before_it_counts() -> None:
    first = BehaviorContextStat(behavior=Behavior.EXPLORE, bucket="day:present:weekday:other")
    one = first.with_outcome(completed=True, reward=0.6, now=START, learning_rate=0.5)
    assert one.attempts == 1
    assert abs(one.bias) < 0.06
    full = one
    for _ in range(4):
        full = full.with_outcome(completed=True, reward=0.6, now=START, learning_rate=0.5)
    assert abs(full.bias) > abs(one.bias)
    assert -1.0 <= full.bias <= 1.0


def test_context_learning_is_recorded_per_bucket_and_survives_restart(tmp_path: Path) -> None:
    clock = FakeClock()
    store, _state, engine = boot_engine(tmp_path, clock, rng_seed=11)
    engine.tick(world=make_world(clock))
    tick_for(engine, clock, 12)
    assert engine.context_stats
    bucket_stats = engine.context_stats
    assert all(bucket.count(":") == 3 for _b, bucket in bucket_stats)
    assert all(bucket.startswith("day:") for _b, bucket in bucket_stats)
    store.close()

    reopened = SQLiteStateStore(tmp_path / "pet.db")
    loaded = reopened.load_behavior_context_stats()
    assert loaded
    assert set(loaded) == set(bucket_stats)
    reopened.close()


def test_zone_preference_is_learned_after_exploring(tmp_path: Path) -> None:
    clock = FakeClock()
    store, _state, engine = boot_engine(tmp_path, clock, rng_seed=11)
    engine.tick(world=make_world(clock))
    engine._start_forced(Behavior.EXPLORE, "去那边看看", clock(), make_world(clock))
    zone = engine.active.target_zone
    assert zone in ZONE_NAMES
    tick_for(engine, clock, 30)

    preferences = store.load_zone_preferences(hour_bucket(clock.now.hour))
    assert zone in preferences
    assert preferences[zone].visits >= 1
    store.close()


def test_exploration_target_follows_zone_preferences() -> None:
    world = make_world(FakeClock())
    chosen = choose_exploration_target(
        world,
        recent_zones=(),
        rng=random.Random(0),
        random_fraction=False,
        preferences={zone: 0.0 for zone in ZONE_NAMES},
    )
    assert chosen[2] in ZONE_NAMES

    favoured = choose_exploration_target(
        world,
        recent_zones=(),
        rng=random.Random(0),
        random_fraction=False,
        preferences={"右下": 1.0, "左上": -1.0},
    )
    assert favoured[2] == "右下"


def test_scoring_uses_context_bias_and_memory_echo() -> None:
    state = InternalState(energy=80.0, curiosity=55.0, updated_at=START)
    baseline = score_candidates(
        state,
        next_behavior=None,
        stats={},
        world=make_world(FakeClock()),
        local_hour=12,
        last_behavior=None,
        recent_event_count=3,
        rng=random.Random(0),
        config=AutonomyConfig(jitter=0.0),
    )
    boosted = score_candidates(
        state,
        next_behavior=None,
        stats={},
        world=make_world(FakeClock()),
        local_hour=12,
        last_behavior=None,
        recent_event_count=3,
        rng=random.Random(0),
        config=AutonomyConfig(jitter=0.0),
        context_stats={
            (Behavior.EXPLORE, "day:present:weekday:other"): BehaviorContextStat(
                behavior=Behavior.EXPLORE,
                bucket="day:present:weekday:other",
                attempts=8,
                successes=8,
                avg_reward=1.0,
                last_occurred_at=START,
            )
        },
        context_bucket="day:present:weekday:other",
        echo={"observe": 0.05},
    )
    base_scores = {c.behavior: c.score for c in baseline}
    boosted_scores = {c.behavior: c.score for c in boosted}
    assert boosted_scores[Behavior.EXPLORE] > base_scores[Behavior.EXPLORE]
    assert boosted_scores[Behavior.OBSERVE] == pytest.approx(
        base_scores[Behavior.OBSERVE] + 0.05
    )


def test_memory_echo_turns_memories_into_small_biases(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    try:
        empty = memory.behavior_echo()
        assert empty.for_behavior("observe") == 0.0
        assert empty.for_zone("右下") == 0.0

        memory.remember_preference(
            "右下角",
            "喜欢",
            "喜欢在右下角待着，常常观察四周",
            now=clock.now,
        )
        echo = memory.behavior_echo()
        assert echo.for_behavior("observe") > 0
        assert echo.for_zone("右下") > 0
        assert echo.for_behavior("observe") <= 0.08
        assert echo.for_zone("右下") <= 0.12
    finally:
        store.close()


def test_engine_uses_injected_memory_echo(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    engine = AutonomyService(
        state,
        store,
        clock=clock,
        rng=random.Random(3),
        config=FAST_CONFIG,
        memory_echo=lambda: MemoryEcho(behavior_bias={"explore": 0.06}),
    )
    engine.start()
    engine.tick(world=make_world(clock))
    assert engine.echo_hints.for_behavior("explore") == pytest.approx(0.06)
    store.close()


def test_zone_preference_guards_its_inputs() -> None:
    with pytest.raises(ValueError):
        ZonePreference(zone="", hour_bucket="上午")
    with pytest.raises(ValueError):
        ZonePreference(zone="左上", hour_bucket="清晨")
    with pytest.raises(ValueError):
        MemoryEcho(behavior_bias={"explore": 2.0})
    with pytest.raises(ValueError):
        MemoryEcho(zone_bias={"左上": -2.0})


def test_memory_status_active_is_used_for_echo_scan(tmp_path: Path) -> None:
    """回响只看生效中的记忆，被替代的历史版本不再参与。"""

    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    try:
        memory.remember_preference("左下角", "喜欢", "喜欢在左下角发呆", now=clock.now)
        memory.remember_preference("左下角", "不喜欢", "现在不喜欢左下角了", now=clock.now)
        active = memory.list_memories(status=MemoryStatus.ACTIVE, limit=50)
        assert len(active) == 1
        echo = memory.behavior_echo()
        # 被替代后的立场是"不喜欢"，回响应当把它变成负偏置而不是正偏置。
        assert echo.for_zone("左下") < 0
    finally:
        store.close()
