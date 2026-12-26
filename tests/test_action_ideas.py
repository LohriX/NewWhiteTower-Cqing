"""模型行动念头：严格解析、上下文、冷却消费、自主候选合并与观察窗显示。"""

from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from _helpers import FakeClock, boot_engine, make_world

from project_pet.application.action_ideas import (
    ACTION_SYSTEM_PROMPT,
    ActionIdeaService,
    build_action_context,
    parse_action_ideas,
)
from project_pet.application.action_scope import is_desktop_feasible
from project_pet.application.inspector import InspectorService
from project_pet.application.runtime import PetRuntime
from project_pet.autonomy.behaviors import Candidate
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.models import ActionIdea, Behavior
from project_pet.autonomy.service import AutonomyService
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow


def _payload() -> dict[str, object]:
    return {
        "actions": [
            {
                "label": "琢磨猫为什么爱纸箱",
                "behavior": "study",
                "reason": "刚看到一篇关于猫和纸箱的文章。",
                "confidence": 0.9,
            },
            {
                "label": "编一个颜色搭配的小故事",
                "behavior": "create",
                "reason": "想给脑子里添一点新点子。",
                "confidence": 0.8,
            },
            {
                "label": "整理一下自己的小窝",
                "behavior": "tidy",
                "reason": "看到自己的小窝有点乱，想收拾清爽。",
                "confidence": 0.7,
            },
            {
                "label": "重复的研究",
                "behavior": "study",
                "reason": "这个行为重复了，应该被丢弃。",
                "confidence": 0.5,
            },
            {
                "label": "飞出去看看",
                "behavior": "fly",
                "reason": "未知行为必须被丢弃。",
                "confidence": 0.9,
            },
        ]
    }


def _raw(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False)


class _FakeCognition:
    reflect_enabled = True

    def __init__(self, response: str | None) -> None:
        self.response = response
        self.calls: list[dict[str, object]] = []

    async def reflect(self, **kwargs: object) -> str | None:
        self.calls.append(kwargs)
        return self.response


def test_parse_action_ideas_is_strict_and_deduplicates() -> None:
    clock = FakeClock()
    ideas = parse_action_ideas(_raw(_payload()), now=clock.now)
    assert [idea.label for idea in ideas] == [
        "琢磨猫为什么爱纸箱",
        "编一个颜色搭配的小故事",
        "整理一下自己的小窝",
    ]
    assert [idea.behavior for idea in ideas] == [
        Behavior.STUDY,
        Behavior.CREATE,
        Behavior.TIDY,
    ]
    assert all(idea.created_at == clock.now for idea in ideas)
    assert parse_action_ideas("not json", now=clock.now) == ()
    assert parse_action_ideas('{"actions": []}', now=clock.now) == ()

    recent = parse_action_ideas(
        _raw(_payload()),
        now=clock.now,
        recent_labels=("编一个颜色搭配的小故事",),
    )
    assert [idea.label for idea in recent] == ["琢磨猫为什么爱纸箱", "整理一下自己的小窝"]

    one_valid = {"actions": [_payload()["actions"][0]]}  # type: ignore[index]
    assert parse_action_ideas(_raw(one_valid), now=clock.now) == ()


def test_action_ideas_reject_unrealistic_physical_actions() -> None:
    clock = FakeClock()
    payload = {
        "actions": [
            {
                "label": "去窗边看看新长出来的叶子",
                "behavior": "explore",
                "reason": "想看看那盆植物今天有没有变化。",
                "confidence": 0.9,
            },
            {
                "label": "喝一口水再继续",
                "behavior": "rest",
                "reason": "有点渴了想补充点水分。",
                "confidence": 0.8,
            },
            {
                "label": "打开浏览器查资料",
                "behavior": "study",
                "reason": "想马上上网搜索一下。",
                "confidence": 0.8,
            },
            {
                "label": "琢磨猫为什么爱纸箱",
                "behavior": "study",
                "reason": "刚看到一篇关于猫和纸箱的文章。",
                "confidence": 0.9,
            },
            {
                "label": "在屏幕里走到右边角落",
                "behavior": "explore",
                "reason": "想换个位置看看屏幕右边有什么。",
                "confidence": 0.8,
            },
        ]
    }
    ideas = parse_action_ideas(_raw(payload), now=clock.now)
    assert [idea.label for idea in ideas] == [
        "琢磨猫为什么爱纸箱",
        "在屏幕里走到右边角落",
    ]
    assert not is_desktop_feasible("去窗边看看新长出来的叶子")
    assert not is_desktop_feasible("整理一下桌面")
    assert is_desktop_feasible("整理一下自己的小窝")
    assert "不能离开屏幕" in ACTION_SYSTEM_PROMPT
    assert "不能碰现实物品" in ACTION_SYSTEM_PROMPT


