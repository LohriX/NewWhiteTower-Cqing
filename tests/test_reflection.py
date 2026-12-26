"""日终反思：配置解析、模型输出的健壮解析、本地回退。

这里全部用假认知对象，不发真实请求：验证的是"模型不可用时本地结果仍然完整"
以及"模型返回乱七八糟的东西时只取能用的部分"。
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine

from project_pet.application.narrative import NarrativeService
from project_pet.application.reflection import (
    MAX_MEMORY_TEXT,
    MAX_REFLECTED_MEMORIES,
    ReflectionService,
    memory_key_for,
    parse_memories,
)
from project_pet.cognition.config import (
    REFLECT_DEFAULT_CALLS,
    REFLECT_DEFAULT_TOKENS,
    ConfigurationError,
    CognitionConfig,
    load_cognition_config,
)
from project_pet.cognition.models import LLMRole
from project_pet.cognition.service import CognitionService
from project_pet.memory.service import MemoryService

ROOT = Path(__file__).resolve().parents[1]


class FakeCognition:
    """只实现反思层需要的那两个接口。"""

    def __init__(
        self,
        *,
        summary: str | None = None,
        memories: str | None = None,
        enabled: bool = True,
    ) -> None:
        self.reflect_enabled = enabled
        self._summary = summary
        self._memories = memories
        self.calls: list[bool] = []

    async def reflect(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 200,
        json_mode: bool = False,
    ) -> str | None:
        self.calls.append(bool(json_mode))
        return self._memories if json_mode else self._summary


# ------------------------------------------------------------------ 配置


def test_reflect_role_defaults_when_fields_omitted(tmp_path: Path) -> None:
    path = tmp_path / "reflect.json"
    path.write_text(
        json.dumps(
            {
                "enabled": True,
                "providers": {"p": {"base_url": "http://127.0.0.1:9999/v1"}},
                "roles": {
                    "chat": {"provider": "p", "model": "m"},
                    # 只写"我也想让它反思"就够了，预算用兜底值。
                    "reflect": {},
                },
            }
        ),
        encoding="utf-8",
    )
    config = load_cognition_config(path)
    reflect = config.role_for(LLMRole.REFLECT)
    assert reflect is not None
    assert reflect.provider == "p"
    assert reflect.daily_call_budget == REFLECT_DEFAULT_CALLS
    assert config.role_for(LLMRole.CHAT).provider == "p"


def test_reflect_role_must_share_the_single_provider(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps(
            {
                "enabled": True,
                "providers": {"p": {"base_url": "http://127.0.0.1:9999/v1"}},
                "roles": {
                    "chat": {"provider": "p", "model": "m"},
                    "reflect": {"provider": "other", "model": "m2"},
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        load_cognition_config(path)


# ------------------------------------------------------------- 解析模型输出


def test_parse_memories_accepts_plain_json() -> None:
    raw = json.dumps(
        {"memories": [{"kind": "episode", "text": "第一次跑到屏幕左上角"}]}
    )
    assert parse_memories(raw) == (("episode", "第一次跑到屏幕左上角"),)


def test_parse_memories_tolerates_code_fences_and_noise() -> None:
    raw = '```json\n{"memories": [{"kind": "fact", "text": "喜欢安静"}]}\n```'
    assert parse_memories(raw) == (("fact", "喜欢安静"),)


def test_parse_memories_normalizes_and_caps() -> None:
    items = [
        {"kind": "unknown", "text": "  多   余   空格  "},
        {"kind": "fact", "text": "x" * 200},
        {"kind": "preference", "text": "喜欢靠右下角"},
        {"kind": "episode", "text": "第 4 条应该被丢掉"},
    ]
    parsed = parse_memories(json.dumps({"memories": items}))
    assert len(parsed) == MAX_REFLECTED_MEMORIES
    assert parsed[0] == ("episode", "多 余 空格")  # 未知 kind 退化成 episode
    assert parsed[1][1].endswith("…") and len(parsed[1][1]) == MAX_MEMORY_TEXT
    assert parsed[2] == ("preference", "喜欢靠右下角")


def test_memory_key_is_stable_and_distinct() -> None:
    assert memory_key_for("同一句话") == memory_key_for("同一句话")
    assert memory_key_for("同一句话") != memory_key_for("另一句话")
    assert memory_key_for("同一句话").startswith("reflect:")


# --------------------------------------------------------- 反思与本地回退


def _prepare_yesterday(tmp_path: Path):
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    yesterday = clock.now.date() - timedelta(days=1)
    clock.now = clock.now - timedelta(days=1)
    boot.state.record_event(
        "behavior_completed", "做了：观察四周", {"zone": "左上", "behavior": "explore"}
    )
    boot.state.record_event(
        "behavior_completed", "做了：整理收藏", {"zone": "右下", "behavior": "tidy"}
    )
    boot.state.record_event("goal_completed", "完成了目标：整理书桌", {})
    clock.now = clock.now + timedelta(days=1)
    narrative = NarrativeService(boot.state, clock=clock)
    day = narrative.maybe_close_day()
    assert day is not None and day.day == yesterday
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    return boot, clock, narrative, memory, day


def _service(narrative, memory, state, cognition) -> ReflectionService:
    return ReflectionService(cognition, narrative, memory, state)


def test_reflect_day_polishes_summary_and_saves_memories(tmp_path: Path) -> None:
    boot, clock, narrative, memory, day = _prepare_yesterday(tmp_path)
    cognition = FakeCognition(
        summary="昨天没走远，就在两个角落来回，把书架理了理。",
        memories=json.dumps(
            {"memories": [{"kind": "episode", "text": "第一次把书桌整理完"}]}
        ),
    )
    service = _service(narrative, memory, boot.state, cognition)
    assert service.enabled

    outcome = asyncio.run(service.reflect_day(day.day))

    assert outcome.changed
    assert outcome.summary == "昨天没走远，就在两个角落来回，把书架理了理。"
    assert outcome.memories == ("第一次把书桌整理完",)
    # 自述已经落库，观察窗与聊天上下文都会读到润色后的版本。
    assert boot.state.load_self_day(day.day).summary == outcome.summary
    # 记忆确实写进了长期记忆。
    texts = [item.content for item in memory.list_memories()]
    assert "第一次把书桌整理完" in texts
    # 两次调用：一次润色（非 JSON），一次提炼（JSON）。
    assert cognition.calls == [False, True]


def test_reflect_day_keeps_local_text_when_model_says_nothing(tmp_path: Path) -> None:
    boot, clock, narrative, memory, day = _prepare_yesterday(tmp_path)
    original = boot.state.load_self_day(day.day).summary
    service = _service(narrative, memory, boot.state, FakeCognition())

    outcome = asyncio.run(service.reflect_day(day.day))

    assert outcome.skipped_reason is None
    assert outcome.summary is None and outcome.memories == ()
    assert boot.state.load_self_day(day.day).summary == original


def test_reflect_day_saves_a_model_wish_without_changing_local_steps(tmp_path: Path) -> None:
    boot, clock, narrative, memory, day = _prepare_yesterday(tmp_path)
    cognition = FakeCognition(
        summary="今天把两个角落都看了一遍，顺手收拾了一下。",
        memories=json.dumps(
            {
                "memories": [],
                "wish": {
                    "template": "tidy",
                    "title": "把桌角再收一收",
                    "description": "把右边那堆小东西归位。",
                    "reason": "今天看到桌角有点乱",
                },
            }
        ),
    )
    service = ReflectionService(
        cognition, narrative, memory, boot.state, wish_store=boot.store
    )

    outcome = asyncio.run(service.reflect_day(day.day))

    assert outcome.changed and outcome.wish is not None
    saved = boot.store.latest_goal_wish()
    assert saved is not None
    assert saved.title == "把桌角再收一收" and saved.template == "tidy"
    assert boot.store.latest_goal_wish(include_consumed=True).reason == "今天看到桌角有点乱"


def test_reflect_day_without_role_is_skipped(tmp_path: Path) -> None:
    boot, clock, narrative, memory, day = _prepare_yesterday(tmp_path)
    service = _service(narrative, memory, boot.state, None)
    assert not service.enabled
    outcome = asyncio.run(service.reflect_day(day.day))
    assert outcome.skipped_reason == "reflect_disabled"
    assert not outcome.changed


def test_reflect_day_without_self_day_is_skipped(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    narrative = NarrativeService(boot.state, clock=clock)
    memory = MemoryService(boot.state, boot.store.memory, clock=clock)
    service = _service(narrative, memory, boot.state, FakeCognition(summary="随便说说"))

    outcome = asyncio.run(service.reflect_day(clock.now.date() - timedelta(days=1)))

    assert outcome.skipped_reason == "no_self_day"
    assert not outcome.changed


def test_reflect_memories_are_idempotent_across_days(tmp_path: Path) -> None:
    boot, clock, narrative, memory, day = _prepare_yesterday(tmp_path)
    payload = json.dumps({"memories": [{"kind": "fact", "text": "偏爱安静的角落"}]})
    cognition = FakeCognition(memories=payload)
    service = _service(narrative, memory, boot.state, cognition)

    asyncio.run(service.reflect_day(day.day))
    first = len(memory.list_memories())
    asyncio.run(service.reflect_day(day.day))
    second = len(memory.list_memories())

    # 同样的提炼结果重复写入应当合并，而不是堆出第二条同样的记忆。
    assert second == first
    assert (
        sum(1 for item in memory.list_memories() if item.content == "偏爱安静的角落") == 1
    )


# ------------------------------------------------- 真实认知服务的门禁语义


def test_cognition_reflect_returns_none_when_role_absent(tmp_path: Path) -> None:
    boot = boot_engine(tmp_path, FakeClock(), with_autonomy=False)
    memory = MemoryService(boot.state, boot.store.memory)
    service = CognitionService(
        boot.state,
        memory,
        None,
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        config=CognitionConfig.disabled(),
    )
    assert service.reflect_enabled is False
    assert asyncio.run(service.reflect(system="s", user="u")) is None
