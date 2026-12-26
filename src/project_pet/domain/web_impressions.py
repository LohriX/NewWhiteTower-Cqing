"""网上见闻卡：宠物从外部网页摘要里留下的一小段有时效的记忆。

它不是长期记忆，也不是可信事实。卡片只保存清洗后的文字和出处，不保存链接。
只有用户回应或同一主题反复出现时，才由应用层升格为带“未核实”标记的长期记忆。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from project_pet.domain.validation import ensure_aware, optional_aware

WEB_IMPRESSION_KINDS = frozenset({"search", "reading"})
WEB_PROMOTION_LABELS: dict[str, str] = {
    "engaged": "你回应过，已记入长期记忆",
    "repeat_topic": "同主题反复出现，已记入长期记忆",
}


def _optional_time(value: datetime | None, label: str) -> None:
    optional_aware(value, label)


@dataclass(frozen=True)
class WebImpression:
    """一张网上见闻卡；``id == 0`` 表示尚未插入数据库。"""

    id: int
    kind: str
    topic_key: str
    topic: str
    query: str
    source: str
    title: str
    summary: str
    event_id: int
    seen_at: datetime
    expires_at: datetime
    spoken_at: datetime | None = None
    engaged_at: datetime | None = None
    memory_id: int | None = None
    promotion_reason: str | None = None
    promoted_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("见闻卡 id 必须是非负整数")
        if self.kind not in WEB_IMPRESSION_KINDS:
            raise ValueError("见闻卡 kind 只能是 search 或 reading")
        for label, value, maximum in (
            ("topic_key", self.topic_key, 160),
            ("topic", self.topic, 80),
            ("query", self.query, 200),
            ("source", self.source, 120),
            ("title", self.title, 200),
            ("summary", self.summary, 2000),
        ):
            if not isinstance(value, str) or len(value) > maximum:
                raise ValueError(f"见闻卡 {label} 必须是不超过 {maximum} 字符的文字")
            if label in {"topic_key", "source", "title"} and not value.strip():
                raise ValueError(f"见闻卡 {label} 不能为空")
        if isinstance(self.event_id, bool) or not isinstance(self.event_id, int) or self.event_id <= 0:
            raise ValueError("见闻卡 event_id 必须是正整数")
        if any(ord(character) < 32 and character not in "\n\t" for character in self.title + self.source):
            raise ValueError("见闻卡来源与标题不能包含控制字符")
        ensure_aware(self.seen_at, "seen_at")
        ensure_aware(self.expires_at, "expires_at")
        if self.expires_at <= self.seen_at:
            raise ValueError("见闻卡 expires_at 必须晚于 seen_at")
        for label, value in (
            ("spoken_at", self.spoken_at),
            ("engaged_at", self.engaged_at),
            ("promoted_at", self.promoted_at),
        ):
            _optional_time(value, label)
        if self.memory_id is not None and (
            isinstance(self.memory_id, bool)
            or not isinstance(self.memory_id, int)
            or self.memory_id <= 0
        ):
            raise ValueError("见闻卡 memory_id 必须是正整数或 None")
        if self.promotion_reason is not None and self.promotion_reason not in WEB_PROMOTION_LABELS:
            raise ValueError("见闻卡 promotion_reason 只能是 engaged、repeat_topic 或 None")
        if (self.memory_id is None) != (self.promoted_at is None):
            raise ValueError("见闻卡 memory_id 与 promoted_at 必须同时存在")
        if self.memory_id is not None and self.promotion_reason is None:
            raise ValueError("已进入长期记忆的见闻卡必须带晋升原因")

    @property
    def promoted(self) -> bool:
        return self.memory_id is not None

    def expired(self, now: datetime) -> bool:
        ensure_aware(now, "now")
        return now >= self.expires_at

    def with_spoken(self, now: datetime) -> "WebImpression":
        ensure_aware(now, "spoken_at")
        return replace(self, spoken_at=self.spoken_at or now)

    def with_engagement(self, now: datetime) -> "WebImpression":
        ensure_aware(now, "engaged_at")
        return replace(self, engaged_at=self.engaged_at or now)

    def with_promotion(self, memory_id: int, reason: str, now: datetime) -> "WebImpression":
        if isinstance(memory_id, bool) or not isinstance(memory_id, int) or memory_id <= 0:
            raise ValueError("memory_id 必须是正整数")
        if reason not in WEB_PROMOTION_LABELS:
            raise ValueError("未知的晋升原因")
        ensure_aware(now, "promoted_at")
        return replace(
            self,
            memory_id=memory_id,
            promotion_reason=reason,
            promoted_at=now,
        )


class WebImpressionStore(Protocol):
    def insert(self, impression: WebImpression) -> WebImpression: ...

    def update(self, impression: WebImpression) -> None: ...

    def get(self, impression_id: int) -> WebImpression | None: ...

    def purge_expired(self, cutoff: datetime) -> int: ...

    def list_active(self, *, now: datetime, limit: int = 80) -> tuple[WebImpression, ...]: ...

    def list_by_topic(
        self, topic_key: str, *, now: datetime, limit: int = 10
    ) -> tuple[WebImpression, ...]: ...
