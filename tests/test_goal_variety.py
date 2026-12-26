"""目标与行为的多样性：新动作、愿望解析、持久化与自主消费。"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine, make_world

from project_pet.application.reflection import parse_wish
from project_pet.autonomy.behaviors import BEHAVIORS, NORMAL_BEHAVIORS, score_candidates
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.goals import GOAL_TEMPLATES
from project_pet.autonomy.models import Behavior, GoalWish
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import InternalState
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService


def test_new_daily_behaviors_are_scored_when_conditions_fit() -> None:
    clock = FakeClock()
    state = InternalState(energy=80.0, curiosity=70.0, focus=70.0, social=60.0, updated_at=clock.now)
    candidates = score_candidates(
        state,
        next_behavior=None,
        stats={},
        world=make_world(clock),
        local_hour=12,
        last_behavior=None,
        recent_event_count=5,
        rng=random.Random(3),
        config=FAST_CONFIG,
    )
    by_behavior = {candidate.behavior: candidate for candidate in candidates}
    for behavior in (
        Behavior.TIDY,
        Behavior.CREATE,
        Behavior.STUDY,
        Behavior.PLAY,
        Behavior.REMEMBER,
    ):
        assert behavior in by_behavior
        assert behavior in NORMAL_BEHAVIORS
        assert BEHAVIORS[behavior].activity is not None
        assert -1.0 <= by_behavior[behavior].score <= 2.0


def test_goal_templates_only_use_known_behaviors_and_cover_new_ones() -> None:
    assert len(GOAL_TEMPLATES) >= 8
    used = {
        behavior
        for template in GOAL_TEMPLATES.values()
        for behavior, _title in template.steps
    }
    assert used <= set(BEHAVIORS)
    assert {Behavior.TIDY, Behavior.CREATE, Behavior.STUDY, Behavior.PLAY, Behavior.REMEMBER} <= used


def test_parse_wish_accepts_only_known_templates_and_short_text() -> None:
    clock = FakeClock()
    raw = json.dumps(
        {
            "memories": [],
            "wish": {
                "template": "study",
                "title": "研究一下刚才的动静",
                "description": "看看屏幕右上角那块总是在动的东西。",
                "reason": "屏幕一直在动",
            },
        }
    )
    wish = parse_wish(raw, now=clock.now)
    assert wish is not None
    assert wish.template == "study" and wish.id == 0

    unknown = json.dumps({"wish": {"template": "fly", "title": "飞", "description": "飞走"}})
    assert parse_wish(unknown, now=clock.now) is None
    too_long = json.dumps(
        {"wish": {"template": "tidy", "title": "很长" * 20, "description": "整理"}}
    )
    assert parse_wish(too_long, now=clock.now) is None
    assert parse_wish("not json", now=clock.now) is None


def test_goal_wish_store_roundtrip_and_consume(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        saved = store.save_goal_wish(
            GoalWish(
                id=0,
                title="做点小东西",
                description="想动手做一件很小的东西。",
                template="create",
                reason="今天看到了不少东西",
                created_at=clock.now,
            )
        )
        assert saved.id > 0
        latest = store.latest_goal_wish()
        assert latest == saved
        assert store.consume_goal_wish(saved.id, clock.now) is True
        assert store.latest_goal_wish() is None
        assert store.latest_goal_wish(include_consumed=True).consumed is True
        assert store.consume_goal_wish(saved.id, clock.now) is False
    finally:
        store.close()


def test_autonomy_consumes_a_saved_wish_once(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        state = PetStateService(store, clock=clock)
        state.start()
        saved = store.save_goal_wish(
            GoalWish(
                id=0,
                title="研究一下刚才的动静",
                description="看看屏幕右上角那块总是在动的东西。",
                template="study",
                reason="屏幕一直在动",
                created_at=clock.now,
            )
        )
        engine = AutonomyService(
            state,
            store,
            clock=clock,
            rng=random.Random(9),
            config=FAST_CONFIG,
            wish_provider=store.latest_goal_wish,
        )
        engine.start()
        engine.tick(world=make_world(clock))
        assert engine.goal is not None
        assert engine.goal.template == "study"
        assert engine.goal.title == "研究一下刚才的动静"
        assert engine.goal.plan[0].behavior is Behavior.OBSERVE
        assert store.latest_goal_wish() is None
        assert store.latest_goal_wish(include_consumed=True).id == saved.id
    finally:
        store.close()


def test_low_energy_keeps_the_wish_for_later(tmp_path: Path) -> None:
    clock = FakeClock()
    initial = InternalState(energy=20.0, curiosity=55.0, updated_at=clock.now)
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        store.save_state(initial)
        state = PetStateService(store, clock=clock)
        state.start()
        saved = store.save_goal_wish(
            GoalWish(
                id=0,
                title="做点小东西",
                description="想动手做一件很小的东西。",
                template="create",
                reason="今天看到了不少东西",
                created_at=clock.now,
            )
        )
        engine = AutonomyService(
            state,
            store,
            clock=clock,
            rng=random.Random(9),
            config=FAST_CONFIG,
            wish_provider=store.latest_goal_wish,
        )
        engine.start()
        engine.tick(world=make_world(clock, hour=12))
        assert engine.goal is not None and engine.goal.template == "recharge"
        assert store.latest_goal_wish().id == saved.id
    finally:
        store.close()
