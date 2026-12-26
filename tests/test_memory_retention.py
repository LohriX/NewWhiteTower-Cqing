from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from _helpers import FakeClock

from project_pet.application.runtime import PetRuntime
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryKind, MemoryRetentionPolicy
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService

START = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def _memory(tmp_path: Path, clock: FakeClock | None = None):
    clock = clock or FakeClock(START)
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    return store, state, memory, clock


def test_retention_policy_defaults_validates_persists_and_records_no_content(
    tmp_path: Path,
) -> None:
    store, state, memory, clock = _memory(tmp_path)
    default = memory.get_retention_policy()
    assert default == MemoryRetentionPolicy()
    assert default.enabled is False and not default.updated_at
    for kind in MemoryKind:
        assert default.days_for(kind) == 0

    policy = MemoryRetentionPolicy(
        enabled=True,
        episode_days=30,
        activity_summary_days=14,
        preference_days=0,
        fact_days=365,
    )
    saved = memory.set_retention_policy(policy, now=clock.now)
    assert saved == policy.__class__(**{**policy.__dict__, "updated_at": clock.now})
    assert saved.days_for(MemoryKind.EPISODE) == 30
    assert saved.days_for(MemoryKind.FACT) == 365
    event = state.events_after(0)[-1]
    assert event.kind == "memory_retention_updated"
    assert event.metadata == {
        "enabled": True,
        "episode": 30,
        "activity_summary": 14,
        "preference": 0,
        "fact": 365,
    }
    assert "用户" not in event.message
    # 保存策略本身不删除记忆；重新打开后策略仍在。
    fact = memory.remember_fact("颜色", "用户喜欢青绿色。", now=clock.now)
    assert memory.get_memory(fact.id) is not None
    store.close()
    store = SQLiteStateStore(tmp_path / "pet.db")
    assert store.memory.get_retention_policy() == saved
    store.close()

    for invalid in (
        dict(enabled=True),
        dict(enabled=False, episode_days=-1),
        dict(enabled=False, fact_days=36_501),
        dict(enabled=False, preference_days=True),
        dict(enabled=1, fact_days=1),
    ):
        with pytest.raises((TypeError, ValueError)):
            MemoryRetentionPolicy(**invalid)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        memory.set_retention_policy(object())  # type: ignore[arg-type]


def test_retention_expires_only_configured_kinds_by_last_update_and_keeps_journal(
    tmp_path: Path,
) -> None:
    store, state, memory, clock = _memory(tmp_path)
    old_fact = memory.remember_fact("饮品", "用户早上通常喝热豆浆。", now=clock.now)
    preference = memory.remember_preference("茶", "like", "用户偏好清香型绿茶。", now=clock.now)
    due = clock.now + timedelta(days=90)
    memory.schedule_deletion(old_fact.id, due, now=clock.now)
    # 同类型较新的条目不受旧条目保留期影响；更新/强化会刷新 updated_at。
    clock.advance(10 * 24 * 3600)
    new_fact = memory.remember_fact("运动", "用户喜欢傍晚散步。", now=clock.now)
    old_fact_again = memory.remember_fact("饮品", "用户早上通常喝热豆浆。", now=clock.now)
    assert old_fact_again.id == old_fact.id
    assert old_fact_again.updated_at == clock.now
    clock.advance(2 * 24 * 3600)
    memory.remember_fact("运动", "用户喜欢傍晚散步。", now=clock.now)
    policy = memory.set_retention_policy(
        MemoryRetentionPolicy(enabled=True, fact_days=7, preference_days=30),
        now=clock.now,
    )
    events_before = len(state.events_after(0))
    # old_fact 因第 10 天强化，当前只过了 2 天；尚未到期。
    assert memory.list_expired_memories(now=clock.now) == ()
    assert memory.apply_retention_policy(now=clock.now) == ()
    clock.advance(6 * 24 * 3600)
    # old_fact 上次更新距今 8 天 -> 到期；新 fact 最后更新距今 6 天 -> 未到期。
    expired = memory.list_expired_memories(now=clock.now)
    assert [item.id for item in expired] == [old_fact.id]
    assert memory.list_expired_memories(now=clock.now, policy=policy.__class__()) == ()
    deleted = memory.apply_retention_policy(now=clock.now)
    assert deleted == (old_fact.id,)
    assert memory.apply_retention_policy(now=clock.now) == ()
    assert memory.get_memory(old_fact.id) is None
    assert memory.get_memory(new_fact.id) is not None
    assert memory.get_memory(preference.id) is not None
    # 关联的按条定时计划随记忆级联清理；原始日志（含此前所有事件）仍在。
    assert memory.get_scheduled_deletion(old_fact.id) is None
    assert len(state.events_after(0)) > events_before
    event = state.events_after(0)[-1]
    assert event.kind == "memory_deleted"
    assert event.metadata == {
        "memory_id": old_fact.id,
        "kind": "fact",
        "reason": "retention",
        "retention_days": 7,
    }
    assert old_fact.content not in event.message
    assert memory.retrieve("豆浆", limit=5, now=clock.now) == ()
    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")

    # 未配置保留天数的偏好永不按保留期删除；关闭后所有类型都不再自动过期。
    clock.advance(400 * 24 * 3600)
    saved_off = memory.set_retention_policy(
        MemoryRetentionPolicy(enabled=False, preference_days=30, fact_days=7), now=clock.now
    )
    assert saved_off.enabled is False
    assert memory.apply_retention_policy(now=clock.now) == ()
    assert memory.get_memory(preference.id) is not None
    assert memory.get_memory(new_fact.id) is not None
    store.close()


