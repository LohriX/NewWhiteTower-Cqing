"""自我连续性、主动社交邀请与气泡回应闭环。"""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from _helpers import START, FakeClock, boot_engine, make_world

from project_pet.application.runtime import PetRuntime
from project_pet.application.self_model import SelfModelService
from project_pet.application.social_bids import SocialBidController
from project_pet.autonomy.config import FAST_CONFIG
from project_pet.autonomy.service import AutonomyService
from project_pet.cognition.config import CognitionConfig
from project_pet.cognition.models import (
    ChatMessage,
    LLMRole,
    MessageKind,
    MessageRole,
    ProactiveState,
)
from project_pet.cognition.service import CognitionService
from project_pet.domain.models import SelfDay
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.lines import SOCIAL_BID_ACTIONS
from project_pet.presentation.pet_window import PetWindow
from project_pet.infrastructure.paths import default_pet_dir


def _service(store, state, *, autonomy=None, messages=(), clock=None) -> SelfModelService:
    return SelfModelService(
        state,
        autonomy,
        dialogue_provider=lambda _limit: tuple(messages),
        clock=clock or (lambda: START),
    )


def test_self_snapshot_uses_real_receipts_intents_and_yesterday(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock)
    engine = boot.engine
    assert engine is not None
    engine.tick(world=make_world(clock))
    assert engine.active is not None

    boot.state.record_event(
        "behavior_completed",
        "完成行为：观察四周",
        {"label": "观察四周", "reason": "想看看周围", "misstep": False},
    )
    boot.state.record_event(
        "behavior_misstep",
        "这次没做成：探索新角落",
        {"label": "探索新角落", "reason": "那边好像有点动静", "misstep": True},
    )
    boot.state.record_event("chat_user_message", "收到一条用户对话消息", {})
    boot.state.record_event("user_petted", "用户摸了摸我", {})
    boot.state.save_self_day(
        SelfDay(
            day=START.date() - timedelta(days=1),
            summary="昨天做成了一件事，去右下角转了转。",
            mood="calm",
        )
    )
    proactive = ChatMessage(
        id=1,
        role=MessageRole.ASSISTANT,
        kind=MessageKind.PROACTIVE,
        content="你刚才在忙什么？",
        # 在用户来找它之后才发出的主动消息，才是“还没回”的那一句。
        created_at=START + timedelta(minutes=1),
    )
    model = _service(boot.store, boot.state, autonomy=engine, messages=(proactive,))

    snapshot = model.snapshot(now=START + timedelta(minutes=5))

    assert snapshot.doing.startswith(engine.active.label)
    assert snapshot.receipts[0].label == "探索新角落"
    assert snapshot.receipts[0].outcome == "没做成"
    assert snapshot.receipts[1].reason == "想看看周围"
    assert "昨天做成了一件事" in (snapshot.yesterday or "")
    assert "你找我聊了 1 次" in snapshot.relationship
    assert "摸了我 1 下" in snapshot.relationship
    assert snapshot.open_question == "你刚才在忙什么？"
    block = snapshot.prompt_block()
    assert "【自我连续性" in block
    assert "没做成" in block and "想看看周围" in block
    assert "昨天的我" in block
    assert "你还没回" in block
    assert len(block) <= 900


