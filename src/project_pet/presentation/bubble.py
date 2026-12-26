"""桌面气泡：宠物在你身边说话的地方。

它不抢焦点、不进入任务栏；只负责把一句话安静地显示几秒，让"它在说话"发生在
桌面上，而不是藏在聊天窗口里。

阶段 13 起，气泡可以携带最多 3 个快捷按钮（"摸摸""好呀""等会儿"）：这样用户
不用打开聊天窗就能回应宠物。没有按钮时气泡仍然完全穿透鼠标，行为和以前一致；
有按钮时整块气泡才接收鼠标，悬停会暂停自动收起，避免点击途中被收掉。
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

PADDING_X = 11
PADDING_Y = 8
RADIUS = 10
TAIL_HEIGHT = 7
ACTION_ROW_HEIGHT = 24
ACTION_GAP = 6
MAX_ACTIONS = 3
BUBBLE_BG = QColor(255, 255, 255, 238)
BUBBLE_BORDER = QColor(206, 214, 226)
BUBBLE_TEXT = QColor(38, 48, 62)

ACTION_STYLESHEET = """
QPushButton#bubbleAction {
    background: #EEF4FF;
    border: 1px solid #D3E0F5;
    border-radius: 9px;
    color: #1D4ED8;
    padding: 1px 9px;
    font-size: 12px;
}
QPushButton#bubbleAction:hover { background: #E1ECFF; border-color: #B9CFF0; }
QPushButton#bubbleAction:pressed { background: #D6E4FB; }
"""



def fit_bubble_size(
    text: str,
    *,
    max_width: int = 260,
    fm: QFontMetrics,
    action_count: int = 0,
) -> tuple[int, int, int]:
    """按文本计算气泡的（宽、高、可用文本宽），对长句先按最大宽度折行。

    ``action_count`` 个快捷按钮会额外占用一行高度，并把最小宽度撑到放得下按钮。
    """

    available = max(40, int(max_width) - PADDING_X * 2)
    flags = Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere
    rect = fm.boundingRect(QRect(0, 0, available, 10000), flags, text)
    text_width = max(1, min(available, rect.width()))
    text_height = max(fm.height(), rect.height())
    width = text_width + PADDING_X * 2
    height = text_height + PADDING_Y * 2 + TAIL_HEIGHT
    count = max(0, min(MAX_ACTIONS, int(action_count)))
    if count:
        height += ACTION_ROW_HEIGHT + ACTION_GAP
        # 按钮比最长的一行字更宽时，把气泡撑开，避免按钮挤在一起。
        buttons_width = 52 * count + 6 * (count - 1) + PADDING_X * 2
        width = max(width, buttons_width)
    return width, height, text_width


class SpeechBubble(QWidget):
    """一句话（可选带快捷按钮）的轻量气泡；由宠物窗口持有，随窗口移动。"""

    action_triggered = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, max_width: int = 260) -> None:
        super().__init__(parent)
        self._max_width = max(80, int(max_width))
        self._text = ""
        self._font = QFont()
        self._font.setPointSizeF(9.5)
        self._buttons: list[QPushButton] = []
        self._actions: tuple[tuple[str, str], ...] = ()
        self._hovered = False
        self._remaining_ms = 0
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        # 没有按钮时保持鼠标穿透，避免挡住宠物自己的悬停/拖动判断。
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_hide_timeout)
        self.setStyleSheet(ACTION_STYLESHEET)

    @property
    def text(self) -> str:
        return self._text

    @property
    def actions(self) -> tuple[tuple[str, str], ...]:
        return self._actions

    def say(
        self,
        text: str,
        *,
        seconds: float = 4.2,
        actions: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        """显示一句话；空文本等价于收起。``actions`` 非空时显示快捷按钮。"""

        cleaned = " ".join(str(text).split())
        if not cleaned:
            self.hide()
            return
        self._text = cleaned
        self._set_actions(actions or ())
        fm = QFontMetrics(self._font)
        width, height, _ = fit_bubble_size(
            cleaned,
            max_width=self._max_width,
            fm=fm,
            action_count=len(self._actions),
        )
        self.setFixedSize(width, height)
        self._layout_buttons()
        self._remaining_ms = max(600, int(seconds * 1000))
        if not self._hovered:
            self._hide_timer.start(self._remaining_ms)
        self.show()
        self.raise_()
        self.update()

    def clear_actions(self) -> None:
        """收起快捷按钮（例如按钮已经被点过）。"""

        if self._actions:
            self._set_actions(())
            self._hide_timer.start(1200)

    def follow(self, anchor_rect: QRect) -> None:
        """把气泡放在锚点正上方，并夹在屏幕可用范围内。"""

        if not self.isVisible() or not anchor_rect.isValid():
            return
        x = anchor_rect.center().x() - self.width() // 2
        y = anchor_rect.top() - self.height() - 6
        screen = QGuiApplication.screenAt(anchor_rect.center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            x = min(max(area.left() + 4, x), area.right() - self.width() - 4)
            if y < area.top() + 4:
                # 上方放不下时改到下方，避免贴边被裁掉。
                y = min(anchor_rect.bottom() + 6, area.bottom() - self.height() - 4)
        self.move(QPoint(int(x), int(y)))

    # ------------------------------------------------------------------ 快捷按钮

    def _set_actions(self, actions: tuple[tuple[str, str], ...]) -> None:
        cleaned: list[tuple[str, str]] = []
        for key, label in actions[:MAX_ACTIONS]:
            if not isinstance(key, str) or not key.strip():
                continue
            if not isinstance(label, str) or not label.strip():
                continue
            cleaned.append((key.strip(), label.strip()))
        self._actions = tuple(cleaned)
        for button in self._buttons:
            button.setParent(None)
            button.deleteLater()
        self._buttons = []
        for key, label in self._actions:
            button = QPushButton(label, self)
            button.setObjectName("bubbleAction")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _checked=False, value=key: self._on_action(value))
            button.show()
            self._buttons.append(button)
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, not self._actions
        )

    def _layout_buttons(self) -> None:
        if not self._buttons:
            return
        fm = QFontMetrics(self._font)
        row_top = self.height() - TAIL_HEIGHT - ACTION_ROW_HEIGHT - ACTION_GAP // 2
        widths = [max(52, fm.horizontalAdvance(button.text()) + 22) for button in self._buttons]
        total = sum(widths) + 6 * (len(widths) - 1)
        x = max(PADDING_X, (self.width() - total) // 2)
        for button, width in zip(self._buttons, widths):
            button.setGeometry(x, row_top, width, ACTION_ROW_HEIGHT - 4)
            x += width + 6

    def _on_action(self, key: str) -> None:
        self.clear_actions()
        self.action_triggered.emit(key)

    def _on_hide_timeout(self) -> None:
        if self._hovered:
            return
        self.hide()

    def enterEvent(self, event: object) -> None:
        super().enterEvent(event)  # type: ignore[arg-type]
        self._hovered = True
        if self._actions and self._hide_timer.isActive():
            self._remaining_ms = self._hide_timer.remainingTime()
            self._hide_timer.stop()

    def leaveEvent(self, event: object) -> None:
        super().leaveEvent(event)  # type: ignore[arg-type]
        self._hovered = False
        if self._actions:
            self._hide_timer.start(max(1200, self._remaining_ms))

    def hideEvent(self, event: object) -> None:
        self._hide_timer.stop()
        self._hovered = False
        super().hideEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            body = QRect(0, 0, self.width(), max(1, self.height() - TAIL_HEIGHT))
            painter.setPen(QPen(BUBBLE_BORDER, 1))
            painter.setBrush(BUBBLE_BG)
            painter.drawRoundedRect(body.adjusted(0, 0, -1, -1), RADIUS, RADIUS)
            tail_center = min(max(body.center().x(), 18), body.right() - 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(BUBBLE_BG)
            painter.drawPolygon(
                [
                    QPoint(tail_center - 6, body.bottom() - 1),
                    QPoint(tail_center + 6, body.bottom() - 1),
                    QPoint(tail_center, self.height() - 1),
                ]
            )
            painter.setFont(self._font)
            painter.setPen(QPen(BUBBLE_TEXT))
            text_height = body.height() - PADDING_Y * 2
            if self._actions:
                text_height -= ACTION_ROW_HEIGHT + ACTION_GAP
            painter.drawText(
                QRect(
                    PADDING_X,
                    PADDING_Y,
                    body.width() - PADDING_X * 2,
                    max(1, text_height),
                ),
                Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere,
                self._text,
            )
        finally:
            painter.end()
