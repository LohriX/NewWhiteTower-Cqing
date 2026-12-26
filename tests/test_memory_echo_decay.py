"""记忆回响的时间衰减测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import ECHO_HALF_LIFE_DAYS, ECHO_MIN_WEIGHT, MemoryService
from project_pet.state.service import PetStateService

LOCAL_TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=LOCAL_TZ)


def _boot(tmp_path: Path, clock) -> tuple[SQLiteStateStore, PetStateService]:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    return store, state


def test_older_memory_echoes_weaker(tmp_path: Path) -> None:
    store, state = _boot(tmp_path, lambda: NOW)
    memory = MemoryService(state, store.memory, clock=lambda: NOW)
    try:
        fresh = NOW - timedelta(days=1)
        aged = NOW - timedelta(days=60)
        memory.remember_preference("左上角", "喜欢", "喜欢左上角", now=fresh)
        older = memory.remember_preference("右下角", "喜欢", "喜欢右下角", now=aged)
        echo = memory.behavior_echo(now=NOW)
        fresh_zone = echo.for_zone("左上")
        aged_zone = echo.for_zone("右下")
        assert fresh_zone > 0 and aged_zone > 0
        # 60 天 ≈ 两个半衰期 → 约 1/4 权重（不低于下限 10%）。
        ratio = aged_zone / fresh_zone
        assert 0.2 <= ratio <= 0.3
        assert older.updated_at < NOW
    finally:
        store.close()


def test_decay_is_bounded_by_floor(tmp_path: Path) -> None:
    store, state = _boot(tmp_path, lambda: NOW)
    memory = MemoryService(state, store.memory, clock=lambda: NOW)
    try:
        ancient = NOW - timedelta(days=400)
        memory.remember_preference("中间", "喜欢", "喜欢中间", now=ancient)
        echo = memory.behavior_echo(now=NOW)
        assert echo.for_zone("中间") > 0
        # 下限 10%：400 天衰减后仍然保留可观测的影响，而不是彻底消失。
        assert echo.for_zone("中间") >= 0.012 * 1.0 * ECHO_MIN_WEIGHT * 0.6
    finally:
        store.close()


def test_half_life_constant_is_sane() -> None:
    assert ECHO_HALF_LIFE_DAYS == pytest.approx(30.0)
    assert 0.0 < ECHO_MIN_WEIGHT < 0.5
