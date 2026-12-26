"""本地行动权限：读取 agency.json、判定白名单能力、执行动作并保留可撤销审计。

Agent 不是系统权限层：它只决定桌宠自己的本地动作是否被允许，能力表是硬编码的。
没有 shell、文件删除、键鼠注入或模型任意指令这些入口；``full`` 也只覆盖白名单。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from project_pet.domain.agency import (
    AGENCY_CAPABILITY_LABELS,
    AGENCY_LEVEL_LABELS,
    AGENCY_STATUS_LABELS,
    AgencyAction,
    AgencyActionResult,
    AgencyCapability,
    AgencyConfig,
    AgencyDecision,
    AgencyLevel,
    AgencyLimits,
    AgencySnapshot,
    AgencyStatus,
    AgencyActionView,
)
from project_pet.infrastructure.paths import user_data_dir

logger = logging.getLogger(__name__)

_LEVEL_RANK = {
    AgencyLevel.OBSERVE: 0,
    AgencyLevel.SUGGEST: 1,
    AgencyLevel.ACT: 2,
    AgencyLevel.FULL: 3,
}

_MIN_LEVEL = {
    AgencyCapability.SHOW_BUBBLE: AgencyLevel.SUGGEST,
    AgencyCapability.OPEN_CHAT: AgencyLevel.ACT,
}

HARD_ACTS_PER_HOUR = 6
HARD_ACTS_PER_DAY = 20
HARD_UNDO_TTL_HOURS = 72

_TOP_KEYS = {"enabled", "level", "capabilities", "limits"}
_LIMIT_KEYS = {"acts_per_hour", "acts_per_day", "undo_ttl_hours"}


class AgencyConfigError(ValueError):
    """agency.json 不合法；调用方回退保守默认配置。"""


class AgencyStore(Protocol):
    def append_action(
        self,
        *,
        capability: AgencyCapability,
        level: AgencyLevel,
        status: AgencyStatus,
        summary: str,
        payload: Mapping[str, object],
        created_at: datetime,
        expires_at: datetime | None,
    ) -> AgencyAction: ...

    def get_action(self, action_id: int) -> AgencyAction | None: ...

    def list_actions(self, *, limit: int = 20) -> tuple[AgencyAction, ...]: ...

    def count_since(self, since: datetime) -> int: ...

    def mark_undone(self, action_id: int, *, now: datetime) -> bool: ...

    def mark_status(self, action_id: int, status: AgencyStatus) -> bool: ...


def agency_config_path() -> Path:
    override = os.environ.get("PROJECT_PET_AGENCY_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return user_data_dir() / "agency.json"


def _bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise AgencyConfigError(f"{label} 必须是布尔值")
    return value


def _bounded_int(value: Any, label: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AgencyConfigError(f"{label} 必须是整数")
    return max(1, min(maximum, value))


def load_agency_config(path: Path | str | None = None) -> AgencyConfig:
    """读取 agency.json；文件不存在时返回保守默认值，坏配置抛错由调用方降级。"""

    target = Path(path) if path is not None else agency_config_path()
    if not target.exists():
        return AgencyConfig()
    if target.stat().st_size > 64 * 1024:
        raise AgencyConfigError("agency.json 过大（上限 64 KiB）")
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AgencyConfigError(f"无法读取 agency.json：{target.name}") from exc
    if not isinstance(raw, dict):
        raise AgencyConfigError("agency.json 顶层必须是对象")
    unknown = sorted(set(raw) - _TOP_KEYS)
    if unknown:
        raise AgencyConfigError("agency.json 包含未知字段：" + ", ".join(unknown))
    enabled = _bool(raw.get("enabled", True), "enabled")
    level_text = raw.get("level", AgencyLevel.SUGGEST.value)
    try:
        level = AgencyLevel(str(level_text))
    except ValueError as exc:
        raise AgencyConfigError(f"未知权限等级：{level_text}") from exc
    defaults = AgencyConfig()
    raw_caps = raw.get("capabilities", {})
    if not isinstance(raw_caps, Mapping):
        raise AgencyConfigError("capabilities 必须是对象")
    capabilities = dict(defaults.capabilities)
    for key, value in raw_caps.items():
        if key not in AGENCY_CAPABILITY_LABELS:
            raise AgencyConfigError(f"capabilities 包含未知能力：{key}")
        capabilities[key] = _bool(value, f"capabilities.{key}")
    raw_limits = raw.get("limits", {})
    if not isinstance(raw_limits, Mapping):
        raise AgencyConfigError("limits 必须是对象")
    unknown_limits = sorted(set(raw_limits) - _LIMIT_KEYS)
    if unknown_limits:
        raise AgencyConfigError("limits 包含未知字段：" + ", ".join(unknown_limits))
    limits = AgencyLimits(
        acts_per_hour=_bounded_int(
            raw_limits.get("acts_per_hour", HARD_ACTS_PER_HOUR),
            "limits.acts_per_hour",
            maximum=HARD_ACTS_PER_HOUR,
        ),
        acts_per_day=_bounded_int(
            raw_limits.get("acts_per_day", HARD_ACTS_PER_DAY),
            "limits.acts_per_day",
            maximum=HARD_ACTS_PER_DAY,
        ),
        undo_ttl_hours=_bounded_int(
            raw_limits.get("undo_ttl_hours", 24),
            "limits.undo_ttl_hours",
            maximum=HARD_UNDO_TTL_HOURS,
        ),
    )
    return AgencyConfig(enabled=enabled, level=level, capabilities=capabilities, limits=limits)


class AgencyPolicy:
    """只回答“这个能力现在能不能做”，不执行动作、不碰数据库。"""

    def __init__(self, config: AgencyConfig) -> None:
        self._config = config

    @property
    def config(self) -> AgencyConfig:
        return self._config

    def minimum_level(self, capability: AgencyCapability) -> AgencyLevel:
        return _MIN_LEVEL.get(capability, AgencyLevel.FULL)

    def authorize(
        self,
        capability: AgencyCapability,
        *,
        used_hour: int = 0,
        used_day: int = 0,
    ) -> AgencyDecision:
        if not isinstance(capability, AgencyCapability):
            raise TypeError("capability 必须是 AgencyCapability")
        if not self._config.enabled:
            return AgencyDecision(False, capability, "行动权限已关闭")
        if not self._config.allows(capability):
            return AgencyDecision(False, capability, "这个能力没有在 agency.json 中启用")
        needed = self.minimum_level(capability)
        if _LEVEL_RANK[self._config.level] < _LEVEL_RANK[needed]:
            return AgencyDecision(
                False,
                capability,
                f"当前等级「{AGENCY_LEVEL_LABELS[self._config.level.value]}」"
                f"低于该能力要求的「{AGENCY_LEVEL_LABELS[needed.value]}」",
            )
        if used_hour >= self._config.limits.acts_per_hour:
            return AgencyDecision(False, capability, "每小时行动次数已达上限")
        if used_day >= self._config.limits.acts_per_day:
            return AgencyDecision(False, capability, "每日行动次数已达上限")
        return AgencyDecision(True, capability, "允许")


class AgencyService:
    """执行白名单动作，并把每次执行、拒绝与撤销写进审计表。"""

    def __init__(
        self,
        store: AgencyStore,
        config: AgencyConfig,
        *,
        config_path: Path | str = "",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._config = config
        self._policy = AgencyPolicy(config)
        self._config_path = str(config_path)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._handlers: dict[
            AgencyCapability,
            tuple[Callable[[Mapping[str, object]], bool], Callable[[Mapping[str, object]], bool] | None],
        ] = {}
        self._notice = ""

    @property
    def policy(self) -> AgencyPolicy:
        return self._policy

    @property
    def config(self) -> AgencyConfig:
        return self._config

    @property
    def notice(self) -> str:
        return self._notice

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("权限时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def register(
        self,
        capability: AgencyCapability,
        apply: Callable[[Mapping[str, object]], bool],
        undo: Callable[[Mapping[str, object]], bool] | None = None,
    ) -> None:
        if not callable(apply):
            raise TypeError("apply 必须可调用")
        self._handlers[capability] = (apply, undo)

    def perform(
        self,
        capability: AgencyCapability,
        summary: str,
        payload: Mapping[str, object] | None = None,
        *,
        now: datetime | None = None,
    ) -> AgencyActionResult:
        moment = self._now(now)
        body = dict(payload or {})
        text = " ".join(str(summary).split())[:200] or AGENCY_CAPABILITY_LABELS.get(capability.value, capability.value)
        decision = self._policy.authorize(
            capability,
            used_hour=self._store.count_since(moment - timedelta(hours=1)),
            used_day=self._store.count_since(moment - timedelta(days=1)),
        )
        if not decision.allowed:
            self._store.append_action(
                capability=capability,
                level=self._config.level,
                status=AgencyStatus.DENIED,
                summary=text,
                payload={"reason": decision.reason, **body},
                created_at=moment,
                expires_at=None,
            )
            self._notice = "这次没有执行：" + decision.reason
            return AgencyActionResult(False, decision, error=decision.reason)
        handler = self._handlers.get(capability)
        if handler is None:
            self._store.append_action(
                capability=capability,
                level=self._config.level,
                status=AgencyStatus.FAILED,
                summary=text,
                payload={"reason": "没有注册执行器", **body},
                created_at=moment,
                expires_at=None,
            )
            self._notice = "这个能力还没有执行器"
            return AgencyActionResult(False, decision, error="no_handler")
        apply, _undo = handler
        try:
            ok = bool(apply(body))
        except Exception:
            logger.exception("受控动作执行失败 capability=%s", capability.value)
            ok = False
        if not ok:
            self._store.append_action(
                capability=capability,
                level=self._config.level,
                status=AgencyStatus.FAILED,
                summary=text,
                payload=body,
                created_at=moment,
                expires_at=None,
            )
            self._notice = "动作没有真正发生"
            return AgencyActionResult(False, decision, error="apply_failed")
        action = self._store.append_action(
            capability=capability,
            level=self._config.level,
            status=AgencyStatus.APPLIED,
            summary=text,
            payload=body,
            created_at=moment,
            expires_at=moment + timedelta(hours=self._config.limits.undo_ttl_hours),
        )
        self._notice = "已执行：" + text
        return AgencyActionResult(True, decision, action=action)

    def undo(self, action_id: int, *, now: datetime | None = None) -> bool:
        moment = self._now(now)
        action = self._store.get_action(action_id)
        if action is None or action.status is not AgencyStatus.APPLIED:
            self._notice = "这条动作已经不能撤销"
            return False
        if action.expires_at is not None and moment > action.expires_at:
            self._store.mark_status(action_id, AgencyStatus.EXPIRED)
            self._notice = "撤销窗口已过期"
            return False
        handler = self._handlers.get(action.capability)
        if handler is None or handler[1] is None:
            self._notice = "这个动作没有撤销通道"
            return False
        try:
            ok = bool(handler[1](action.payload))
        except Exception:
            logger.exception("撤销动作失败 action_id=%s", action_id)
            ok = False
        if not ok:
            self._notice = "撤销没有成功"
            return False
        self._store.mark_undone(action_id, now=moment)
        self._notice = "已撤销：" + action.summary
        return True

    def snapshot(self, *, limit: int = 8) -> AgencySnapshot:
        moment = self._now()
        actions = self._store.list_actions(limit=limit)
        views = tuple(
            AgencyActionView(
                id=action.id,
                capability_label=AGENCY_CAPABILITY_LABELS.get(
                    action.capability.value, action.capability.value
                ),
                summary=action.summary,
                status_label=AGENCY_STATUS_LABELS.get(action.status.value, action.status.value),
                created_at=action.created_at,
                can_undo=(
                    action.can_undo
                    and (action.expires_at is None or moment <= action.expires_at)
                ),
            )
            for action in actions
        )
        limits = self._config.limits
        enabled_caps = [
            AGENCY_CAPABILITY_LABELS[key]
            for key, value in self._config.capabilities.items()
            if value
        ]
        return AgencySnapshot(
            enabled=self._config.enabled,
            level=self._config.level.value,
            level_label=AGENCY_LEVEL_LABELS.get(self._config.level.value, self._config.level.value),
            config_path=self._config_path,
            limits_text=(
                f"每小时最多 {limits.acts_per_hour} 次 · 每天最多 {limits.acts_per_day} 次 · "
                f"撤销有效期 {limits.undo_ttl_hours} 小时"
            ),
            capabilities_text="、".join(enabled_caps) if enabled_caps else "没有启用任何动作",
            actions=views,
            notice=self._notice,
        )
