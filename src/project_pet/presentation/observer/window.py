"""观察窗主窗口：组装标题、侧栏与五个页签，并把快照刷新转交给各页签。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QScrollArea,
    QStyleFactory,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.inspector import InspectorSnapshot
from project_pet.application.settings import CognitionSettingsView
from project_pet.presentation.observer_style import OBSERVER_STYLESHEET
from project_pet.presentation.windowing import centered_window_geometry
from project_pet.release_notes import CURRENT_STAGE, CURRENT_VERSION

from .cards import ActiveCard, GoalCard, ModelCard, StateCard, UserActivityCard
from .common import (
    TAB_DECISION,
    TAB_KEYS,
    TAB_LABELS,
    TAB_LOG,
    TAB_MEMORY,
    TAB_SETTINGS,
    TAB_WEB,
    TAB_WORKSHOP,
    _label,
    _local_time,
)
from .decisions_page import DecisionPage
from .log_page import LogPage
from .memory_page import MemoryPage
from .settings_help_page import SettingsHelpPage
from .web_page import WebPage
from .workshop_page import WorkshopPage


class InspectorWindow(QWidget):
    """独立、可复用的桌面观察窗；每次刷新由 PetRuntime 推送快照。"""

    memory_search_requested = Signal(str)
    memory_delete_requested = Signal(int)
    memory_schedule_requested = Signal(int, object)
    memory_schedule_cancel_requested = Signal(int)
    memory_retention_save_requested = Signal(object)
    memory_retention_run_requested = Signal()
    goal_create_requested = Signal(object)
    usage_export_requested = Signal()
    shortcut_requested = Signal()
    chat_requested = Signal()
    activity_settings_save_requested = Signal(object)
    agency_undo_requested = Signal(int)
    companion_action_requested = Signal(str)
    persona_save_requested = Signal(str)
    note_leave_requested = Signal(str)
    behavior_feedback_requested = Signal(str, str)

    def __init__(self, *, icon: QIcon | None = None) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("observerRoot")
        self.setWindowTitle("Project Pet · 思维与行动")
        self.setStyle(QStyleFactory.create("Fusion"))
        self.setStyleSheet(OBSERVER_STYLESHEET)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if icon is not None and not icon.isNull():
            self.setWindowIcon(icon)
        self.setMinimumSize(820, 560)
        self.resize(1160, 880)
        self.snapshot: InspectorSnapshot | None = None
        self._positioned = False
        self._delegate_pages: tuple[object, ...] = ()
        self._build_ui()

    # ------------------------------------------------------------------ UI 构建

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 14)
        root.setSpacing(12)
        root.addLayout(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_tabs(), 1)
        root.addLayout(body, 1)

        footer = _label(
            f"Project Pet · {CURRENT_STAGE} · v{CURRENT_VERSION} · 本地只读视图 · 观察窗不调用模型、不上传数据",
            "tiny",
            wrap=True,
        )
        root.addWidget(footer)
        self._delegate_pages = (
            self._state_card,
            self._user_activity_card,
            self._model_card,
            self._goal_card,
            self._active_card,
            self._decision_page,
            self._settings_help_page,
            self._settings_page,
            self._manual_page,
            self._memory_page,
            self._log_page,
            self._web_page,
            self._workshop_page,
        )

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(16)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(_label("本机状态", "kicker"))
        titles.addWidget(_label("思维与行动", "h1"))
        titles.addWidget(
            _label("看懂它此刻的选择、精力状态、记忆与一路留下的经历。", "subtitle")
        )
        header.addLayout(titles)
        header.addStretch(1)
        live = QVBoxLayout()
        live.setSpacing(4)
        live.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._status_badge = _label("正在读取…", "pill")
        self._status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        live.addWidget(self._status_badge, 0, Qt.AlignmentFlag.AlignRight)
        self._updated_label = _label("等待第一次刷新", "tiny")
        self._updated_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        live.addWidget(self._updated_label)
        live.addWidget(
            _label(f"{CURRENT_STAGE} · v{CURRENT_VERSION}", "kicker"),
            0,
            Qt.AlignmentFlag.AlignRight,
        )
        header.addLayout(live)
        return header

    def _build_sidebar(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setFixedWidth(322)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("sidebarPanel")
        content = QWidget()
        content.setObjectName("scrollContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)
        self._state_card = StateCard()
        self._user_activity_card = UserActivityCard()
        self._model_card = ModelCard(self.select_tab)
        self._goal_card = GoalCard()
        self._active_card = ActiveCard()
        layout.addWidget(self._state_card)
        layout.addWidget(self._user_activity_card)
        layout.addWidget(self._model_card)
        layout.addWidget(self._goal_card)
        layout.addWidget(self._active_card)
        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _build_tabs(self) -> QTabWidget:
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self._decision_page = DecisionPage(self)
        self.tabs.addTab(self._decision_page, TAB_LABELS[TAB_DECISION])
        self._settings_help_page = SettingsHelpPage(self)
        # 兼容旧代码：设置与手册两个区块仍可按原属性名访问。
        self._settings_page = self._settings_help_page.settings
        self._manual_page = self._settings_help_page.manual
        self.tabs.addTab(self._settings_help_page, TAB_LABELS[TAB_SETTINGS])
        self._memory_page = MemoryPage(self)
        self.tabs.addTab(self._memory_page, TAB_LABELS[TAB_MEMORY])
        self._log_page = LogPage()
        self.tabs.addTab(self._log_page, TAB_LABELS[TAB_LOG])
        self._web_page = WebPage()
        self.tabs.addTab(self._web_page, TAB_LABELS[TAB_WEB])
        self._workshop_page = WorkshopPage()
        self.tabs.addTab(self._workshop_page, TAB_LABELS[TAB_WORKSHOP])
        self.tabs.currentChanged.connect(self._log_page._on_tab_changed)
        return self.tabs

    # ------------------------------------------------------------------ 公开接口

    def show_inspector(self, snapshot: InspectorSnapshot) -> None:
        if not self._positioned:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                x, y, width, height = centered_window_geometry(
                    self, area, preferred=(1160, 880), margin=72
                )
                self.setGeometry(x, y, width, height)
            self._positioned = True
        self.set_snapshot(snapshot)
        self.show()
        self.raise_()
        self.activateWindow()
        if self.tabs.currentIndex() == TAB_LOG:
            self._log_page.follow_latest()

    def set_snapshot(self, snapshot: InspectorSnapshot) -> None:
        if not isinstance(snapshot, InspectorSnapshot):
            raise TypeError("snapshot 必须是 InspectorSnapshot")
        self.snapshot = snapshot
        self._updated_label.setText(
            f"本地实时 · 更新于 {_local_time(snapshot.captured_at)}"
        )
        self._update_status(snapshot)
        self._state_card.refresh(snapshot)
        self._user_activity_card.refresh(snapshot)
        self._goal_card.refresh(snapshot)
        self._active_card.refresh(snapshot)
        self._decision_page.refresh(snapshot)
        self._log_page.refresh(snapshot)
        self._memory_page.refresh(snapshot)
        self._web_page.refresh(snapshot)
        self._workshop_page.refresh(snapshot)
        view = snapshot.cognition_settings or CognitionSettingsView()
        self._model_card.refresh(view)
        self._settings_help_page.refresh(view)
        self._settings_help_page.refresh_activity(snapshot.user_activity)
        self._settings_help_page.refresh_agency(snapshot.agency)
        self._settings_help_page.refresh_persona(snapshot.persona)
        self._settings_help_page.refresh_companion(snapshot.companion)

    def select_tab(self, tab: str | int) -> None:
        """按语义键或页签序号切换；托盘/宠物“模型与对话”走同一入口。

        ``"growth"`` 与 ``"manual"`` 是历史别名：原独立的「目标与成长」页签已并入
        「决策与成长」，原「使用手册」已并入「设置与帮助」，传它们不会报错，而是切到
        合并后的页；未知键仍抛 ValueError，非字符串/整数仍抛 TypeError。
        """

        if isinstance(tab, bool):
            raise ValueError("未知的页签")
        if isinstance(tab, int):
            index = tab
        elif isinstance(tab, str):
            key = tab.strip().lower()
            if key not in TAB_KEYS:
                raise ValueError(f"未知的页签：{tab}")
            index = TAB_KEYS[key]
        else:
            raise TypeError("tab 必须是字符串或整数")
        if not 0 <= index < self.tabs.count():
            raise ValueError("页签序号超出范围")
        self.tabs.setCurrentIndex(index)

    def set_log_filter(self, key: str) -> None:
        self._log_page.set_filter(key)

    @property
    def visible_event_ids(self) -> tuple[int, ...]:
        return self._log_page.visible_event_ids

    @property
    def manual_steps(self) -> list[QFrame]:
        return self._settings_help_page.manual_steps

    @property
    def memory_input(self) -> QLineEdit:
        return self._memory_page.memory_input

    @property
    def event_filter(self) -> QComboBox:
        return self._log_page.event_filter

    def __getattr__(self, name: str) -> Any:
        """兼容旧的窗口级私有属性访问：转发到持有该控件的页签或卡片。

        拆分前所有控件都直接挂在 InspectorWindow 上；为了不改测试与冒烟脚本，
        仍未搬迁的私有名（如 ``_memory_buttons``）按页签顺序逐个查找。
        """

        if name.startswith("__") or name == "_delegate_pages":
            raise AttributeError(name)
        pages = self.__dict__.get("_delegate_pages")
        if pages:
            for page in pages:
                try:
                    return getattr(page, name)
                except AttributeError:
                    continue
        raise AttributeError(f"{type(self).__name__!s} 对象没有属性 {name!r}")

    # ------------------------------------------------------------------ 顶部状态

    def _update_status(self, snapshot: InspectorSnapshot) -> None:
        if snapshot.paused:
            text, foreground, background, border = (
                "已暂停 · 时间冻结", "#4B5563", "#F1F3F6", "#E3E8EF",
            )
        elif not snapshot.autonomy_enabled:
            text, foreground, background, border = (
                "手动预览 · 自主已暂停", "#8A5A12", "#FBF4E6", "#EAD9B4",
            )
        elif snapshot.active_behavior is not None:
            text = f"自主生活中 · 正在{snapshot.active_behavior.label}"
            foreground, background, border = "#1F9D7A", "#EDF8F4", "#CDE8DF"
        else:
            text, foreground, background, border = (
                "自主生活中 · 准备下一步", "#1F9D7A", "#EDF8F4", "#CDE8DF",
            )
        self._status_badge.setText(text)
        self._status_badge.setStyleSheet(
            f"color: {foreground}; background-color: {background}; "
            f"border: 1px solid {border}; border-radius: 9px; "
            "padding: 4px 11px; font-weight: 500; font-size: 12px;"
        )
