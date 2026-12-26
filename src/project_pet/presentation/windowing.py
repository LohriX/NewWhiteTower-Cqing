"""窗口摆放的唯一实现：在可用屏幕内居中、并保证不小于最小尺寸。

观察窗、聊天窗和更新日志窗都需要同一条规则，之前三处各写了一遍，
改一处忘两处就会让某个窗口在小平板上被裁掉。
"""

from __future__ import annotations

from PySide6.QtCore import QRect

__all__ = ["centered_window_geometry"]


def centered_window_geometry(
    window,
    area: QRect,
    *,
    preferred: tuple[int, int],
    margin: int = 96,
) -> tuple[int, int, int, int]:
    """返回 ``(x, y, 宽, 高)``：优先用 ``preferred``，再夹进 ``area`` 与最小尺寸。"""

    if margin < 0:
        raise ValueError("边距不能为负")
    preferred_width, preferred_height = preferred
    if preferred_width <= 0 or preferred_height <= 0:
        raise ValueError("首选宽高必须为正")
    minimum_width = max(0, int(window.minimumWidth()))
    minimum_height = max(0, int(window.minimumHeight()))
    width = max(minimum_width, min(int(preferred_width), int(area.width()) - margin * 2))
    height = max(minimum_height, min(int(preferred_height), int(area.height()) - margin * 2))
    width = min(width, max(minimum_width, int(area.width())))
    height = min(height, max(minimum_height, int(area.height())))
    x = area.x() + max(0, (area.width() - width) // 2)
    y = area.y() + max(0, (area.height() - height) // 2)
    return int(x), int(y), int(width), int(height)
