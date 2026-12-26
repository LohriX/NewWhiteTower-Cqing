"""活动日志归档与记忆情绪符号的回归测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryDraft, MemoryKind, MemoryStatus
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService

LOCAL_TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=LOCAL_TZ)


def _boot(tmp_path: Path) -> tuple[SQLiteStateStore, PetStateService]:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=lambda: NOW)
    state.start()
    return store, state


def test_archiving_folds_old_events_into_daily_counts(tmp_path: Path) -> None:
    store, state = _boot(tmp_path)
    try:
        old = NOW - timedelta(days=100)
        for offset in (0, 1, 2):
            store.append_event(
                occurred_at=old + timedelta(hours=offset),
                kind="behavior_completed",
                message=f"旧事件 {offset}",
                activity="think",
                metadata={"behavior": "observe"},
            )
        store.append_event(
            occurred_at=old + timedelta(days=1),
            kind="goal_completed",
            message="旧目标完成",
            activity="happy",
        )
        fresh = store.append_event(
            occurred_at=NOW - timedelta(days=1),
            kind="behavior_started",
            message="新事件",
            activity="think",
        )

        removed = state.archive_events_before(NOW - timedelta(days=90))
        assert removed == 4
        remaining = store.recent_events(limit=100)
        # 状态服务自己写入的启动事件仍在保留期内，因此只断言"过期原文已消失"。
        assert fresh.id in {entry.id for entry in remaining}
        assert all(
            entry.occurred_at >= NOW - timedelta(days=90) for entry in remaining
        )
        assert state.archived_log_totals() == (4, 2)

        # 幂等：再归档一次没有可折叠的记录。
        assert state.archive_events_before(NOW - timedelta(days=90)) == 0
        assert state.archived_log_totals() == (4, 2)
    finally:
        store.close()


def test_archiving_requires_aware_cutoff(tmp_path: Path) -> None:
    store, state = _boot(tmp_path)
    try:
        with pytest.raises(ValueError):
            state.archive_events_before(datetime(2026, 1, 1))
    finally:
        store.close()


def test_preference_stance_becomes_memory_valence(tmp_path: Path) -> None:
    store, state = _boot(tmp_path)
    memory = MemoryService(state, store.memory, clock=lambda: NOW)
    try:
        liked = memory.remember_preference("右下角", "喜欢", "喜欢在右下角待着", now=NOW)
        disliked = memory.remember_preference("左下角", "不喜欢", "不喜欢左下角", now=NOW)
        assert liked.valence == pytest.approx(0.6)
        assert disliked.valence == pytest.approx(-0.6)
        reloaded = store.memory.get_memory(disliked.id)
        assert reloaded is not None and reloaded.valence == pytest.approx(-0.6)
    finally:
        store.close()


def test_negative_memory_pushes_echo_away(tmp_path: Path) -> None:
    store, state = _boot(tmp_path)
    memory = MemoryService(state, store.memory, clock=lambda: NOW)
    try:
        memory.remember_preference("右下角", "不喜欢", "不喜欢右下角，那里总是被打断", now=NOW)
        memory.remember_preference("左上角", "喜欢", "喜欢左上角，很安静", now=NOW)
        echo = memory.behavior_echo()
        assert echo.for_zone("右下") < 0
        assert echo.for_zone("左上") > 0
    finally:
        store.close()


def test_draft_valence_is_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        MemoryDraft(
            kind=MemoryKind.FACT,
            content="x",
            memory_key="fact:x",
            valence=2.0,
        )
    with pytest.raises(TypeError):
        MemoryDraft(
            kind=MemoryKind.FACT,
            content="x",
            memory_key="fact:x",
            valence=True,  # type: ignore[arg-type]
        )


def test_activity_summary_valence_reflects_outcomes(tmp_path: Path) -> None:
    store, state = _boot(tmp_path)
    memory = MemoryService(state, store.memory, clock=lambda: NOW, summary_batch_size=4)
    try:
        base = NOW - timedelta(hours=2)
        for index in range(3):
            store.append_event(
                occurred_at=base + timedelta(minutes=index),
                kind="behavior_completed",
                message="完成行为：观察四周",
                activity="think",
                metadata={"behavior": "observe", "label": "观察四周"},
            )
        store.append_event(
            occurred_at=base + timedelta(minutes=10),
            kind="behavior_misstep",
            message="这次没做成：探索新角落",
            activity="walk",
            metadata={"behavior": "explore", "label": "探索新角落"},
        )
        memory.consolidate(now=NOW + timedelta(seconds=1))
        summaries = [
            item
            for item in memory.list_memories(status=MemoryStatus.ACTIVE, limit=20)
            if item.kind is MemoryKind.ACTIVITY_SUMMARY
        ]
        assert summaries
        assert summaries[0].valence > 0
    finally:
        store.close()
