"""认知用量账本的直接回归：预留上限、记账、耗尽与客户端接线。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from project_pet.cognition.budget import UsageLedger
from project_pet.cognition.client import OpenAICompatibleClient
from project_pet.cognition.config import CognitionConfig, ProviderConfig, RoleConfig
from project_pet.cognition.errors import BudgetExceededError
from project_pet.cognition.models import LLMRole, PromptMessage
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
