"""认知层的精简领域模型：对话、用量、主动状态与失败原因。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from project_pet.domain.validation import ensure_aware, optional_aware


class LLMRole(StrEnum):
    CHAT = "chat"
    # 可选的低频反思角色：只用来给每日自述润色、把一天压成长期记忆。
    # 它不参与决策，也不生成对话回复。
    REFLECT = "reflect"
    # 可选的触发式视觉角色：只在用户明确要求“看看这个”时截一帧屏幕。
    VISION = "vision"


ROLE_LABELS: dict[str, str] = {
    LLMRole.CHAT.value: "对话",
    LLMRole.REFLECT.value: "反思",
    LLMRole.VISION.value: "看屏幕",
}


SCREEN_FOCUSES = frozenset({"left", "right", "top", "bottom", "window"})


@dataclass(frozen=True)
class ScreenRequest:
    """一次“看一眼”的取景要求；由认知层决定，截图适配器负责执行。"""

    focus: str | None = None
    motion: bool = False
    # 由窗口文字快照选出的前台/最大窗口矩形（物理像素）；仅 focus="window" 时使用。
    window_rect: tuple[int, int, int, int] | None = None

    def __post_init__(self) -> None:
        if self.focus is not None and self.focus not in SCREEN_FOCUSES:
            raise ValueError(f"focus 必须是 {sorted(SCREEN_FOCUSES)} 之一或 None")
        if not isinstance(self.motion, bool):
            raise TypeError("motion 必须是布尔值")
        if self.window_rect is not None:
            if (
                not isinstance(self.window_rect, tuple)
                or len(self.window_rect) != 4
                or not all(isinstance(value, int) and not isinstance(value, bool) for value in self.window_rect)
            ):
                raise TypeError("window_rect 必须是四个整数")
            if self.window_rect[2] <= 0 or self.window_rect[3] <= 0:
                raise ValueError("window_rect 的宽高必须大于 0")


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageKind(StrEnum):
    CHAT = "chat"
    PROACTIVE = "proactive"
    ERROR = "error"


@dataclass(frozen=True)
class ChatMessage:
    id: int
    role: MessageRole
    kind: MessageKind
    content: str
    created_at: datetime
    provider: str | None = None
    model: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    conversation_id: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id <= 0:
            raise ValueError("消息 id 必须是正整数")
        if not isinstance(self.role, MessageRole):
            raise TypeError("role 必须是 MessageRole")
        if not isinstance(self.kind, MessageKind):
            raise TypeError("kind 必须是 MessageKind")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("消息内容不能为空")
        if len(self.content) > 4000:
            raise ValueError("消息内容不能超过 4000 个字符")
        if self.role is MessageRole.USER and self.kind is not MessageKind.CHAT:
            raise ValueError("用户消息只能是普通对话")
        ensure_aware(self.created_at, "created_at")
        if self.provider is not None and (not isinstance(self.provider, str) or not self.provider.strip()):
            raise ValueError("provider 必须是非空字符串或 None")
        if self.model is not None and (not isinstance(self.model, str) or not self.model.strip()):
            raise ValueError("model 必须是非空字符串或 None")
        if isinstance(self.conversation_id, bool) or not isinstance(self.conversation_id, int) or self.conversation_id <= 0:
            raise ValueError("conversation_id 必须是正整数")


@dataclass(frozen=True)
class PromptMessage:
    """发给模型的一条消息；只承载本次任务的有界内容。"""

    role: str
    content: str
    image_url: str | None = None

    def __post_init__(self) -> None:
        if self.role not in {"system", "user", "assistant"}:
            raise ValueError("PromptMessage.role 只能是 system、user 或 assistant")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("PromptMessage.content 不能为空")
        if self.image_url is not None:
            if not isinstance(self.image_url, str) or not self.image_url.startswith(
                ("data:image/png;base64,", "data:image/jpeg;base64,")
            ):
                raise ValueError("PromptMessage.image_url 必须是 PNG/JPEG data URL")


@dataclass(frozen=True)
class LLMResponse:
    content: str
    role: LLMRole
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    usage_reported: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.role, LLMRole):
            raise TypeError("role 必须是 LLMRole")
        for label, value in (("input_tokens", self.input_tokens), ("output_tokens", self.output_tokens)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        if not math.isfinite(self.cost_usd) or self.cost_usd < 0:
            raise ValueError("cost_usd 必须是非负有限数字")
        if not math.isfinite(self.latency_ms) or self.latency_ms < 0:
            raise ValueError("latency_ms 必须是非负有限数字")
        if not isinstance(self.usage_reported, bool):
            raise TypeError("usage_reported 必须是布尔值")


@dataclass(frozen=True)
class RoleUsageSummary:
    role: LLMRole
    calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    call_budget: int
    token_budget: int
    cost_budget_usd: float
    exhausted: bool


@dataclass(frozen=True)
class BudgetOverview:
    calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    call_budget: int
    token_budget: int
    cost_budget_usd: float
    roles: tuple[RoleUsageSummary, ...]
    global_exhausted: bool
    local_only: bool
    auto_local_on_budget: bool
    local_reason: str | None = None


@dataclass(frozen=True)
class RoleStatus:
    role: LLMRole
    configured: bool
    credential_present: bool
    circuit_open: bool
    budget_available: bool
    provider: str | None = None
    model: str | None = None
    reason: str | None = None

    @property
    def ready(self) -> bool:
        return self.configured and self.credential_present and not self.circuit_open and self.budget_available


@dataclass(frozen=True)
class UsageTotals:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0

    def __post_init__(self) -> None:
        for label, value in (("calls", self.calls), ("input_tokens", self.input_tokens), ("output_tokens", self.output_tokens), ("total_tokens", self.total_tokens)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        if not math.isfinite(self.cost_usd) or self.cost_usd < 0:
            raise ValueError("cost_usd 必须是非负有限数字")


@dataclass(frozen=True)
class UsageRecord:
    id: int
    occurred_at: datetime
    role: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    success: bool
    failure_kind: str | None
    latency_ms: float

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id <= 0:
            raise ValueError("用量 id 必须是正整数")
        ensure_aware(self.occurred_at, "occurred_at")
        for label, value in (("role", self.role), ("provider", self.provider), ("model", self.model)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"用量 {label} 不能为空")
        for label, value in (("input_tokens", self.input_tokens), ("output_tokens", self.output_tokens), ("total_tokens", self.total_tokens)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"用量 {label} 必须是非负整数")
        if not math.isfinite(self.cost_usd) or self.cost_usd < 0:
            raise ValueError("用量 cost_usd 必须是非负有限数字")
        if not isinstance(self.success, bool):
            raise TypeError("用量 success 必须是布尔值")
        if self.failure_kind is not None and not isinstance(self.failure_kind, str):
            raise TypeError("用量 failure_kind 必须是字符串或 None")
        if not math.isfinite(self.latency_ms) or self.latency_ms < 0:
            raise ValueError("用量 latency_ms 必须是非负有限数字")


@dataclass(frozen=True)
class ProactiveState:
    last_proactive_at: datetime | None = None
    last_user_at: datetime | None = None
    awaiting_reply_since: datetime | None = None
    ignored_streak: int = 0
    delivered_date: str | None = None
    delivered_today: int = 0
    muted_until: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        for label, value in (("last_proactive_at", self.last_proactive_at), ("last_user_at", self.last_user_at), ("awaiting_reply_since", self.awaiting_reply_since), ("muted_until", self.muted_until), ("updated_at", self.updated_at)):
            optional_aware(value, label)
        if isinstance(self.ignored_streak, bool) or not isinstance(self.ignored_streak, int) or self.ignored_streak < 0:
            raise ValueError("ignored_streak 必须是非负整数")
        if isinstance(self.delivered_today, bool) or not isinstance(self.delivered_today, int) or self.delivered_today < 0:
            raise ValueError("delivered_today 必须是非负整数")


@dataclass(frozen=True)
class ChatTurnResult:
    user_message: ChatMessage
    assistant_message: ChatMessage
    error_code: str | None = None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
