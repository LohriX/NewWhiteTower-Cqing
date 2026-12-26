"""独处思考：严格 JSON 解析、低频调用与失败时的本地项目兜底。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from _helpers import FakeClock, boot_engine

from project_pet.application.solitude import (
    SOLITUDE_SYSTEM_PROMPT,
    SolitudeThinker,
    parse_solitude,
)
from project_pet.selfhood.service import SelfhoodService


def _payload(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "thought": "今天想弄明白猫为什么总爱钻进纸箱。",
        "open_question": "狭小的地方为什么让它安心？",
        "mood_note": "安静",
        "belief": {
            "statement": "我好像越来越愿意慢慢弄懂一件事",
            "axis": "curiosity",
            "confidence": 0.65,
        },
        "project": {
            "title": "弄懂猫的小习惯",
            "description": "从纸箱开始，慢慢观察猫为什么喜欢狭小的地方",
            "why": "想更懂身边的动物",
            "milestones": ["查一查猫的躲藏习惯", "观察一次纸箱", "记下自己的发现"],
        },
        "curiosity": {"question": "猫为什么喜欢纸箱", "topic": "动物"},
    }
    data.update(overrides)
    return data


def test_parse_solitude_accepts_bounded_fields_and_drops_unsafe_ones() -> None:
    parsed = parse_solitude(json.dumps(_payload(), ensure_ascii=False))
    assert parsed is not None and parsed.has_content
    assert parsed.thought == "今天想弄明白猫为什么总爱钻进纸箱。"
    assert parsed.belief is not None and parsed.belief["axis"] == "curiosity"
    assert parsed.project is not None and len(parsed.project["milestones"]) == 3
    assert parsed.curiosity == {"question": "猫为什么喜欢纸箱", "topic": "动物"}

    unsafe = parse_solitude(
        json.dumps(
            _payload(
                thought="<script>alert(1)</script>",
                belief={
                    "statement": "这不是以我开头的看法",
                    "axis": "curiosity",
                    "confidence": 0.65,
                },
                project={
                    "title": "坏项目",
                    "description": "这个项目的里程碑重复了",
                    "why": "",
                    "milestones": ["重复的一步", "重复的一步"],
                },
                curiosity={"question": "https://example.com", "topic": "动物"},
            ),
            ensure_ascii=False,
        )
    )
    assert unsafe is not None
    assert unsafe.thought is None
    assert unsafe.belief is None
    assert unsafe.project is None
    assert unsafe.curiosity is None
    assert unsafe.open_question == "狭小的地方为什么让它安心？"

    assert parse_solitude("not json") is None
    assert parse_solitude('{"thought": null, "open_question": null}') is None
    assert parse_solitude(json.dumps(_payload(thought="短"), ensure_ascii=False)) is not None
    assert parse_solitude(json.dumps(_payload(thought="短"), ensure_ascii=False)).thought is None


class _FakeCognition:
    reflect_enabled = True

    def __init__(self, responses: list[str | None]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, object]] = []

    async def reflect(self, **kwargs: object) -> str | None:
        self.calls.append(dict(kwargs))
        await asyncio.sleep(0)
        return self._responses.pop(0) if self._responses else None


def test_solitude_thinker_claims_due_applies_result_and_respects_pace(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        selfhood = SelfhoodService(
            built.store.selfhood,
            built.state,
            clock=clock,
            seed_projects=False,
        )
        selfhood.start()
        cognition = _FakeCognition(
            [json.dumps(_payload(), ensure_ascii=False), None]
        )
        thinker = SolitudeThinker(cognition, selfhood)
        assert thinker.enabled
        assert thinker.claim_due() is True
        assert thinker.claim_due() is False
        result = asyncio.run(thinker.propose())
        assert result is not None and result.thought
        assert len(cognition.calls) == 1
        call = cognition.calls[0]
        assert call["system"] == SOLITUDE_SYSTEM_PROMPT
        assert call["json_mode"] is True
        assert call["max_tokens"] == 260
        assert len(str(call["user"])) <= 2000
        assert len(SOLITUDE_SYSTEM_PROMPT) <= 1600
        context = selfhood.life_context()
        assert context.active_project is not None
        assert context.active_project.origin == "model"
        assert context.last_thought == "今天想弄明白猫为什么总爱钻进纸箱。"
        assert context.beliefs and context.open_questions

        clock.advance(181 * 60)
        assert asyncio.run(thinker.maybe_think()) is None
        assert len(cognition.calls) == 2
        assert selfhood.active_project() is not None
    finally:
        built.store.close()


def test_solitude_failure_falls_back_to_seed_project(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        selfhood = SelfhoodService(
            built.store.selfhood,
            built.state,
            clock=clock,
            seed_projects=False,
        )
        selfhood.start()
        assert selfhood.active_project() is None
        cognition = _FakeCognition([None])
        thinker = SolitudeThinker(cognition, selfhood)
        assert asyncio.run(thinker.maybe_think()) is None
        project = selfhood.active_project()
        assert project is not None and project.origin == "seed"
        assert len(cognition.calls) == 1
    finally:
        built.store.close()
