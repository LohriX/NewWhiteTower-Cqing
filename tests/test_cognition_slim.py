from __future__ import annotations

import json
from pathlib import Path

import pytest

from project_pet.cognition.config import (
    REFLECT_DEFAULT_CALLS,
    VISION_DEFAULT_CALLS,
    HARD_DAILY_CALL_BUDGET,
    HARD_DAILY_COST_BUDGET_USD,
    HARD_DAILY_TOKEN_BUDGET,
    HARD_MAX_OUTPUT_TOKENS,
    HARD_MAX_RETRIES,
    HARD_RECENT_MESSAGES,
    PROACTIVE_CHECK_EVERY_TICKS,
    ConfigurationError,
    CognitionConfig,
    ProactiveConfig,
    ProviderConfig,
    RoleConfig,
    load_cognition_config,
)
from project_pet.cognition.models import LLMRole
from project_pet.application.settings import role_summary

ROOT = Path(__file__).resolve().parents[1]


def test_example_config_is_single_chat_provider_and_within_hard_limits() -> None:
    config = load_cognition_config(ROOT / "config" / "cognition.example.json")
    assert config.enabled is True
    assert list(config.providers) == ["primary"]
    # 示例配置里 chat 必选、reflect / vision 可选；都共用同一套 provider。
    assert list(config.roles) == [LLMRole.CHAT, LLMRole.REFLECT, LLMRole.VISION]
    assert config.total_daily_call_budget == 80
    assert HARD_DAILY_CALL_BUDGET == 200
    assert config.total_daily_token_budget == 300_000
    assert HARD_DAILY_TOKEN_BUDGET == 800_000
    assert config.total_daily_cost_budget_usd == pytest.approx(HARD_DAILY_COST_BUDGET_USD)
    assert config.role_for(LLMRole.CHAT).max_tokens <= HARD_MAX_OUTPUT_TOKENS
    assert config.role_for(LLMRole.REFLECT).daily_call_budget == REFLECT_DEFAULT_CALLS
    assert config.role_for(LLMRole.VISION).daily_call_budget == VISION_DEFAULT_CALLS
    assert config.provider_for(LLMRole.REFLECT) is config.provider_for(LLMRole.CHAT)
    assert config.provider_for(LLMRole.CHAT).max_retries <= HARD_MAX_RETRIES
    assert config.recent_message_limit <= HARD_RECENT_MESSAGES
    assert PROACTIVE_CHECK_EVERY_TICKS == 300
    assert config.role_for(LLMRole.CHAT).model == "replace-with-chat-model"


def test_settings_role_summary_lists_chat_reflect_and_vision() -> None:
    """观察台不能只显示 chat；三个角色各自用的是哪个 provider/model 都要写清楚。"""

    config = load_cognition_config(ROOT / "config" / "cognition.example.json")
    text = role_summary(config)
    assert "对话：示例模型 / replace-with-chat-model" in text
    assert "反思：示例模型 / replace-with-chat-model" in text
    assert "看屏幕：示例模型 / replace-with-vision-model" in text


