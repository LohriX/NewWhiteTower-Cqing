"""情绪惯性与每日自述：跨天之后，它应该还认得昨天的自己。"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine, tick_for

from project_pet.application.inspector import InspectorService
from project_pet.application.narrative import NarrativeService
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.domain.models import Activity, InternalState, Mood
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService

START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)


def test_mood_pressure_shapes_mood_and_survives_roundtrip(tmp_path: Path) -> None:
    calm = InternalState(updated_at=START)
    assert calm.mood_pressure == 0.0 and calm.mood is Mood.CALM
    assert replace(calm, mood_pressure=0.6).mood is Mood.CHEERFUL
    assert replace(calm, mood_pressure=-0.6).mood is Mood.TIRED
    # 睡着时情绪不覆盖"疲倦"；这是唯一一个不受惯性影响的特例。
    assert replace(calm, activity=Activity.SLEEP, mood_pressure=0.9).mood is Mood.TIRED
    with pytest.raises(ValueError, match="mood_pressure"):
        replace(calm, mood_pressure=1.5)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        store.save_state(replace(calm, mood_pressure=0.6))
        loaded = store.load_state()
        assert loaded is not None and loaded.mood_pressure == pytest.approx(0.6)
        assert loaded.mood is Mood.CHEERFUL


def test_apply_experience_moves_pressure_within_bounds(tmp_path: Path) -> None:
    clock = FakeClock(START)
    with SQLiteStateStore(tmp_path / "pet.db") as store:
        service = PetStateService(store, clock=clock)
        service.start()
        assert service.apply_experience(mood_delta=0.7).mood_pressure == pytest.approx(0.7)
        assert service.apply_experience(mood_delta=1.0).mood_pressure == pytest.approx(1.0)
        assert service.apply_experience(mood_delta=-9.0).mood_pressure == pytest.approx(-1.0)


def test_successes_raise_pressure_and_missteps_lower_it(tmp_path: Path) -> None:
    good_clock = FakeClock()
    store, state, engine = boot_engine(tmp_path / "good", good_clock)
    assert engine is not None
    tick_for(engine, good_clock, 40)
    assert state.current.mood_pressure > 0.1
    store.close()

    bad_clock = FakeClock()
    store, state, engine = boot_engine(
        tmp_path / "bad", bad_clock, config=replace(FAST_CONFIG, misstep_chance=1.0)
    )
    assert engine is not None
    tick_for(engine, bad_clock, 40)
    assert state.current.mood_pressure < -0.1
    store.close()


def test_daily_narrative_closes_yesterday_once(tmp_path: Path) -> None:
    local_tz = datetime.now().astimezone().tzinfo
    clock = FakeClock(datetime(2026, 12, 20, 23, 40, tzinfo=local_tz))
    store, state, engine = boot_engine(tmp_path, clock)
    assert engine is not None
    tick_for(engine, clock, 20)
    narrative = NarrativeService(state, clock=clock)

    assert narrative.maybe_close_day() is None, "同一天不该结算"
    clock.advance(1800)
    day = narrative.maybe_close_day()
    assert day is not None
    assert day.day == date(2026, 12, 20)
    assert day.behavior_count > 0
    assert day.summary.startswith("昨天") and day.summary.endswith("。")
    assert day.mood in {mood.value for mood in Mood}
    assert state.recent_self_days(3) == (day,)
    assert any(entry.kind == "day_summary" for entry in state.recent_history(10))
    assert narrative.maybe_close_day() is None, "同一天只写一次"

    snapshot = InspectorService(state, engine, clock=clock).snapshot()
    assert [item.day for item in snapshot.self_days] == [date(2026, 12, 20)]
    store.close()


def test_narrative_skips_days_without_records(tmp_path: Path) -> None:
    local_tz = datetime.now().astimezone().tzinfo
    clock = FakeClock(datetime(2026, 12, 20, 0, 5, tzinfo=local_tz))
    store, state, _engine = boot_engine(tmp_path, clock, with_autonomy=False)
    narrative = NarrativeService(state, clock=clock)
    # 前一天完全没有记录：不写空自述，也不留下 day_summary 事件。
    assert narrative.maybe_close_day() is None
    assert state.recent_self_days(3) == ()
    assert not any(entry.kind == "day_summary" for entry in state.recent_history(10))
    store.close()
