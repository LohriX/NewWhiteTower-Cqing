"""单套 OpenAI-compatible 认知配置与硬性低频护栏。

只支持一个供应商；角色必须是 ``chat`` 加上可选的 ``reflect``：

* ``chat`` 负责对话与主动交流，启用认知层时必须有；
* ``reflect`` 是可选的低频反思角色，只用于给每日自述润色、把一天压成长期记忆，
  不参与行为决策。它不是"第二个大脑"，只是同一套供应商下的另一档预算。

历史多供应商/多角色配置仍可读取，但只会加载 ``chat`` 角色实际引用的那一个供应商，
其余条目被忽略。本模块不写配置、不管理凭据，也不含任何明文 Key。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from project_pet.cognition.models import LLMRole
from project_pet.infrastructure.paths import user_data_dir

# 硬性护栏：配置文件中的单日上限不能超过这里；需要更高必须改代码。
HARD_DAILY_CALL_BUDGET = 200
HARD_DAILY_TOKEN_BUDGET = 800_000
# 用户可以把单日上限调到 1 美元；超过这个数必须改代码，避免误配烧钱。
HARD_DAILY_COST_BUDGET_USD = 1.00
# 普通对话仍由配置限制在 400 tokens；受控自改提案需要较大的 JSON 补丁输出。
HARD_MAX_OUTPUT_TOKENS = 2_000
HARD_MAX_RETRIES = 1
HARD_RECENT_MESSAGES = 6

# 主动交流在运行时的检查节拍（约 5 分钟一次）；是否真正调用还受本地冷却、日上限与预算约束。
PROACTIVE_CHECK_EVERY_TICKS = 300

SUPPORTED_PROTOCOLS = {"openai_chat"}
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PROVIDER_KEYS = {
    "base_url", "label", "models", "protocol", "api_key_env", "credential_target",
    "timeout_seconds", "max_retries", "retry_backoff_seconds",
    "circuit_failure_threshold", "circuit_cooldown_seconds",
    "input_price_per_million", "output_price_per_million", "json_mode",
}
_ROLE_KEYS = {
    "provider", "model", "max_tokens", "temperature",
    "daily_call_budget", "daily_token_budget", "daily_cost_budget_usd",
}
_TOP_KEYS = {
    "enabled", "providers", "roles", "proactive", "auto_local_on_budget",
    "daily_call_budget", "daily_token_budget", "daily_cost_budget_usd",
    "recent_message_limit",
    # 旧版字段：为兼容已有配置而接受，但不再使用或用于自动调用。
    "memory_candidate_limit", "memory_confidence_threshold",
    "reflection_every_ticks", "reflection_cooldown_minutes", "proactive_every_ticks",
}
_PROACTIVE_KEYS = {
    "enabled", "quiet_start_hour", "quiet_end_hour", "cooldown_minutes",
    "after_user_minutes", "daily_limit", "ignore_limit", "ignore_window_minutes",
    "mute_hours",
}


class ConfigurationError(ValueError):
    """配置无效；消息不包含 API Key 等凭据。"""


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"{label} 必须是 JSON 对象")
    return value


def _unknown_keys(raw: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ConfigurationError(f"{label} 包含未知字段：{', '.join(str(item) for item in unknown)}")


def _number(value: Any, label: str, *, minimum: float, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{label} 必须是数字")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ConfigurationError(f"{label} 必须是有限数字")
    if number < minimum or (maximum is not None and number > maximum):
        upper = f" 到 {maximum}" if maximum is not None else ""
        raise ConfigurationError(f"{label} 必须在 {minimum}{upper} 之间")
    return number


def _integer(value: Any, label: str, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError(f"{label} 必须是整数")
    if value < minimum or (maximum is not None and value > maximum):
        upper = f" 到 {maximum}" if maximum is not None else ""
        raise ConfigurationError(f"{label} 必须在 {minimum}{upper} 之间")
    return value


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigurationError(f"{label} 必须是布尔值")
    return value


def _models(value: Any, label: str, *, limit: int = 50) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ConfigurationError(f"{label} 必须是字符串数组")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 200:
            raise ConfigurationError(f"{label} 中的模型名必须是 1 到 200 字符的字符串")
        name = item.strip()
        if name not in result:
            result.append(name)
    if len(result) > limit:
        raise ConfigurationError(f"{label} 最多 {limit} 个模型名")
    return tuple(result)


def _optional_integer(value: Any, label: str, *, minimum: int, maximum: int) -> int | None:
    return None if value is None else _integer(value, label, minimum=minimum, maximum=maximum)


def _optional_number(value: Any, label: str, *, minimum: float, maximum: float) -> float | None:
    return None if value is None else _number(value, label, minimum=minimum, maximum=maximum)


@dataclass(frozen=True)
class ProviderConfig:
    base_url: str
    label: str = ""
    models: tuple[str, ...] = ()
    protocol: str = "openai_chat"
    api_key_env: str = "PROJECT_PET_LLM_API_KEY"
    credential_target: str = "ProjectPet:default"
    timeout_seconds: float = 20.0
    max_retries: int = HARD_MAX_RETRIES
    retry_backoff_seconds: float = 0.5
    circuit_failure_threshold: int = 3
    circuit_cooldown_seconds: float = 60.0
    input_price_per_million: float = 0.0
    output_price_per_million: float = 0.0
    json_mode: bool = True

    def __post_init__(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ConfigurationError("provider.base_url 必须是 http 或 https 的完整地址")
        if not isinstance(self.label, str) or len(self.label) > 60:
            raise ConfigurationError("provider.label 必须是不超过 60 字符的字符串")
        if self.protocol not in SUPPORTED_PROTOCOLS:
            raise ConfigurationError("provider.protocol 只支持 openai_chat")
        if not isinstance(self.models, tuple) or len(self.models) > 50:
            raise ConfigurationError("provider.models 最多 50 个模型名")
        for model in self.models:
            if not isinstance(model, str) or not model.strip() or len(model) > 200:
                raise ConfigurationError("provider.models 中的模型名必须是 1 到 200 字符的字符串")
        if not isinstance(self.api_key_env, str) or not _ENV_NAME.fullmatch(self.api_key_env):
            raise ConfigurationError("provider.api_key_env 必须是合法的环境变量名")
        if not isinstance(self.credential_target, str) or not self.credential_target.strip():
            raise ConfigurationError("provider.credential_target 不能为空")
        _number(self.timeout_seconds, "provider.timeout_seconds", minimum=0.1, maximum=300.0)
        _integer(self.max_retries, "provider.max_retries", minimum=0, maximum=HARD_MAX_RETRIES)
        _number(self.retry_backoff_seconds, "provider.retry_backoff_seconds", minimum=0.0, maximum=30.0)
        _integer(self.circuit_failure_threshold, "provider.circuit_failure_threshold", minimum=1, maximum=20)
        _number(self.circuit_cooldown_seconds, "provider.circuit_cooldown_seconds", minimum=1.0, maximum=3600.0)
        _number(self.input_price_per_million, "provider.input_price_per_million", minimum=0.0)
        _number(self.output_price_per_million, "provider.output_price_per_million", minimum=0.0)
        _boolean(self.json_mode, "provider.json_mode")

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], label: str) -> ProviderConfig:
        raw = _require_mapping(raw, label)
        _unknown_keys(raw, _PROVIDER_KEYS, label)
        if "base_url" not in raw:
            raise ConfigurationError(f"{label}.base_url 缺失")
        defaults = cls(base_url=str(raw["base_url"]))
        try:
            return cls(
                base_url=str(raw["base_url"]),
                label=str(raw.get("label", defaults.label)),
                models=_models(raw.get("models", defaults.models), f"{label}.models"),
                protocol=str(raw.get("protocol", defaults.protocol)),
                api_key_env=str(raw.get("api_key_env", defaults.api_key_env)),
                credential_target=str(raw.get("credential_target", defaults.credential_target)),
                timeout_seconds=_number(raw.get("timeout_seconds", defaults.timeout_seconds), f"{label}.timeout_seconds", minimum=0.1, maximum=300.0),
                max_retries=min(_integer(raw.get("max_retries", defaults.max_retries), f"{label}.max_retries", minimum=0, maximum=100), HARD_MAX_RETRIES),
                retry_backoff_seconds=_number(raw.get("retry_backoff_seconds", defaults.retry_backoff_seconds), f"{label}.retry_backoff_seconds", minimum=0.0, maximum=30.0),
                circuit_failure_threshold=_integer(raw.get("circuit_failure_threshold", defaults.circuit_failure_threshold), f"{label}.circuit_failure_threshold", minimum=1, maximum=20),
                circuit_cooldown_seconds=_number(raw.get("circuit_cooldown_seconds", defaults.circuit_cooldown_seconds), f"{label}.circuit_cooldown_seconds", minimum=1.0, maximum=3600.0),
                input_price_per_million=_number(raw.get("input_price_per_million", defaults.input_price_per_million), f"{label}.input_price_per_million", minimum=0.0),
                output_price_per_million=_number(raw.get("output_price_per_million", defaults.output_price_per_million), f"{label}.output_price_per_million", minimum=0.0),
                json_mode=_boolean(raw.get("json_mode", defaults.json_mode), f"{label}.json_mode"),
            )
        except ConfigurationError:
            raise
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"{label} 配置无效：{exc}") from exc


@dataclass(frozen=True)
class RoleConfig:
    provider: str
    model: str
    max_tokens: int = 320
    temperature: float = 0.6
    daily_call_budget: int = HARD_DAILY_CALL_BUDGET
    daily_token_budget: int = HARD_DAILY_TOKEN_BUDGET
    daily_cost_budget_usd: float = HARD_DAILY_COST_BUDGET_USD

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ConfigurationError("role.provider 不能为空")
        if not isinstance(self.model, str) or not self.model.strip() or len(self.model) > 200:
            raise ConfigurationError("role.model 必须是 1 到 200 字符的字符串")
        _integer(self.max_tokens, "role.max_tokens", minimum=1, maximum=HARD_MAX_OUTPUT_TOKENS)
        _number(self.temperature, "role.temperature", minimum=0.0, maximum=2.0)
        _integer(self.daily_call_budget, "role.daily_call_budget", minimum=1, maximum=HARD_DAILY_CALL_BUDGET)
        _integer(self.daily_token_budget, "role.daily_token_budget", minimum=1, maximum=HARD_DAILY_TOKEN_BUDGET)
        _number(self.daily_cost_budget_usd, "role.daily_cost_budget_usd", minimum=0.0, maximum=HARD_DAILY_COST_BUDGET_USD)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], label: str) -> RoleConfig:
        raw = _require_mapping(raw, label)
        _unknown_keys(raw, _ROLE_KEYS, label)
        if "provider" not in raw or "model" not in raw:
            raise ConfigurationError(f"{label} 必须包含 provider 与 model")
        defaults = cls(provider=str(raw["provider"]), model=str(raw["model"]))
        return cls(
            provider=str(raw["provider"]),
            model=str(raw["model"]),
            max_tokens=min(_integer(raw.get("max_tokens", defaults.max_tokens), f"{label}.max_tokens", minimum=1, maximum=4096), HARD_MAX_OUTPUT_TOKENS),
            temperature=_number(raw.get("temperature", defaults.temperature), f"{label}.temperature", minimum=0.0, maximum=2.0),
            daily_call_budget=min(_integer(raw.get("daily_call_budget", defaults.daily_call_budget), f"{label}.daily_call_budget", minimum=1, maximum=100_000), HARD_DAILY_CALL_BUDGET),
            daily_token_budget=min(_integer(raw.get("daily_token_budget", defaults.daily_token_budget), f"{label}.daily_token_budget", minimum=1, maximum=100_000_000), HARD_DAILY_TOKEN_BUDGET),
            daily_cost_budget_usd=min(_number(raw.get("daily_cost_budget_usd", defaults.daily_cost_budget_usd), f"{label}.daily_cost_budget_usd", minimum=0.0), HARD_DAILY_COST_BUDGET_USD),
        )


# 反思角色的默认预算：一天最多 4 次，够"晚上润色 + 抽几条记忆"，又不会挤占对话。
REFLECT_DEFAULT_CALLS = 4
REFLECT_DEFAULT_TOKENS = 4_000
REFLECT_DEFAULT_COST_USD = 0.10

# 视觉角色：只在用户明确要求时使用；默认允许一天 50 次、最多 1 美元。
# 单次仍受图片分辨率与回答长度约束，不会因为次数放宽就无限放大。
VISION_DEFAULT_CALLS = 50
VISION_DEFAULT_TOKENS = 150_000
VISION_DEFAULT_COST_USD = 1.00


def _load_reflect_role(
    raw: Mapping[str, Any], chat_role: RoleConfig
) -> RoleConfig:
    """解析可选的 ``roles.reflect``；省略的字段用同一供应商下的小额默认值。"""

    merged = dict(raw)
    merged.setdefault("provider", chat_role.provider)
    merged.setdefault("model", chat_role.model)
    # 日终反思只请求短句；后台目标灵感复用该角色时要能输出 2–3 个带步骤的 JSON。
    merged.setdefault("max_tokens", 1000)
    merged.setdefault("temperature", 0.4)
    merged.setdefault("daily_call_budget", REFLECT_DEFAULT_CALLS)
    merged.setdefault("daily_token_budget", REFLECT_DEFAULT_TOKENS)
    merged.setdefault("daily_cost_budget_usd", REFLECT_DEFAULT_COST_USD)
    role = RoleConfig.from_mapping(merged, "roles.reflect")
    if role.provider != chat_role.provider:
        raise ConfigurationError("roles.reflect 必须使用与 chat 相同的 provider")
    return role


def _load_vision_role(
    raw: Mapping[str, Any], chat_role: RoleConfig
) -> RoleConfig:
    """解析可选的 ``roles.vision``；默认更小、更低频，只用于用户触发的看屏。"""

    merged = dict(raw)
    merged.setdefault("provider", chat_role.provider)
    merged.setdefault("model", chat_role.model)
    merged.setdefault("max_tokens", 300)
    merged.setdefault("temperature", 0.2)
    merged.setdefault("daily_call_budget", VISION_DEFAULT_CALLS)
    merged.setdefault("daily_token_budget", VISION_DEFAULT_TOKENS)
    merged.setdefault("daily_cost_budget_usd", VISION_DEFAULT_COST_USD)
    role = RoleConfig.from_mapping(merged, "roles.vision")
    if role.provider != chat_role.provider:
        raise ConfigurationError("roles.vision 必须使用与 chat 相同的 provider")
    return role


@dataclass(frozen=True)
class ProactiveConfig:
    enabled: bool = False
    quiet_start_hour: int = 22
    quiet_end_hour: int = 8
    cooldown_minutes: int = 180
    after_user_minutes: int = 30
    daily_limit: int = 2
    ignore_limit: int = 2
    ignore_window_minutes: int = 30
    mute_hours: int = 24

    def __post_init__(self) -> None:
        _boolean(self.enabled, "proactive.enabled")
        _integer(self.quiet_start_hour, "proactive.quiet_start_hour", minimum=0, maximum=23)
        _integer(self.quiet_end_hour, "proactive.quiet_end_hour", minimum=0, maximum=23)
        if self.quiet_start_hour == self.quiet_end_hour:
            raise ConfigurationError("proactive.quiet_start_hour 与 quiet_end_hour 不能相同")
        _integer(self.cooldown_minutes, "proactive.cooldown_minutes", minimum=60, maximum=10_080)
        _integer(self.after_user_minutes, "proactive.after_user_minutes", minimum=0, maximum=10_080)
        _integer(self.daily_limit, "proactive.daily_limit", minimum=1, maximum=2)
        _integer(self.ignore_limit, "proactive.ignore_limit", minimum=1, maximum=10)
        _integer(self.ignore_window_minutes, "proactive.ignore_window_minutes", minimum=1, maximum=1440)
        _integer(self.mute_hours, "proactive.mute_hours", minimum=1, maximum=720)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any], label: str = "proactive") -> ProactiveConfig:
        raw = _require_mapping(raw, label)
        _unknown_keys(raw, _PROACTIVE_KEYS, label)
        defaults = cls()
        return cls(
            enabled=_boolean(raw.get("enabled", defaults.enabled), f"{label}.enabled"),
            quiet_start_hour=_integer(raw.get("quiet_start_hour", defaults.quiet_start_hour), f"{label}.quiet_start_hour", minimum=0, maximum=23),
            quiet_end_hour=_integer(raw.get("quiet_end_hour", defaults.quiet_end_hour), f"{label}.quiet_end_hour", minimum=0, maximum=23),
            cooldown_minutes=_integer(raw.get("cooldown_minutes", defaults.cooldown_minutes), f"{label}.cooldown_minutes", minimum=60, maximum=10_080),
            after_user_minutes=_integer(raw.get("after_user_minutes", defaults.after_user_minutes), f"{label}.after_user_minutes", minimum=0, maximum=10_080),
            daily_limit=_integer(raw.get("daily_limit", defaults.daily_limit), f"{label}.daily_limit", minimum=1, maximum=2),
            ignore_limit=_integer(raw.get("ignore_limit", defaults.ignore_limit), f"{label}.ignore_limit", minimum=1, maximum=10),
            ignore_window_minutes=_integer(raw.get("ignore_window_minutes", defaults.ignore_window_minutes), f"{label}.ignore_window_minutes", minimum=1, maximum=1440),
            mute_hours=_integer(raw.get("mute_hours", defaults.mute_hours), f"{label}.mute_hours", minimum=1, maximum=720),
        )


@dataclass(frozen=True)
class CognitionConfig:
    enabled: bool = False
    providers: Mapping[str, ProviderConfig] = field(default_factory=dict)
    roles: Mapping[LLMRole, RoleConfig] = field(default_factory=dict)
    proactive: ProactiveConfig = field(default_factory=ProactiveConfig)
    auto_local_on_budget: bool = True
    daily_call_budget: int | None = None
    daily_token_budget: int | None = None
    daily_cost_budget_usd: float | None = None
    recent_message_limit: int = HARD_RECENT_MESSAGES

    def __post_init__(self) -> None:
        _boolean(self.enabled, "enabled")
        _boolean(self.auto_local_on_budget, "auto_local_on_budget")
        if self.daily_call_budget is not None:
            _integer(self.daily_call_budget, "daily_call_budget", minimum=1, maximum=HARD_DAILY_CALL_BUDGET)
        if self.daily_token_budget is not None:
            _integer(self.daily_token_budget, "daily_token_budget", minimum=1, maximum=HARD_DAILY_TOKEN_BUDGET)
        if self.daily_cost_budget_usd is not None:
            _number(self.daily_cost_budget_usd, "daily_cost_budget_usd", minimum=0.0, maximum=HARD_DAILY_COST_BUDGET_USD)
        _integer(self.recent_message_limit, "recent_message_limit", minimum=1, maximum=HARD_RECENT_MESSAGES)
        if self.enabled:
            allowed = {LLMRole.CHAT, LLMRole.REFLECT, LLMRole.VISION}
            if len(self.providers) != 1:
                raise ConfigurationError("启用认知层时只允许一套 provider")
            if LLMRole.CHAT not in self.roles:
                raise ConfigurationError("启用认知层时必须配置 chat 角色")
            unknown = set(self.roles) - allowed
            if unknown:
                raise ConfigurationError(
                    f"不支持的角色：{sorted(str(item) for item in unknown)}；"
                    "只允许 chat 与可选的 reflect / vision"
                )
            provider_name = next(iter(self.providers))
            for role_name, role in self.roles.items():
                if role.provider != provider_name:
                    raise ConfigurationError(
                        f"{role_name} 角色引用了不存在的 provider：{role.provider}"
                    )

    @classmethod
    def disabled(cls) -> CognitionConfig:
        return cls()

    def provider_for(self, role: LLMRole) -> ProviderConfig | None:
        role_config = self.roles.get(role)
        if role_config is None:
            return None
        return self.providers.get(role_config.provider)

    def role_for(self, role: LLMRole) -> RoleConfig | None:
        return self.roles.get(role)

    @property
    def total_daily_call_budget(self) -> int:
        if self.daily_call_budget is not None:
            return self.daily_call_budget
        return sum(config.daily_call_budget for config in self.roles.values()) or HARD_DAILY_CALL_BUDGET

    @property
    def total_daily_token_budget(self) -> int:
        if self.daily_token_budget is not None:
            return self.daily_token_budget
        return sum(config.daily_token_budget for config in self.roles.values()) or HARD_DAILY_TOKEN_BUDGET

    @property
    def total_daily_cost_budget_usd(self) -> float:
        if self.daily_cost_budget_usd is not None:
            return float(self.daily_cost_budget_usd)
        return float(sum(config.daily_cost_budget_usd for config in self.roles.values())) if self.roles else HARD_DAILY_COST_BUDGET_USD


def cognition_config_path() -> Path:
    override = os.environ.get("PROJECT_PET_COGNITION_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return user_data_dir() / "cognition.json"


def load_cognition_config(path: Path | str | None = None) -> CognitionConfig:
    """读取单套配置；兼容旧版多供应商 JSON，但只取 chat 角色引用的 provider。"""

    target = Path(path) if path is not None else cognition_config_path()
    if not target.exists():
        return CognitionConfig.disabled()
    if target.stat().st_size > 256 * 1024:
        raise ConfigurationError("认知配置文件过大（上限 256 KiB）")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigurationError(f"无法读取认知配置文件：{target.name}") from exc
    root = _require_mapping(raw, "config")
    _unknown_keys(root, _TOP_KEYS, "config")
    enabled = _boolean(root.get("enabled", True), "enabled")
    proactive = ProactiveConfig.from_mapping(_require_mapping(root.get("proactive", {}), "proactive"), "proactive")
    if not enabled:
        return CognitionConfig(enabled=False, proactive=proactive)
    raw_providers = _require_mapping(root.get("providers", {}), "providers")
    raw_roles = _require_mapping(root.get("roles", {}), "roles")
    chat_raw = _require_mapping(raw_roles.get(LLMRole.CHAT.value), "roles.chat")
    role = RoleConfig.from_mapping(chat_raw, "roles.chat")
    provider_raw = _require_mapping(raw_providers.get(role.provider), f"providers.{role.provider}")
    provider = ProviderConfig.from_mapping(provider_raw, f"providers.{role.provider}")
    roles: dict[LLMRole, RoleConfig] = {LLMRole.CHAT: role}
    reflect_raw = raw_roles.get(LLMRole.REFLECT.value)
    if reflect_raw is not None:
        roles[LLMRole.REFLECT] = _load_reflect_role(
            _require_mapping(reflect_raw, "roles.reflect"), role
        )
    vision_raw = raw_roles.get(LLMRole.VISION.value)
    if vision_raw is not None:
        roles[LLMRole.VISION] = _load_vision_role(
            _require_mapping(vision_raw, "roles.vision"), role
        )
    top_calls = _optional_integer(root.get("daily_call_budget"), "daily_call_budget", minimum=1, maximum=100_000)
    top_tokens = _optional_integer(root.get("daily_token_budget"), "daily_token_budget", minimum=1, maximum=100_000_000)
    top_cost = _optional_number(root.get("daily_cost_budget_usd"), "daily_cost_budget_usd", minimum=0.0, maximum=1_000_000)
    return CognitionConfig(
        enabled=True,
        providers={role.provider: provider},
        roles=roles,
        proactive=proactive,
        auto_local_on_budget=_boolean(root.get("auto_local_on_budget", True), "auto_local_on_budget"),
        daily_call_budget=min(top_calls, HARD_DAILY_CALL_BUDGET) if top_calls is not None else None,
        daily_token_budget=min(top_tokens, HARD_DAILY_TOKEN_BUDGET) if top_tokens is not None else None,
        daily_cost_budget_usd=min(top_cost, HARD_DAILY_COST_BUDGET_USD) if top_cost is not None else None,
        recent_message_limit=min(_integer(root.get("recent_message_limit", HARD_RECENT_MESSAGES), "recent_message_limit", minimum=1, maximum=40), HARD_RECENT_MESSAGES),
    )