def test_legacy_multi_provider_config_is_read_but_only_clamped_chat_provider_loads(tmp_path: Path) -> None:
    legacy = {
        "enabled": True,
        "auto_local_on_budget": True,
        "daily_call_budget": 90,
        "daily_token_budget": 150000,
        "daily_cost_budget_usd": 1.0,
        "providers": {
            "deepseek": {"base_url": "https://api.deepseek.com/v1"},
            "chosen": {
                "base_url": "https://api.example.com/v1",
                "api_key_env": "PROJECT_PET_CHOSEN_KEY",
                "credential_target": "ProjectPet:chosen",
                "max_retries": 2,
                "input_price_per_million": 0,
                "output_price_per_million": 0,
            },
            "unused-third": {"base_url": "https://unused.example/v1"},
        },
        "roles": {
            "chat": {
                "provider": "chosen", "model": "small-model", "max_tokens": 700,
                "temperature": 0.7, "daily_call_budget": 90,
                "daily_token_budget": 150000, "daily_cost_budget_usd": 1.0,
            },
            "memory": {"provider": "deepseek", "model": "old-memory"},
            "reflection": {"provider": "unused-third", "model": "old-reflection"},
        },
        "proactive": {
            "enabled": True, "quiet_start_hour": 22, "quiet_end_hour": 8,
            "cooldown_minutes": 180, "after_user_minutes": 30, "daily_limit": 2,
            "ignore_limit": 2, "ignore_window_minutes": 30, "mute_hours": 24,
        },
        "recent_message_limit": 12,
        "memory_candidate_limit": 5,
        "memory_confidence_threshold": 0.82,
        "reflection_every_ticks": 600,
        "proactive_every_ticks": 60,
        "reflection_cooldown_minutes": 120,
    }
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    config = load_cognition_config(path)
    assert list(config.providers) == ["chosen"]
    assert list(config.roles) == [LLMRole.CHAT]
    role = config.roles[LLMRole.CHAT]
    provider = config.providers["chosen"]
    assert role.model == "small-model"
    assert role.max_tokens == 700 <= HARD_MAX_OUTPUT_TOKENS
    assert HARD_MAX_OUTPUT_TOKENS == 2_000
    assert role.daily_call_budget == config.total_daily_call_budget == 90
    assert role.daily_token_budget == config.total_daily_token_budget == 150_000
    assert role.daily_cost_budget_usd == config.total_daily_cost_budget_usd == 1.0
    assert provider.max_retries == HARD_MAX_RETRIES == 1
    assert config.recent_message_limit == HARD_RECENT_MESSAGES == 6
    assert config.proactive.enabled is True
    assert not hasattr(config, "reflection_every_ticks")
    assert not hasattr(config, "memory_candidate_limit")


def test_lower_custom_limits_are_respected_and_missing_or_disabled_is_local(tmp_path: Path) -> None:
    assert load_cognition_config(tmp_path / "missing.json").enabled is False
    path = tmp_path / "lower.json"
    path.write_text(json.dumps({
        "enabled": True,
        "daily_call_budget": 3,
        "daily_token_budget": 4000,
        "daily_cost_budget_usd": 0.1,
        "recent_message_limit": 2,
        "providers": {"p": {"base_url": "http://127.0.0.1:9999/v1"}},
        "roles": {"chat": {"provider": "p", "model": "m", "max_tokens": 120, "daily_call_budget": 2, "daily_token_budget": 2000, "daily_cost_budget_usd": 0.05}},
        "proactive": {"enabled": True, "cooldown_minutes": 180, "daily_limit": 2},
    }), encoding="utf-8")
    config = load_cognition_config(path)
    assert config.total_daily_call_budget == 3 and config.roles[LLMRole.CHAT].daily_call_budget == 2
    assert config.total_daily_token_budget == 4000 and config.roles[LLMRole.CHAT].max_tokens == 120
    assert config.recent_message_limit == 2
    disabled_path = tmp_path / "disabled.json"
    disabled_path.write_text(json.dumps({"enabled": False, "proactive": {"enabled": True}}), encoding="utf-8")
    disabled = load_cognition_config(disabled_path)
    assert disabled.enabled is False and disabled.roles == {} and disabled.providers == {}


def test_programmatic_config_cannot_exceed_hard_limits() -> None:
    with pytest.raises(ConfigurationError):
        RoleConfig(provider="p", model="m", max_tokens=2_001)
    with pytest.raises(ConfigurationError):
        RoleConfig(provider="p", model="m", daily_call_budget=201)
    with pytest.raises(ConfigurationError):
        RoleConfig(provider="p", model="m", daily_token_budget=800_001)
    with pytest.raises(ConfigurationError):
        ProviderConfig(base_url="https://api.example.com/v1", max_retries=2)
    with pytest.raises(ConfigurationError):
        ProactiveConfig(cooldown_minutes=59)
    with pytest.raises(ConfigurationError):
        ProactiveConfig(daily_limit=3)
    provider = ProviderConfig(base_url="https://api.example.com/v1")
    role = RoleConfig(provider="p", model="m")
    with pytest.raises(ConfigurationError):
        CognitionConfig(enabled=True, providers={"p": provider}, roles={LLMRole.CHAT: role, "memory": role})  # type: ignore[dict-item]
