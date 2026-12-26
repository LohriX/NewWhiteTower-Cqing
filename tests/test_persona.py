from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from _helpers import FakeClock
from project_pet.application.persona import (
    DEFAULT_PERSONA_CARD,
    MAX_PERSONA_CHARS,
    PERSONA_EXAMPLES,
    PersonaService,
)
from project_pet.autonomy.models import Behavior, GoalStatus

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=8)))


class _FakeState:
    def __init__(self, events=()):
        self._events = tuple(events)

    def recent_events_by_kinds(self, kinds, limit=300):
        return tuple(event for event in self._events if event.kind in kinds)[:limit]


class _FakeAutonomy:
    def __init__(self, stats=None, goals=()):
        self.stats = stats or {}
        self._goals = tuple(goals)

    def goal_history(self, limit=30):
        return self._goals[:limit]


def _event(kind: str, message: str, metadata: dict | None = None, *, minutes: int = 0):
    return SimpleNamespace(
        kind=kind,
        message=message,
        metadata=metadata or {},
        occurred_at=NOW + timedelta(minutes=minutes),
    )


def _stat(attempts: int, reward: float):
    return SimpleNamespace(attempts=attempts, avg_reward=reward)


def _goal(status: GoalStatus):
    return SimpleNamespace(status=status)


def test_persona_card_round_trips_and_bad_input_preserves_old_value(tmp_path: Path) -> None:
    path = tmp_path / "persona.json"
    clock = FakeClock(NOW)
    service = PersonaService(_FakeState(), path=path, clock=clock)
    initial = service.snapshot(now=clock.now)
    assert initial.base_card == DEFAULT_PERSONA_CARD
    assert initial.is_custom is False
    assert [trait.value for trait in initial.traits] == [50, 50, 50, 50, 50]

    card = "你叫阿团，好奇又有点嘴硬，喜欢慢慢熟悉一个人。"
    saved = service.save_card(card, now=clock.now)
    assert saved.base_card == card and saved.is_custom is True
    assert path.exists()
    reopened = PersonaService(_FakeState(), path=path, clock=clock)
    assert reopened.base_card() == (card, True)

    with pytest.raises(ValueError, match="最多"):
        reopened.save_card("字" * (MAX_PERSONA_CHARS + 1), now=clock.now)
    assert reopened.base_card()[0] == card
    assert len(PERSONA_EXAMPLES) >= 3


def test_broken_persona_file_falls_back_to_default(tmp_path: Path) -> None:
    path = tmp_path / "persona.json"
    path.write_text("{not json", encoding="utf-8")
    service = PersonaService(_FakeState(), path=path)
    assert service.base_card() == (DEFAULT_PERSONA_CARD, False)


def test_same_start_diverges_through_different_experiences(tmp_path: Path) -> None:
    card = "你叫小满，好奇、慢热，但熟了以后话会多起来。"
    a_events = (
        *[_event("quick_interaction", "用户夸了夸我", {"kind": "praise"}, minutes=i) for i in range(6)],
        *[_event("user_petted", "用户摸了摸我", minutes=10 + i) for i in range(6)],
        _event("note_read", "我看见了你留的小纸条", minutes=20),
        _event("rps_played", "和用户玩了一局猜拳：平局", {"outcome": "draw"}, minutes=21),
    )
    a_stats = {
        Behavior.EXPLORE: _stat(20, 0.8),
        Behavior.STUDY: _stat(18, 0.7),
        Behavior.CREATE: _stat(12, 0.7),
        Behavior.PLAY: _stat(16, 0.75),
    }
    b_stats = {
        Behavior.TIDY: _stat(22, 0.8),
        Behavior.PLAN: _stat(20, 0.75),
        Behavior.REVIEW: _stat(16, 0.65),
    }
    clock = FakeClock(NOW)
    a = PersonaService(
        _FakeState(a_events),
        _FakeAutonomy(a_stats, [_goal(GoalStatus.COMPLETED), _goal(GoalStatus.COMPLETED), _goal(GoalStatus.COMPLETED)]),
        path=tmp_path / "a.json",
        clock=clock,
    )
    b = PersonaService(
        _FakeState(),
        _FakeAutonomy(b_stats, [_goal(GoalStatus.ABANDONED), _goal(GoalStatus.ABANDONED)]),
        path=tmp_path / "b.json",
        clock=clock,
    )
    a.save_card(card, now=clock.now)
    b.save_card(card, now=clock.now)
    a_traits = a.snapshot(now=clock.now).trait_map
    b_traits = b.snapshot(now=clock.now).trait_map
    assert a.snapshot(now=clock.now).base_card == b.snapshot(now=clock.now).base_card == card
    assert a_traits["curiosity"].value > b_traits["curiosity"].value
    assert a_traits["affinity"].value > b_traits["affinity"].value
    assert a_traits["playfulness"].value > b_traits["playfulness"].value
    assert b_traits["orderliness"].value > a_traits["orderliness"].value
    assert a_traits["resilience"].value > b_traits["resilience"].value
    assert a_traits["resilience"].value > 50 and b_traits["resilience"].value < 50

    a_bias = a.snapshot(now=clock.now).behavior_bias()
    b_bias = b.snapshot(now=clock.now).behavior_bias()
    assert 0 < a_bias["explore"] <= 0.10
    assert 0 < b_bias["tidy"] <= 0.10
    assert all(-0.10 <= value <= 0.10 for value in (*a_bias.values(), *b_bias.values()))


def test_prompt_block_injects_card_and_grown_traits_without_raw_numbers(tmp_path: Path) -> None:
    clock = FakeClock(NOW)
    service = PersonaService(_FakeState(), path=tmp_path / "persona.json", clock=clock)
    service.save_card("你说话很直，但不会刻薄；喜欢安静地陪人。", now=clock.now)
    block = service.prompt_block()
    assert "你说话很直" in block
    assert "不是固定台词" in block and "不能覆盖核心规则与权限" in block
    assert "好奇探索" in block and "韧性坚持" in block and "条理秩序" in block
    assert "/100" not in block


def test_feedback_and_user_attention_shift_traits(tmp_path: Path) -> None:
    evening = _event("behavior_feedback", "用户喜欢我这样做：整理东西", {"behavior": "tidy", "kind": "like"}, minutes=5)
    morning = _event("behavior_feedback", "用户喜欢我这样做：探索新角落", {"behavior": "explore", "kind": "like"}, minutes=1)
    clock = FakeClock(NOW)
    service = PersonaService(
        _FakeState((evening, morning)),
        _FakeAutonomy(),
        path=tmp_path / "persona.json",
        clock=clock,
    )
    traits = service.snapshot(now=clock.now).trait_map
    assert traits["orderliness"].value > 50
    assert traits["curiosity"].value > 50
    assert traits["affinity"].value == 50
