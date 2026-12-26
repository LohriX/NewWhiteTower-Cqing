from __future__ import annotations

import asyncio
import random
from datetime import timedelta
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine
from project_pet.application.companion import CompanionService, TREATS_PER_DAY
from project_pet.memory.models import MemoryKind, MemoryStatus
from project_pet.memory.service import MemoryService


def _setup(tmp_path: Path):
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(built.state, built.store.memory, clock=clock)
    companion = CompanionService(
        built.state,
        memory=memory,
        path=tmp_path / "companion.json",
        clock=clock,
        rng=random.Random(3),
    )
    return clock, built, memory, companion


def test_quick_actions_reply_record_events_and_limit_treats(tmp_path: Path) -> None:
    clock, built, _memory, companion = _setup(tmp_path)
    before = built.state.current
    praise = companion.quick_action("praise")
    assert praise.text and praise.animation == "happy"
    after_praise = built.state.current
    assert after_praise.social > before.social and after_praise.mood_pressure > before.mood_pressure
    call = companion.quick_action("call_name")
    assert call.text
    energy_before = built.state.current.energy
    for _ in range(TREATS_PER_DAY):
        reply = companion.quick_action("treat")
        assert reply.text
    assert built.state.current.energy > energy_before
    extra = companion.quick_action("treat")
    assert "够多" in extra.text
    events = [
        entry
        for entry in built.state.recent_history(20)
        if entry.kind == "quick_interaction"
    ]
    treats = [entry for entry in events if entry.metadata.get("kind") == "treat"]
    assert len(treats) == TREATS_PER_DAY
    assert companion.snapshot().treats_today == TREATS_PER_DAY
    with pytest.raises(ValueError):
        companion.quick_action("unknown")


def test_behavior_feedback_records_once_per_cooldown_and_validates(tmp_path: Path) -> None:
    clock, built, _memory, companion = _setup(tmp_path)
    first = companion.behavior_feedback("explore", "like")
    assert first is not None
    events = [
        e for e in built.state.recent_history(20) if e.kind == "behavior_feedback"
    ]
    assert len(events) == 1 and events[0].metadata == {
        "behavior": "explore",
        "label": "探索新角落",
        "kind": "like",
    }
    again = companion.behavior_feedback("explore", "like")
    assert again is not None and "说过" in again.text
    assert len([e for e in built.state.recent_history(20) if e.kind == "behavior_feedback"]) == 1
    clock.advance(46)
    companion.behavior_feedback("explore", "like")
    assert len([e for e in built.state.recent_history(20) if e.kind == "behavior_feedback"]) == 2
    differ = companion.behavior_feedback("explore", "differ")
    assert differ is not None and differ.text
    latest = next(e for e in built.state.recent_history(20) if e.kind == "behavior_feedback")
    assert latest.metadata["kind"] == "differ" and latest.metadata["behavior"] == "explore"
    assert companion.behavior_feedback("not-a-behavior", "like") is None
    with pytest.raises(ValueError):
        companion.behavior_feedback("explore", "hate")


def test_note_persists_is_read_once_and_becomes_traceable_memory(tmp_path: Path) -> None:
    clock, built, memory, companion = _setup(tmp_path)
    with pytest.raises(ValueError):
        companion.leave_note("   ")
    with pytest.raises(ValueError):
        companion.leave_note("字" * 121)
    message = companion.leave_note("记得喝点水，别太累。")
    assert "纸条" in message
    assert companion.read_note_if_due() is None

    reopened = CompanionService(
        built.state,
        memory=memory,
        path=tmp_path / "companion.json",
        clock=clock,
        rng=random.Random(4),
    )
    assert reopened.pending_note == "记得喝点水，别太累。"
    clock.advance(6)
    reply = reopened.read_note_if_due()
    assert reply is not None and "记得喝点水" in reply.text
    assert reopened.pending_note is None
    assert reopened.read_note_if_due() is None
    assert reopened.snapshot().pending_note is None
    memories = built.store.memory.list_memories(status=MemoryStatus.ACTIVE, limit=10)
    assert len(memories) == 1
    entry = memories[0]
    assert entry.kind is MemoryKind.FACT and entry.source == "user"
    assert "记得喝点水，别太累。" in entry.content and "纸条" in entry.content
    assert entry.source_event_ids
    note_event = next(e for e in built.state.recent_history(20) if e.kind == "note_read")
    assert entry.source_event_ids == (note_event.id,)


def test_focus_companion_only_accepts_15_or_25_and_completes_or_stops(tmp_path: Path) -> None:
    clock, built, _memory, companion = _setup(tmp_path)
    with pytest.raises(ValueError):
        companion.start_focus(10)
    assert companion.tick_focus() is None and companion.stop_focus() is None
    started = companion.start_focus(15)
    assert "15" in started.text and companion.focus_active
    assert companion.snapshot().focus_remaining_seconds == 900
    clock.advance(600)
    assert companion.tick_focus() is None and companion.snapshot().focus_remaining_seconds == 300
    clock.advance(300)
    finished = companion.tick_focus()
    assert finished is not None and finished.text
    assert not companion.focus_active
    completed = next(e for e in built.state.recent_history(20) if e.kind == "companion_focus_completed")
    assert completed.metadata["minutes"] == 15

    companion.start_focus(25)
    clock.advance(60)
    stopped = companion.stop_focus()
    assert stopped is not None and not companion.focus_active
    event = next(e for e in built.state.recent_history(20) if e.kind == "companion_focus_stopped")
    assert event.metadata["minutes"] == 25 and event.metadata["completed"] is False


def test_rock_paper_scissors_uses_bubble_keys_and_times_out(tmp_path: Path) -> None:
    clock, built, _memory, companion = _setup(tmp_path)
    assert companion.play_rps("rps_rock") is None
    prompt = companion.start_rps()
    assert "猜拳" in prompt.text and companion.snapshot().rps_active
    clock.advance(121)
    assert companion.play_rps("rps_rock") is None
    companion.start_rps()
    reply = companion.play_rps("rps_rock")
    assert reply is not None
    assert any(name in reply.text for name in ("石头", "剪刀", "布"))
    event = next(e for e in built.state.recent_history(20) if e.kind == "rps_played")
    assert event.metadata["user"] == "rock"
    assert event.metadata["pet"] in {"rock", "scissors", "paper"}
    assert event.metadata["outcome"] in {"draw", "user", "pet"}
    assert companion.play_rps("rps_rock") is None
    with pytest.raises(ValueError):
        companion.leave_note(None)
