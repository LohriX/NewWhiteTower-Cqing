"""认知用量账本的直接回归：预留上限、记账、耗尽与客户端接线。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from project_pet.application.settings import build_settings_snapshot
from project_pet.cognition.budget import UsageLedger
from project_pet.cognition.client import OpenAICompatibleClient
from project_pet.cognition.config import CognitionConfig, ProviderConfig, RoleConfig
from project_pet.cognition.errors import BudgetExceededError
from project_pet.cognition.models import (
    BudgetOverview,
    LLMRole,
    PromptMessage,
    RoleStatus,
    RoleUsageSummary,
)
from project_pet.infrastructure.repositories import SQLiteStateStore

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def _config(*, calls: int = 2, total_calls: int | None = None):
    provider = ProviderConfig(base_url="https://example.com/v1", api_key_env="P_KEY")
    role = RoleConfig(
        provider="p",
        model="m",
        max_tokens=300,
        daily_call_budget=calls,
        daily_token_budget=100_000,
        daily_cost_budget_usd=1.0,
    )
    config = CognitionConfig(
        enabled=True,
        providers={"p": provider},
        roles={LLMRole.CHAT: role},
        auto_local_on_budget=True,
        daily_call_budget=total_calls,
    )
    return config, provider, role


def _multi_role_config():
    provider = ProviderConfig(base_url="https://example.com/v1", api_key_env="P_KEY")
    chat = RoleConfig(
        provider="p",
        model="chat-model",
        max_tokens=400,
        daily_call_budget=30,
        daily_token_budget=60_000,
        daily_cost_budget_usd=0.6,
    )
    reflect = RoleConfig(
        provider="p",
        model="reflect-model",
        max_tokens=400,
        daily_call_budget=24,
        daily_token_budget=30_000,
        daily_cost_budget_usd=0.1,
    )
    config = CognitionConfig(
        enabled=True,
        providers={"p": provider},
        roles={LLMRole.CHAT: chat, LLMRole.REFLECT: reflect},
        auto_local_on_budget=True,
        daily_call_budget=80,
        daily_token_budget=300_000,
        daily_cost_budget_usd=1.0,
    )
    return config, provider, chat, reflect


def test_usage_ledger_reserves_caps_and_trips_budget(tmp_path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        config, provider, role = _config(calls=2)
        ledger = UsageLedger(config, store.cognition, clock=lambda: NOW)
        message = PromptMessage("user", "你好")
        plan = ledger.reserve(
            role=LLMRole.CHAT,
            role_config=role,
            provider=provider,
            messages=[message],
            max_tokens=150,
            now=NOW,
        )
        assert plan.output_cap == 150
        assert plan.prompt_estimate >= 19

        for index in range(2):
            ledger.record_usage(
                occurred_at=NOW,
                role=LLMRole.CHAT,
                provider="p",
                model="m",
                input_tokens=10,
                output_tokens=5,
                cost_usd=0.01,
                success=True,
                failure_kind=None,
                latency_ms=1.0 + index,
            )
        summary = ledger.role_summary(LLMRole.CHAT, role, now=NOW)
        assert summary.calls == 2 and summary.total_tokens == 30
        assert summary.exhausted is True
        overview = ledger.budget_overview(now=NOW)
        assert overview.calls == 2 and overview.local_only is True
        assert overview.local_reason == "今日模型预算已用完 · 已自动切换到本地模式"
        assert ledger.budget_local_active(now=NOW) is True
        with pytest.raises(BudgetExceededError, match="本地模式"):
            ledger.reserve(
                role=LLMRole.CHAT,
                role_config=role,
                provider=provider,
                messages=[message],
                max_tokens=150,
                now=NOW,
            )
    finally:
        store.close()


def test_reflect_prompt_over_its_token_cap_only_disables_reflect(tmp_path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        config, provider, chat, reflect = _multi_role_config()
        client = OpenAICompatibleClient(
            config, store.cognition, clock=lambda: NOW, environ={"P_KEY": "x"}
        )
        ledger = client._usage
        # 实际用量仍在 30000 以下，但下一次反思的提示词放不进剩余额度。
        ledger.record_usage(
            occurred_at=NOW,
            role=LLMRole.REFLECT,
            provider="p",
            model="reflect-model",
            input_tokens=28_165,
            output_tokens=1,
            cost_usd=0.0,
            success=True,
            failure_kind=None,
            latency_ms=1.0,
        )
        with pytest.raises(BudgetExceededError, match="仅该角色"):
            ledger.reserve(
                role=LLMRole.REFLECT,
                role_config=reflect,
                provider=provider,
                messages=[PromptMessage("user", "长" * 1_300)],
                max_tokens=100,
                now=NOW,
            )
        overview = ledger.budget_overview(now=NOW)
        assert overview.local_only is False
        assert overview.global_exhausted is False
        assert overview.calls == 1
        assert ledger.role_summary(LLMRole.REFLECT, reflect, now=NOW).exhausted is True
        assert ledger.role_summary(LLMRole.CHAT, chat, now=NOW).exhausted is False
        # 可选角色触顶不能拖累对话；聊天仍能正常拿到输出上限。
        plan = ledger.reserve(
            role=LLMRole.CHAT,
            role_config=chat,
            provider=provider,
            messages=[PromptMessage("user", "你好")],
            max_tokens=150,
            now=NOW,
        )
        assert plan.output_cap == 150
        # 当天已触顶的反思角色后续直接本地降级，不再反复消耗账本。
        with pytest.raises(BudgetExceededError, match="仅该角色"):
            ledger.reserve(
                role=LLMRole.REFLECT,
                role_config=reflect,
                provider=provider,
                messages=[PromptMessage("user", "短问题")],
                max_tokens=100,
                now=NOW,
            )

        assert client.role_status(LLMRole.CHAT, now=NOW).ready is True
        reflect_status = client.role_status(LLMRole.REFLECT, now=NOW)
        assert reflect_status.budget_available is False
        assert reflect_status.reason is not None and "仅该角色" in reflect_status.reason
    finally:
        store.close()


def test_total_budget_trip_still_switches_all_models_to_local(tmp_path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        config, provider, chat, reflect = _multi_role_config()
        config = CognitionConfig(
            enabled=True,
            providers={"p": provider},
            roles={LLMRole.CHAT: chat, LLMRole.REFLECT: reflect},
            auto_local_on_budget=True,
            daily_call_budget=1,
            daily_token_budget=300_000,
            daily_cost_budget_usd=1.0,
        )
        ledger = UsageLedger(config, store.cognition, clock=lambda: NOW)
        ledger.record_usage(
            occurred_at=NOW,
            role=LLMRole.REFLECT,
            provider="p",
            model="reflect-model",
            input_tokens=100,
            output_tokens=10,
            cost_usd=0.0,
            success=True,
            failure_kind=None,
            latency_ms=1.0,
        )
        overview = ledger.budget_overview(now=NOW)
        assert overview.global_exhausted is True
        assert overview.local_only is True
        with pytest.raises(BudgetExceededError, match="本地模式"):
            ledger.reserve(
                role=LLMRole.CHAT,
                role_config=chat,
                provider=provider,
                messages=[PromptMessage("user", "你好")],
                max_tokens=100,
                now=NOW,
            )
    finally:
        store.close()


def test_settings_snapshot_shows_per_role_usage_and_keeps_chat_online(tmp_path) -> None:
    config, _provider, _chat, _reflect = _multi_role_config()
    chat_summary = RoleUsageSummary(
        role=LLMRole.CHAT,
        calls=8,
        input_tokens=7_000,
        output_tokens=1_578,
        total_tokens=8_578,
        cost_usd=0.0,
        call_budget=30,
        token_budget=60_000,
        cost_budget_usd=0.6,
        exhausted=False,
    )
    reflect_summary = RoleUsageSummary(
        role=LLMRole.REFLECT,
        calls=18,
        input_tokens=25_000,
        output_tokens=3_166,
        total_tokens=28_166,
        cost_usd=0.0,
        call_budget=24,
        token_budget=30_000,
        cost_budget_usd=0.1,
        exhausted=True,
    )
    overview = BudgetOverview(
        calls=26,
        input_tokens=32_000,
        output_tokens=4_744,
        total_tokens=36_744,
        cost_usd=0.0,
        call_budget=80,
        token_budget=300_000,
        cost_budget_usd=1.0,
        roles=(chat_summary, reflect_summary),
        global_exhausted=False,
        local_only=False,
        auto_local_on_budget=True,
        local_reason=None,
    )
    status = RoleStatus(
        role=LLMRole.CHAT,
        configured=True,
        credential_present=True,
        circuit_open=False,
        budget_available=True,
        provider="p",
        model="chat-model",
    )

    class StubCognition:
        def __init__(self) -> None:
            self.config = config

        def chat_status(self) -> RoleStatus:
            return status

        def budget_overview(self) -> BudgetOverview:
            return overview

    view = build_settings_snapshot(
        StubCognition(), config_path=tmp_path / "cognition.json"
    )
    assert view.status_text == "认知在线"
    assert "总计，含各角色" in view.usage_text
    assert "已自动进入本地模式" not in view.usage_text
    assert "对话：8/30 次 · 8578/60000 tokens" in view.roles_usage_text
    assert "反思：18/24 次 · 28166/30000 tokens" in view.roles_usage_text
    assert "已用完" in view.roles_usage_text
    assert "只停自己" in view.roles_usage_text


def test_client_uses_ledger_cap_and_records_real_usage(tmp_path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    config, _provider, _role = _config()
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "你好呀"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
            headers={"content-type": "application/json"},
        )

    async def scenario() -> None:
        client = OpenAICompatibleClient(
            config,
            store.cognition,
            clock=lambda: NOW,
            transport=httpx.MockTransport(handler),
            environ={"P_KEY": "test-key"},
        )
        try:
            response = await client.complete(
                LLMRole.CHAT,
                [PromptMessage("user", "你好呀")],
                max_tokens=80,
            )
            assert response.content == "你好呀"
            assert seen[0]["max_tokens"] == 80
            summary = client.usage_summary(LLMRole.CHAT, now=NOW)
            assert summary.calls == 1
            assert summary.input_tokens == 12 and summary.output_tokens == 4
            assert client.budget_overview(now=NOW).local_only is False
        finally:
            await client.aclose()

    try:
        asyncio.run(scenario())
    finally:
        store.close()