def test_action_ideas_allow_builtin_web_search_but_not_browser_control() -> None:
    clock = FakeClock()
    payload = {
        "actions": [
            {
                "label": "上网查查猫为什么爱纸箱",
                "behavior": "web_search",
                "reason": "想弄明白猫为什么总爱钻进纸箱。",
                "confidence": 0.9,
            },
            {
                "label": "打开浏览器查资料",
                "behavior": "web_search",
                "reason": "想马上上网搜索一下。",
                "confidence": 0.8,
            },
            {
                "label": "在屏幕里走到右边角落",
                "behavior": "explore",
                "reason": "想换个位置看看屏幕右边有什么。",
                "confidence": 0.8,
            },
        ]
    }
    ideas = parse_action_ideas(_raw(payload), now=clock.now)
    assert [idea.label for idea in ideas] == [
        "上网查查猫为什么爱纸箱",
        "在屏幕里走到右边角落",
    ]
    assert ideas[0].behavior is Behavior.WEB_SEARCH
    assert is_desktop_feasible("上网查资料")
    assert is_desktop_feasible("搜一搜猫为什么爱纸箱")
    assert not is_desktop_feasible("打开浏览器查资料")
    assert "web_search" in ACTION_SYSTEM_PROMPT
    assert "不打开真实浏览器" in ACTION_SYSTEM_PROMPT


def test_runtime_triggers_builtin_search_once_per_web_search_behavior() -> None:
    clock = FakeClock()

    class _FakeWebAutonomy:
        def __init__(self) -> None:
            self.calls = 0

        def request_search(self) -> bool:
            self.calls += 1
            return True

    fake = SimpleNamespace(
        autonomy=SimpleNamespace(
            active=SimpleNamespace(
                behavior=Behavior.WEB_SEARCH,
                started_at=clock.now,
            )
        ),
        web_autonomy=_FakeWebAutonomy(),
        _web_search_started_at=None,
        _refresh_inspector=lambda: None,
    )
    PetRuntime._maybe_run_chosen_web_search(fake)
    PetRuntime._maybe_run_chosen_web_search(fake)
    assert fake.web_autonomy.calls == 1
    fake.autonomy.active = None
    PetRuntime._maybe_run_chosen_web_search(fake)
    assert fake._web_search_started_at is None


