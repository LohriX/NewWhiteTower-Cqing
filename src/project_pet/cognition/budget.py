"""认知调用的用量账本：Token 估算、每日预算、预留和失败/成功记账。

这里不发 HTTP、不处理重试与熔断；客户端在请求前调用 ``reserve``，拿到允许的
输出上限后再真正发包。预算状态只属于本进程，用量事实保存在既有 usage 表。
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from project_pet.cognition.config import CognitionConfig, ProviderConfig, RoleConfig
from project_pet.cognition.errors import BudgetExceededError, CognitionError
from project_pet.cognition.models import (
    BudgetOverview,
    LLMRole,
    PromptMessage,
    ROLE_LABELS,
    RoleUsageSummary,
    UsageTotals,
    utc_now,
)
from project_pet.domain.ports import CognitionStore

logger = logging.getLogger(__name__)


def estimate_tokens(text: str) -> int:
    """保守估算 Token：非 ASCII 字符 1.5、ASCII 字符 0.25，向上取整。"""

    if not isinstance(text, str):
        raise TypeError("text 必须是字符串")
    non_ascii = sum(1 for character in text if ord(character) > 127)
    ascii_count = len(text) - non_ascii
    estimate = non_ascii * 1.5 + ascii_count * 0.25
    return max(1, int(math.ceil(estimate)))


def estimate_message_tokens(message: PromptMessage) -> int:
    """文本按字符估算；一张图按固定上限计入，避免把 base64 当正文。"""

    tokens = estimate_tokens(message.content)
    if message.image_url is not None:
        # 1600px 宽的截图在许多兼容供应商上约 1k–1.5k tokens；保守多算一些。
        tokens += 1_600
    return tokens


def local_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """返回本机本地自然日对应的 UTC 起止时刻，左闭右开。"""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now 必须带时区")
    local_now = now.astimezone()
    start_local = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


@dataclass(frozen=True)
class BudgetPlan:
    """一次请求被预算允许的提示估算与最大输出 Token。"""

    prompt_estimate: int
    output_cap: int


class UsageLedger:
    """按本地自然日统计用量；预算耗尽时决定是否自动转本地模式。"""

    def __init__(
        self,
        config: CognitionConfig,
        store: CognitionStore,
        *,
        clock=utc_now,
    ) -> None:
        self._config = config
        self._store = store
        self._clock = clock
        # 只有总预算或 chat 角色触顶才停止全部模型调用；reflect / vision
        # 是可选的并行角色，它们各自触顶时只关闭自己，不能把聊天拖进本地模式。
        self._global_tripped_day: str | None = None
        self._role_tripped_days: dict[LLMRole, str] = {}

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("认知层的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    @staticmethod
    def cost(provider: ProviderConfig, input_tokens: int, output_tokens: int) -> float:
        return round(
            input_tokens * provider.input_price_per_million / 1_000_000
            + output_tokens * provider.output_price_per_million / 1_000_000,
            8,
        )

    def _summary(
        self, role: LLMRole, role_config: RoleConfig, now: datetime
    ) -> RoleUsageSummary:
        start, end = local_day_bounds(now)
        usage: UsageTotals = self._store.usage_between(start, end, role=role.value)
        cost_exhausted = self._cost_exhausted(
            usage.cost_usd, role_config.daily_cost_budget_usd
        )
        exhausted = (
            usage.calls >= role_config.daily_call_budget
            or usage.total_tokens >= role_config.daily_token_budget
            or cost_exhausted
            or self._role_tripped_today(role, now)
        )
        return RoleUsageSummary(
            role=role,
            calls=usage.calls,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=usage.cost_usd,
            call_budget=role_config.daily_call_budget,
            token_budget=role_config.daily_token_budget,
            cost_budget_usd=role_config.daily_cost_budget_usd,
            exhausted=exhausted,
        )

    @staticmethod
    def _cost_exhausted(usage_cost: float, budget: float) -> bool:
        # 0 预算表示“不允许产生费用”；只有实际产生费用后才视为耗尽。
        return usage_cost > 0 if budget == 0 else usage_cost >= budget

    def _budget_day_key(self, now: datetime) -> str:
        return now.astimezone().date().isoformat()

    def _global_tripped_today(self, now: datetime) -> bool:
        if self._global_tripped_day == self._budget_day_key(now):
            return True
        self._global_tripped_day = None
        return False

    def _role_tripped_today(self, role: LLMRole, now: datetime) -> bool:
        if self._role_tripped_days.get(role) == self._budget_day_key(now):
            return True
        self._role_tripped_days.pop(role, None)
        return False

    @staticmethod
    def _optional_role_message(role: LLMRole, kind: str) -> str:
        label = ROLE_LABELS.get(role.value, role.value)
        return f"今日{label}模型{kind}预算已用完，仅该角色保持本地运行。"

    def _trip_budget(
        self,
        now: datetime,
        message: str,
        *,
        role: LLMRole | None = None,
    ) -> None:
        if self._config.auto_local_on_budget:
            day = self._budget_day_key(now)
            if role in (None, LLMRole.CHAT):
                self._global_tripped_day = day
            else:
                self._role_tripped_days[role] = day
            raise BudgetExceededError(message)
        raise BudgetExceededError(message.replace("，已自动切换到本地模式", ""))

    def role_summary(
        self, role: LLMRole, role_config: RoleConfig, *, now: datetime | None = None
    ) -> RoleUsageSummary:
        moment = now.astimezone(timezone.utc) if now is not None else self._now()
        return self._summary(role, role_config, moment)

    def budget_overview(self, *, now: datetime | None = None) -> BudgetOverview:
        """返回今日全部角色合计用量与是否已进入自动本地模式。"""

        moment = now.astimezone(timezone.utc) if now is not None else self._now()
        start, end = local_day_bounds(moment)
        usage: UsageTotals = self._store.usage_between(start, end)
        summaries: list[RoleUsageSummary] = []
        if self._config.enabled:
            for role in LLMRole:
                role_config = self._config.role_for(role)
                provider = self._config.provider_for(role)
                if role_config is not None and provider is not None:
                    summaries.append(self._summary(role, role_config, moment))
        call_budget = self._config.total_daily_call_budget
        token_budget = self._config.total_daily_token_budget
        cost_budget = self._config.total_daily_cost_budget_usd
        global_exhausted = (
            usage.calls >= call_budget
            or usage.total_tokens >= token_budget
            or self._cost_exhausted(usage.cost_usd, cost_budget)
        )
        # reflect / vision 是可选能力：它们用尽时只关闭自己，不能把对话也拖进本地模式。
        chat_exhausted = any(
            item.role is LLMRole.CHAT and item.exhausted for item in summaries
        )
        tripped = self._global_tripped_today(moment)
        chat_tripped = self._role_tripped_today(LLMRole.CHAT, moment)
        local_only = bool(
            self._config.enabled
            and self._config.auto_local_on_budget
            and (global_exhausted or chat_exhausted or tripped or chat_tripped)
        )
        return BudgetOverview(
            calls=usage.calls,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=usage.cost_usd,
            call_budget=call_budget,
            token_budget=token_budget,
            cost_budget_usd=cost_budget,
            roles=tuple(summaries),
            global_exhausted=global_exhausted,
            local_only=local_only,
            auto_local_on_budget=self._config.auto_local_on_budget,
            local_reason=(
                "今日模型预算已用完 · 已自动切换到本地模式"
                if local_only
                else ("今日模型总预算已用完 · 保持本地模式" if global_exhausted else None)
            ),
        )

    def budget_local_active(self, *, now: datetime | None = None) -> bool:
        if not self._config.enabled or not self._config.auto_local_on_budget:
            return False
        return self.budget_overview(now=now).local_only

    def record_usage(
        self,
        *,
        occurred_at: datetime,
        role: LLMRole,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        success: bool,
        failure_kind: str | None,
        latency_ms: float,
    ) -> None:
        try:
            self._store.append_usage(
                occurred_at=occurred_at,
                role=role.value,
                provider=provider,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd,
                success=success,
                failure_kind=failure_kind,
                latency_ms=round(latency_ms, 3),
            )
        except Exception:
            logger.error("写入 LLM 用量账本失败 role=%s provider=%s", role.value, provider)
            raise CognitionError(
                "用量账本写入失败，本次认知调用已停止；本地自主活动不受影响。",
                code="usage_ledger_error",
            ) from None

    def reserve(
        self,
        *,
        role: LLMRole,
        role_config: RoleConfig,
        provider: ProviderConfig,
        messages: Sequence[PromptMessage],
        max_tokens: int | None,
        now: datetime,
    ) -> BudgetPlan:
        """请求前检查总额与角色配额，返回允许的输出 Token 上限。"""

        start, end = local_day_bounds(now)
        role_usage = self._store.usage_between(start, end, role=role.value)
        total_usage = self._store.usage_between(start, end)
        if role not in (LLMRole.CHAT,) and self._role_tripped_today(role, now):
            raise BudgetExceededError(self._optional_role_message(role, "额度"))
        total_calls = self._config.total_daily_call_budget
        total_tokens = self._config.total_daily_token_budget
        total_cost = self._config.total_daily_cost_budget_usd
        if total_usage.calls + 1 > total_calls:
            self._trip_budget(now, "今日模型调用总预算已用完，已自动切换到本地模式。")
        if role_usage.calls + 1 > role_config.daily_call_budget:
            message = (
                "今日模型调用次数预算已用完，已自动切换到本地模式。"
                if role is LLMRole.CHAT
                else self._optional_role_message(role, "调用次数")
            )
            self._trip_budget(now, message, role=role)
        prompt_estimate = sum(estimate_message_tokens(message) for message in messages) + 16
        total_remaining = total_tokens - total_usage.total_tokens - prompt_estimate
        if total_remaining < 1:
            self._trip_budget(now, "今日模型 Token 总预算已用完，已自动切换到本地模式。")
        remaining_tokens = (
            role_config.daily_token_budget - role_usage.total_tokens - prompt_estimate
        )
        if remaining_tokens < 1:
            message = (
                "今日模型 Token 预算已用完，已自动切换到本地模式。"
                if role is LLMRole.CHAT
                else self._optional_role_message(role, " Token ")
            )
            self._trip_budget(now, message, role=role)
        requested_output = role_config.max_tokens if max_tokens is None else max_tokens
        if (
            isinstance(requested_output, bool)
            or not isinstance(requested_output, int)
            or requested_output < 1
        ):
            raise ValueError("max_tokens 必须是正整数")
        output_cap = min(
            requested_output, role_config.max_tokens, remaining_tokens, total_remaining
        )
        worst_case_cost = self.cost(provider, prompt_estimate, output_cap)
        if total_usage.cost_usd + worst_case_cost > total_cost + 1e-12:
            self._trip_budget(now, "今日模型费用总预算已用完，已自动切换到本地模式。")
        if role_usage.cost_usd + worst_case_cost > role_config.daily_cost_budget_usd + 1e-12:
            message = (
                "今日模型费用预算已用完，已自动切换到本地模式。"
                if role is LLMRole.CHAT
                else self._optional_role_message(role, "费用")
            )
            self._trip_budget(now, message, role=role)
        return BudgetPlan(prompt_estimate=prompt_estimate, output_cap=output_cap)
