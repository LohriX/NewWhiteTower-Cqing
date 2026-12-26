"""触发式屏幕截图：只在用户明确让它“看看”时抓取，不保存、不落盘、不上传。

两种取景：

- 单帧：默认整块桌面；说到“左边/右边/上面/下面/这个窗口”时只裁该区域，
  保留原生分辨率再按需缩到 1920 宽，避免整屏缩小后字看不清。
- 连续帧：用户在问视频、动图、正在播放的内容时，隔约 0.35 秒抓 4 帧，
  拼成一张 2×2 的连续画面，让视觉模型能看到“变化”，而不是一张静帧。

抓屏失败返回 ``None``，调用方按“这次没看到”处理。
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen

from project_pet.cognition.models import ScreenRequest
from project_pet.environment.presence import read_foreground_rect

_MAX_WIDTH = 1920
_MIN_WIDTH = 320
_DEFAULT_QUALITY = 82


@dataclass(frozen=True)
class ScreenFrame:
    """一帧（或一张连续帧总览）画面；只存在于本次请求内。"""

    data_url: str
    width: int
    height: int
    screens: int
    kind: str = "single"
    frames: int = 1
    focus: str | None = None

    @property
    def summary(self) -> str:
        return f"{self.width}×{self.height} · {self.screens} 块屏幕"


def _virtual_rect() -> QRect:
    virtual = QRect()
    for screen in QGuiApplication.screens():
        virtual = virtual.united(screen.geometry())
    return virtual


def _grab_desktop() -> tuple[QImage, QRect, float] | None:
    """抓全部显示器并拼成一张原生像素画布。"""

    screens = QGuiApplication.screens()
    if not screens:
        return None
    virtual = QRect()
    for screen in screens:
        virtual = virtual.united(screen.geometry())
    if virtual.isEmpty():
        return None
    dpr = max(float(screen.devicePixelRatio()) or 1.0 for screen in screens)
    canvas = QImage(
        max(1, int(round(virtual.width() * dpr))),
        max(1, int(round(virtual.height() * dpr))),
        QImage.Format.Format_RGB32,
    )
    canvas.fill(QColor(0, 0, 0))
    painter = QPainter(canvas)
    try:
        captured = 0
        for screen in screens:
            pixmap = screen.grabWindow(0)
            if pixmap.isNull():
                continue
            geometry = screen.geometry()
            target = QRect(
                int(round((geometry.x() - virtual.x()) * dpr)),
                int(round((geometry.y() - virtual.y()) * dpr)),
                max(1, int(round(geometry.width() * dpr))),
                max(1, int(round(geometry.height() * dpr))),
            )
            painter.drawPixmap(target, pixmap)
            captured += 1
    finally:
        painter.end()
    if captured == 0:
        return None
    return canvas, virtual, dpr


def _focus_rect(
    focus: str | None,
    canvas: QImage,
    virtual: QRect,
    dpr: float,
    window_rect: tuple[int, int, int, int] | None = None,
) -> QRect:
    if focus == "left":
        return QRect(0, 0, max(1, canvas.width() // 2), canvas.height())
    if focus == "right":
        half = max(1, canvas.width() // 2)
        return QRect(canvas.width() - half, 0, half, canvas.height())
    if focus == "top":
        return QRect(0, 0, canvas.width(), max(1, canvas.height() // 2))
    if focus == "bottom":
        half = max(1, canvas.height() // 2)
        return QRect(0, canvas.height() - half, canvas.width(), half)
    if focus == "window":
        if window_rect is not None:
            x, y, width, height = window_rect
            return QRect(
                int(x - virtual.x() * dpr),
                int(y - virtual.y() * dpr),
                max(1, width),
                max(1, height),
            ).intersected(canvas.rect())
        rect = read_foreground_rect()
        if rect is not None:
            x, y, width, height = rect
            return QRect(
                int(round((x - virtual.x()) * dpr)),
                int(round((y - virtual.y()) * dpr)),
                max(1, int(round(width * dpr))),
                max(1, int(round(height * dpr))),
            ).intersected(canvas.rect())
    return canvas.rect()


def _scaled(image: QImage, max_width: int) -> QImage:
    if image.width() <= max_width:
        return image
    return image.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)


def _encode(
    image: QImage,
    *,
    max_width: int,
    quality: int,
    screens: int,
    kind: str,
    frames: int,
    focus: str | None,
) -> ScreenFrame | None:
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return None
    scaled = _scaled(image, max_width)
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        return None
    try:
        if not scaled.save(buffer, "JPEG", quality):
            return None
    finally:
        buffer.close()
    raw = bytes(data)
    if not raw:
        return None
    encoded = base64.b64encode(raw).decode("ascii")
    return ScreenFrame(
        data_url=f"data:image/jpeg;base64,{encoded}",
        width=scaled.width(),
        height=scaled.height(),
        screens=screens,
        kind=kind,
        frames=frames,
        focus=focus,
    )


def _contact_sheet(frames: list[QImage], *, quality: int, screens: int) -> ScreenFrame | None:
    """把 4 帧拼成 2×2 总览；每格左上角标序号和时间。"""

    frames = [frame for frame in frames if not frame.isNull()]
    if not frames:
        return None
    cell_width = min(940, max(frame.width() for frame in frames))
    scaled = [frame.scaledToWidth(cell_width, Qt.TransformationMode.SmoothTransformation) for frame in frames]
    cell_height = max(frame.height() for frame in scaled)
    gap = 10
    label_height = 26
    columns = 2
    rows = max(1, (len(scaled) + columns - 1) // columns)
    sheet = QImage(
        columns * cell_width + gap * (columns - 1),
        rows * (cell_height + label_height) + gap * (rows - 1),
        QImage.Format.Format_RGB32,
    )
    sheet.fill(QColor(24, 24, 28))
    painter = QPainter(sheet)
    try:
        font = QFont("Segoe UI", 12)
        painter.setFont(font)
        for index, frame in enumerate(scaled):
            column = index % columns
            row = index // columns
            x = column * (cell_width + gap)
            y = row * (cell_height + label_height + gap)
            painter.fillRect(x, y, cell_width, label_height, QColor(40, 40, 48))
            painter.setPen(QPen(QColor(235, 235, 240)))
            painter.drawText(
                QRect(x + 8, y, cell_width - 16, label_height),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f"{index + 1} · {index * 0.35:.2f}s",
            )
            painter.drawImage(
                QRect(x, y + label_height, cell_width, cell_height),
                frame,
            )
    finally:
        painter.end()
    return _encode(
        sheet,
        max_width=_MAX_WIDTH,
        quality=quality,
        screens=screens,
        kind="motion",
        frames=len(scaled),
        focus=None,
    )


def capture_virtual_desktop(
    *,
    max_width: int = _MAX_WIDTH,
    quality: int = _DEFAULT_QUALITY,
    region: tuple[int, int, int, int] | None = None,
) -> ScreenFrame | None:
    """把全部显示器拼成一张图；``region`` 为逻辑坐标裁剪区域。"""

    if max_width < _MIN_WIDTH or max_width > 3840:
        raise ValueError("max_width 必须在 320 到 3840 之间")
    if quality < 40 or quality > 95:
        raise ValueError("quality 必须在 40 到 95 之间")
    grabbed = _grab_desktop()
    if grabbed is None:
        return None
    canvas, _virtual, _dpr = grabbed
    if region is not None:
        x, y, width, height = region
        target = QRect(x, y, width, height).intersected(canvas.rect())
        if not target.isEmpty():
            canvas = canvas.copy(target)
    return _encode(
        canvas,
        max_width=max_width,
        quality=quality,
        screens=max(1, len(QGuiApplication.screens())),
        kind="single",
        frames=1,
        focus=None,
    )


def capture_for_request(
    request: ScreenRequest | None = None,
    *,
    max_width: int = _MAX_WIDTH,
    quality: int = _DEFAULT_QUALITY,
) -> ScreenFrame | None:
    """按取景要求抓一张；``motion`` 时抓 4 帧拼成连续画面。"""

    request = request or ScreenRequest()
    if max_width < _MIN_WIDTH or max_width > 3840:
        raise ValueError("max_width 必须在 320 到 3840 之间")
    if quality < 40 or quality > 95:
        raise ValueError("quality 必须在 40 到 95 之间")
    grabbed = _grab_desktop()
    if grabbed is None:
        return None
    canvas, virtual, dpr = grabbed
    # 连续画面如果没有指定方向，默认对准前台窗口：整屏 4 格会把字缩得看不清。
    effective_focus = request.focus or ("window" if request.motion else None)
    region = _focus_rect(
        effective_focus, canvas, virtual, dpr, request.window_rect
    )
    if region.isEmpty():
        region = canvas.rect()
    screens = max(1, len(QGuiApplication.screens()))
    cropped = canvas.copy(region)
    if not request.motion:
        return _encode(
            cropped,
            max_width=max_width,
            quality=quality,
            screens=screens,
            kind="single",
            frames=1,
            focus=effective_focus,
        )
    frames = [cropped]
    for _ in range(3):
        time.sleep(0.35)
        next_grab = _grab_desktop()
        if next_grab is None:
            break
        next_canvas, _next_virtual, _next_dpr = next_grab
        next_region = region.intersected(next_canvas.rect())
        if next_region.isEmpty():
            continue
        frames.append(next_canvas.copy(next_region))
    if len(frames) == 1:
        frames = frames * 2
    sheet = _contact_sheet(frames, quality=quality, screens=screens)
    if sheet is None:
        return None
    return ScreenFrame(
        data_url=sheet.data_url,
        width=sheet.width,
        height=sheet.height,
        screens=sheet.screens,
        kind=sheet.kind,
        frames=sheet.frames,
        focus=effective_focus,
    )
