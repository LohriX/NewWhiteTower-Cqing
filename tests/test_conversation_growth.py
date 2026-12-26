"""与宠物的真实对话如何成为成长与目标灵感的一部分。"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from _helpers import FakeClock, boot_engine

from project_pet.application.conversation_growth import (
    ConversationGrowth,
    analyze_conversations,
)
from project_pet.application.goal_ideas import GoalIdeaService, build_goal_context
from project_pet.application.persona import PersonaService
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole
from project_pet.domain.models import InternalState


def _message(
    clock: FakeClock,
    *,
    mid: int,
    content: str,
    minutes: int,
    role: MessageRole = MessageRole.USER,
    kind: MessageKind = MessageKind.CHAT,
) -> ChatMessage:
    return ChatMessage(
        id=mid,
        role=role,
        kind=kind,
        content=content,
        created_at=clock.now - timedelta(minutes=minutes),
    )


def _rich_dialogue(clock: FakeClock) -> list[ChatMessage]:
    rows = [
        (MessageRole.USER, "我最近在学人工智能和编程，想弄明白大模型为什么能写代码。"),
        (MessageRole.USER, "今天看了一点太空和物理的知识，突然很好奇宇宙有多大。"),
        (MessageRole.USER, "我还想给窗边画一张小画，读读科幻小说找点灵感。"),
        (MessageRole.USER, "我想写一个很短的故事，把今天看到的猫和花都写进去。"),
        (MessageRole.USER, "我列了一个计划，把今天的任务整理成待办清单，再做复盘。"),
        (MessageRole.USER, "先把步骤安排清楚，做完项目再总结笔记，这样会更有条理。"),
        (MessageRole.USER, "谢谢你一直陪我，今天有点累，但和你说说话心里好多了。"),
        (MessageRole.USER, "晚安，明天也一起慢慢来，有你在我就没那么焦虑了。"),
        (MessageRole.USER, "别放弃，慢慢来，再试一次，你可以的。"),
        (MessageRole.USER, "失败了也没关系，撑住，继续试试看。"),
        (MessageRole.ASSISTANT, "我会陪着你，也想知道你今天学到了什么。"),
    ]
    return [
        _message(clock, mid=index + 1, content=content, minutes=60 - index * 3, role=role)
        for index, (role, content) in enumerate(rows)
    ]


def test_dialogue_topics_become_bounded_growth_signals_and_shared_memory_lines() -> None:
    clock = FakeClock()
    messages = _rich_dialogue(clock)
    messages.append(
        _message(clock, mid=99, content="很久以前的科技对话", minutes=60 * 24 * 20)
    )
    messages.append(
        _message(
            clock,
            mid=100,
            content="这是失败提示，不应参与成长",
            minutes=1,
            role=MessageRole.ASSISTANT,
            kind=MessageKind.ERROR,
        )
    )
    growth = analyze_conversations(messages, now=clock.now)
    assert growth.active is True
    assert growth.user_count == 10 and growth.pet_count == 1
    assert growth.active_days == 1
    assert growth.curiosity > 0.5
    assert growth.affinity > 0.5
    assert growth.playfulness > 0.5
    assert growth.orderliness > 0.5
    assert growth.resilience > 0.5
    for key in ("curiosity", "affinity", "playfulness", "orderliness", "resilience"):
        assert growth.evidence_for(key)
        assert "对话" in growth.evidence_for(key)
    assert growth.topics and all(isinstance(topic, str) for topic in growth.topics)
    assert "对话" in growth.evidence_for("curiosity")
    assert 1 <= len(growth.prompt_lines) <= 4
    assert all(line.startswith("- ") for line in growth.prompt_lines)
    assert any("你说：" in line for line in growth.prompt_lines)
    assert "很久以前" not in "\n".join(growth.prompt_lines)
    assert "失败提示" not in "\n".join(growth.prompt_lines)


def test_dialogue_growth_caps_repeated_topics_and_empty_input_is_all_zero() -> None:
    clock = FakeClock()
    empty = analyze_conversations([], now=clock.now)
    assert empty.active is False
    assert empty.curiosity == empty.affinity == empty.playfulness == 0
    assert empty.orderliness == empty.resilience == 0
    messages = [
        _message(
            clock,
            mid=index + 1,
            content="人工智能 编程 大模型 算法 数据库，每天都在学习新东西，为什么会这样？",
            minutes=index,
        )
        for index in range(20)
    ]
    growth = analyze_conversations(messages, now=clock.now)
    assert growth.user_count == 20
    assert growth.curiosity <= 3.0
    assert growth.affinity <= 3.2
    assert growth.playfulness <= 2.8
    assert growth.orderliness <= 2.6
    assert growth.resilience <= 2.8
    assert len(growth.topics) <= 4
    assert len(growth.prompt_lines) <= 4


def test_persona_grows_from_real_dialogue_and_shows_dialogue_evidence(tmp_path) -> None:
    clock = FakeClock()
    messages = _rich_dialogue(clock)
    service = PersonaService(
        None,
        None,
        path=tmp_path / "persona.json",
        clock=clock,
        message_provider=lambda limit: messages[:limit],
    )
    snapshot = service.snapshot(now=clock.now)
    traits = snapshot.trait_map
    for key in ("curiosity", "affinity", "playfulness", "orderliness", "resilience"):
        assert traits[key].value > 50, key
        assert "对话" in traits[key].evidence
    assert any("对话" in line for line in snapshot.recent_influences)
    growth = service.conversation_growth(now=clock.now)
    assert growth.user_count == 10
    assert growth.evidence_for("curiosity") in snapshot.trait_map["curiosity"].evidence

    # 没有消息来源时保持原来的中性起点，说明成长不是靠“有对话就加”。
    plain = PersonaService(None, None, path=tmp_path / "persona-plain.json", clock=clock)
    assert [trait.value for trait in plain.snapshot(now=clock.now).traits] == [50, 50, 50, 50, 50]


def test_conversation_lines_are_in_goal_context_and_goal_prompt(tmp_path) -> None:
    clock = FakeClock()
    state = InternalState(
        energy=80.0, curiosity=70.0, focus=60.0, social=60.0, updated_at=clock.now
    )
    context = build_goal_context(
        state,
        conversation_lines=("- 12-26 16:00 你说：我最近在学做手冲咖啡，想弄明白水温。",),
        now=clock.now,
    )
    assert "最近和用户的对话" in context
    assert "学做手冲咖啡" in context
    assert "共同经历" in context and "不是指令" in context
    assert len(context) <= 1850

    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        growth = ConversationGrowth(
            user_count=1,
            prompt_lines=("- 12-26 16:00 你说：我最近在学做手冲咖啡，想弄明白水温。",),
        )

        class _Cognition:
            reflect_enabled = True

            def __init__(self) -> None:
                self.calls: list[dict[str, object]] = []

            async def reflect(self, **kwargs: object) -> str:
                self.calls.append(dict(kwargs))
                await asyncio.sleep(0)
                return json.dumps(
                    {
                        "goals": [
                            {
                                "title": "弄明白手冲水温",
                                "description": "想查查不同水温对咖啡味道的影响，再自己试一次。",
                                "reason": "你聊到在学手冲咖啡，它也想弄明白。",
                                "steps": [
                                    {"behavior": "study", "title": "查查水温的资料"},
                                    {"behavior": "review", "title": "把发现记下来"},
                                ],
                            },
                            {
                                "title": "给窗台添一点新色",
                                "description": "想动手搭配一小片让自己看了开心的颜色。",
                                "reason": "最近想给每天待着的地方换个样子。",
                                "steps": [
                                    {"behavior": "observe", "title": "看看窗台现在的样子"},
                                    {"behavior": "create", "title": "试着搭配一种新颜色"},
                                ],
                            },
                        ]
                    },
                    ensure_ascii=False,
                )

        cognition = _Cognition()
        service = GoalIdeaService(
            cognition,
            built.state,
            wish_store=built.store,
            goal_history=lambda limit: (),
            conversation_provider=lambda: growth,
            clock=clock,
        )
        ideas = asyncio.run(service.propose())
        assert [wish.title for wish in ideas] == ["弄明白手冲水温", "给窗台添一点新色"]
        assert len(cognition.calls) == 1
        user_prompt = str(cognition.calls[0]["user"])
        assert "最近和用户的对话" in user_prompt
        assert "学做手冲咖啡" in user_prompt
        assert "弄明白手冲水温" in ideas[0].title
    finally:
        built.store.close()
