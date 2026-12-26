"""自我连续性：v18 存储、情绪惯性、核心项目、信念、章节、关系记忆与好奇。"""

from __future__ import annotations

import asyncio
import json
import random
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from _helpers import FakeClock, boot_engine, make_world, tick_for

from project_pet.application.web_mood import WebMoodGate, web_desire
from project_pet.application.web_search import WebSearchService
from project_pet.application.goal_ideas import parse_goal_ideas
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.models import Behavior, GoalWish
from project_pet.autonomy.service import AutonomyService
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole
from project_pet.domain.models import Activity, InternalState
from project_pet.environment.search import (
    CURIOSITY_TEMPLATE,
    SearchConfig,
    SearchQuery,
    make_curiosity_query,
)
from project_pet.environment.web import FeedItem
from project_pet.memory.models import MemoryStatus
from project_pet.memory.service import MemoryService
from project_pet.selfhood.models import CoreAffect
from project_pet.selfhood.service import (
    SelfhoodService,
    extract_relationship_memory,
)
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService


def test_v18_repository_roundtrip_projects_beliefs_chapters_and_curiosity(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        repo = built.store.selfhood
        state = repo.load_operational_state(clock.now)
        assert state.valence == 0.0 and state.last_observed_event_id == 0
        state = state.__class__(
            valence=0.2,
            arousal=0.6,
            security=0.7,
            last_solitude_at=clock.now,
            solitude_day="2026-12-15",
            solitude_count=2,
            open_question="为什么猫喜欢纸箱？",
            last_thought="今天想安静一点",
            last_relationship_message_id=7,
            last_observed_event_id=9,
            last_chapter_day="2026-12-14",
            updated_at=clock.now,
        )
        repo.save_operational_state(state)
        assert repo.load_operational_state(clock.now) == state

        project = repo.create_project(
            title="做一个自己的小发现本",
            description="把最近好奇的事记下来，慢慢攒成自己的小册子",
            why="让好奇心有个落脚处",
            milestones=("挑一个问题", "读一点、试一点", "回头看看"),
            priority=0.8,
            origin="seed",
            now=clock.now,
        )
        assert project is not None and project.progress == 0
        assert repo.create_project(
            title="另一个项目",
            description="同时只能有一个活跃项目",
            why="测试唯一约束",
            milestones=("第一步", "第二步"),
            priority=0.8,
            origin="model",
            now=clock.now,
        ) is None
        advanced, completed = repo.advance_project(project.id, clock.now)
        assert advanced is not None and advanced.progress == 1 and not completed
        advanced, completed = repo.advance_project(project.id, clock.now)
        assert advanced is not None and advanced.progress == 2 and not completed
        advanced, completed = repo.advance_project(project.id, clock.now)
        assert advanced is not None and advanced.status == "completed" and completed
        assert advanced.completed_at is not None
        assert repo.active_project() is None
        assert repo.project_count() == 1

        first = repo.upsert_belief(
            statement="我越来越敢主动开口",
            axis="affinity",
            confidence=0.6,
            now=clock.now,
        )
        assert first is not None and first.evidence_count == 1
        second = repo.upsert_belief(
            statement="我越来越敢主动开口",
            axis="affinity",
            confidence=0.8,
            now=clock.now,
        )
        assert second is not None and second.evidence_count == 2
        assert second.confidence == pytest.approx(0.7)
        assert repo.nudge_beliefs("affinity", 0.1, clock.now) == 1
        nudged = repo.get_belief(first.id)
        assert nudged is not None and nudged.confidence == pytest.approx(0.8)
        for index in range(9):
            repo.upsert_belief(
                statement=f"我还在认识自己的第{index}件小事",
                axis="curiosity",
                confidence=0.3 + index * 0.05,
                now=clock.now,
            )
        assert len(repo.list_beliefs(active_only=True, limit=50)) <= 8

        chapter = repo.save_chapter(
            day=clock.now.date() - timedelta(days=1),
            title="好奇心带我看了些新东西",
            summary="昨天读了一点新东西。",
            citations=(3, 5),
            now=clock.now,
        )
        assert chapter.citations == (3, 5)
        updated = repo.save_chapter(
            day=chapter.day,
            title="安静想了想自己的一天",
            summary="把昨天重新写了一遍。",
            citations=(5,),
            now=clock.now,
        )
        assert updated.id == chapter.id and updated.title == "安静想了想自己的一天"
        assert repo.latest_chapters(3)[0].day == chapter.day

        question = repo.add_curiosity(
            question="猫为什么喜欢纸箱",
            topic="动物",
            source="solitude",
            now=clock.now,
        )
        assert question is not None and question.status == "open"
        assert repo.next_open_curiosity() == question
        assert repo.find_open_curiosity("猫为什么喜欢纸箱", "动物") == question
        assert repo.count_open_curiosity() == 1
        assert repo.mark_curiosity(question.id, "exploring", clock.now) is True
        assert repo.next_open_curiosity() is None
        assert repo.count_open_curiosity() == 0
    finally:
        built.store.close()


def test_selfhood_tick_advances_linked_project_and_builds_life_context(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        service = SelfhoodService(
            built.store.selfhood,
            built.state,
            clock=clock,
            seed_projects=True,
        )
        service.start()
        project = service.active_project()
        assert project is not None and project.origin == "seed"
        built.state.record_event(
            "goal_completed",
            "完成了目标：为发现本挑一个问题",
            {"goal_id": 11, "project_id": project.id, "template": "custom"},
        )
        clock.advance(600)
        context = service.tick()
        assert context.active_project is not None
        assert context.active_project.progress == 1
        assert context.affect.updated_at == clock.now
        assert context.affect.valence > 0.0
        kinds = [entry.kind for entry in built.state.recent_history(20)]
        assert "project_advanced" in kinds
        assert "project_started" in kinds

        belief = service.add_or_reinforce_belief(
            "我越来越敢主动开口", "affinity", 0.65
        )
        assert belief is not None
        question = service.add_curiosity("猫为什么喜欢纸箱", "动物")
        assert question is not None
        query = service.next_curiosity_query()
        assert query is not None and query.template == CURIOSITY_TEMPLATE
        assert query.text == "猫为什么喜欢纸箱"
        assert service.mark_curiosity_explored(query) is True
        assert built.store.selfhood.next_open_curiosity() is None
        context = service.life_context()
        assert context.beliefs and context.beliefs[0].statement == "我越来越敢主动开口"
        assert context.affect.label
        assert "长期项目" in context.prompt_block()
        assert "我对自己的一些看法" in context.prompt_block()
    finally:
        built.store.close()


def test_relationship_memory_extraction_dedupes_and_supersedes(
    tmp_path: Path,
) -> None:
    assert extract_relationship_memory("我喜欢什么？") is None
    assert extract_relationship_memory("我喜欢喝乌龙茶。") is not None
    assert extract_relationship_memory("我不喜欢喝乌龙茶") is not None
    assert extract_relationship_memory("我叫小林") is not None
    assert extract_relationship_memory("记住：我周六通常有空") is not None
    assert extract_relationship_memory("今天天气不错") is None

    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        memory = MemoryService(built.state, built.store.memory, clock=clock)
        messages = [
            ChatMessage(
                id=1,
                role=MessageRole.USER,
                kind=MessageKind.CHAT,
                content="我喜欢喝乌龙茶。",
                created_at=clock.now,
            ),
            ChatMessage(
                id=2,
                role=MessageRole.USER,
                kind=MessageKind.CHAT,
                content="我喜欢什么？",
                created_at=clock.now,
            ),
            ChatMessage(
                id=3,
                role=MessageRole.USER,
                kind=MessageKind.CHAT,
                content="我叫小林",
                created_at=clock.now,
            ),
            ChatMessage(
                id=4,
                role=MessageRole.USER,
                kind=MessageKind.CHAT,
                content="记住：我周六通常有空",
                created_at=clock.now,
            ),
        ]
        service = SelfhoodService(
            built.store.selfhood,
            built.state,
            memory=memory,
            dialogue_provider=lambda _limit: tuple(messages),
            clock=clock,
            seed_projects=True,
        )
        service.start()
        assert service.sync_relationship_memories() == 3
        assert service.sync_relationship_memories() == 0
        active = memory.list_memories(status=MemoryStatus.ACTIVE, limit=50)
        contents = {item.content for item in active}
        assert "用户喜欢喝乌龙茶" in contents
        assert "用户叫小林" in contents
        assert "用户希望我记得：我周六通常有空" in contents
        assert all(item.source_detail == "对话里记住的" for item in active)
        context = service.life_context()
        assert any("乌龙茶" in line for line in context.relationship_memories)

        messages.append(
            ChatMessage(
                id=5,
                role=MessageRole.USER,
                kind=MessageKind.CHAT,
                content="我不喜欢喝乌龙茶",
                created_at=clock.now,
            )
        )
        assert service.sync_relationship_memories() == 1
        active = memory.list_memories(status=MemoryStatus.ACTIVE, limit=50)
        contents = {item.content for item in active}
        assert "用户不喜欢喝乌龙茶" in contents
        assert "用户喜欢喝乌龙茶" not in contents
    finally:
        built.store.close()


def test_daily_chapter_uses_yesterday_events_and_citations(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        today = clock.now.astimezone().date()
        yesterday = today - timedelta(days=1)
        clock.now = clock.now - timedelta(days=1)
        first = built.state.record_event(
            "chat_user_message", "你说：今天想聊聊猫", {"source": "chat"}
        )
        second = built.state.record_event(
            "web_read",
            "自己上网翻了翻「少数派」，看到「猫为什么喜欢纸箱」",
            {"source": "少数派", "title": "猫为什么喜欢纸箱"},
        )
        third = built.state.record_event(
            "goal_completed", "完成了目标：给猫画一张小像", {"goal_id": 3}
        )
        clock.now = clock.now + timedelta(days=1)
        service = SelfhoodService(
            built.store.selfhood,
            built.state,
            clock=clock,
            seed_projects=True,
        )
        service.start()
        chapter = service.maybe_write_chapter()
        assert chapter is not None and chapter.day == yesterday
        assert set(chapter.citations) <= {first.id, second.id, third.id}
        assert chapter.citations
        assert "和你聊了 1 次" in chapter.summary
        assert "完成了 1 个小目标" in chapter.summary
        assert service.maybe_write_chapter() is None
        assert len(built.store.selfhood.latest_chapters(5)) == 1
        assert service.life_context().latest_chapter == chapter
        assert any(
            entry.kind == "life_chapter_written"
            for entry in built.state.recent_history(10)
        )
    finally:
        built.store.close()


def test_solitude_claim_apply_and_curiosity_search_chain(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        service = SelfhoodService(
            built.store.selfhood,
            built.state,
            clock=clock,
            seed_projects=False,
        )
        service.start()
        assert service.active_project() is None
        assert service.claim_solitude(max_per_day=3, cooldown_minutes=180) is True
        assert service.claim_solitude(max_per_day=3, cooldown_minutes=180) is False
        result = SimpleNamespace(
            thought="今天想弄明白猫为什么总爱钻进纸箱。",
            open_question="狭小的地方为什么让它安心？",
            mood_note="安静",
            belief={
                "statement": "我好像越来越愿意慢慢弄懂一件事",
                "axis": "curiosity",
                "confidence": 0.65,
            },
            project={
                "title": "弄懂猫的小习惯",
                "description": "从纸箱开始，慢慢观察猫为什么喜欢狭小的地方",
                "why": "想更懂身边的动物",
                "milestones": ["查一查猫的躲藏习惯", "观察一次纸箱", "记下自己的发现"],
            },
            curiosity={"question": "猫为什么喜欢纸箱", "topic": "动物"},
        )
        summary = service.apply_solitude(result)
        assert summary["thought"] == result.thought
        assert summary["belief_id"] > 0
        assert summary["project_id"] > 0
        assert summary["question_id"] > 0
        project = service.active_project()
        assert project is not None and project.origin == "model"
        context = service.life_context()
        assert context.last_thought == result.thought
        assert context.open_question == result.open_question
        assert context.open_questions[0].question == "猫为什么喜欢纸箱"
        assert any(
            entry.kind == "solitude_thought"
            for entry in built.state.recent_history(20)
        )
        clock.advance(181 * 60)
        assert service.claim_solitude(max_per_day=3, cooldown_minutes=180) is True
        clock.advance(181 * 60)
        assert service.claim_solitude(max_per_day=3, cooldown_minutes=180) is True
        clock.advance(181 * 60)
        assert service.claim_solitude(max_per_day=3, cooldown_minutes=180) is False

        class _Fetcher:
            def __init__(self) -> None:
                self.queries: list[SearchQuery] = []

            async def search(self, query: SearchQuery) -> tuple[FeedItem, ...]:
                self.queries.append(query)
                return (FeedItem(title="猫为什么喜欢纸箱", summary="狭小空间带来安全感。"),)

        used: list[SearchQuery] = []
        fetcher = _Fetcher()
        search = WebSearchService(
            built.state,
            SearchConfig(enabled=True, topics=("动物",), cooldown_minutes=60),
            clock=clock,
            fetcher=fetcher,
            curiosity_provider=service.next_curiosity_query,
            curiosity_used=lambda query: (
                used.append(query),
                service.mark_curiosity_explored(query),
            ),
        )
        reading = asyncio.run(search.maybe_search())
        assert reading is not None and reading.template == CURIOSITY_TEMPLATE
        assert fetcher.queries[0].text == "猫为什么喜欢纸箱"
        assert used and used[0].template == CURIOSITY_TEMPLATE
        assert built.store.selfhood.next_open_curiosity() is None
        assert any(
            entry.kind == "curiosity_explored"
            for entry in built.state.recent_history(20)
        )
    finally:
        built.store.close()


def test_curiosity_query_rejects_urls_and_core_affect_changes_web_desire() -> None:
    query = make_curiosity_query("猫为什么喜欢纸箱", "动物")
    assert query.template == CURIOSITY_TEMPLATE
    with pytest.raises(ValueError):
        make_curiosity_query("https://example.com/secret", "动物")
    with pytest.raises(ValueError):
        make_curiosity_query("猫" * 61, "动物")

    clock = FakeClock()
    state = InternalState(
        activity=Activity.HAPPY,
        energy=80.0,
        curiosity=70.0,
        focus=50.0,
        social=60.0,
        updated_at=clock.now,
    )
    bright = CoreAffect(valence=0.6, arousal=0.6, security=0.8, updated_at=clock.now)
    low = CoreAffect(valence=-0.6, arousal=0.4, security=0.2, updated_at=clock.now)
    assert web_desire(state, bright) > web_desire(state) > web_desire(state, low)
    class _AlwaysGo:
        def random(self) -> float:
            return 0.0

        def uniform(self, low: float, high: float) -> float:
            return high

    gate = WebMoodGate(
        lambda: state,
        clock=clock,
        rng=_AlwaysGo(),
        affect_provider=lambda: bright,
    )
    assert gate.allows("search") is True


def test_goal_wish_project_id_roundtrip_parse_and_autonomy_event(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        saved = built.store.save_goal_wish(
            GoalWish(
                id=0,
                title="为发现本挑一个问题",
                description="从最近好奇的事里挑一个开始。",
                template="custom",
                reason="想推进自己的长期项目",
                created_at=clock.now,
                plan=((Behavior.OBSERVE, "先看看周围"), (Behavior.STUDY, "查一点资料")),
                project_id=7,
            )
        )
        assert saved.project_id == 7
        assert built.store.latest_goal_wish().project_id == 7

        raw = json.dumps(
            {
                "goals": [
                    {
                        "title": "为发现本挑一个问题",
                        "description": "从最近好奇的事里挑一个开始。",
                        "reason": "想推进自己的长期项目",
                        "project_id": 7,
                        "steps": [
                            {"behavior": "observe", "title": "先看看周围"},
                            {"behavior": "study", "title": "查一点资料"},
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        )
        allowed = parse_goal_ideas(raw, now=clock.now, allowed_project_ids=(7,))
        assert allowed and allowed[0].project_id == 7
        disallowed = parse_goal_ideas(raw, now=clock.now, allowed_project_ids=(8,))
        assert disallowed and disallowed[0].project_id == 0
    finally:
        built.store.close()

    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "autonomy.db")
    try:
        state = PetStateService(store, clock=clock)
        state.start()
        store.save_goal_wish(
            GoalWish(
                id=0,
                title="为发现本挑一个问题",
                description="从最近好奇的事里挑一个开始。",
                template="custom",
                reason="想推进自己的长期项目",
                created_at=clock.now,
                plan=((Behavior.OBSERVE, "先看看周围"), (Behavior.STUDY, "查一点资料")),
                project_id=7,
            )
        )
        engine = AutonomyService(
            state,
            store,
            clock=clock,
            rng=random.Random(9),
            config=FAST_CONFIG,
            wish_provider=store.latest_goal_wish,
        )
        engine.start()
        tick_for(engine, clock, 80)
        created = [
            entry for entry in state.recent_history(100) if entry.kind == "goal_created"
        ]
        completed = [
            entry for entry in state.recent_history(100) if entry.kind == "goal_completed"
        ]
        assert created and created[-1].metadata["project_id"] == 7
        assert completed and completed[-1].metadata["project_id"] == 7
    finally:
        store.close()
