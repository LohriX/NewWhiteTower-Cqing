"""系统托盘图标及其快捷菜单。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSystemTrayIcon

from project_pet.presentation.quick_menu import QuickMenu, export_action_aliases
from project_pet.release_notes import CURRENT_STAGE

logger = logging.getLogger(__name__)


class PetTray(QObject):
    visibility_toggle_requested = Signal()
    activity_requested = Signal(str)
    pause_toggle_requested = Signal()
    autonomy_toggle_requested = Signal()
    chat_requested = Signal()
    companion_action_requested = Signal(str)
    inspector_requested = Signal()
    settings_requested = Signal()
    shortcut_requested = Signal()
    changelog_requested = Signal()
    quit_requested = Signal()

    def __init__(
        self,
        icon: QIcon,
        parent: QObject | None = None,
        *,
        initial_activity: str = "idle",
    ) -> None:
        super().__init__(parent)
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip(f"Project Pet · {CURRENT_STAGE}")
        menu = QuickMenu(
            avatar=icon,
            initial_activity=initial_activity,
            show_visibility=True,
        )
        for source, target in (
            (menu.chat_requested, self.chat_requested),
            (menu.activity_requested, self.activity_requested),
            (menu.companion_action_requested, self.companion_action_requested),
            (menu.pause_requested, self.pause_toggle_requested),
            (menu.autonomy_toggle_requested, self.autonomy_toggle_requested),
            (menu.inspector_requested, self.inspector_requested),
            (menu.settings_requested, self.settings_requested),
            (menu.changelog_requested, self.changelog_requested),
            (menu.shortcut_requested, self.shortcut_requested),
            (menu.visibility_toggle_requested, self.visibility_toggle_requested),
            (menu.quit_requested, self.quit_requested),
        ):
            source.connect(target.emit)
        self._menu = menu
        export_action_aliases(self, menu)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_activated)

    @property
    def visibility_action_text(self) -> str:
        return self._visibility_action.text()

    @property
    def is_visible(self) -> bool:
        return self._tray.isVisible()

    @property
    def context_menu(self) -> QuickMenu:
        return self._menu

    def set_focus_active(self, active: bool) -> None:
        self._menu.set_focus_active(bool(active))

    def set_status_text(self, text: str) -> None:
        self._menu.set_status_text(text)
        tooltip = f"Project Pet · {CURRENT_STAGE}\n{self._info_action.text()}"
        self._tray.setToolTip(tooltip[:120])

    def set_chat_unread(self, count: int) -> None:
        self._menu.set_chat_unread(count)

    def set_activity(self, name: str) -> None:
        self._menu.set_activity(name)

    def set_paused(self, paused: bool) -> None:
        self._menu.set_paused(paused)

    def set_autonomy_enabled(self, enabled: bool) -> None:
        self._menu.set_autonomy_enabled(enabled)

    def set_pet_visible(self, visible: bool) -> None:
        self._menu.set_pet_visible(visible)

    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._tray.hide()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            logger.debug("单击托盘图标，请求切换宠物可见性")
            self.visibility_toggle_requested.emit()
