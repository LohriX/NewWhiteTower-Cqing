"""跨模块共用的最小校验助手。

领域模型只做结构校验、不碰 IO；同一条规则被多个模型用到时放在这里，
提示格式只维护一份，避免各模块的报错文案慢慢漂移。
"""

from __future__ import annotations

from datetime import datetime, timezone


def ensure_aware(value: datetime, label: str) -> None:
    """要求时间带时区；label 直接拼进提示，报错能定位到具体字段。"""

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} 必须带时区")


def optional_aware(value: datetime | None, label: str) -> None:
    """可选时间字段：None 允许通过，给了值就必须带时区。"""

    if value is not None:
        ensure_aware(value, label)


def as_utc(value: datetime, label: str) -> datetime:
    """要求带时区的时间并统一转为 UTC；仓储与领域对象共用一条规则。"""

    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} 必须是带时区的时间")
    return value.astimezone(timezone.utc)
