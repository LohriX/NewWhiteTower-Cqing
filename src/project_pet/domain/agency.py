"""本地行动权限的领域模型：等级、白名单能力、审计记录与快照。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Mapping


class AgencyLevel(StrEnum):
    """权限从低到高；full 也只覆盖白名单动作，不是任意系统权限。"""

    OBSERVE = "observe"
    SUGGEST = "suggest"
    ACT = "act"
    FULL = "full"


AGENCY_LEVEL_LABELS: dict[str, str] = {
    AgencyLevel.OBSERVE.value: "只看不做",
    AgencyLevel.SUGGEST.value: "只提建议",
    AgencyLevel.ACT.value: "可做可撤销",
    AgencyLevel.FULL.value: "完全（仅白名单）",
}


class AgencyCapability(StrEnum):
    """宠物被允许执行的本地动作；没有列进来的能力一律不可用。"""

    SHOW_BUBBLE = "show_bubble"
    OPEN_CHAT = "open_chat"


AGENCY_CAPABILITY_LABELS: dict[str, str] = {
    AgencyCapability.SHOW_BUBBLE.value: "在桌面气泡里说话",
    AgencyCapability.OPEN_CHAT.value: "主动打开聊天窗",
}


class AgencyStatus(StrEnum):
    APPLIED = "applied"
    UNDONE = "undone"
    DENIED = "denied"
    FAILED = "failed"
    EXPIRED = "expired"


AGENCY_STATUS_LABELS: dict[str, str] = {
    AgencyStatus.APPLIED.value: "已执行",
    AgencyStatus.UNDONE.value: "已撤销",
    AgencyStatus.DENIED.value: "被拒绝",
    AgencyStatus.FAILED.value: "执行失败",
    AgencyStatus.EXPIRED.value: "已过期",
}


@dataclass(frozen=True)
class AgencyLimits:
    """硬上限；配置文件只能调低，加载时会夹取。"""

    acts_per_hour: int = 6
    acts_per_day: int = 20
    undo_ttl_hours: int = 24

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("acts_per_hour", self.acts_per_hour, 6),
            ("acts_per_day", self.acts_per_day, 20),
            ("undo_ttl_hours", self.undo_ttl_hours, 72),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
                raise ValueError(f"{name} 必须是 1 到 {maximum} 的整数")


@dataclass(frozen=True)
class AgencyConfig:
    """`agency.json` 解析后的只读配置。默认值刻意保守。"""

    enabled: bool = True
    level: AgencyLevel = AgencyLevel.SUGGEST
    capabilities: Mapping[str, bool] = field(
        default_factory=lambda: {
            AgencyCapability.SHOW_BUBBLE.value: True,
            AgencyCapability.OPEN_CHAT.value: False,
        }
    )
    limits: AgencyLimits = field(default_factory=AgencyLimits)

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled 必须是布尔值")
        if not isinstance(self.level, AgencyLevel):
            raise ValueError("level 必须是 AgencyLevel")
        if not isinstance(self.limits, AgencyLimits):
            raise ValueError("limits 必须是 AgencyLimits")
        for key, value in self.capabilities.items():
            if key not in AGENCY_CAPABILITY_LABELS:
                raise ValueError(f"未知能力：{key}")
            if not isinstance(value, bool):
                raise ValueError(f"capabilities.{key} 必须是布尔值")

    def allows(self, capability: AgencyCapability) -> bool:
        return bool(self.capabilities.get(capability.value, False))


@dataclass(frozen=True)
class AgencyDecision:
    allowed: bool
    capability: AgencyCapability
    reason: str


@dataclass(frozen=True)
class AgencyAction:
    id: int
    capability: AgencyCapability
    level: AgencyLevel
    status: AgencyStatus
    summary: str
    payload: Mapping[str, object]
    created_at: datetime
    expires_at: datetime | None
    undone_at: datetime | None = None

    @property
    def can_undo(self) -> bool:
        return self.status is AgencyStatus.APPLIED


@dataclass(frozen=True)
class AgencyActionView:
    id: int
    capability_label: str
    summary: str
    status_label: str
    created_at: datetime
    can_undo: bool


@dataclass(frozen=True)
class AgencySnapshot:
    enabled: bool
    level: str
    level_label: str
    config_path: str
    limits_text: str
    capabilities_text: str
    actions: tuple[AgencyActionView, ...] = ()
    notice: str = ""


@dataclass(frozen=True)
class AgencyActionResult:
    ok: bool
    decision: AgencyDecision
    action: AgencyAction | None = None
    error: str | None = None
