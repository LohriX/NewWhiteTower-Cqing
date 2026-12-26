"""用户在场感知：只读取系统空闲时长、前台进程名与窗口类名，并且只做分类。

隐私边界（本模块自身不放宽）：

- 窗口侧只取类名和所属进程的可执行文件名，不读取窗口标题、不读取窗口内容；
  标题只允许 ``environment.activity`` 在用户显式允许时读取；
- 进程只保留 basename，完整路径读完即丢，不写数据库、不写日志；
- 所有系统调用失败都静默降级为 ``None``，不抛异常、不阻塞主循环。

采样结果只用于区分宠物/桌面/浏览器/编辑器/影音/聊天等大类，不落盘。
底层 Win32 调用统一收敛在 ``environment.winapi``。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

from project_pet.environment import winapi

PRESENCE_KINDS: tuple[str, ...] = (
    "pet",
    "desktop",
    "browser",
    "editor",
    "media",
    "chat",
    "other",
)

# 小写进程名（已去目录与 .exe）到在场大类的映射；未命中回落 "other"。
PROCESS_KINDS: dict[str, str] = {
    "chrome": "browser",
    "msedge": "browser",
    "firefox": "browser",
    "brave": "browser",
    "opera": "browser",
    "code": "editor",
    "devenv": "editor",
    "pycharm": "editor",
    "idea": "editor",
    "sublime_text": "editor",
    "notepad++": "editor",
    "vim": "editor",
    "windowsterminal": "editor",
    "pwsh": "editor",
    "powershell": "editor",
    "cmd": "editor",
    "explorer": "desktop",
    "spotify": "media",
    "vlc": "media",
    "mpv": "media",
    "potplayer": "media",
    "music.ui": "media",
    "foobar2000": "media",
    "wechat": "chat",
    "weixin": "chat",
    "qq": "chat",
    "telegram": "chat",
    "discord": "chat",
    "feishu": "chat",
    "dingtalk": "chat",
    "slack": "chat",
    "teams": "chat",
    "projectpet": "pet",
    "python": "pet",
    "pythonw": "pet",
}

# 只靠窗口类名兜底的映射，键为小写类名；用于拿不到进程名的场景。
WINDOW_CLASS_KINDS: dict[str, str] = {
    "progman": "desktop",
    "workerw": "desktop",
    "shell_traywnd": "desktop",
    "consolewindowclass": "editor",
}

__all__ = [
    "PRESENCE_KINDS",
    "PROCESS_KINDS",
    "WINDOW_CLASS_KINDS",
    "PresenceSample",
    "classify_process",
    "read_foreground_rect",
    "sample_presence",
]


@dataclass(frozen=True)
class PresenceSample:
    """一次在场采样的只读快照；只有分类，不含标题、路径或窗口内容。"""

    idle_seconds: float
    foreground_kind: str
    sampled_at: datetime

    def __post_init__(self) -> None:
        if isinstance(self.idle_seconds, bool) or not isinstance(
            self.idle_seconds, (int, float)
        ):
            raise ValueError("idle_seconds 必须是数值")
        if not math.isfinite(self.idle_seconds) or self.idle_seconds < 0:
            raise ValueError("idle_seconds 必须是 >=0 的有限数")
        if self.foreground_kind not in PRESENCE_KINDS:
            raise ValueError(f"foreground_kind 必须是 {PRESENCE_KINDS} 之一")
        if not isinstance(self.sampled_at, datetime):
            raise ValueError("sampled_at 必须是 datetime")
        if self.sampled_at.tzinfo is None or self.sampled_at.utcoffset() is None:
            raise ValueError("sampled_at 必须带时区")


def classify_process(process_stem: str | None, class_name: str = "") -> str:
    """把前台进程名或窗口类名归类为 ``PRESENCE_KINDS`` 之一；纯函数。

    进程名优先（大小写不敏感、忽略目录与 .exe）；进程名为 ``None`` 或空串时
    才用窗口类名兜底；都判断不出来返回 ``"other"``。不触碰任何系统 API。
    """

    stem = winapi.normalize_process_stem(process_stem)
    if stem:
        return PROCESS_KINDS.get(stem, "other")
    if isinstance(class_name, str):
        window_class = class_name.strip().lower()
        if window_class:
            return WINDOW_CLASS_KINDS.get(window_class, "other")
    return "other"


def _platform_available() -> bool:
    """本平台是否支持采样；单独抽出来让测试可以只替换 ``sys.platform``。"""

    return sys.platform == "win32" and winapi.available()


def _read_idle_seconds() -> float | None:
    """读取系统空闲秒数；不可用或失败时返回 ``None``。"""

    if not _platform_available():
        return None
    return winapi.idle_seconds()


def _read_foreground() -> tuple[str | None, str]:
    """读取前台窗口的进程名（basename）与类名；任一步失败只降级不抛异常。

    返回 ``(process_stem, class_name)``；拿不到进程名时 ``process_stem`` 为
    ``None``，此时由类名兜底。不读取窗口标题或窗口内容。
    """

    if not _platform_available():
        return None, ""
    try:
        handle = winapi.foreground_window()
        if handle is None:
            return None, ""
        return winapi.window_process_stem(handle), winapi.window_class(handle) or ""
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None, ""


def read_foreground_rect() -> tuple[int, int, int, int] | None:
    """读取前台窗口的屏幕矩形（x, y, 宽, 高）；只读，失败返回 None。

    最小化或尺寸异常的窗口视为"没有可用的前台窗口"。
    """

    if not _platform_available():
        return None
    try:
        handle = winapi.foreground_window()
        if handle is None:
            return None
        return winapi.window_rect(handle)
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None


def sample_presence(now: datetime | None = None) -> PresenceSample | None:
    """采样一次在场信息；非 Windows 或任何系统调用失败时返回 ``None``。

    ``now`` 省略时使用 ``datetime.now(timezone.utc)``；显式传入时必须带时区，
    否则抛 ``ValueError``（调用方错误，不属于环境失败）。
    """

    if now is not None:
        if not isinstance(now, datetime):
            raise ValueError("now 必须是 datetime")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now 必须带时区")
    if not _platform_available():
        return None
    try:
        idle = _read_idle_seconds()
        if idle is None:
            return None
        process_stem, class_name = _read_foreground()
        sampled_at = now if now is not None else datetime.now(timezone.utc)
        return PresenceSample(
            idle_seconds=float(idle),
            foreground_kind=classify_process(process_stem, class_name),
            sampled_at=sampled_at,
        )
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None
