from __future__ import annotations

from datetime import timezone
from pathlib import Path

import pytest

from _helpers import START, FakeClock, boot_engine, make_world

from project_pet.autonomy.config import AutonomyConfig
from project_pet.autonomy.service import AutonomyService
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import (
    MAX_CONTEXT_MEMORIES,
    MemoryDraft,
    MemoryKind,
    MemoryStatus,
    WorkingContext,
)
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService


def _fast_config() -> AutonomyConfig:
    return AutonomyConfig(
        observe_seconds=0.3,
        explore_seconds=0.4,
        review_seconds=0.3,
        rest_seconds=0.3,
        plan_seconds=0.35,
        celebrate_seconds=0.25,
        reconsider_seconds=0.25,
        sleep_min_seconds=0.3,
        sleep_max_seconds=0.45,
        jitter=0.0,
        duration_jitter=0.0,
        misstep_chance=0.0,
        hesitation_chance=0.0,
        # 阶段 14：考虑阶段也必须压到 0，否则每一拍都在"想"，行为推进不动。
        deliberation_base_seconds=0.0,
        deliberation_extra_seconds=0.0,
        second_guess_chance=0.0,
    )


def _boot(
    tmp_path: Path, clock: FakeClock, *, batch_size: int = 8, with_autonomy: bool = True
) -> tuple[SQLiteStateStore, PetStateService, AutonomyService | None, MemoryService]:
    built = boot_engine(
        tmp_path, clock, config=_fast_config(), with_autonomy=with_autonomy
    )
    memory = MemoryService(
        built.state, built.store.memory, clock=clock, summary_batch_size=batch_size
    )
    return built.store, built.state, built.engine, memory


def _finish_one_goal(engine: AutonomyService, clock: FakeClock) -> None:
    engine.tick(world=make_world(clock))
    for _ in range(4):
        clock.advance(1)
        engine.tick(world=make_world(clock))
        if engine.goal is None:
            break


