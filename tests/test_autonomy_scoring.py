from __future__ import annotations

import random
from datetime import datetime, timezone

import pytest

from _helpers import FakeClock, make_world

from project_pet.autonomy.behaviors import NORMAL_BEHAVIORS, Candidate, score_candidates
from project_pet.autonomy.config import AutonomyConfig, is_night_hour
from project_pet.autonomy.models import Behavior, BehaviorStat
from project_pet.domain.models import InternalState
from project_pet.environment.world import (
    ZONE_NAMES,
    ScreenRect,
    WorldView,
    choose_exploration_target,
)

NOW = datetime(2026, 12, 15, 4, 0, tzinfo=timezone.utc)
ZERO_JITTER = AutonomyConfig(jitter=0.0)


def _world(*, cursor: bool = False, width: int = 1200, height: int = 800) -> WorldView:
    return make_world(
        FakeClock(), cursor=cursor, screen=(0, 0, width, height), pet=(120, 120), hour=12
    )


def _state(
    *,
    energy: float = 80.0,
    curiosity: float = 55.0,
    interests: tuple[tuple[str, float], ...] | None = None,
) -> InternalState:
    return InternalState(
        energy=energy,
        curiosity=curiosity,
        interests=interests if interests is not None else (
            ("探索新事物", 0.65), ("整理收藏", 0.55), ("观察四周", 0.45)
        ),
        updated_at=NOW,
    )


def _scores(
    state: InternalState,
    *,
    next_behavior: Behavior | None = None,
    stats: dict[Behavior, BehaviorStat] | None = None,
    world: WorldView | None = None,
    local_hour: int = 12,
    last_behavior: Behavior | None = None,
    recent_event_count: int = 3,
    config: AutonomyConfig = ZERO_JITTER,
    mood: float = 0.0,
    temperament: dict[str, float] | None = None,
    web_search_available: bool = True,
) -> dict[Behavior, Candidate]:
    if world is None:
        world = _world()
    candidates = score_candidates(
        state,
        next_behavior=next_behavior,
        stats=stats or {},
        world=world,
        local_hour=local_hour,
        last_behavior=last_behavior,
        recent_event_count=recent_event_count,
        rng=random.Random(0),
        config=config,
        mood=mood,
        temperament=temperament,
        web_search_available=web_search_available,
    )
    return {candidate.behavior: candidate for candidate in candidates}


def test_temperament_is_a_bounded_component_that_changes_total() -> None:
    state = _state(energy=90.0, curiosity=55.0)
    neutral = _scores(state)
    biased = _scores(state, temperament={"explore": 0.08, "plan": -0.05, "tidy": 0.5})
    assert neutral[Behavior.EXPLORE].components["temperament"] == 0.0
    assert biased[Behavior.EXPLORE].components["temperament"] == pytest.approx(0.08)
    assert biased[Behavior.PLAN].components["temperament"] == pytest.approx(-0.05)
    # 上限固定为 ±0.10，异常大的外部传入也不能让性情压过其他因素。
    assert biased[Behavior.TIDY].components["temperament"] == pytest.approx(0.10)
    assert biased[Behavior.EXPLORE].score - neutral[Behavior.EXPLORE].score == pytest.approx(0.08, abs=1e-4)


def test_web_search_candidate_only_appears_when_search_is_available() -> None:
    state = _state(energy=80.0, curiosity=70.0)
    available = _scores(state, web_search_available=True)
    unavailable = _scores(state, web_search_available=False)
    assert Behavior.WEB_SEARCH in available
    assert Behavior.WEB_SEARCH not in unavailable
    assert available[Behavior.WEB_SEARCH].components["base"] > 0.0


def test_mood_inertia_is_bounded_and_biases_approach_or_rest() -> None:
    state = _state(energy=90.0, curiosity=55.0)
    neutral = _scores(state, mood=0.0)
    upbeat = _scores(state, mood=0.8)
    low = _scores(state, mood=-0.8)

    assert neutral[Behavior.EXPLORE].components["mood"] == 0.0
    assert upbeat[Behavior.EXPLORE].components["mood"] == pytest.approx(0.08)
    assert low[Behavior.EXPLORE].components["mood"] == pytest.approx(-0.08)
    assert low[Behavior.REST].components["mood"] == pytest.approx(0.064)
    assert upbeat[Behavior.EXPLORE].score > neutral[Behavior.EXPLORE].score
    assert upbeat[Behavior.PLAY].score > neutral[Behavior.PLAY].score
    assert low[Behavior.REST].score > neutral[Behavior.REST].score
    assert low[Behavior.EXPLORE].score < neutral[Behavior.EXPLORE].score
    assert all(abs(item.components["mood"]) <= 0.10 for item in upbeat.values())
    assert _scores(state, mood=5.0)[Behavior.EXPLORE].components["mood"] == pytest.approx(0.10)
    assert _scores(state, mood=-5.0)[Behavior.EXPLORE].components["mood"] == pytest.approx(-0.10)
    with pytest.raises(ValueError, match="mood"):
        _scores(state, mood=float("nan"))