def test_retention_policy_updates_through_runtime_and_heartbeat(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock(START)
    store, state, memory, _clock = _memory(tmp_path / "source", clock)
    old_fact = memory.remember_fact("音乐", "用户喜欢在散步时听轻音乐。", now=clock.now)
    initial = state.current
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value
    )
    runtime = PetRuntime(
        qapp, window, state, autonomy=None, memory=memory,
        heartbeat_log_every=100, health_log_every=100,
    )
    runtime.inspector._clock = clock  # 与状态/记忆共用测试时钟
    view = runtime.open_inspector()
    view.select_tab("memory")
    qapp.processEvents()
    assert view._memory_retention_enabled.isEnabled()
    assert view._memory_retention_enabled.isChecked() is False
    assert view._memory_retention_fact_days.value() == 0
    assert "未启用" in view._memory_retention_due_label.text()

    # 通过真实按钮发出保存意图；启用但全为 0 时 UI 本地拒绝，不发信号、不改策略。
    view._memory_retention_enabled.setChecked(True)
    view._memory_retention_save_button.click()
    qapp.processEvents()
    assert memory.get_retention_policy().enabled is False
    assert view._memory_action_notice.text().startswith("无法保存保留策略")

    view._memory_retention_fact_days.setValue(7)
    view._memory_retention_preference_days.setValue(30)
    view._memory_retention_save_button.click()
    qapp.processEvents()
    saved = memory.get_retention_policy()
    assert saved.enabled is True and saved.fact_days == 7 and saved.preference_days == 30
    assert runtime.maintenance.memory_notice.startswith("已保存记忆保留策略（启用）")
    assert view._memory_action_notice.text().startswith("已保存记忆保留策略")
    assert "fact 7 天" in view._memory_action_notice.text()
    assert memory.get_memory(old_fact.id) is not None

    # 到期后先刷新界面：只显示待清理数量；连续两次点击后才立即删除。
    clock.advance(8 * 24 * 3600)
    runtime._refresh_inspector()
    qapp.processEvents()
    assert view.snapshot is not None and view.snapshot.memory_retention_due_count == 1
    assert "1 条" in view._memory_retention_due_label.text()
    assert view._memory_retention_run_button.isEnabled()
    view._memory_retention_run_button.click()
    assert memory.get_memory(old_fact.id) is not None
    assert view._memory_retention_run_button.text() == "再点一次确认清理"
    # 改动天数会取消待确认状态。
    view._memory_retention_fact_days.setValue(8)
    assert view._memory_retention_run_button.text() == "立即清理到期记忆"
    view._memory_retention_fact_days.setValue(7)
    view._memory_retention_run_button.click()
    view._memory_retention_run_button.click()
    qapp.processEvents()
    assert memory.get_memory(old_fact.id) is None
    assert runtime.maintenance.memory_notice.startswith("保留策略已清理")
    assert old_fact.id not in {item.id for item in view.snapshot.memories}
    kinds = [e.kind for e in state.events_after(0)]
    assert {"state_initialized", "app_started", "memory_retention_updated"} <= set(kinds)
    assert state.events_after(0)[-1].kind == "memory_deleted"
    assert state.events_after(0)[-1].metadata["reason"] == "retention"
    assert old_fact.content not in state.events_after(0)[-1].message

    # 新记忆到期后由正常本地心跳自动清理，无需点击立即清理。
    new_preference = memory.remember_preference(
        "运动", "like", "用户喜欢傍晚在公园散步。", now=clock.now
    )
    clock.advance(31 * 24 * 3600)
    runtime._on_heartbeat_tick(1)
    qapp.processEvents()
    assert memory.get_memory(new_preference.id) is None
    assert runtime.maintenance.memory_notice.startswith("保留策略已清理")
    assert "原始活动日志保留" in runtime.maintenance.memory_notice
    assert new_preference.id not in {item.id for item in view.snapshot.memories}

    runtime.motion.display_check_timer.stop()
    view.close()
    window.close()
    store.close()
