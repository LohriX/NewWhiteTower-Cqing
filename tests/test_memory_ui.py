from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import QApplication, QLabel

from project_pet.application.inspector import InspectorService
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryKind, MemoryStatus
from project_pet.memory.service import MemoryService
from project_pet.presentation.observer_window import InspectorWindow
from project_pet.state.service import PetStateService

LOCAL_TZ = timezone(timedelta(hours=8))
START = datetime(2026, 12, 15, 12, 0, 0, tzinfo=LOCAL_TZ)


def _memory_bundle(tmp_path: Path, query: str = ""):
    class Clock:
        def __init__(self) -> None:
            self.now = START

        def __call__(self) -> datetime:
            return self.now

        def advance(self, seconds: float) -> None:
            self.now += timedelta(seconds=seconds)

    clock = Clock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    old = memory.remember_preference(
        "咖啡", "like", "用户喜欢喝热拿铁咖啡。", topic="饮品", now=clock.now
    )
    clock.advance(60)
    current = memory.remember_preference(
        "咖啡", "dislike", "用户现在不喜欢咖啡，改喝茶了。", topic="饮品", now=clock.now
    )
    clock.advance(60)
    fact = memory.remember_fact(
        "喜欢的水果", "用户最喜欢的水果是芒果。", topic="饮食", now=clock.now
    )
    inspector = InspectorService(state, None, memory=memory, clock=clock)
    snapshot = inspector.snapshot(memory_query=query, memory_limit=50)
    return store, state, memory, inspector, clock, old, current, fact, snapshot


def test_inspector_snapshot_aggregates_memory_overview_search_and_scores(tmp_path: Path) -> None:
    store, _state, memory, inspector, _clock, old, current, fact, snapshot = _memory_bundle(tmp_path)
    overview = snapshot.memory_overview
    assert overview is not None
    assert overview.active_count == 2 and overview.superseded_count == 1
    counts = dict(overview.counts_by_kind)
    assert counts[MemoryKind.PREFERENCE] == 1 and counts[MemoryKind.FACT] == 1
    assert counts[MemoryKind.EPISODE] == 0 and counts[MemoryKind.ACTIVITY_SUMMARY] == 0
    assert {item.id for item in snapshot.memories} == {old.id, current.id, fact.id}
    assert snapshot.memory_query == "" and snapshot.memory_scores == ()
    assert memory.get_memory(old.id).status is MemoryStatus.SUPERSEDED
    assert memory.get_memory(old.id).superseded_by == current.id
    assert memory.get_memory(current.id).status is MemoryStatus.ACTIVE
    assert memory.get_memory(current.id).supersedes_id == old.id

    searched = inspector.snapshot(memory_query="  茶  ", memory_limit=50)
    assert searched.memory_query == "茶"
    assert [item.id for item in searched.memories] == [current.id]
    assert len(searched.memory_scores) == 1
    assert searched.memory_scores[0][0] == current.id and searched.memory_scores[0][1] > 0
    # 列表检索只是查看，不增加工作上下文调用次数。
    assert memory.get_memory(current.id).access_count == 0
    assert searched.memory_overview == snapshot.memory_overview

    limited = inspector.snapshot(memory_limit=1, memory_query="")
    assert len(limited.memories) == 1
    for bad_limit in (0, 51, True):
        try:
            inspector.snapshot(memory_limit=bad_limit)
            raise AssertionError("非法 memory_limit 应被拒绝")
        except ValueError as exc:
            assert "memory_limit" in str(exc)
    try:
        inspector.snapshot(memory_query=123)  # type: ignore[arg-type]
        raise AssertionError("非字符串查询应被拒绝")
    except TypeError as exc:
        assert "memory_query" in str(exc)
    store.close()