def test_consolidation_extracts_goal_episodes_and_batch_summaries_with_provenance(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    store, state, engine, memory = _boot(tmp_path, clock, batch_size=8)
    assert engine is not None
    _finish_one_goal(engine, clock)
    events = state.events_after(0, limit=1000)
    raw_ids = {event.id for event in events}
    raw_count = len(events)
    completed = next(event for event in events if event.kind == "goal_completed")
    assert completed.metadata["goal_id"] == 1

    result = memory.consolidate(now=clock.now)
    assert result.goals_extracted == 1
    assert result.summaries_created == raw_count // 8 >= 1
    assert result.events_scanned == raw_count
    assert result.duplicates == 0
    overview = memory.overview()
    assert overview.active_count == 1 + raw_count // 8
    assert overview.superseded_count == 0
    counts = dict(overview.counts_by_kind)
    assert counts[MemoryKind.EPISODE] == 1
    assert counts[MemoryKind.ACTIVITY_SUMMARY] == raw_count // 8
    assert counts[MemoryKind.PREFERENCE] == counts[MemoryKind.FACT] == 0
    assert overview.last_consolidated_event_id == result.summary_cursor
    assert overview.last_run_at == clock.now.astimezone(timezone.utc)

    active = memory.list_memories(status=MemoryStatus.ACTIVE, limit=100)
    episode = next(item for item in active if item.kind is MemoryKind.EPISODE)
    assert episode.source_event_ids == (completed.id,)
    assert episode.created_at == completed.occurred_at
    assert episode.subject == "探索一个新角落"
    assert episode.content.startswith("我完成了目标「探索一个新角落」：")
    assert "→" in episode.content and episode.content.endswith("。")
    assert episode.importance == 0.72 and episode.confidence == 0.96
    assert episode.source == "self" and episode.occurrence_count == 1
    assert episode.memory_key == "goal:1:completed" and episode.status is MemoryStatus.ACTIVE

    summaries = [item for item in active if item.kind is MemoryKind.ACTIVITY_SUMMARY]
    assert len(summaries) == raw_count // 8
    for summary in summaries:
        assert 1 <= len(summary.source_event_ids) <= 8
        assert set(summary.source_event_ids) <= raw_ids
        assert summary.source_event_ids == tuple(sorted(summary.source_event_ids))
        assert summary.content.endswith("。") and "的活动纪要：" in summary.content
        assert summary.source == "system" and summary.memory_key.startswith("activity:")
        assert summary.access_count == 0 and summary.last_accessed_at is None
    # 目标完成事件可能正好落在当天尚未凑满一批的尾段；不提前压缩尾段。
    # 跨到下一天后再整理，尾段会按同一天闭合，目标数量应出现在纪要中。
    if not any("完成了 1 个目标" in summary.content for summary in summaries):
        clock.advance(24 * 3600)
        closed = memory.consolidate(now=clock.now)
        assert closed.summaries_created >= 1
        summaries = [
            item
            for item in memory.list_memories(status=MemoryStatus.ACTIVE, limit=100)
            if item.kind is MemoryKind.ACTIVITY_SUMMARY
        ]
    assert any("完成了 1 个目标" in summary.content for summary in summaries)

    # 原始活动日志不被压缩删除；重复提炼不新增、不重复计数。
    after_events = state.events_after(0, limit=1000)
    assert [event.id for event in after_events] == [event.id for event in events]
    overview = memory.overview()
    again = memory.consolidate(now=clock.now)
    assert again.goals_extracted == again.summaries_created == 0
    assert memory.overview().active_count == overview.active_count
    assert memory.consolidate(now=clock.now).summaries_created == 0

    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")
    store.close()


def test_closed_day_tail_is_compacted_even_below_batch_size(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, _engine, memory = _boot(
        tmp_path, clock, batch_size=8, with_autonomy=False
    )
    clock.advance(60)
    state.record_event(
        "behavior_completed",
        "完成行为：观察四周（用时 8.0 秒）",
        {"behavior": "observe", "label": "观察四周", "reward": 0.5},
    )
    clock.advance(15)
    state.record_event(
        "behavior_interrupted",
        "自主行为被打断：睡一觉（用户拖动宠物）",
        {"behavior": "sleep", "reason": "用户拖动宠物"},
    )
    day_one_events = state.events_after(0, limit=100)
    assert len(day_one_events) == 4  # 两条启动记录 + 观察完成 + 被打断
    assert len(day_one_events) < 8
    same_day = memory.consolidate(now=clock.now)
    assert same_day.summaries_created == 0
    assert memory.list_memories(status=MemoryStatus.ACTIVE) == ()

    clock.advance(24 * 3600)
    next_day = memory.consolidate(now=clock.now)
    assert next_day.summaries_created == 1
    summary = memory.list_memories(status=MemoryStatus.ACTIVE)[0]
    assert summary.kind is MemoryKind.ACTIVITY_SUMMARY
    assert summary.source_event_ids == tuple(event.id for event in day_one_events)
    assert summary.created_at == day_one_events[-1].occurred_at
    expected_day = day_one_events[0].occurred_at.astimezone().strftime("%m月%d日")
    assert expected_day in summary.content
    assert "观察四周×1" in summary.content and "有 1 次行为被打断" in summary.content
    assert memory.consolidate(now=clock.now).summaries_created == 0
    store.close()


def test_preference_reinforcement_supersession_and_restart(tmp_path: Path) -> None:
    clock = FakeClock()
    store, _state, _engine, memory = _boot(
        tmp_path, clock, with_autonomy=False
    )
    first = memory.remember_preference(
        "咖啡", "like", "用户喜欢喝拿铁咖啡。", topic="饮品", now=clock.now
    )
    repeated = memory.remember_preference(
        "咖啡", "like", "用户喜欢喝拿铁咖啡。", topic="饮品", now=clock.now
    )
    assert repeated.id == first.id and repeated.occurrence_count == 2
    assert repeated.importance == pytest.approx(0.67)
    assert memory.overview().active_count == 1

    changed = memory.remember_preference(
        "咖啡", "dislike", "用户不再喜欢咖啡，现在更常喝茶。", topic="饮品", now=clock.now
    )
    assert changed.id != first.id and changed.supersedes_id == first.id
    assert changed.occurrence_count == 1 and changed.stance == "dislike"
    old = memory.get_memory(first.id)
    assert old is not None and old.status is MemoryStatus.SUPERSEDED
    assert old.superseded_by == changed.id and old.occurrence_count == 2
    assert old.content == "用户喜欢喝拿铁咖啡。"  # 旧版本仍在，可追溯
    overview = memory.overview()
    assert overview.active_count == 1 and overview.superseded_count == 1
    assert dict(overview.counts_by_kind)[MemoryKind.PREFERENCE] == 1
    ordered = memory.list_memories(limit=10)
    assert [item.id for item in ordered] == [changed.id, old.id]
    assert [item.status for item in ordered] == [MemoryStatus.ACTIVE, MemoryStatus.SUPERSEDED]
    assert memory.list_memories(status=MemoryStatus.SUPERSEDED) == (old,)

    hits = memory.retrieve("咖啡", limit=5, now=clock.now)
    assert [hit.memory.id for hit in hits] == [changed.id]
    assert "不再喜欢咖啡" in hits[0].memory.content
    assert memory.retrieve("拿铁", limit=5, now=clock.now) == ()

    again = memory.remember_preference(
        "咖啡", "dislike", "用户不再喜欢咖啡，现在更常喝茶。", topic="饮品", now=clock.now
    )
    assert again.id == changed.id and again.occurrence_count == 2
    assert memory.get_memory(old.id).superseded_by == changed.id
    store.close()

    with SQLiteStateStore(tmp_path / "pet.db") as reopened:
        reopened_service = MemoryService(
            PetStateService(reopened, clock=clock), reopened.memory, clock=clock
        )
        persisted_active = reopened_service.list_memories(status=MemoryStatus.ACTIVE)
        persisted_old = reopened_service.list_memories(status=MemoryStatus.SUPERSEDED)
        assert [item.id for item in persisted_active] == [changed.id]
        assert persisted_active[0].occurrence_count == 2
        assert persisted_old == (old,)
        assert reopened_service.retrieve("咖啡", now=clock.now)[0].memory.id == changed.id
        assert reopened_service.retrieve("拿铁", now=clock.now) == ()
        reopened._connection.execute(
            "INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')"
        )


def test_fact_supersession_and_generic_source_dedupe(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, _engine, memory = _boot(
        tmp_path, clock, with_autonomy=False
    )
    fact = memory.remember_fact(
        "常去的咖啡馆", "用户常去街角的晨光咖啡馆。", topic="生活习惯", now=clock.now
    )
    same = memory.remember_fact(
        "常去的咖啡馆", "用户常去街角的晨光咖啡馆。", topic="生活习惯", now=clock.now
    )
    assert same.id == fact.id and same.occurrence_count == 2
    moved = memory.remember_fact(
        "常去的咖啡馆", "用户现在常去河边的白鹭咖啡馆。", topic="生活习惯", now=clock.now
    )
    assert moved.supersedes_id == fact.id and moved.occurrence_count == 1
    assert memory.get_memory(fact.id).status is MemoryStatus.SUPERSEDED
    assert memory.retrieve("晨光", now=clock.now) == ()
    hits = memory.retrieve("白鹭", now=clock.now)
    assert hits[0].memory.id == moved.id

    events = state.recent_history(2)
    source_a = events[0].id
    draft = MemoryDraft(
        kind=MemoryKind.EPISODE,
        content="我沿着窗边走到一个新角落，发现阳光正好。",
        memory_key="test:window-walk",
        topic="小发现",
        importance=0.6,
        source="self",
        source_event_ids=(source_a,),
    )
    first = memory.remember(draft, now=clock.now, occurred_at=START)
    duplicate = memory.remember(draft, now=clock.now, occurred_at=START)
    assert duplicate.id == first.id and duplicate.occurrence_count == 1
    assert duplicate.created_at == START.astimezone(timezone.utc)

    richer = memory.remember(
        MemoryDraft(
            kind=MemoryKind.EPISODE,
            content="我沿着窗边走到一个新角落，发现阳光正好。",
            memory_key="test:window-walk",
            topic="小发现",
            importance=0.6,
            source="self",
            source_event_ids=(source_a, events[1].id),
        ),
        now=clock.now,
    )
    assert richer.id == first.id and richer.occurrence_count == 1
    assert set(richer.source_event_ids) == {source_a, events[1].id}

    reinforced = memory.remember(
        MemoryDraft(
            kind=MemoryKind.EPISODE,
            content="我沿着窗边走到一个新角落，发现阳光正好。",
            memory_key="test:window-walk",
            topic="小发现",
            importance=0.6,
            source="self",
        ),
        now=clock.now,
    )
    assert reinforced.id == first.id and reinforced.occurrence_count == 2
    store.close()


def test_working_context_is_bounded_records_access_and_keeps_recent_order(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    store, state, _engine, memory = _boot(
        tmp_path, clock, with_autonomy=False
    )
    for index in range(7):
        memory.remember_fact(
            f"饮品{index}",
            f"用户喜欢的第 {index} 种饮品是拿铁咖啡。",
            topic="饮品",
            importance=0.5 + index * 0.01,
            now=clock.now,
        )
    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")
    context = memory.build_working_context(
        "用户喜欢什么拿铁咖啡",
        memory_limit=5,
        recent_event_limit=8,
        context_terms=("咖啡",),
        now=clock.now,
    )
    assert isinstance(context, WorkingContext)
    assert len(context.memories) == MAX_CONTEXT_MEMORIES == 5
    assert all(hit.lexical > 0 for hit in context.memories)
    assert [hit.score for hit in context.memories] == sorted(
        (hit.score for hit in context.memories), reverse=True
    )
    assert len(context.recent_events) == 2  # 新数据库只有初始化与启动两条；仍按旧→新
    assert [event.id for event in context.recent_events] == sorted(
        event.id for event in context.recent_events
    )
    assert context.current_goal is None
    for hit in context.memories:
        assert hit.memory.access_count == 1
        assert hit.memory.last_accessed_at == clock.now.astimezone(timezone.utc)
        stored = memory.get_memory(hit.memory.id)
        assert stored.access_count == 1 and stored.last_accessed_at is not None
    assert memory.get_memory(context.memories[0].memory.id).status is MemoryStatus.ACTIVE

    with pytest.raises(ValueError, match="memory_limit"):
        memory.build_working_context("咖啡", memory_limit=6, now=clock.now)
    with pytest.raises(ValueError, match="recent_event_limit"):
        memory.build_working_context("咖啡", recent_event_limit=21, now=clock.now)
    with pytest.raises(ValueError, match="最多包含 5 条"):
        WorkingContext(
            query="x",
            memories=context.memories + context.memories[:1],
            recent_events=(),
            current_goal=None,
            captured_at=clock.now,
        )
    store.close()


def test_delete_removes_memory_and_fts_without_deleting_raw_journal(tmp_path: Path) -> None:
    clock = FakeClock()
    store, state, engine, memory = _boot(tmp_path, clock, batch_size=8)
    assert engine is not None
    _finish_one_goal(engine, clock)
    memory.consolidate(now=clock.now)
    episode = next(
        item
        for item in memory.list_memories(status=MemoryStatus.ACTIVE, limit=100)
        if item.kind is MemoryKind.EPISODE
    )
    raw_before = state.events_after(0, limit=1000)
    assert memory.retrieve("我完成了目标", limit=5, now=clock.now)[0].memory.id == episode.id

    assert memory.delete_memory(episode.id, now=clock.now) is True
    assert memory.get_memory(episode.id) is None
    assert episode.id not in {
        item.id for item in memory.list_memories(status=MemoryStatus.ACTIVE, limit=100)
    }
    assert memory.retrieve("我完成了目标", limit=5, now=clock.now) == ()
    assert memory.delete_memory(episode.id) is False
    raw_after = state.events_after(0, limit=1000)
    assert [event.id for event in raw_after[: len(raw_before)]] == [
        event.id for event in raw_before
    ]
    assert len(raw_after) == len(raw_before) + 1
    assert raw_after[-1].kind == "memory_deleted"
    assert raw_after[-1].metadata == {"memory_id": episode.id, "kind": "episode"}
    assert episode.content not in raw_after[-1].message
    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")

    # 删除替代旧版本的新偏好后，旧记录保持为历史，不会悄悄重新生效。
    old = memory.remember_preference("茶", "like", "用户喜欢喝清香绿茶。", topic="饮品", now=clock.now)
    new = memory.remember_preference("茶", "dislike", "用户现在不太喝绿茶。", topic="饮品", now=clock.now)
    assert memory.delete_memory(new.id, now=clock.now) is True
    old_after = memory.get_memory(old.id)
    assert old_after is not None and old_after.status is MemoryStatus.SUPERSEDED
    assert old_after.superseded_by is None
    assert memory.retrieve("绿茶", limit=5, now=clock.now) == ()
    store._connection.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check')")
    store.close()
