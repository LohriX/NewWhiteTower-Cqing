"""统一异步 LLM 客户端：OpenAI-compatible、预算、重试、熔断与用量账本。"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

import httpx

from project_pet.cognition.budget import (
    UsageLedger,
    estimate_message_tokens,
    estimate_tokens,
    local_day_bounds,
)
from project_pet.cognition.config import CognitionConfig, ProviderConfig, RoleConfig
from project_pet.cognition.credentials import read_credential
from project_pet.cognition.errors import (
    AuthenticationError,
    BudgetExceededError,
    CircuitOpenError,
    CognitionError,
    MalformedResponseError,
    MissingCredentialError,
    NotConfiguredError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from project_pet.cognition.models import (
    BudgetOverview,
    LLMResponse,
    LLMRole,
    PromptMessage,
    ROLE_LABELS,
    RoleStatus,
    RoleUsageSummary,
    utc_now,
)
from project_pet.domain.ports import CognitionStore

logger = logging.getLogger(__name__)


def _message_payload(message: PromptMessage) -> dict[str, object]:
    if message.image_url is None:
        content: object = message.content
    else:
        content = [
            {"type": "text", "text": message.content},
            {
                "type": "image_url",
                "image_url": {"url": message.image_url, "detail": "high"},
            },
        ]
    return {"role": message.role, "content": content}


@dataclass
class _Circuit:
    failures: int = 0
    open_until: datetime | None = None


class _Retry(Exception):
    """一次可重试的失败：再由重试循环决定等多久、还是就此放弃。"""

    def __init__(self, error: CognitionError, message: str, delay: float | None = None) -> None:
        super().__init__(message)
        self.error = error
        self.message = message
        self.delay = delay


class OpenAICompatibleClient:
    """只依赖 OpenAI-compatible `/chat/completions` 基础协议；业务层不感知供应商差异。"""

    def __init__(
        self,
        config: CognitionConfig,
        store: CognitionStore,
        *,
        clock=utc_now,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep=asyncio.sleep,
        environ: Mapping[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._store = store
        self._clock = clock
        self._sleep = sleep
        self._environ = environ
        self._circuits: dict[str, _Circuit] = {}
        self._locks: dict[LLMRole, asyncio.Lock] = {}
        self._usage = UsageLedger(config, store, clock=clock)
        self._owns_http = http_client is None
        if http_client is not None:
            self._http = http_client
        else:
            self._http = httpx.AsyncClient(
                transport=transport,
                follow_redirects=False,
            )

    @property
    def config(self) -> CognitionConfig:
        return self._config

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("认知层的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _role_config(self, role: LLMRole) -> tuple[RoleConfig, ProviderConfig]:
        if not isinstance(role, LLMRole):
            raise TypeError("role 必须是 LLMRole")
        if not self._config.enabled:
            raise NotConfiguredError("未启用认知模型，桌宠会继续在本地自主运行。")
        role_config = self._config.role_for(role)
        provider = self._config.provider_for(role)
        if role_config is None or provider is None:
            raise NotConfiguredError(
                f"尚未配置「{ROLE_LABELS.get(role.value, role.value)}」模型角色，桌宠会继续在本地自主运行。"
            )
        return role_config, provider

    def _circuit(self, provider_name: str) -> _Circuit:
        circuit = self._circuits.get(provider_name)
        if circuit is None:
            circuit = _Circuit()
            self._circuits[provider_name] = circuit
        return circuit

    def _circuit_is_open(self, provider_name: str, now: datetime) -> bool:
        circuit = self._circuit(provider_name)
        if circuit.open_until is None:
            return False
        if now < circuit.open_until:
            return True
        circuit.failures = 0
        circuit.open_until = None
        return False

    def _circuit_success(self, provider_name: str) -> None:
        circuit = self._circuit(provider_name)
        circuit.failures = 0
        circuit.open_until = None

    def _circuit_failure(
        self, provider_name: str, now: datetime, provider: ProviderConfig
    ) -> None:
        circuit = self._circuit(provider_name)
        circuit.failures += 1
        if circuit.failures >= provider.circuit_failure_threshold:
            circuit.open_until = now + timedelta(seconds=provider.circuit_cooldown_seconds)

    def budget_overview(self, *, now: datetime | None = None) -> BudgetOverview:
        """委派给独立用量账本；对外签名保持兼容。"""

        return self._usage.budget_overview(now=now)

    def budget_local_active(self, *, now: datetime | None = None) -> bool:
        return self._usage.budget_local_active(now=now)

    def usage_summary(self, role: LLMRole, *, now: datetime | None = None) -> RoleUsageSummary:
        role_config, _provider = self._role_config(role)
        return self._usage.role_summary(role, role_config, now=now)

    def _credential(self, provider: ProviderConfig) -> str | None:
        return read_credential(
            provider.api_key_env,
            provider.credential_target,
            environ=self._environ,
        )

    def role_status(self, role: LLMRole, *, now: datetime | None = None) -> RoleStatus:
        if not isinstance(role, LLMRole):
            raise TypeError("role 必须是 LLMRole")
        moment = now.astimezone(timezone.utc) if now is not None else self._now()
        if not self._config.enabled:
            return RoleStatus(
                role=role,
                configured=False,
                credential_present=False,
                circuit_open=False,
                budget_available=False,
                reason="未启用认知模型 · 本地自主运行",
            )
        role_config = self._config.role_for(role)
        provider = self._config.provider_for(role)
        if role_config is None or provider is None:
            return RoleStatus(
                role=role,
                configured=False,
                credential_present=False,
                circuit_open=False,
                budget_available=False,
                reason="尚未配置该模型角色 · 本地自主运行",
            )
        credential_present = bool(self._credential(provider))
        circuit_open = self._circuit_is_open(role_config.provider, moment)
        summary = self._usage.role_summary(role, role_config, now=moment)
        overview = self.budget_overview(now=moment)
        global_block = overview.local_only or overview.global_exhausted
        budget_available = not summary.exhausted and not global_block
        reason: str | None = None
        if not credential_present:
            reason = "已配置模型，但未找到 API Key · 本地自主运行"
        elif global_block:
            reason = overview.local_reason or "今日模型总预算已用完 · 保持本地模式"
        elif circuit_open:
            reason = "模型服务暂时熔断 · 稍后再试"
        elif not budget_available:
            if role is LLMRole.CHAT:
                reason = "今日模型预算已用完 · 保持本地模式"
            else:
                label = ROLE_LABELS.get(role.value, role.value)
                reason = f"今日{label}模型预算已用完 · 仅该角色保持本地运行"
        return RoleStatus(
            role=role,
            configured=True,
            credential_present=credential_present,
            circuit_open=circuit_open,
            budget_available=budget_available,
            provider=role_config.provider,
            model=role_config.model,
            reason=reason,
        )



    @staticmethod
    def _usage_tokens(data: object) -> tuple[int, int] | None:
        if not isinstance(data, dict):
            return None
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return None
        raw_input = usage.get("prompt_tokens", usage.get("input_tokens"))
        raw_output = usage.get("completion_tokens", usage.get("output_tokens"))
        if (
            isinstance(raw_input, bool)
            or isinstance(raw_output, bool)
            or not isinstance(raw_input, (int, float))
            or not isinstance(raw_output, (int, float))
        ):
            return None
        input_tokens = int(max(0, round(raw_input)))
        output_tokens = int(max(0, round(raw_output)))
        return input_tokens, output_tokens

    @staticmethod
    def _response_json(response: httpx.Response) -> dict[str, object] | None:
        try:
            decoded = response.json()
        except ValueError:
            return None
        return decoded if isinstance(decoded, dict) else None

    @staticmethod
    def _message_content(data: Mapping[str, object]) -> str | None:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        first = choices[0]
        if not isinstance(first, dict):
            return None
        message = first.get("message")
        if not isinstance(message, dict):
            return None
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            return None
        return content.strip()

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        raw = response.headers.get("Retry-After")
        if raw is None:
            return None
        try:
            value = float(raw.strip())
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        return max(0.0, min(value, 30.0))

    async def complete(
        self,
        role: LLMRole,
        messages: Sequence[PromptMessage],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        role_config, provider = self._role_config(role)
        normalized = tuple(messages)
        if not normalized or any(not isinstance(item, PromptMessage) for item in normalized):
            raise ValueError("messages 必须是非空的 PromptMessage 序列")
        api_key = self._credential(provider)
        if not api_key:
            raise MissingCredentialError()
        lock = self._locks.setdefault(role, asyncio.Lock())
        async with lock:
            return await self._complete_locked(
                role=role,
                role_config=role_config,
                provider=provider,
                api_key=api_key,
                messages=normalized,
                json_mode=json_mode,
                max_tokens=max_tokens,
            )

    async def _complete_locked(
        self,
        *,
        role: LLMRole,
        role_config: RoleConfig,
        provider: ProviderConfig,
        api_key: str,
        messages: tuple[PromptMessage, ...],
        json_mode: bool,
        max_tokens: int | None,
    ) -> LLMResponse:
        """预算与熔断闸门在这里，单次往返与各类失败处理交给 _attempt。"""

        provider_name = role_config.provider
        for attempt in range(provider.max_retries + 1):
            now = self._now()
            if self._config.auto_local_on_budget and self.budget_local_active(now=now):
                raise BudgetExceededError("今日模型预算已用完，已自动切换到本地模式。")
            if self._circuit_is_open(provider_name, now):
                raise CircuitOpenError()
            try:
                return await self._attempt(
                    role=role,
                    role_config=role_config,
                    provider=provider,
                    provider_name=provider_name,
                    api_key=api_key,
                    messages=messages,
                    json_mode=json_mode,
                    max_tokens=max_tokens,
                    now=now,
                    attempt=attempt,
                )
            except _Retry as pending:
                if attempt >= provider.max_retries:
                    logger.warning("%s attempt=%d", pending.message, attempt + 1)
                    raise pending.error from None
                await self._sleep(self._retry_delay(pending, provider, attempt))
        raise ProviderUnavailableError()  # 循环里要么返回要么抛出，这里只为类型收口。

    @staticmethod
    def _retry_delay(pending: _Retry, provider: ProviderConfig, attempt: int) -> float:
        if pending.delay is not None:
            return pending.delay
        return provider.retry_backoff_seconds * (2**attempt)

    async def _attempt(
        self,
        *,
        role: LLMRole,
        role_config: RoleConfig,
        provider: ProviderConfig,
        provider_name: str,
        api_key: str,
        messages: tuple[PromptMessage, ...],
        json_mode: bool,
        max_tokens: int | None,
        now: datetime,
        attempt: int,
    ) -> LLMResponse:
        """跑一次 HTTP 往返：成功返回响应，可重试的失败抛 _Retry，终态失败直接抛。"""

        url = provider.base_url.rstrip("/") + "/chat/completions"
        plan = self._usage.reserve(
            role=role,
            role_config=role_config,
            provider=provider,
            messages=messages,
            max_tokens=max_tokens,
            now=now,
        )
        payload: dict[str, object] = {
            "model": role_config.model,
            "messages": [_message_payload(message) for message in messages],
            "max_tokens": plan.output_cap,
            "temperature": role_config.temperature,
            "stream": False,
        }
        if json_mode and provider.json_mode:
            payload["response_format"] = {"type": "json_object"}
        prompt_estimate = plan.prompt_estimate
        output_cap = plan.output_cap
        started = time.perf_counter()
        try:
            response = await self._http.post(
                url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=provider.timeout_seconds,
            )
        except httpx.TimeoutException:
            latency_ms = (time.perf_counter() - started) * 1000
            self._record_failure(
                role=role,
                role_config=role_config,
                provider_name=provider_name,
                now=now,
                failure_kind="timeout",
                latency_ms=latency_ms,
            )
            self._circuit_failure(provider_name, self._now(), provider)
            raise _Retry(
                ProviderTimeoutError(), f"LLM 超时 role={role.value} provider={provider_name}"
            ) from None
        except (httpx.HTTPError, OSError):
            latency_ms = (time.perf_counter() - started) * 1000
            self._record_failure(
                role=role,
                role_config=role_config,
                provider_name=provider_name,
                now=now,
                failure_kind="network",
                latency_ms=latency_ms,
            )
            self._circuit_failure(provider_name, self._now(), provider)
            raise _Retry(
                ProviderUnavailableError(), f"LLM 网络失败 role={role.value} provider={provider_name}"
            ) from None
        latency_ms = (time.perf_counter() - started) * 1000
        if response.status_code == 200:
            return self._record_success(
                response=response,
                role=role,
                role_config=role_config,
                provider=provider,
                provider_name=provider_name,
                now=now,
                latency_ms=latency_ms,
                prompt_estimate=prompt_estimate,
                output_cap=output_cap,
            )
        raise self._status_failure(
            response=response,
            role=role,
            role_config=role_config,
            provider=provider,
            provider_name=provider_name,
            now=now,
            latency_ms=latency_ms,
            attempt=attempt,
        )

    def _record_failure(
        self,
        *,
        role: LLMRole,
        role_config: RoleConfig,
        provider_name: str,
        now: datetime,
        failure_kind: str,
        latency_ms: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        """失败也要记账：一次没成的调用同样会消耗预算判断所需的事实。"""

        self._usage.record_usage(
            occurred_at=now,
            role=role,
            provider=provider_name,
            model=role_config.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            success=False,
            failure_kind=failure_kind,
            latency_ms=latency_ms,
        )

    def _record_success(
        self,
        *,
        response: httpx.Response,
        role: LLMRole,
        role_config: RoleConfig,
        provider: ProviderConfig,
        provider_name: str,
        now: datetime,
        latency_ms: float,
        prompt_estimate: int,
        output_cap: int,
    ) -> LLMResponse:
        data = self._response_json(response)
        usage_tokens = self._usage_tokens(data)
        content = self._message_content(data) if data is not None else None
        if not content:
            # 200 但没有可用内容：算一次畸形响应，不重试——再问一遍通常也一样。
            input_tokens = usage_tokens[0] if usage_tokens is not None else prompt_estimate
            output_tokens = usage_tokens[1] if usage_tokens is not None else output_cap
            self._record_failure(
                role=role,
                role_config=role_config,
                provider_name=provider_name,
                now=now,
                failure_kind="malformed_response",
                latency_ms=latency_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=self._usage.cost(provider, input_tokens, output_tokens),
            )
            self._circuit_failure(provider_name, self._now(), provider)
            logger.warning(
                "LLM 返回畸形响应 role=%s provider=%s reason=%s",
                role.value,
                provider_name,
                "not_json_object" if data is None else "missing_choices_or_content",
            )
            raise MalformedResponseError() from None
        if usage_tokens is None:
            input_tokens, output_tokens = prompt_estimate, estimate_tokens(content)
        else:
            input_tokens, output_tokens = usage_tokens
        cost = self._usage.cost(provider, input_tokens, output_tokens)
        self._usage.record_usage(
            occurred_at=now,
            role=role,
            provider=provider_name,
            model=role_config.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            success=True,
            failure_kind=None,
            latency_ms=latency_ms,
        )
        self._circuit_success(provider_name)
        logger.info(
            "LLM 调用成功 role=%s provider=%s model=%s input=%d output=%d cost=%.6f latency=%.0fms",
            role.value,
            provider_name,
            role_config.model,
            input_tokens,
            output_tokens,
            cost,
            latency_ms,
        )
        return LLMResponse(
            content=content,
            role=role,
            provider=provider_name,
            model=role_config.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            latency_ms=round(latency_ms, 3),
            usage_reported=usage_tokens is not None,
        )

    def _status_failure(
        self,
        *,
        response: httpx.Response,
        role: LLMRole,
        role_config: RoleConfig,
        provider: ProviderConfig,
        provider_name: str,
        now: datetime,
        latency_ms: float,
        attempt: int,
    ) -> _Retry:
        """非 200 的分类：返回 _Retry 表示可再试，直接抛表示终态。"""

        status = response.status_code
        if status == 429:
            failure_kind = "rate_limited"
        elif status >= 500:
            failure_kind = "server_error"
        elif status in (401, 403):
            failure_kind = "authentication"
        elif 300 <= status < 400:
            failure_kind = "redirect_blocked"
        elif status in (400, 404, 422):
            failure_kind = "request_rejected"
        else:
            failure_kind = "http_error"
        self._record_failure(
            role=role,
            role_config=role_config,
            provider_name=provider_name,
            now=now,
            failure_kind=failure_kind,
            latency_ms=latency_ms,
        )
        if status in (401, 403):
            logger.warning("LLM 鉴权失败 role=%s provider=%s status=%d", role.value, provider_name, status)
            raise AuthenticationError() from None
        if status == 429:
            delay = self._retry_after_seconds(response)
            if delay is None:
                delay = provider.retry_backoff_seconds * (2**attempt)
            return _Retry(
                RateLimitError(), f"LLM 被限流 role={role.value} provider={provider_name}", delay
            )
        if status >= 500:
            self._circuit_failure(provider_name, self._now(), provider)
            return _Retry(
                ProviderUnavailableError(),
                f"LLM 服务端错误 role={role.value} provider={provider_name} status={status}",
            )
        logger.warning("LLM 请求被拒绝 role=%s provider=%s status=%d", role.value, provider_name, status)
        raise ProviderRequestError() from None

class LLMClient(Protocol):
    """给服务层使用的协议；测试可注入轻量假实现。"""

    async def complete(
        self,
        role: LLMRole,
        messages: Sequence[PromptMessage],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...

    def role_status(self, role: LLMRole, *, now: datetime | None = None) -> RoleStatus: ...

    def usage_summary(
        self, role: LLMRole, *, now: datetime | None = None
    ) -> RoleUsageSummary: ...

    async def aclose(self) -> None: ...