def test_energy_and_time_of_day_change_sleep_eligibility_and_ranking() -> None:
    low = _scores(_state(energy=20.0), local_hour=12)
    assert max(low, key=lambda behavior: low[behavior].score) is Behavior.SLEEP
    assert low[Behavior.SLEEP].score > low[Behavior.OBSERVE].score + 0.15
    assert Behavior.EXPLORE not in low and Behavior.PLAN not in low

    high = _scores(_state(energy=90.0), local_hour=12)
    assert Behavior.SLEEP not in high  # 精力充足且是白天，不会去睡
    assert max(high, key=lambda behavior: high[behavior].score) is Behavior.EXPLORE

    evening = _scores(_state(energy=79.0), local_hour=22)
    assert Behavior.SLEEP in evening
    daytime = _scores(_state(energy=79.0), local_hour=14)
    assert Behavior.SLEEP not in daytime
    assert evening[Behavior.SLEEP].score > daytime.get(Behavior.SLEEP, Candidate(Behavior.SLEEP, 0.0, {})).score


def test_curiosity_and_interests_shift_exploration_scores() -> None:
    high_curiosity = _scores(_state(curiosity=90.0))
    low_curiosity = _scores(_state(curiosity=10.0))
    assert (
        high_curiosity[Behavior.EXPLORE].score - low_curiosity[Behavior.EXPLORE].score
        == pytest.approx(0.38 * 0.8, abs=1e-3)
    )

    keen = _state(interests=(("探索新事物", 0.95), ("观察四周", 0.05)))
    uninterested = _state(interests=(("探索新事物", 0.05), ("观察四周", 0.95)))
    keen_scores = _scores(keen)
    uninterested_scores = _scores(uninterested)
    assert keen_scores[Behavior.EXPLORE].score > uninterested_scores[Behavior.EXPLORE].score + 0.35
    assert uninterested_scores[Behavior.OBSERVE].score > keen_scores[Behavior.OBSERVE].score + 0.25
    assert max(uninterested_scores, key=lambda behavior: uninterested_scores[behavior].score) is Behavior.OBSERVE


def test_cursor_adds_observation_pull_only_when_visible() -> None:
    with_cursor = _scores(_state(), world=_world(cursor=True))
    without = _scores(_state(), world=_world(cursor=False))
    assert with_cursor[Behavior.OBSERVE].score - without[Behavior.OBSERVE].score == pytest.approx(0.06, abs=1e-4)
    assert with_cursor[Behavior.EXPLORE].score == pytest.approx(without[Behavior.EXPLORE].score, abs=1e-4)


def test_current_goal_step_receives_bonus_and_becomes_preferred() -> None:
    free = _scores(_state(), next_behavior=None)
    directed = _scores(_state(), next_behavior=Behavior.REVIEW)
    assert max(free, key=lambda behavior: free[behavior].score) is Behavior.EXPLORE
    assert max(directed, key=lambda behavior: directed[behavior].score) is Behavior.REVIEW
    assert directed[Behavior.REVIEW].components["goal"] == pytest.approx(ZERO_JITTER.goal_bonus)
    assert directed[Behavior.REVIEW].score - free[Behavior.REVIEW].score == pytest.approx(ZERO_JITTER.goal_bonus, abs=1e-4)
    assert directed[Behavior.EXPLORE].components["goal"] == 0.0