def test_autonomy_merges_web_search_idea_into_candidate(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        idea = ActionIdea(
            label="上网查查猫为什么爱纸箱",
            behavior=Behavior.WEB_SEARCH,
            reason="想弄明白猫为什么总爱钻进纸箱。",
            confidence=0.9,
            created_at=clock.now,
        )
        engine = AutonomyService(
            built.state,
            built.store,
            clock=clock,
            rng=random.Random(42),
            config=FAST_CONFIG,
            action_idea_provider=lambda: (idea,),
        )
        candidate = Candidate(
            behavior=Behavior.WEB_SEARCH,
            score=0.2,
            components={"idea": 0.0, "total": 0.2},
        )
        merged = engine._merge_action_ideas((candidate,), clock.now)
        assert len(merged) == 1
        assert merged[0].behavior is Behavior.WEB_SEARCH
        assert merged[0].label == "上网查查猫为什么爱纸箱"
        assert merged[0].source == "llm"
        assert merged[0].components["idea"] == pytest.approx(0.15)
        assert merged[0].score == pytest.approx(0.35)
    finally:
        built.store.close()


def test_action_context_includes_state_goal_and_recent_labels(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        built.state.record_event(
            "web_read",
            "自己上网翻了翻「少数派」，看到「猫为什么喜欢纸箱」",
            {
                "source": "少数派",
                "title": "猫为什么喜欢纸箱",
                "summary": "猫喜欢狭小空间带来的安全感。",
            },
        )
        goal = SimpleNamespace(
            title="弄明白植物怎么长得更好",
            next_step=SimpleNamespace(title="查查光照需求"),
        )
        context = build_action_context(
            built.state.current,
            recent_events=built.state.recent_events_by_kinds(("web_read",), limit=6),
            recent_labels=("整理一下自己的小窝", "编一个颜色搭配的小故事"),
            persona="好奇、慢热但心软。" * 30,
            life_block="【此刻的自我】情绪底色「平静」",
            active_goal=goal,
            conversation_lines=("用户说：今天读了一篇讲植物向光生长的文章。",),
            now=clock.now,
        )
        assert "猫为什么喜欢纸箱" in context
        assert "查查光照需求" in context
        assert "整理一下自己的小窝" in context
        assert "共同经历" in context
        assert len(context) <= 1500
        with pytest.raises(ValueError):
            build_action_context(
                built.state.current,
                now=clock.now.replace(tzinfo=None),
            )
    finally:
        built.store.close()


def test_action_idea_service_cools_down_consumes_and_degrades(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        cognition = _FakeCognition(_raw(_payload()))
        service = ActionIdeaService(
            cognition,
            built.state,
            clock=clock,
            persona_provider=lambda: "好奇、慢热。",
            life_context_provider=lambda: SimpleNamespace(
                prompt_block=lambda: "【此刻的自我】情绪底色「平静」"
            ),
            active_goal_provider=lambda: None,
        )
        assert service.enabled
        assert service.claim_due() is True
        assert service.claim_due() is False
        ideas = asyncio.run(service.propose())
        assert len(ideas) == 3
        assert service.current_ideas() == ideas
        assert any(entry.kind == "action_ideas" for entry in built.state.recent_history(10))

        service.mark_used("琢磨猫为什么爱纸箱")
        assert [idea.label for idea in service.current_ideas()] == [
            "编一个颜色搭配的小故事",
            "整理一下自己的小窝",
        ]
        assert service.claim_due() is False
        clock.advance(46 * 60)
        assert service.current_ideas() == ()
        assert service.claim_due() is True

        bad = ActionIdeaService(_FakeCognition("not json"), built.state, clock=clock)
        assert asyncio.run(bad.propose()) == ()
        assert bad.current_ideas() == ()

        class _Disabled:
            reflect_enabled = False

        assert not ActionIdeaService(_Disabled(), built.state, clock=clock).enabled
    finally:
        built.store.close()


def test_autonomy_merges_model_ideas_and_inspector_shows_them(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        ideas = (
            ActionIdea(
                label="在屏幕里走到右边角落",
                behavior=Behavior.EXPLORE,
                reason="想换个位置看看屏幕右边有什么。",
                confidence=1.0,
                created_at=clock.now,
            ),
            ActionIdea(
                label="看看屏幕右边的新动静",
                behavior=Behavior.OBSERVE,
                reason="想安静地留意屏幕上的小变化。",
                confidence=0.9,
                created_at=clock.now,
            ),
        )
        used: list[str] = []
        engine = AutonomyService(
            built.state,
            built.store,
            clock=clock,
            rng=random.Random(42),
            config=FAST_CONFIG,
            action_idea_provider=lambda: ideas,
            action_idea_used=used.append,
        )
        engine.start()
        engine.tick(world=make_world(clock))
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "behavior_started"
        )
        assert event.metadata["behavior"] == "observe"
        assert event.metadata["label"] == "看看屏幕右边的新动静"
        assert event.metadata["components"]["idea"] == pytest.approx(0.15)
        assert used == ["看看屏幕右边的新动静"]
        assert any(
            alt["label"] == "在屏幕里走到右边角落" and alt["source"] == "llm"
            for alt in event.metadata["alternatives"]
        )

        snapshot = InspectorService(built.state, engine, clock=clock).snapshot()
        assert snapshot.decision is not None
        assert snapshot.decision.label == "看看屏幕右边的新动静"
        assert any(
            alt.label == "在屏幕里走到右边角落"
            for alt in snapshot.decision.alternatives
        )
    finally:
        built.store.close()


def test_autonomy_falls_back_when_action_idea_provider_fails(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        def _broken() -> tuple[ActionIdea, ...]:
            raise RuntimeError("model unavailable")

        engine = AutonomyService(
            built.state,
            built.store,
            clock=clock,
            rng=random.Random(42),
            config=FAST_CONFIG,
            action_idea_provider=_broken,
        )
        engine.start()
        engine.tick(world=make_world(clock))
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "behavior_started"
        )
        assert event.metadata["label"] == "观察四周"
        assert event.metadata["components"]["idea"] == 0.0
    finally:
        built.store.close()


def test_runtime_wires_action_ideas_into_autonomy_and_self_life(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    engine = AutonomyService(
        state,
        store,
        clock=clock,
        rng=random.Random(42),
        config=FAST_CONFIG,
    )
    engine.start()
    cognition = _FakeCognition(_raw(_payload()))
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir),
        asset_dir,
        initial_state=state.current.activity.value,
    )
    runtime = PetRuntime(
        qapp,
        window,
        state,
        autonomy=engine,
        cognition=cognition,
        wish_store=store,
        heartbeat_log_every=100,
        health_log_every=100,
    )
    try:
        assert runtime.action_ideas is not None
        assert runtime.self_life.action_ideas is runtime.action_ideas
        ideas = asyncio.run(runtime.action_ideas.propose())
        assert len(ideas) == 3
        assert engine._action_idea_provider() == ideas
        engine.tick(world=make_world(clock))
        event = next(
            entry for entry in state.recent_history(20) if entry.kind == "behavior_started"
        )
        assert any(
            alt.get("label") in {idea.label for idea in ideas}
            for alt in event.metadata["alternatives"]
        )
    finally:
        runtime.motion.stop()
        window.close()
        store.close()
