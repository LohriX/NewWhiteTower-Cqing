"""用户活动感知的可配置项与持久化。

阶段 13 把"读不读窗口标题"变成用户可关闭的开关：配置放在用户数据目录的
``activity.json``，损坏或缺失时一律退回保守默认值，绝不让桌宠启动失败。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path

from project_pet.infrastructure.paths import user_data_dir

logger = logging.getLogger(__name__)

ACTIVITY_SETTINGS_FILE = "activity.json"
_MIN_RETAIN_DAYS = 1
_MAX_RETAIN_DAYS = 365
_MIN_SESSION_MINUTES = 1
_MAX_SESSION_MINUTES = 120


@dataclass(frozen=True)
class ActivitySettings:
    """用户活动感知的开关与阈值；默认值就是产品默认行为。"""

    enabled: bool = True
    read_titles: bool = True
    comment: bool = True
    follow_audio: bool = False
    retain_days: int = 14
    min_session_minutes: int = 15

    def __post_init__(self) -> None:
        for label, value in (
            ("enabled", self.enabled),
            ("read_titles", self.read_titles),
            ("comment", self.comment),
            ("follow_audio", self.follow_audio),
        ):
            if not isinstance(value, bool):
                raise TypeError(f"{label} 必须是布尔值")
        if (
            isinstance(self.retain_days, bool)
            or not isinstance(self.retain_days, int)
            or not _MIN_RETAIN_DAYS <= self.retain_days <= _MAX_RETAIN_DAYS
        ):
            raise ValueError(
                f"retain_days 必须是 {_MIN_RETAIN_DAYS} 到 {_MAX_RETAIN_DAYS} 的整数"
            )
        if (
            isinstance(self.min_session_minutes, bool)
            or not isinstance(self.min_session_minutes, int)
            or not _MIN_SESSION_MINUTES <= self.min_session_minutes <= _MAX_SESSION_MINUTES
        ):
            raise ValueError(
                "min_session_minutes 必须是 "
                f"{_MIN_SESSION_MINUTES} 到 {_MAX_SESSION_MINUTES} 的整数"
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "read_titles": self.read_titles,
            "comment": self.comment,
            "follow_audio": self.follow_audio,
            "retain_days": self.retain_days,
            "min_session_minutes": self.min_session_minutes,
        }

    @classmethod
    def from_dict(cls, payload: object) -> ActivitySettings:
        """从 JSON 对象构造；字段缺失走默认值，非法值抛 ``ValueError``。"""

        if not isinstance(payload, dict):
            raise ValueError("activity.json 顶层必须是对象")
        base = cls()
        known = {
            "enabled": bool,
            "read_titles": bool,
            "comment": bool,
            "follow_audio": bool,
            "retain_days": int,
            "min_session_minutes": int,
        }
        changes: dict[str, object] = {}
        for key, expected in known.items():
            if key not in payload:
                continue
            value = payload[key]
            if expected is bool and not isinstance(value, bool):
                raise ValueError(f"{key} 必须是布尔值")
            if expected is int and (
                isinstance(value, bool) or not isinstance(value, int)
            ):
                raise ValueError(f"{key} 必须是整数")
            changes[key] = value
        return replace(base, **changes)


def activity_settings_path() -> Path:
    """活动配置的默认位置；可用环境变量改数据目录间接覆盖。"""

    override = os.environ.get("PROJECT_PET_ACTIVITY_CONFIG")
    if override:
        return Path(override).expanduser()
    return user_data_dir() / ACTIVITY_SETTINGS_FILE


def load_activity_settings(path: Path | str | None = None) -> ActivitySettings:
    """读取配置；文件不存在返回默认值，损坏则记一条警告后按默认值继续。"""

    target = Path(path) if path is not None else activity_settings_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ActivitySettings()
    except OSError:
        logger.warning("读取活动配置失败，使用默认值：%s", target)
        return ActivitySettings()
    try:
        return ActivitySettings.from_dict(json.loads(raw))
    except (ValueError, TypeError, json.JSONDecodeError):
        logger.warning("活动配置内容无效，使用默认值：%s", target)
        return ActivitySettings()


def save_activity_settings(
    settings: ActivitySettings, path: Path | str | None = None
) -> Path:
    """原子写入配置；返回实际写入的路径。"""

    if not isinstance(settings, ActivitySettings):
        raise TypeError("settings 必须是 ActivitySettings")
    target = Path(path) if path is not None else activity_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target
