"""桌宠与系统托盘共用的紧凑快捷菜单：负责布局、图标与视觉，不保存业务状态。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMenu, QWidget, QWidgetAction

from project_pet.domain.models import ACTIVITY_LABELS
from project_pet.presentation.ui_kit import ELECTRON_BLUE, ELECTRON_RED

MENU_WIDTH = 232
MENU_INNER_WIDTH = MENU_WIDTH - 12
_SUBMENU_WIDTH = {"companion": 190, "activity": 148, "more": 204}
_TEXT, _MUTED, _FAINT, _ICON = "#263244", "#748196", "#9AA7B8", "#66758B"
_FONT = "Microsoft YaHei UI"

_MENU_STYLE = f"""
QMenu#quickMenu {{
    background: #FFFFFF; border: 1px solid #DCE4EE; border-radius: 12px;
    padding: 5px; color: {_TEXT}; font-family: "{_FONT}", "Segoe UI"; font-size: 13px;
}}
QMenu#quickMenu::item {{
    background: transparent; color: {_TEXT}; border-radius: 7px;
    padding: 5px 26px 5px 34px; margin: 1px 2px; min-height: 18px;
}}
QMenu#quickMenu::item:selected {{ background: #EEF4FF; color: #1D4ED8; }}
QMenu#quickMenu::item:pressed {{ background: #E1ECFF; }}
QMenu#quickMenu::item:disabled {{ color: {_FAINT}; }}
QMenu#quickMenu::separator {{ height: 1px; background: #EAF0F6; margin: 3px 10px; }}
QMenu#quickMenu::indicator, QMenu#quickMenu::right-arrow {{ width: 0px; height: 0px; image: none; }}
"""

# 24×24 视图框内的线性图标；运行时栅格化为高分屏 QIcon，不依赖外部图标文件。
_ICON_SVG = {
    "chat": '<path d="M20 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z"/><path d="M8 10h.01M12 10h.01M16 10h.01"/>',
    "heart": '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8l1.1 1.1L12 21.2l7.7-7.7 1.1-1.1a5.5 5.5 0 0 0 0-7.8z"/>',
    "gift": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/><path d="M7.5 8a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8s1-5 4.5-5a2.5 2.5 0 0 1 0 5"/>',
    "volume": '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
    "spark": '<path d="m12 3 1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="m19 16 .7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "pause": '<path d="M8 4v16M16 4v16"/>',
    "play": '<path d="m8 5 11 7-11 7z"/>',
    "leaf": '<path d="M11 20A7 7 0 0 1 4 13c0-5 4-9 16-9 0 12-4 16-9 16Z"/><path d="M4 20c2-5 5-8 10-10"/>',
    "wave": '<path d="M4 9v6M9 5v14M15 8v8M20 10v4"/>',
    "more": '<circle cx="5" cy="12" r="1.5" fill="{tone}" stroke="none"/><circle cx="12" cy="12" r="1.5" fill="{tone}" stroke="none"/><circle cx="19" cy="12" r="1.5" fill="{tone}" stroke="none"/>',
    "eye": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="2.8"/>',
    "eye_off": '<path d="M3 12s3.5-7 9-7c1.6 0 3 .5 4.2 1.2M21 12s-3.5 7-9 7c-1.6 0-3-.5-4.2-1.2"/><path d="m4 4 16 16"/>',
    "pulse": '<path d="M2 12h4l2.5-6 4 12 2.5-6H22"/>',
    "sliders": '<path d="M4 6h5M13 6h7M4 12h9M17 12h3M4 18h3M11 18h9"/><circle cx="11" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="9" cy="18" r="2"/>',
    "file": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
    "monitor": '<rect x="2.5" y="4" width="19" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
    "power": '<path d="M18.4 6.6a9 9 0 1 1-12.8 0"/><path d="M12 2v10"/>',
    "stop": '<circle cx="12" cy="12" r="9"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "check": '<circle cx="12" cy="12" r="9" fill="{tone}" stroke="none"/><path d="m8 12 2.6 2.6L16 9" stroke="#FFFFFF" stroke-width="2.2"/>',
    "dot": '<circle cx="12" cy="12" r="2.4" fill="{tone}" stroke="none"/>',
}


def _render_icon(name: str, tone: str) -> QPixmap:
    body = _ICON_SVG[name].format(tone=tone)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="{tone}" stroke-width="1.9" stroke-linecap="round" '
        'stroke-linejoin="round">{body}</svg>'
    ).format(tone=tone, body=body)
    pixmap = QPixmap(72, 72)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(4.5)
    return pixmap


@lru_cache(maxsize=None)
def _icon(
    name: str, tone: str = _ICON, active: str = ELECTRON_BLUE, disabled: str = "#B6C0CE"
) -> QIcon:
    icon = QIcon()
    for mode, color in (
        (QIcon.Mode.Normal, tone), (QIcon.Mode.Active, active),
        (QIcon.Mode.Selected, active), (QIcon.Mode.Disabled, disabled),
    ):
        icon.addPixmap(_render_icon(name, color), mode)
    return icon


def _font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(_FONT)
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


def _emit(signal: Signal, *args: object) -> object:
    return lambda _checked=False: signal.emit(*args)


def _add(menu: QMenu, text: str, icon: str = "", *, tone: str | None = None, active: str | None = None) -> QAction:
    action = menu.addAction(text)
    if icon:
        action.setIcon(_icon(icon, tone or _ICON, active or ELECTRON_BLUE))
    return action


def parse_status(text: str) -> tuple[str, str, str]:
    """把一行完整状态拆成头部标题、右侧标签与四项紧凑数值。"""

    chunks = [part.strip() for part in text.split("·") if part.strip()]
    if not chunks:
        return "状态加载中…", "", ""
    labels = {"精力": "精力", "好奇心": "好奇", "社交": "社交", "专注": "专注"}
    metrics: list[str] = []
    mood = activity = ""
    extras: list[str] = []
    for chunk in chunks:
        head, _, value = chunk.partition(" ")
        if head in labels and value:
            metrics.append(f"{labels[head]} {value.split('/', 1)[0]}")
        elif head == "心情":
            mood = value
        elif head == "活动":
            activity = value
        else:
            extras.append(chunk)
    doing = next((item for item in extras if item.startswith("正在") and "考虑要不要" not in item), "")
    title = doing or activity or "当前状态"
    phase = re.fullmatch(r"(.+?)（([^（）]+)）", title)
    if phase:
        title = f"{phase.group(1)} · {phase.group(2)}"
    if "已暂停" in extras:
        badge = "已暂停"
    elif "自主活动已暂停" in extras:
        badge = "自主已暂停"
    elif "认知本地模式" in extras:
        badge = "本地模式"
    elif mood:
        badge = f"心情 {mood}"
    else:
        badge = ""
    return title, badge, " · ".join(metrics)


class _StatusHeader(QWidget):
    """菜单顶部状态卡片：头像 + 当前活动 + 紧凑数值。"""

    def __init__(self, icon: QIcon | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon or QIcon()
        self._title, self._badge, self._stats = "状态加载中…", "", ""
        self.setFixedSize(MENU_INNER_WIDTH, 58)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def sizeHint(self) -> QSize:
        return QSize(MENU_INNER_WIDTH, 58)

    def set_status(self, text: str) -> None:
        self._title, self._badge, self._stats = parse_status(text)
        self.update()

    def _text(self, painter: QPainter, text: str, font: QFont, color: str, rect: QRectF, *, elide: bool = False, align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter) -> None:
        if elide:
            text = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(rect, align, text)

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        painter.setPen(QPen(QColor("#E5ECF5"), 1))
        painter.setBrush(QColor("#F5F8FC"))
        painter.drawRoundedRect(card, 10, 10)

        avatar = QRectF(9, 7, 28, 28)
        painter.setPen(QPen(QColor("#D5E4FC"), 1))
        painter.setBrush(QColor("#E8F1FF"))
        painter.drawEllipse(avatar)
        pixmap = self._icon.pixmap(QSize(26, 26))
        if not pixmap.isNull():
            logical = pixmap.deviceIndependentSize()
            target = QRectF(
                avatar.center().x() - logical.width() / 2,
                avatar.center().y() - logical.height() / 2,
                logical.width(), logical.height(),
            )
            painter.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
        else:
            painter.setFont(_font(12, QFont.Weight.DemiBold))
            painter.setPen(QColor(ELECTRON_BLUE))
            painter.drawText(avatar, Qt.AlignmentFlag.AlignCenter, "P")

        right = self.width() - 11.0
        if self._badge:
            badge_font = _font(10)
            badge_width = QFontMetrics(badge_font).horizontalAdvance(self._badge)
            badge_rect = QRectF(right - badge_width, 8, badge_width + 1, 20)
            self._text(painter, self._badge, badge_font, _MUTED, badge_rect, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            right = badge_rect.left() - 8
        self._text(
            painter, self._title, _font(13, QFont.Weight.DemiBold), _TEXT,
            QRectF(48, 6, max(20.0, right - 48), 30), elide=True,
        )
        if self._stats:
            self._text(
                painter, self._stats, _font(11), _MUTED,
                QRectF(11, 35, self.width() - 22, 18), elide=True,
            )
        painter.end()


class QuickMenu(QMenu):
    """右键快捷菜单；触发时只发出用户意图，不直接改业务状态。"""

    chat_requested = Signal()
    companion_action_requested = Signal(str)
    activity_requested = Signal(str)
    pause_requested = Signal()
    autonomy_toggle_requested = Signal()
    inspector_requested = Signal()
    settings_requested = Signal()
    changelog_requested = Signal()
    shortcut_requested = Signal()
    visibility_toggle_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self, parent: QWidget | None = None, *, width: int = MENU_WIDTH, title: str = "",
        avatar: QIcon | None = None, activities: Sequence[str] | None = None,
        initial_activity: str = "idle", show_visibility: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("quickMenu")
        self.setWindowFlags(
            self.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(width)
        self.setStyleSheet(_MENU_STYLE)
        if title:
            self.setTitle(title)
            return
        self._build(avatar, activities or tuple(ACTIVITY_LABELS), initial_activity, show_visibility)

    def _submenu(self, title: str, width: int) -> QuickMenu:
        menu = QuickMenu(self, width=width, title=title)
        self.addMenu(menu)
        return menu

    def _build(self, avatar: QIcon | None, activities: Sequence[str], initial_activity: str, show_visibility: bool) -> None:
        self.info_action = QAction("状态加载中…", self)
        self.info_action.setEnabled(False)
        self.header = _StatusHeader(avatar, self)
        header_action = QWidgetAction(self)
        header_action.setDefaultWidget(self.header)
        header_action.setEnabled(False)
        self.addAction(header_action)

        self.chat_action = _add(self, "和宠物聊聊…", "chat")
        self.chat_action.setToolTip("打开聊天窗口")
        self.chat_action.triggered.connect(_emit(self.chat_requested))

        companion = self._submenu("和它互动", _SUBMENU_WIDTH["companion"])
        companion.menuAction().setIcon(_icon("heart"))
        for key, label, icon in (
            ("praise", "夸夸它", "heart"), ("treat", "递一口小零食", "gift"), ("call_name", "叫叫它的名字", "volume"),
        ):
            _add(companion, label, icon).triggered.connect(_emit(self.companion_action_requested, key))
        companion.addSeparator()
        for key, label, icon in (
            ("rps", "玩一局猜拳", "spark"), ("focus15", "陪我专注 15 分钟", "clock"), ("focus25", "陪我专注 25 分钟", "clock"),
        ):
            _add(companion, label, icon).triggered.connect(_emit(self.companion_action_requested, key))
        self.focus_stop_action = _add(companion, "结束陪伴专注", "stop")
        self.focus_stop_action.setEnabled(False)
        self.focus_stop_action.triggered.connect(_emit(self.companion_action_requested, "focus_stop"))

        self.addSeparator()
        self.pause_action = _add(self, "暂停动画与状态", "pause")
        self.pause_action.triggered.connect(_emit(self.pause_requested))
        self.autonomy_action = _add(self, "暂停自主活动", "leaf")
        self.autonomy_action.triggered.connect(_emit(self.autonomy_toggle_requested))
        self.visibility_action: QAction | None = None
        if show_visibility:
            self.visibility_action = _add(self, "隐藏宠物", "eye")
            self.visibility_action.triggered.connect(_emit(self.visibility_toggle_requested))

        more = self._submenu("更多", _SUBMENU_WIDTH["more"])
        more.menuAction().setIcon(_icon("more"))
        self.activity_group = QActionGroup(more)
        self.activity_group.setExclusive(True)
        self.activity_actions: dict[str, QAction] = {}
        activity_menu = more._submenu("切换状态", _SUBMENU_WIDTH["activity"])
        activity_menu.menuAction().setIcon(_icon("wave"))
        for name in activities:
            action = _add(activity_menu, ACTIVITY_LABELS.get(name, name), "dot", tone="#BFCADB", active="#BFCADB")
            action.setCheckable(True)
            action.setData(name)
            self.activity_group.addAction(action)
            action.toggled.connect(self._refresh_activity_icons)
            action.triggered.connect(_emit(self.activity_requested, name))
            self.activity_actions[name] = action
        self.set_activity(initial_activity)
        more.addSeparator()
        self.inspector_action = _add(more, "查看思维与行动…", "pulse")
        self.inspector_action.triggered.connect(_emit(self.inspector_requested))
        self.settings_action = _add(more, "模型设置…", "sliders")
        self.settings_action.triggered.connect(_emit(self.settings_requested))
        self.changelog_action = _add(more, "查看更新日志…", "file")
        self.changelog_action.triggered.connect(_emit(self.changelog_requested))
        self.shortcut_action = _add(more, "创建桌面快捷方式", "monitor")
        self.shortcut_action.triggered.connect(_emit(self.shortcut_requested))

        self.addSeparator()
        self.quit_action = _add(self, "退出 Project Pet", "power", tone=ELECTRON_RED, active="#C2413C")
        self.quit_action.triggered.connect(_emit(self.quit_requested))

    def set_status_text(self, text: str) -> None:
        text = text or "状态加载中…"
        self.info_action.setText(text)
        self.header.set_status(text)

    def set_chat_unread(self, count: int) -> None:
        count = max(0, int(count))
        self.chat_action.setText("和宠物聊聊…" + (f"（{count}）" if count else ""))
        self.chat_action.setToolTip(f"打开聊天窗口 · {count} 条新消息" if count else "打开聊天窗口")

    def set_focus_active(self, active: bool) -> None:
        self.focus_stop_action.setEnabled(bool(active))

    def set_paused(self, paused: bool) -> None:
        self.pause_action.setText("继续动画与状态" if paused else "暂停动画与状态")
        self.pause_action.setIcon(_icon("play" if paused else "pause"))

    def set_autonomy_enabled(self, enabled: bool) -> None:
        self.autonomy_action.setText("暂停自主活动" if enabled else "恢复自主活动")
        self.autonomy_action.setIcon(_icon("leaf" if enabled else "play"))

    def set_pet_visible(self, visible: bool) -> None:
        if self.visibility_action is not None:
            self.visibility_action.setText("隐藏宠物" if visible else "显示宠物")
            self.visibility_action.setIcon(_icon("eye" if visible else "eye_off"))

    def set_activity(self, name: str) -> None:
        action = self.activity_actions.get(name)
        if action is not None:
            action.setChecked(True)
            self._refresh_activity_icons()

    def _refresh_activity_icons(self, _checked: bool = False) -> None:
        for action in self.activity_actions.values():
            if action.isChecked():
                action.setIcon(_icon("check", ELECTRON_BLUE, ELECTRON_BLUE))
            else:
                action.setIcon(_icon("dot", "#BFCADB", "#BFCADB"))

    def paintEvent(self, event: object) -> None:
        super().paintEvent(event)  # type: ignore[arg-type]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(_FAINT), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        for action in self.actions():
            if action.menu() is None or not action.isVisible():
                continue
            rect = self.actionGeometry(action)
            pen.setColor(QColor(ELECTRON_BLUE if self.activeAction() is action else _FAINT))
            painter.setPen(pen)
            x, y = rect.right() - 14.0, rect.center().y() + 0.5
            painter.drawLine(QPointF(x - 2.2, y - 3.8), QPointF(x + 1.6, y))
            painter.drawLine(QPointF(x + 1.6, y), QPointF(x - 2.2, y + 3.8))
        painter.end()


_ALIASES = (
    "info_action", "chat_action", "focus_stop_action", "visibility_action", "inspector_action",
    "settings_action", "changelog_action", "shortcut_action", "pause_action", "autonomy_action", "quit_action",
)


def export_action_aliases(owner: object, menu: QuickMenu) -> None:
    """把菜单动作挂到宿主的私有属性，兼容既有窗口/托盘测试与调用方。"""

    for name in _ALIASES:
        action = getattr(menu, name, None)
        if action is not None:
            setattr(owner, f"_{name}", action)
    setattr(owner, "_activity_actions", menu.activity_actions)
    setattr(owner, "_activity_group", menu.activity_group)
