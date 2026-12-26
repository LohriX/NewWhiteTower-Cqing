from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryDraft, MemoryKind
from project_pet.memory.retrieval import (
    fts_trigram_query,
    lexical_features,
    normalize_for_compare,
    rank_memories,
    recency_score,
)
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService

LOCAL_TZ = timezone(timedelta(hours=8))
START = datetime(2026, 12, 15, 12, 0, 0, tzinfo=LOCAL_TZ)


def _memory_service(tmp_path: Path) -> tuple[SQLiteStateStore, MemoryService]:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=lambda: START)
    state.start()
    return store, MemoryService(state, store.memory, clock=lambda: START)


def _seed_labeled_memories(memory: MemoryService) -> None:
    memory.remember_preference(
        "咖啡", "like", "用户喜欢喝热拿铁咖啡。", topic="饮品", now=START
    )
    memory.remember_fact(
        "喜欢的水果", "用户最喜欢的水果是芒果。", topic="饮食", now=START
    )
    memory.remember_preference(
        "音乐", "like", "用户喜欢在晚上听轻音乐。", topic="兴趣", now=START
    )
    memory.remember_fact(
        "工作习惯", "用户上午通常在家里工作。", topic="习惯", now=START
    )
    memory.remember_preference(
        "环境", "dislike", "用户不喜欢太吵闹的环境，更喜欢安静的地方。", topic="环境", now=START
    )
    memory.remember(
        MemoryDraft(
            kind=MemoryKind.EPISODE,
            content="我完成了目标「探索新角落」：四处张望 → 走向最近没去过的角落 → 回味发现。",
            memory_key="goal:test:explore",
            topic="探索新角落",
            subject="探索新角落",
            importance=0.72,
            source="self",
            source_event_ids=(101,),
        ),
        now=START,
        occurred_at=START - timedelta(minutes=30),
    )
    memory.remember(
        MemoryDraft(
            kind=MemoryKind.ACTIVITY_SUMMARY,
            content="12月15日上午的活动纪要：完成了 1 个目标；主要行为：观察四周×2、睡了一觉×1。",
            memory_key="activity:test:summary",
            topic="活动纪要",
            importance=0.46,
            source="system",
            source_event_ids=(102, 103),
        ),
        now=START,
        occurred_at=START - timedelta(hours=1),
    )


@pytest.mark.parametrize(
    ("query", "expected_id", "expected_kind"),
    [
        ("咖啡", "喜欢喝热拿铁", MemoryKind.PREFERENCE),
        ("用户喜欢喝什么", "喜欢喝热拿铁", MemoryKind.PREFERENCE),
        ("晚上听什么", "晚上听轻音乐", MemoryKind.PREFERENCE),
        ("最喜欢的水果", "最喜欢的水果是芒果", MemoryKind.FACT),
        ("用户不喜欢什么环境", "不喜欢太吵闹的环境", MemoryKind.PREFERENCE),
        ("探索新角落", "我完成了目标「探索新角落」", MemoryKind.EPISODE),
        ("睡了一觉", "12月15日上午的活动纪要", MemoryKind.ACTIVITY_SUMMARY),
        ("安静的地方", "更喜欢安静的地方", MemoryKind.PREFERENCE),
    ],
)
def test_labeled_chinese_queries_rank_expected_memory_first(
    tmp_path: Path, query: str, expected_id: str, expected_kind: MemoryKind
) -> None:
    store, memory = _memory_service(tmp_path)
    _seed_labeled_memories(memory)
    hits = memory.retrieve(query, limit=3, now=START)
    assert hits, f"查询没有命中：{query}"
    assert expected_id in hits[0].memory.content
    assert hits[0].memory.kind is expected_kind
    assert hits[0].lexical > 0
    assert hits[0].score >= hits[1].score if len(hits) > 1 else True
    store.close()


def test_search_features_cover_short_queries_and_natural_question_bigrams() -> None:
    assert lexical_features("咖啡") == ("咖啡",)
    features = lexical_features("用户喜欢喝什么")
    assert "用户" in features and "喜欢" in features and "欢喝" in features
    assert normalize_for_compare("用户 喜欢，喝拿铁！") == "用户喜欢喝拿铁"
    assert fts_trigram_query("咖啡") is None
    trigram = fts_trigram_query("探索新角落")
    assert trigram is not None and '"探索新"' in trigram and '"新角落"' in trigram
    assert fts_trigram_query("!!!") is None


def test_structured_importance_recency_context_and_access_weights(tmp_path: Path) -> None:
    store, memory = _memory_service(tmp_path)
    old = memory.remember_fact(
        "旧记录", "用户会在周末去咖啡馆记录生活。", topic="习惯", importance=0.55, now=START
    )
    recent = memory.remember_fact(
        "新记录", "用户会在周末去咖啡馆记录生活。", topic="习惯", importance=0.55, now=START
    )
    # 通过同键强化旧记录，使它的 updated_at 更新；此处直接核对纯排序函数的时间因子。
    assert recency_score(START - timedelta(days=14), START) == pytest.approx(0.5)
    assert recency_score(START + timedelta(days=1), START) == 1.0
    memories = memory.list_memories(status="active", limit=10)
    ranked = rank_memories(memories, query="咖啡馆", now=START)
    assert {hit.memory.id for hit in ranked[:2]} == {old.id, recent.id}
    assert all(hit.lexical == 1.0 and hit.importance == pytest.approx(0.55) for hit in ranked)
    older = rank_memories(
        memories, query="咖啡馆", now=START + timedelta(days=30)
    )
    assert older[0].recency < ranked[0].recency

    # 重要性在关键词覆盖相同时可以改变首选。
    important = memory.remember_fact(
        "重要咖啡", "用户每天早上都离不开手冲咖啡。", topic="饮品", importance=0.95, now=START
    )
    plain = memory.remember_fact(
        "普通咖啡", "早餐时也会想到手冲咖啡的香味。", topic="饮品", importance=0.25, now=START
    )
    hits = memory.retrieve("手冲咖啡", limit=5, now=START)
    assert hits[0].memory.id == important.id
    assert next(hit for hit in hits if hit.memory.id == plain.id).score < hits[0].score

    # 当前情境可以小幅提高与目标相关的记忆；空查询也按重要度与时间给出有限结果。
    hobby = memory.remember_fact(
        "画画", "用户喜欢在周末画画。", topic="兴趣", importance=0.62, now=START
    )
    walk = memory.remember_fact(
        "散步", "用户喜欢在傍晚户外散步。", topic="兴趣", importance=0.70, now=START
    )
    without_context = memory.retrieve("", limit=3, now=START)
    assert all("画画" not in hit.memory.content for hit in without_context[:2])
    with_context = memory.retrieve(
        "", limit=3, context_terms=("画画",), now=START
    )
    drawing_hit = next(hit for hit in with_context if hit.memory.id == hobby.id)
    assert drawing_hit.context == 1.0 and drawing_hit.lexical == 0.0
    assert with_context[0].memory.id in {hobby.id, walk.id, important.id}

    # 最近强化过、与问题无关的一条不应因为访问次数而挤掉相关命中。
    hits_before = {hit.memory.id: hit.memory.access_count for hit in memory.retrieve("咖啡", limit=5, now=START)}
    context = memory.build_working_context(
        "拿铁咖啡", memory_limit=3, recent_event_limit=2, now=START
    )
    assert len(context.memories) <= 3
    for hit in context.memories:
        assert hit.memory.access_count == hits_before.get(hit.memory.id, 0) + 1
    store.close()
