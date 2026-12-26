"""短期念头账本：未完成的事、关切提醒及其持久化、偏置和冷却。

它不参与目标推进或行为评分；只维护“心里还惦记什么”，让自主服务专注决策。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from project_pet.autonomy.config import AutonomyConfig
from project_pet.autonomy.models import Behavior, Intent, IntentKind
from project_pet.domain.models import UserSignal
from project_pet.domain.ports import AutonomyStore
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)


def optional_store_method(store: object, name: str) -> Callable[..., Any] | None:
    """按名字取仓储上的可选能力；测试替身没有实现时安静跳过。"""

    method = getattr(store, name, None)
    return method if callable(method) else None


class IntentLedger:
    """持有当前念头与关切冷却；所有事件写既有活动日志，不新增表。"""

    def __init__(
        self,
        *,
        state: PetStateService,
        store: AutonomyStore,
        config: AutonomyConfig,
    ) -> None:
        self._state = state
        self._store = store
        self._config = config
        self._items: list[Intent] = []
        self._last_care_at: datetime | None = None

    @property
    def items(self) -> list[Intent]:
        return self._items

    def replace(self, items: list[Intent]) -> None:
        self._items = list(items)

    @property
    def last_care_at(self) -> datetime | None:
        return self._last_care_at

    def reload(self) -> None:
        """启动时重置关切冷却，并从仓储读取尚存念头。"""

        self._last_care_at = None
        loader = optional_store_method(self._store, "list_intents")
        if loader is None:
            self._items = []
            return
        try:
            self._items = list(loader())
        except Exception:
            logger.exception("读取念头失败；本次按没有念头继续")
            self._items = []

    def _persist(self, intent: Intent) -> Intent:
        saver = optional_store_method(self._store, "save_intent")
        if saver is None:
            return intent
        try:
            saved = saver(intent)
        except Exception:
            logger.exception("保存念头失败；仍在本进程内保留")
            return intent
        return saved if isinstance(saved, Intent) else intent

    def _forget(self, intent_id: int) -> None:
        self._items = [item for item in self._items if item.id != intent_id]
        deleter = optional_store_method(self._store, "delete_intent")
        if deleter is None:
            return
        try:
            deleter(intent_id)
        except Exception:
            logger.exception("删除念头失败；下次启动会再清一次")

    def _event(self, kind: str, message: str, metadata: dict[str, object], label: str) -> None:
        try:
            self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("%s失败；不影响自主循环", label)

    def create(
        self,
        kind: IntentKind,
        behavior: Behavior,
        label: str,
        priority: float,
        moment: datetime,
        *,
        zone: str | None = None,
    ) -> Intent | None:
        """记下一件“它想做的事”；同种类的念头不会重复堆积。"""

        config = self._config
        if config.max_intents <= 0:
            return None
        for existing in self._items:
            if (
                existing.kind is kind
                and existing.behavior is behavior
                and existing.zone == zone
            ):
                return existing
        if len(self._items) >= config.max_intents:
            weakest = min(self._items, key=lambda item: (item.priority, item.created_at))
            self._forget(weakest.id)
        intent = Intent(
            id=max((item.id for item in self._items), default=0) + 1,
            kind=kind,
            label=label,
            behavior=behavior,
            priority=max(0.0, min(1.0, float(priority))),
            created_at=moment,
            expires_at=moment + timedelta(minutes=config.intent_ttl_minutes),
            zone=zone,
        )
        intent = self._persist(intent)
        self._items.append(intent)
        self._event(
            "intent_created",
            f"心里记下了：{label}",
            {
                "intent_id": intent.id,
                "kind": intent.kind.value,
                "behavior": intent.behavior.value,
                "priority": round(intent.priority, 3),
                "expires_at": intent.expires_at.isoformat(timespec="seconds"),
            },
            "记录念头事件",
        )
        return intent

    def prune(self, moment: datetime) -> None:
        for item in [item for item in self._items if item.is_expired(moment)]:
            self._forget(item.id)
            self._event(
                "intent_expired",
                f"算了，{item.label}这件事先放下",
                {"intent_id": item.id, "kind": item.kind.value},
                "记录念头过期事件",
            )

    def bias(self) -> dict[str, float]:
        """念头对候选行为的加成：同一行为取最强的那个念头，不叠加。"""

        bonus = float(self._config.intent_bonus)
        if bonus <= 0:
            return {}
        bias: dict[str, float] = {}
        for intent in self._items:
            value = round(bonus * float(intent.priority), 6)
            key = intent.behavior.value
            bias[key] = max(bias.get(key, 0.0), value)
        return bias

    def mark_attempted(self, behavior: Behavior, _moment: datetime | None = None) -> None:
        """真的去做一件被惦记的事：记一次尝试，让它看起来在推进。"""

        updated: list[Intent] = []
        changed = False
        for intent in self._items:
            if intent.behavior is behavior:
                intent = intent.with_attempt()
                changed = True
                self._persist(intent)
            updated.append(intent)
        if changed:
            self._items = updated

    def satisfy(self, behavior: Behavior, _moment: datetime | None = None) -> None:
        """做完了就把它从“惦记着”里划掉。"""

        for intent in [item for item in self._items if item.behavior is behavior]:
            self._forget(intent.id)
            self._event(
                "intent_satisfied",
                f"终于把「{intent.label}」这件事做完了",
                {"intent_id": intent.id, "kind": intent.kind.value},
                "记录念头完成事件",
            )

    def note_care(self, moment: datetime) -> None:
        self._last_care_at = moment

    def raise_care(self, moment: datetime, signal: UserSignal | None) -> Intent | None:
        """你在同一件事上待太久时，冒出一个“想过去看看你”的念头。"""

        if signal is None or not signal.present:
            return None
        if float(signal.focused_minutes) < float(self._config.care_min_minutes):
            return None
        if self._last_care_at is not None and (
            moment - self._last_care_at
            < timedelta(minutes=float(self._config.care_cooldown_minutes))
        ):
            return None
        over = float(signal.focused_minutes) - float(self._config.care_min_minutes)
        priority = min(0.9, 0.5 + over / 180.0 * 0.4)
        return self.create(
            IntentKind.CHECK_USER,
            Behavior.CHECK_USER,
            f"想过去看看你（你在{signal.label}）",
            priority,
            moment,
        )
