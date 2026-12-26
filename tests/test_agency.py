"""行动权限：配置夹取、等级矩阵、执行审计与撤销。"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from _helpers import START, FakeClock

from project_pet.application.agency import (
    AgencyConfigError,
    AgencyService,
    load_agency_config,
)
from project_pet.domain.agency import (
    AgencyCapability,
    AgencyConfig,
    AgencyLevel,
    AgencyLimits,
    AgencyStatus,
)
from project_pet.infrastructure.repositories import SQLiteStateStore


def test_agency_config_defaults_conservative_and_clamps_limits(tmp_path: Path) -> None:
    default = load_agency_config(tmp_path / "missing.json")
    assert default.enabled is True
    assert default.level is AgencyLevel.SUGGEST
    assert default.allows(AgencyCapability.SHOW_BUBBLE)
    assert not default.allows(AgencyCapability.OPEN_CHAT)

    path = tmp_path / "agency.json"
    path.write_text(
        json.dumps(
            {
                "enabled": True,
                "level": "full",
                "capabilities": {"show_bubble": True, "open_chat": True},
                "limits": {
                    "acts_per_hour": 999,
                    "acts_per_day": 999,
                    "undo_ttl_hours": 999,
                },
            }
        ),
        encoding="utf-8",
    )
    config = load_agency_config(path)
    assert config.level is AgencyLevel.FULL
    assert config.limits.acts_per_hour == 6
    assert config.limits.acts_per_day == 20
    assert config.limits.undo_ttl_hours == 72


def test_policy_requires_level_capability_and_budget() -> None:
    observe = AgencyConfig(level=AgencyLevel.OBSERVE)
    service = AgencyService(_FakeStore(), observe)
    decision = service.policy.authorize(AgencyCapability.SHOW_BUBBLE)
    assert decision.allowed is False
    assert "低于" in decision.reason

    suggest = AgencyConfig(level=AgencyLevel.SUGGEST)
    service = AgencyService(_FakeStore(), suggest)
    assert service.policy.authorize(AgencyCapability.SHOW_BUBBLE).allowed is True
    assert service.policy.authorize(AgencyCapability.OPEN_CHAT).allowed is False

    act = AgencyConfig(
        level=AgencyLevel.ACT,
        capabilities={
            "show_bubble": True,
            "open_chat": True,
        },
    )
    service = AgencyService(_FakeStore(), act)
    assert service.policy.authorize(AgencyCapability.OPEN_CHAT).allowed is True
    limited = service.policy.authorize(
        AgencyCapability.OPEN_CHAT, used_hour=6
    )
    assert limited.allowed is False and "每小时" in limited.reason


class _FakeStore:
    def __init__(self) -> None:
        self.actions: list[object] = []

    def append_action(self, **kwargs):
        class _Action:
            pass

        action = _Action()
        for key, value in kwargs.items():
            setattr(action, key, value)
        action.id = len(self.actions) + 1
        self.actions.append(action)
        return action

    def get_action(self, action_id):
        return next(
            (item for item in self.actions if getattr(item, "id", None) == action_id),
            None,
        )

    def list_actions(self, *, limit=20):
        return tuple(reversed(self.actions[-limit:]))

    def count_since(self, since):
        return 0

    def mark_undone(self, action_id, *, now):
        return True

    def mark_status(self, action_id, status):
        return True


def test_service_audits_and_undoes_bubble_with_sqlite(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    config = AgencyConfig(
        level=AgencyLevel.ACT,
        capabilities={"show_bubble": True, "open_chat": True},
    )
    service = AgencyService(store.agency, config, config_path=tmp_path / "agency.json", clock=clock)
    calls: list[str] = []
    service.register(
        AgencyCapability.SHOW_BUBBLE,
        lambda payload: calls.append(str(payload["text"])) or True,
        lambda _payload: calls.append("undo") or True,
    )
    result = service.perform(
        AgencyCapability.SHOW_BUBBLE, "说一句话", {"text": "你好"}
    )
    assert result.ok is True and result.action is not None
    assert result.action.status is AgencyStatus.APPLIED
    assert calls == ["你好"]
    assert service.snapshot().actions[0].can_undo is True

    assert service.undo(result.action.id) is True
    assert calls == ["你好", "undo"]
    assert service.snapshot().actions[0].status_label == "已撤销"
    assert store.agency.count_since(START - timedelta(days=1)) == 1
    store.close()


def test_service_records_denied_without_executing(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    service = AgencyService(
        store.agency,
        AgencyConfig(level=AgencyLevel.OBSERVE),
        clock=clock,
    )
    calls: list[bool] = []
    service.register(AgencyCapability.SHOW_BUBBLE, lambda _payload: calls.append(True) or True)
    result = service.perform(AgencyCapability.SHOW_BUBBLE, "不该执行")
    assert result.ok is False and calls == []
    action = store.agency.list_actions(limit=1)[0]
    assert action.status is AgencyStatus.DENIED
    assert store.agency.count_since(START - timedelta(days=1)) == 0
    store.close()


def test_service_undo_expires(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    service = AgencyService(
        store.agency,
        AgencyConfig(
            level=AgencyLevel.ACT,
            capabilities={"show_bubble": True},
            limits=AgencyLimits(undo_ttl_hours=1),
        ),
        clock=clock,
    )
    service.register(
        AgencyCapability.SHOW_BUBBLE,
        lambda _payload: True,
        lambda _payload: True,
    )
    result = service.perform(AgencyCapability.SHOW_BUBBLE, "会过期的动作")
    assert result.action is not None
    clock.advance(3600 * 2)
    assert service.undo(result.action.id) is False
    assert store.agency.get_action(result.action.id).status is AgencyStatus.EXPIRED
    store.close()