def test_self_model_exposes_recent_user_line_for_inner_life(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    fresh = ChatMessage(
        id=1,
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="我在改一个很难的 bug。",
        created_at=START - timedelta(minutes=5),
    )
    model = _service(boot.store, boot.state, messages=(fresh,), clock=clock)
    assert model.recent_user_line() == "我在改一个很难的 bug。"

    stale = ChatMessage(
        id=2,
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="两个小时前说的话。",
        created_at=START - timedelta(hours=2),
    )
    old_model = _service(boot.store, boot.state, messages=(stale,), clock=clock)
    assert old_model.recent_user_line() is None
    boot.store.close()


def test_bubble_response_closes_the_open_question(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.record_event("bubble_action", "用户回应了气泡按钮：ack", {"key": "ack"})
    proactive = ChatMessage(
        id=1,
        role=MessageRole.ASSISTANT,
        kind=MessageKind.PROACTIVE,
        content="要不要歇一会儿？",
        created_at=START - timedelta(minutes=1),
    )
    model = _service(boot.store, boot.state, messages=(proactive,))
    assert model.snapshot(now=START).open_question is None
    boot.store.close()


def test_note_bubble_action_clears_awaiting_and_ignored_streak(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    service = CognitionService(
        boot.state,
        memory,
        None,
        boot.store.cognition,
        None,  # type: ignore[arg-type]
        config=CognitionConfig.disabled(),
        clock=clock,
    )
    boot.store.cognition.save_proactive_state(
        ProactiveState(
            awaiting_reply_since=START,
            ignored_streak=1,
            last_proactive_at=START,
        )
    )

    assert service.note_bubble_action("ack", now=START + timedelta(minutes=2)) is True
    state = boot.store.cognition.load_proactive_state()
    assert state.awaiting_reply_since is None
    assert state.ignored_streak == 0
    assert state.last_user_at == START + timedelta(minutes=2)
    assert service.note_bubble_action("unknown", now=START) is False
    boot.store.close()


def test_self_block_and_recent_dialogue_enter_prompts(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    boot.store.cognition.append_message(
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="我在改一个很难的 bug。",
        created_at=START - timedelta(minutes=10),
    )
    boot.store.cognition.append_message(
        role=MessageRole.ASSISTANT,
        kind=MessageKind.CHAT,
        content="听起来很费神，要不要先喝口水？",
        created_at=START - timedelta(minutes=9),
    )
    service = CognitionService(
        boot.state,
        memory,
        None,
        boot.store.cognition,
        None,  # type: ignore[arg-type]
        config=CognitionConfig.disabled(),
        clock=clock,
        self_narrative_provider=lambda: "【自我连续性】\n- 我刚才做成了观察四周。",
    )
    block = service._working_context_block("现在在做什么", clock.now)
    assert "【自我连续性】" in block and "做成了观察四周" in block

    prompt = service._proactive_prompt(clock.now)
    contents = [message.content for message in prompt]
    assert any("改一个很难的 bug" in content for content in contents)
    assert any("喝口水" in content for content in contents)
    assert "【自我连续性】" in contents[-1]
    boot.store.close()


def test_audio_and_media_context_enter_chat_prompt(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    service = CognitionService(
        boot.state,
        memory,
        None,
        boot.store.cognition,
        None,  # type: ignore[arg-type]
        config=CognitionConfig.disabled(),
        clock=clock,
        user_activity_provider=lambda: "正在看视频「猫和老鼠」",
        audio_provider=lambda: "系统正在出声（有明显节拍）",
    )
    block = service._working_context_block("你在看什么", clock.now)
    assert "正在看视频「猫和老鼠」" in block
    assert "它听到的声音：系统正在出声" in block
    boot.store.close()


def test_workshop_snapshot_enters_chat_prompt_with_room_and_works(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    workshop_text = (
        "【它自己的生活工坊（本机真实记录，不是角色扮演）】\n"
        "- 窗台：小窗；窗台小盆栽（一盆慢慢长高的绿植，叶子朝着光。）\n"
        "- 小诗《深海热泉》：在光照不到的地方，水压把时间压得很慢。"
    )
    service = CognitionService(
        boot.state,
        memory,
        None,
        boot.store.cognition,
        None,  # type: ignore[arg-type]
        config=CognitionConfig.disabled(),
        clock=clock,
        workshop_provider=lambda: workshop_text,
    )
    message = ChatMessage(
        id=7,
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="你窗台的小盆栽里是什么呀？",
        created_at=clock.now,
    )
    prompt = service._chat_prompt(message, clock.now)
    system = prompt[0].content
    assert "【它自己的生活工坊（本机真实记录，不是角色扮演）】" in system
    assert "窗台小盆栽（一盆慢慢长高的绿植，叶子朝着光。）" in system
    assert "小诗《深海热泉》" in system and "水压把时间压得很慢" in system
    assert len(system) <= 5200
    boot.store.close()


def test_social_bid_waits_for_social_need_presence_and_cooldown(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    controller = SocialBidController(boot.state, rng=random.Random(3), clock=clock)
    world = make_world(clock, idle=5.0)
    world_away = make_world(clock, idle=900.0)

    assert controller.offer(world=world, paused=False, visible=True, quiet=False) is None
    boot.state.apply_experience(social_delta=30.0)
    assert controller.offer(world=world_away, paused=False, visible=True, quiet=False) is None
    assert controller.offer(world=world, paused=True, visible=True, quiet=False) is None
    assert controller.offer(world=world, paused=False, visible=False, quiet=False) is None
    assert controller.offer(world=world, paused=False, visible=True, quiet=True) is None

    bid = controller.offer(world=world, paused=False, visible=True, quiet=False)
    assert bid is not None and bid.actions[0][0] == "talk"
    controller.mark(bid)
    assert controller.offer(world=world, paused=False, visible=True, quiet=False) is None
    clock.advance(26 * 60)
    assert controller.offer(world=world, paused=False, visible=True, quiet=False) is not None
    boot.store.close()


def test_social_bid_daily_limit_is_persisted_in_events(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.apply_experience(social_delta=30.0)
    controller = SocialBidController(boot.state, rng=random.Random(4), clock=clock)
    world = make_world(clock, idle=5.0)
    for _ in range(3):
        bid = controller.offer(world=world, paused=False, visible=True, quiet=False)
        assert bid is not None
        controller.mark(bid)
        clock.advance(26 * 60)
    assert controller.offer(world=world, paused=False, visible=True, quiet=False) is None
    restarted = SocialBidController(boot.state, rng=random.Random(4), clock=clock)
    assert restarted.offer(world=world, paused=False, visible=True, quiet=False) is None
    boot.store.close()


def test_runtime_shows_social_bid_with_chat_button_and_remembers_it(
    tmp_path: Path, qapp: QApplication
) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    autonomy = AutonomyService(boot.state, boot.store, clock=clock, config=FAST_CONFIG)
    autonomy.start()
    boot.state.apply_experience(social_delta=30.0)
    runtime = PetRuntime(qapp, window, boot.state, None, autonomy=autonomy)
    try:
        runtime._last_speak_at = 0.0
        world = make_world(clock, idle=5.0)
        assert runtime._maybe_social_bid(world) is True
        assert window.bubble.actions == SOCIAL_BID_ACTIONS
        assert any(entry.kind == "social_bid" for entry in boot.state.recent_history(20))
        assert runtime._maybe_social_bid(world) is False

        opened: list[bool] = []
        runtime.open_chat = lambda: opened.append(True) or None  # type: ignore[method-assign]
        runtime._on_bubble_action("talk")
        assert opened == [True]
        assert any(entry.kind == "bubble_action" for entry in boot.state.recent_history(20))
    finally:
        window.close()
        boot.store.close()
