from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import QApplication

from _helpers import FakeClock

from project_pet.application.runtime import PetRuntime
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryKind, MemoryStatus
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService

START = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
LOCAL_TZ = timezone(timedelta(hours=8))


def _memory(tmp_path: Path, clock: FakeClock | None = None):
    clock = clock or FakeClock(START)
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    return store, state, memory, clock


def test_schedule_deletion_persists_reschedules_and_cancels_without_deleting(tmp_path: Path) -> None:
    store, state, memory, clock = _memory(tmp_path)
    fact = memory.remember_fact("喜欢的水果", "用户最喜欢的水果是芒果。", now=clock.now)
    target = (clock.now + timedelta(days=1)).astimezone(LOCAL_TZ)
    schedule = memory.schedule_deletion(fact.id, target, now=clock.now)
    assert schedule.memory_id == fact.id
    assert schedule.delete_after == target.astimezone(timezone.utc)
    assert schedule.created_at == clock.now
    assert memory.get_scheduled_deletion(fact.id) == schedule
    assert memory.get_memory(fact.id) is not None
    assert memory.list_scheduled_deletions() == (schedule,)
    event = state.events_after(0)[-1]
    assert event.kind == "memory_delete_scheduled"
    assert event.metadata == {
        "memory_id": fact.id,
        "kind": "fact",
        "delete_after": target.astimezone(timezone.utc).isoformat(timespec="seconds"),
    }
    assert fact.content not in event.message

    # 改期更新原计划而不产生第二条；计划在重新打开 SQLite 后仍存在。
    clock.advance(3600)
    second = target + timedelta(hours=3)
    updated = memory.schedule_deletion(fact.id, second, now=clock.now)
    assert updated.delete_after == second.astimezone(timezone.utc)
    assert updated.created_at == clock.now
    assert len(memory.list_scheduled_deletions()) == 1
    store.close()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    assert memory.get_scheduled_deletion(fact.id) == updated
    assert memory.cancel_scheduled_deletion(fact.id) is True
    assert memory.get_scheduled_deletion(fact.id) is None
    assert memory.get_memory(fact.id) is not None
    assert state.events_after(0)[-1].kind == "memory_delete_cancelled"
    assert memory.cancel_scheduled_deletion(fact.id) is False
    store.close()


def test_schedule_deletion_rejects_past_naive_and_missing_memory(tmp_path: Path) -> None:
    store, _state, memory, clock = _memory(tmp_path)
    fact = memory.remember_fact("天气", "今天适合散步。", now=clock.now)
    with pytest.raises(ValueError, match="晚于当前时间"):
        memory.schedule_deletion(fact.id, clock.now, now=clock.now)
    with pytest.raises(ValueError, match="晚于当前时间"):
        memory.schedule_deletion(fact.id, clock.now - timedelta(seconds=1), now=clock.now)
    with pytest.raises(ValueError, match="带时区"):
        memory.schedule_deletion(
            fact.id, datetime(2026, 12, 19, 12, 0), now=clock.now
        )
    with pytest.raises(TypeError, match="datetime"):
        memory.schedule_deletion(fact.id, "tomorrow", now=clock.now)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="memory_id"):
        memory.schedule_deletion(0, clock.now + timedelta(hours=1), now=clock.now)
    with pytest.raises(KeyError):
        memory.schedule_deletion(99999, clock.now + timedelta(hours=1), now=clock.now)
    assert memory.list_scheduled_deletions() == ()
    assert memory.get_scheduled_deletion(fact.id) is None
    assert not [e for e in _state.events_after(0) if e.kind.startswith("memory_delete_")]
    store.close()


def test_due_deletion_removes_memory_fts_and_plan_but_preserves_raw_journal(tmp_path: Path) -> None:
    clock = FakeClock(START)
    store, state, memory, _clock = _memory(tmp_path, clock)
    first = memory.remember_preference("咖啡", "like", "用户喜欢热拿铁咖啡。", now=clock.now)
    second = memory.remember_fact("水果", "用户最喜欢的水果是芒果。", now=clock.now)
    memory.schedule_deletion(first.id, clock.now + timedelta(minutes=10), now=clock.now)
    memory.schedule_deletion(second.id, clock.now + timedelta(minutes=20), now=clock.now)
    raw_before = state.events_after(0)
    assert memory.retrieve("热拿铁", limit=5, now=clock.now)

    clock.advance(9 * 60 + 59)
    assert memory.process_due_deletions(now=clock.now) == ()
    assert memory.get_memory(first.id) is not None
    clock.advance(1)
    assert memory.process_due_deletions(now=clock.now) == (first.id,)
    assert memory.get_memory(first.id) is None
    assert memory.get_scheduled_deletion(first.id) is None
    assert memory.get_memory(second.id) is not None
    assert [item.memory_id for item in memory.list_scheduled_deletions()] == [second.id]
    assert memory.retrieve("热拿铁", limit=5, now=clock.now) == ()
    assert memory.process_due_deletions(now=clock.now) == ()
    raw_after = state.events_after(0)
    assert [event.id for event in raw_after[: len(raw_before)]] == [
        event.id for event in raw_before
    ]
    assert len(raw_after) == len(raw_before) + 1
    deleted = raw_after[-1]
    assert deleted.kind == "memory_deleted"
    assert deleted.metadata == {
        "memory_id": first.id,
        "kind": "preference",
        "reason": "scheduled",
        "delete_after": (START + timedelta(minutes=10)).isoformat(timespec="seconds"),
    }
    assert first.content not in deleted.message
    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")

    # 到期前手动删除同样保留原始日志，并以外键级联清除计划。
    assert memory.delete_memory(second.id, now=clock.now) is True
    assert memory.list_scheduled_deletions() == ()
    assert state.events_after(0)[-1].kind == "memory_deleted"
    assert state.events_after(0)[-1].metadata == {
        "memory_id": second.id,
        "kind": "fact",
    }
    store.close()






