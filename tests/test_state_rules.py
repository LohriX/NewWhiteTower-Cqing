from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from project_pet.domain.models import Activity, Mood, InternalState, describe_state
from project_pet.state.rules import advance_state

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def test_initial_state_has_documented_defaults_and_derived_mood() -> None:
    state = InternalState(updated_at=NOW)
    assert state.activity is Activity.IDLE
    assert (state.energy, state.curiosity) == (80.0, 55.0)
    assert state.interest_map == {"探索新事物": 0.65, "整理收藏": 0.55, "观察四周": 0.45}
    assert state.current_goal is None
    assert state.plan == ()
    assert state.mood is Mood.CALM
    assert "待机" in describe_state(state)
    assert "已暂停" in describe_state(state, paused=True)


def test_idle_consumes_some_energy_and_raises_curiosity() -> None:
    before = InternalState(updated_at=NOW)
    after = advance_state(before, 60.0, now=NOW + timedelta(seconds=60))
    assert after.energy == pytest.approx(79.5)
    assert after.curiosity == pytest.approx(55.8)
    assert after.revision == before.revision + 1
    assert after.updated_at == NOW + timedelta(seconds=60)
    # 原快照不因演化被修改。
    assert (before.energy, before.curiosity, before.revision) == (80.0, 55.0, 0)


def test_sleep_restores_energy_and_lowers_curiosity() -> None:
    before = InternalState(
        activity=Activity.SLEEP, energy=40.0, curiosity=50.0, updated_at=NOW
    )
    after = advance_state(before, 60.0, now=NOW + timedelta(seconds=60))
    assert after.energy == pytest.approx(44.0)
    assert after.curiosity == pytest.approx(49.4)
    assert after.mood is Mood.TIRED


def test_work_and_play_have_different_effects() -> None:
    work = InternalState(activity=Activity.WORK, updated_at=NOW)
    after_work = advance_state(work, 60.0, now=NOW + timedelta(seconds=60))
    assert after_work.energy == pytest.approx(79.0)
    assert after_work.curiosity == pytest.approx(54.2)
    assert after_work.mood is Mood.FOCUSED

    walk = replace(work, activity=Activity.WALK)
    after_walk = advance_state(walk, 60.0, now=NOW + timedelta(seconds=60))
    assert after_walk.energy == pytest.approx(78.6)
    assert after_walk.curiosity == pytest.approx(56.4)


def test_rates_are_clamped_and_long_gaps_are_bounded() -> None:
    walking = InternalState(
        activity=Activity.WALK, energy=0.1, curiosity=99.9, updated_at=NOW
    )
    low = advance_state(walking, 300.0, now=NOW + timedelta(seconds=300))
    assert (low.energy, low.curiosity) == (0.0, 100.0)

    sleeping = InternalState(
        activity=Activity.SLEEP, energy=99.9, curiosity=0.1, updated_at=NOW
    )
    high = advance_state(sleeping, 300.0, now=NOW + timedelta(seconds=300))
    assert (high.energy, high.curiosity) == (100.0, 0.0)

    idle = InternalState(updated_at=NOW)
    capped = advance_state(idle, 12 * 3600.0, now=NOW + timedelta(hours=12))
    assert capped.energy == pytest.approx(77.5)
    assert capped.curiosity == pytest.approx(59.0)


@pytest.mark.parametrize(
    ("activity", "energy", "curiosity", "mood"),
    [
        (Activity.IDLE, 24.9, 50.0, Mood.TIRED),
        (Activity.IDLE, 25.0, 50.0, Mood.CALM),
        (Activity.IDLE, 80.0, 65.0, Mood.CURIOUS),
        (Activity.THINK, 80.0, 10.0, Mood.CURIOUS),
        (Activity.HAPPY, 10.0, 10.0, Mood.CHEERFUL),
        (Activity.CONFUSED, 10.0, 90.0, Mood.CONFUSED),
        (Activity.SLEEP, 100.0, 0.0, Mood.TIRED),
    ],
)
def test_mood_is_derived_from_activity_and_needs(
    activity: Activity, energy: float, curiosity: float, mood: Mood
) -> None:
    state = InternalState(
        activity=activity, energy=energy, curiosity=curiosity, updated_at=NOW
    )
    assert state.mood is mood


@pytest.mark.parametrize("elapsed", [-1.0, float("nan"), float("inf")])
def test_advance_rejects_invalid_elapsed(elapsed: float) -> None:
    with pytest.raises(ValueError):
        advance_state(InternalState(updated_at=NOW), elapsed, now=NOW)


def test_advance_requires_timezone_aware_now() -> None:
    with pytest.raises(ValueError, match="时区"):
        advance_state(InternalState(updated_at=NOW), 1.0, now=datetime(2026, 1, 1))


@pytest.mark.parametrize(
    "overrides",
    [
        {"energy": 100.1},
        {"energy": -0.1},
        {"curiosity": float("nan")},
        {"curiosity": float("inf")},
        {"energy": True},
        {"updated_at": datetime(2026, 1, 1)},
        {"interests": {"探索": 0.5}},
        {"interests": (("探索", 0.5), ("探索", 0.3))},
        {"interests": (("", 0.5),)},
        {"interests": (("探索", 1.1),)},
        {"current_goal": "   "},
        {"plan": ("整理", "")},
        {"revision": -1},
    ],
)
def test_snapshot_rejects_invalid_values(overrides: dict[str, object]) -> None:
    base = InternalState(updated_at=NOW)
    with pytest.raises((TypeError, ValueError)):
        replace(base, **overrides)  # type: ignore[arg-type]
