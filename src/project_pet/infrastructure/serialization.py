"""基础设施层的序列化单一来源：数据库时间与 JSON 字段的编解码。

三个仓储（状态、记忆、认知）都需要同样的规则：时间必须带时区并统一转 UTC，
JSON 字段损坏要给出可定位的字段名。规则放在这里，避免三份实现各自漂移。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


def utc_iso(value: datetime, *, label: str = "时间") -> str:
    """把带时区的时间写成 UTC ISO 字符串；不带时区直接拒绝。"""

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label}必须带时区")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_time(value: str | None, *, label: str = "时间") -> datetime | None:
    """把数据库里的 ISO 字符串解析回 UTC 时间；None 原样返回。"""

    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"数据库中的{label}缺少时区")
    return parsed.astimezone(timezone.utc)


def require_time(value: str | None, *, label: str = "时间") -> datetime:
    """读必填时间列：缺失和缺时区都直接拒绝，供非空字段使用。"""

    parsed = parse_time(value, label=label)
    if parsed is None:
        raise ValueError(f"数据库中的{label}不能为空")
    return parsed


def decode_json(raw: str, label: str) -> Any:
    """解析 JSON 字段；损坏时抛 ValueError 并带上字段名。"""

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"数据库字段 {label} 不是有效 JSON") from exc


def encode_json(value: Any, *, sort_keys: bool = False) -> str:
    """写库用 JSON；中文原样保留，便于人工排查。"""

    return json.dumps(value, ensure_ascii=False, sort_keys=sort_keys)