def test_runtime_memory_page_schedules_cancels_and_deletes_on_heartbeat(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock(START)
    store, state, memory, _clock = _memory(tmp_path, clock)
    initial = state.current
    fact = memory.remember_fact("音乐", "用户喜欢在散步时听轻音乐。", now=clock.now)
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value
    )
    runtime = PetRuntime(qapp, window, state, autonomy=None, memory=memory)
    view = runtime.open_inspector()
    view.select_tab("memory")
    qapp.processEvents()
    assert view.snapshot is not None
    assert [m.id for m in view.snapshot.memories] == [fact.id]
    assert view._memory_delete_at.isEnabled() is True

    first_due = clock.now + timedelta(hours=1)
    view._memory_delete_at.setDateTime(
        QDateTime.fromMSecsSinceEpoch(int(first_due.timestamp() * 1000))
    )
    button = view._memory_schedule_buttons[fact.id]
    assert button.text() == "定时删除"
    button.click()
    assert memory.get_scheduled_deletion(fact.id) is None
    assert view._pending_schedule_id == fact.id
    assert button.text() == "再点一次确认排定"
    button.click()
    qapp.processEvents()
    scheduled = memory.get_scheduled_deletion(fact.id)
    assert scheduled is not None and scheduled.delete_after == first_due.astimezone(timezone.utc)
    assert runtime.maintenance.memory_notice.startswith("已排定定时删除")
    assert view._memory_action_notice.text().startswith("已排定定时删除")
    assert view._pending_schedule_id is None
    assert fact.id in view._memory_cancel_buttons
    # 卡片与提示明确显示本地到期时间；计划已生效但尚未删除。
    local_due = first_due.astimezone()
    card_text = "\n".join(
        label.text() for label in view._memory_layout.itemAt(0).widget().findChildren(type(view._memory_hint))
    )
    assert f"定时删除：已排定于 {local_due:%Y-%m-%d %H:%M}" in card_text
    assert memory.get_memory(fact.id) is not None

    view._memory_cancel_buttons[fact.id].click()
    qapp.processEvents()
    assert memory.get_scheduled_deletion(fact.id) is None
    assert memory.get_memory(fact.id) is not None
    assert runtime.maintenance.memory_notice.startswith("已取消记忆")
    assert view._memory_action_notice.text().startswith("已取消记忆")
    assert fact.id not in view._memory_cancel_buttons
    assert view._memory_schedule_buttons[fact.id].text() == "定时删除"

    # 重新排定并改期，心跳在到期前不删除，到期后自动删除并保留原始日志。
    second_due = clock.now + timedelta(minutes=30)
    assert runtime.schedule_memory_deletion(fact.id, second_due) is True
    third_due = clock.now + timedelta(hours=2)
    assert runtime.schedule_memory_deletion(fact.id, third_due) is True
    assert memory.get_scheduled_deletion(fact.id).delete_after == third_due.astimezone(timezone.utc)
    clock.advance(3600)
    runtime._on_heartbeat_tick(1)
    assert memory.get_memory(fact.id) is not None
    clock.advance(3601)
    runtime._on_heartbeat_tick(2)
    qapp.processEvents()
    assert memory.get_memory(fact.id) is None
    assert memory.get_scheduled_deletion(fact.id) is None
    assert runtime.maintenance.memory_notice.startswith("定时删除已执行")
    assert view._memory_action_notice.text().startswith("定时删除已执行")
    assert fact.id not in view._memory_buttons
    assert view.snapshot is not None and fact.id not in {m.id for m in view.snapshot.memories}
    deleted = [e for e in state.events_after(0) if e.kind == "memory_deleted"][-1]
    assert deleted.metadata["memory_id"] == fact.id
    assert deleted.metadata["reason"] == "scheduled"
    assert fact.content not in deleted.message

    # 无记忆服务时运行时不崩溃并给出明确失败反馈。
    offline_store = SQLiteStateStore(tmp_path / "offline-pet.db")
    offline_state = PetStateService(offline_store, clock=clock)
    offline_window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=offline_state.start().activity.value
    )
    offline = PetRuntime(qapp, offline_window, offline_state, autonomy=None, memory=None)
    assert offline.schedule_memory_deletion(1, clock.now + timedelta(hours=1)) is False
    assert offline.maintenance.memory_notice == "记忆服务未启用，无法排定定时删除。"
    assert offline.cancel_scheduled_memory_deletion(1) is False
    runtime.motion.display_check_timer.stop()
    offline.motion.display_check_timer.stop()
    view.close()
    window.close()
    offline_window.close()
    store.close()
    offline_store.close()
