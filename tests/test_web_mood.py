"""上网心情闸门：额度只是上限，出发由状态决定，不强制用完。"""

from __future__ import annotations

import asyncio
import random
from datetime import timedelta

from _helpers import FakeClock

from project_pet.application.web_autonomy import WebAutonomyScheduler
from project_pet.application.web_mood import WebMoodGate, web_desire
from project_pet.application.web_reading import WebReading
from project_pet.domain.models import Activity, InternalState
from project_pet.environment.search import SearchConfig
from project_pet.environment.web import WebAccessConfig


class _FixedRandom:
    def __init__(self, value: float) -> None:
        self.value = value
        self.uniform_calls: list[tuple[float, float]] = []

    def random(self) -> float:
        return self.value

    def uniform(self, low: float, high: float) -> float:
        self.uniform_calls.append((low, high))
        return high


def test_default_web_allowance_is_twenty_combined_but_soft() -> None:
    reading = WebAccessConfig()
    search = SearchConfig()
    assert reading.cooldown_minutes == 30 and reading.max_reads_per_day == 16
    assert search.cooldown_minutes == 120 and search.max_searches_per_day == 4
    assert reading.max_reads_per_day + search.max_searches_per_day == 20


def test_web_desire_follows_energy_curiosity_and_mood() -> None:
    clock = FakeClock()
    happy = InternalState(
        activity=Activity.HAPPY,
        energy=80.0,
        curiosity=70.0,
        focus=50.0,
        social=60.0,
        updated_at=clock.now,
    )
    tired = InternalState(
        activity=Activity.IDLE,
        energy=80.0,
        curiosity=20.0,
        focus=50.0,
        mood_pressure=-0.8,
        updated_at=clock.now,
    )
    asleep = InternalState(
        activity=Activity.SLEEP,
        energy=100.0,
        curiosity=100.0,
        focus=100.0,
        updated_at=clock.now,
    )
    too_tired = InternalState(
        energy=19.0,
        curiosity=100.0,
        updated_at=clock.now,
    )
    assert web_desire(happy) > web_desire(tired) > 0.0
    assert 0.0 < web_desire(tired) <= 0.25
    assert web_desire(asleep) == 0.0
    assert web_desire(too_tired) == 0.0
    for state in (happy, tired, asleep, too_tired):
        assert 0.0 <= web_desire(state) <= 0.95


def test_mood_gate_blocks_rolls_again_later_and_never_owes_a_browsing_debt() -> None:
    clock = FakeClock()
    state = InternalState(
        activity=Activity.HAPPY,
        energy=80.0,
        curiosity=70.0,
        focus=50.0,
        social=60.0,
        updated_at=clock.now,
    )
    rng = _FixedRandom(0.99)
    gate = WebMoodGate(lambda: state, clock=clock, rng=rng)
    assert web_desire(state) > 0.25

    assert gate.allows("reading") is False
    assert rng.uniform_calls == [(4.0, 10.0)]
    clock.advance(9 * 60)
    assert gate.allows("reading") is False
    assert len(rng.uniform_calls) == 1
    clock.advance(60)
    rng.value = 0.0
    assert gate.allows("reading") is True

    asleep = InternalState(
        activity=Activity.SLEEP,
        energy=100.0,
        curiosity=100.0,
        updated_at=clock.now,
    )
    sleep_rng = _FixedRandom(0.0)
    sleeping_gate = WebMoodGate(lambda: asleep, clock=clock, rng=sleep_rng)
    assert sleeping_gate.allows("search") is False
    assert sleep_rng.uniform_calls == [(30.0, 45.0)]
    clock.advance(timedelta(minutes=44).total_seconds())
    assert sleeping_gate.allows("search") is False
    assert len(sleep_rng.uniform_calls) == 1


def test_scheduler_does_not_start_network_when_mood_gate_says_no() -> None:
    class _FakeReading:
        enabled = True

        def __init__(self) -> None:
            self.calls = 0

        def due(self) -> bool:
            return True

        async def maybe_browse(self) -> WebReading:
            self.calls += 1
            await asyncio.sleep(0)
            return WebReading("测试源", "一条标题", "摘要", 1, FakeClock()())

    async def scenario() -> None:
        fake = _FakeReading()
        allow = {"value": False}
        scheduler = WebAutonomyScheduler(
            reading=fake,
            search=None,
            is_active=lambda: True,
            speak=lambda *_args, **_kwargs: True,
            refresh=lambda: None,
            mood_gate=lambda _key: allow["value"],
        )
        scheduler.tick()
        assert fake.calls == 0 and scheduler.reading_tasks == frozenset()
        allow["value"] = True
        scheduler.tick()
        assert len(scheduler.reading_tasks) == 1
        for _ in range(4):
            await asyncio.sleep(0)
        assert fake.calls == 1 and scheduler.reading_tasks == frozenset()
        await scheduler.shutdown()

    asyncio.run(scenario())


def test_scheduler_request_search_forces_once_and_keeps_daily_quota() -> None:
    class _FakeSearch:
        enabled = True

        def __init__(self) -> None:
            self.calls: list[bool] = []

        def due(self) -> bool:
            return False

        def can_search_now(self) -> bool:
            return True

        async def maybe_search(self, *, force: bool = False) -> None:
            self.calls.append(force)
            await asyncio.sleep(0)
            return None

    async def scenario() -> None:
        fake = _FakeSearch()
        scheduler = WebAutonomyScheduler(
            reading=None,
            search=fake,
            is_active=lambda: True,
            speak=lambda *_args, **_kwargs: True,
            refresh=lambda: None,
        )
        assert scheduler.search_available
        assert scheduler.request_search() is True
        assert scheduler.request_search() is False
        for _ in range(4):
            await asyncio.sleep(0)
        assert fake.calls == [True]
        assert scheduler.search_tasks == frozenset()
        await scheduler.shutdown()

    asyncio.run(scenario())