def test_memory_tab_cards_search_controls_and_two_click_delete(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, memory, inspector, _clock, old, current, fact, snapshot = _memory_bundle(
        tmp_path, query="茶"
    )
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()
    assert window.tabs.count() == 4 and window.tabs.tabText(2) == "记忆与足迹"
    window.select_tab("memory")
    assert window._records_workspace.current_key == "memory"
    assert window.memory_input.text() == "茶"
    assert "搜索「茶」 · 命中 1 条生效记忆" in window._memory_hint.text()
    assert "生效 2 条 / 历史替代 1 条" in window._memory_count_label.text()
    assert "偏好 1" in window._memory_breakdown.text() and "事实 1" in window._memory_breakdown.text()
    assert set(window._memory_buttons) == {current.id}
    card = window._memory_layout.itemAt(0).widget()
    card_texts = [label.text() for label in card.findChildren(QLabel)]
    assert any("改喝茶了" in text for text in card_texts)
    assert any(text == "综合相关度" or text.startswith("综合相关度 ") for text in card_texts)
    assert any("综合相关度" in text for text in card_texts)
    # 直接记录的偏好没有活动来源；界面会明确说明，而不是编造来源编号。
    assert any("无原始活动事件" in text for text in card_texts)

    # 清除搜索后的全部记忆；新记录、事实在前，被替代旧记录保留并标记关系。
    window._clear_memory_search()
    assert window.memory_input.text() == ""
    window.set_snapshot(inspector.snapshot(memory_query="", memory_limit=50))
    qapp.processEvents()
    assert "显示 3 条" in window._memory_hint.text()
    assert set(window._memory_buttons) == {old.id, current.id, fact.id}
    assert window._memory_layout.count() == 3
    second_card = window._memory_layout.itemAt(1).widget()
    second_texts = [label.text() for label in second_card.findChildren(QLabel)]
    assert any("生效中" in text for text in second_texts)
    third_card = window._memory_layout.itemAt(2).widget()
    third_texts = [label.text() for label in third_card.findChildren(QLabel)]
    assert any("已被替代" in text for text in third_texts)
    assert any(f"已被新记忆 #{current.id} 替代" in text for text in third_texts)
    assert any(f"它替代了旧记忆 #{old.id}" in text for text in second_texts)

    # 搜索按钮、回车和清除都只发出意图，由运行时决定查询并刷新快照。
    search_requests: list[str] = []
    delete_requests: list[int] = []
    window.memory_search_requested.connect(search_requests.append)
    window.memory_delete_requested.connect(delete_requests.append)
    window.memory_input.setText("  咖啡  ")
    window._memory_search_button.click()
    assert search_requests == ["咖啡"]
    window.memory_input.setText("芒果")
    window.memory_input.returnPressed.emit()
    assert search_requests[-1] == "芒果"
    window._memory_clear_button.click()
    assert search_requests[-1] == ""

    # 删除必须连续点同一记忆两次；改点另一条会取消前一条的待确认状态。
    button = window._memory_buttons[fact.id]
    button.click()
    assert delete_requests == [] and window._pending_delete_id == fact.id
    assert button.text() == "再点一次确认删除"
    other = window._memory_buttons[current.id]
    other.click()
    assert delete_requests == [] and window._pending_delete_id == current.id
    assert button.text() == "删除这条记忆" and other.text() == "再点一次确认删除"
    other.click()
    assert delete_requests == [current.id] and window._pending_delete_id is None
    assert other.text() == "删除这条记忆"

    # 模拟运行时确认删除新版本；实际删除后旧版本仍保留，但替代它的记录已不存在。
    assert memory.delete_memory(current.id) is True
    updated = inspector.snapshot(memory_query="", memory_limit=50)
    assert updated.memory_overview is not None
    assert updated.memory_overview.active_count == 1
    assert updated.memory_overview.superseded_count == 1
    deleted_old = next(item for item in updated.memories if item.id == old.id)
    assert deleted_old.superseded_by is None and deleted_old.status is MemoryStatus.SUPERSEDED
    window.set_snapshot(updated)
    qapp.processEvents()
    assert "生效 1 条 / 历史替代 1 条" in window._memory_count_label.text()
    assert window.memory_input.text() == ""
    old_card = window._memory_layout.itemAt(window._memory_layout.count() - 1).widget()
    old_texts = [label.text() for label in old_card.findChildren(QLabel)]
    assert any("替代它的新记录后来被删除了" in text for text in old_texts)
    window.close()
    store.close()


def test_memory_tab_handles_empty_disabled_and_no_hits(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, state, memory, inspector, clock, *_ = _memory_bundle(tmp_path)
    window = InspectorWindow()
    disabled = InspectorService(state, None, clock=clock).snapshot()
    window.set_snapshot(disabled)
    assert disabled.memory_overview is None
    assert "尚未在这个运行模式中启用" in window._memory_hint.text()
    assert "启用长期记忆服务" in window._memory_layout.itemAt(0).widget().text()
    assert window._memory_buttons == {}

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    empty_store = SQLiteStateStore(empty_dir / "pet.db")
    empty_state = PetStateService(empty_store, clock=clock)
    empty_state.start()
    empty_memory = MemoryService(empty_state, empty_store.memory, clock=clock)
    empty = InspectorService(empty_state, None, memory=empty_memory, clock=clock).snapshot()
    assert empty.memory_overview is not None and empty.memory_overview.active_count == 0
    window.set_snapshot(empty)
    assert window._memory_breakdown.text() == "尚未形成记忆"
    assert "还没有长期记忆" in window._memory_layout.itemAt(0).widget().text()

    window.set_snapshot(inspector.snapshot(memory_query="完全无关的查询词", memory_limit=50))
    assert "命中 0 条生效记忆" in window._memory_hint.text()
    assert "没有找到相关的生效记忆" in window._memory_layout.itemAt(0).widget().text()
    assert window._memory_buttons == {}
    window.close()
    store.close()
    empty_store.close()


def test_memory_tab_schedules_displays_cancel_and_requires_two_clicks(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, memory, inspector, clock, old, current, fact, snapshot = _memory_bundle(
        tmp_path
    )
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()
    assert window._memory_delete_at.isEnabled() is True
    assert set(window._memory_schedule_buttons) == {old.id, current.id, fact.id}
    assert window._memory_cancel_buttons == {}
    assert window._memory_action_notice.isHidden()
    scheduled: list[tuple[int, datetime]] = []
    cancelled: list[int] = []
    window.memory_schedule_requested.connect(
        lambda memory_id, delete_after: scheduled.append((memory_id, delete_after))
    )
    window.memory_schedule_cancel_requested.connect(cancelled.append)

    target = clock.now + timedelta(hours=3)
    window._memory_delete_at.setDateTime(
        QDateTime.fromMSecsSinceEpoch(int(target.timestamp() * 1000))
    )
    fact_button = window._memory_schedule_buttons[fact.id]
    other_button = window._memory_schedule_buttons[current.id]
    fact_button.click()
    assert scheduled == [] and window._pending_schedule_id == fact.id
    assert fact_button.text() == "再点一次确认排定"
    other_button.click()
    assert scheduled == [] and window._pending_schedule_id == current.id
    assert fact_button.text() == "定时删除"
    assert other_button.text() == "再点一次确认排定"
    # 第一次点击手动删除只进入其自身确认态，并取消另一条的待排定状态。
    manual_button = window._memory_buttons[old.id]
    manual_button.click()
    assert window._pending_delete_id == old.id
    assert window._pending_schedule_id is None
    assert other_button.text() == "定时删除"
    manual_button.click()
    # 第二次排定确认发出真实意图：id 与所选时刻（UTC 规范化）。
    fact_button.click()
    fact_button.click()
    assert len(scheduled) == 1
    assert scheduled[0][0] == fact.id
    assert scheduled[0][1] == target.astimezone(timezone.utc)
    assert scheduled[0][1].tzinfo is not None
    assert window._pending_schedule_id is None
    assert fact_button.text() == "定时删除"

    # 运行时保存计划后推送新快照：卡片显示本地到期时间，可取消或改期。
    memory.schedule_deletion(fact.id, target, now=clock.now)
    scheduled_snapshot = replace(
        inspector.snapshot(memory_query="", memory_limit=50),
        memory_notice="已排定定时删除：记忆 #%d 将于 2026-12-15 17:00（本地时间）删除。" % fact.id,
    )
    window.set_snapshot(scheduled_snapshot)
    qapp.processEvents()
    assert fact.id in window._memory_cancel_buttons
    assert window._memory_schedule_buttons[fact.id].text() == "修改定时时间"
    assert "已排定定时删除" in window._memory_action_notice.text()
    assert not window._memory_action_notice.isHidden()
    due_local = target.astimezone()
    card_labels = [
        label.text()
        for index in range(window._memory_layout.count())
        for label in window._memory_layout.itemAt(index).widget().findChildren(QLabel)
    ]
    assert any(f"定时删除：已排定于 {due_local:%Y-%m-%d %H:%M}" in text for text in card_labels)
    window._memory_cancel_buttons[fact.id].click()
    assert cancelled == [fact.id]
    assert memory.get_scheduled_deletion(fact.id) is not None

    cancelled_snapshot = replace(
        inspector.snapshot(memory_query="", memory_limit=50),
        memory_deletion_schedules=(),
        memory_notice=f"已取消记忆 #{fact.id} 的定时删除，记忆保持不变。",
    )
    memory.cancel_scheduled_deletion(fact.id)
    window.set_snapshot(cancelled_snapshot)
    qapp.processEvents()
    assert window._memory_cancel_buttons == {}
    assert window._memory_schedule_buttons[fact.id].text() == "定时删除"
    assert window._memory_action_notice.text().startswith("已取消记忆")
    assert memory.get_memory(fact.id) is not None

    # 记忆服务关闭时，定时控件禁用并隐藏旧反馈。
    disabled = replace(snapshot, memory_overview=None, memory_notice="")
    window.set_snapshot(disabled)
    qapp.processEvents()
    assert window._memory_delete_at.isEnabled() is False
    assert window._memory_action_notice.isHidden()
    window.close()
    store.close()