def test_learned_history_changes_top_choice_and_repeat_penalty_discourages_sameness() -> None:
    neutral_state = _state(
        energy=90.0, curiosity=0.0,
        interests=(("探索新事物", 0.0), ("观察四周", 0.0), ("整理收藏", 0.0)),
    )
    neutral = _scores(neutral_state, recent_event_count=3)
    assert max(neutral, key=lambda behavior: neutral[behavior].score) is Behavior.PLAN

    learned = {
        Behavior.OBSERVE: BehaviorStat(Behavior.OBSERVE, attempts=12, successes=12, avg_reward=1.0),
        Behavior.REVIEW: BehaviorStat(Behavior.REVIEW, attempts=12, successes=0, avg_reward=-1.0),
    }
    experienced = _scores(neutral_state, stats=learned)
    assert experienced[Behavior.OBSERVE].components["learned"] == pytest.approx(0.22)
    assert experienced[Behavior.REVIEW].components["learned"] == pytest.approx(-0.22)
    assert experienced[Behavior.OBSERVE].score > neutral[Behavior.OBSERVE].score + 0.2
    assert experienced[Behavior.REVIEW].score < neutral[Behavior.REVIEW].score - 0.2
    assert max(experienced, key=lambda behavior: experienced[behavior].score) is Behavior.OBSERVE

    repeat_state = _state(
        energy=82.0, curiosity=0.0,
        interests=(("探索新事物", 0.0), ("观察四周", 0.0), ("整理收藏", 0.0)),
    )
    fresh = _scores(repeat_state)
    repeated = _scores(repeat_state, last_behavior=Behavior.PLAN)
    assert max(fresh, key=lambda behavior: fresh[behavior].score) is Behavior.PLAN
    assert max(repeated, key=lambda behavior: repeated[behavior].score) is Behavior.REST
    assert repeated[Behavior.PLAN].score - fresh[Behavior.PLAN].score == pytest.approx(-ZERO_JITTER.repeat_penalty, abs=1e-4)
    assert repeated[Behavior.PLAN].components["repeat"] == pytest.approx(-ZERO_JITTER.repeat_penalty)


def test_exploration_requires_reasonable_energy_attention_and_desktop_space() -> None:
    assert Behavior.EXPLORE not in _scores(_state(energy=24.9))
    assert Behavior.EXPLORE in _scores(_state(energy=25.0))
    assert Behavior.PLAN not in _scores(_state(energy=29.9))
    assert Behavior.PLAN in _scores(_state(energy=30.0))
    candidates = score_candidates(
        _state(), next_behavior=None, stats={}, world=None, local_hour=12,
        last_behavior=None, recent_event_count=3, rng=random.Random(0), config=ZERO_JITTER,
    )
    assert Behavior.EXPLORE not in {candidate.behavior for candidate in candidates}
    tiny = _scores(_state(), world=_world(width=160, height=160))
    assert Behavior.EXPLORE not in tiny


def test_night_hour_wraps_midnight() -> None:
    assert not is_night_hour(21)
    assert is_night_hour(22) and is_night_hour(23) and is_night_hour(0)
    assert is_night_hour(6) and not is_night_hour(7)
    with pytest.raises(ValueError):
        is_night_hour(24)


def test_world_bounds_clamp_and_cursor_validation() -> None:
    world = WorldView(ScreenRect(-1920, 0, 1920, 1080), 0, 0, 160, 160, cursor_x=10, cursor_y=20)
    assert world.has_cursor
    min_x, max_x, min_y, max_y = world.movement_bounds()
    assert (min_x, max_x) == (-1896, -184)
    assert (min_y, max_y) == (24, 896)
    assert world.clamp_position(-99999, 99999) == (min_x, max_y)
    assert world.clamp_position(-1000, 400) == (-1000, 400)
    with pytest.raises(ValueError):
        WorldView(ScreenRect(0, 0, 100, 100), 0, 0, 160, 160, cursor_x=1)


def test_exploration_prefers_never_visited_then_least_recent_zone() -> None:
    world = _world()
    rng = random.Random(17)
    visited: list[str] = []
    targets: list[tuple[int, int, str]] = []
    for _ in range(6):
        target = choose_exploration_target(world, recent_zones=tuple(reversed(visited)), rng=rng)
        targets.append(target)
        visited.append(target[2])
    assert set(visited[:5]) == set(ZONE_NAMES)
    assert len(set(visited[:5])) == 5
    assert visited[5] == visited[0]  # 五处都去过以后，回到最久没去的那个
    min_x, max_x, min_y, max_y = world.movement_bounds()
    for x, y, _zone in targets:
        assert min_x <= x <= max_x and min_y <= y <= max_y
    with pytest.raises(ValueError):
        choose_exploration_target(_world(width=160, height=160), recent_zones=(), rng=rng)
