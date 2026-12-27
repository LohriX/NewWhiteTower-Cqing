"""观察窗主窗口：组装标题、侧栏与四个工作区，并把快照刷新转交给各子页。"""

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
    TAB_LIFE,
    TAB_LOG,
    TAB_MEMORY,
    TAB_RECORDS,
    TAB_ROUTES,
    TAB_SELFDEV,
    TAB_SETTINGS,
    TAB_WEB,
    TAB_WORKSHOP,
    _label,
    _local_time,
)
from .decisions_page import DecisionPage
from .log_page import LogPage
from .memory_page import MemoryPage
from .selfdev_page import SelfDevPage
from .settings_help_page import SettingsHelpPage
from .web_page import WebPage
from .workspace_page import WorkspacePage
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
    selfdev_apply_requested = Signal(int)
    selfdev_reject_requested = Signal(int)
    selfdev_revert_requested = Signal(int)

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
            self._selfdev_page,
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

        # 生活与探索：生活工坊 + 上网搜索，两个页面原样保留，只收进同一个工作区。
        self._workshop_page = WorkshopPage()
        self._web_page = WebPage()
        self._life_workspace = WorkspacePage("lifeWorkspace")
        self._life_workspace.add_page("workshop", "生活工坊", self._workshop_page)
        self._life_workspace.add_page("web", "上网搜索", self._web_page)
        self._life_workspace.select("workshop")
        self.tabs.addTab(self._life_workspace, TAB_LABELS[TAB_LIFE])

        # 记忆与足迹：长期记忆 + 行动日志。
        self._memory_page = MemoryPage(self)
        self._log_page = LogPage()
        self._records_workspace = WorkspacePage("recordsWorkspace")
        self._records_workspace.add_page("memory", "长期记忆", self._memory_page)
        self._records_workspace.add_page("log", "行动日志", self._log_page)
        self._records_workspace.select("memory")
        self.tabs.addTab(self._records_workspace, TAB_LABELS[TAB_RECORDS])

        # 设置与项目：设置与帮助（内含手册） + 自改工坊。
        self._settings_help_page = SettingsHelpPage(self)
        # 兼容旧代码：设置与手册两个区块仍可按原属性名访问。
        self._settings_page = self._settings_help_page.settings
        self._manual_page = self._settings_help_page.manual
        self._selfdev_page = SelfDevPage(self)
        self._settings_project_workspace = WorkspacePage("settingsProjectWorkspace")
        self._settings_project_workspace.add_page(
            "settings", "设置与帮助", self._settings_help_page
        )
        self._settings_project_workspace.add_page(
            "selfdev", "自改工坊", self._selfdev_page
        )
        self._settings_project_workspace.select("settings")
        self.tabs.addTab(self._settings_project_workspace, TAB_LABELS[TAB_SETTINGS])

        self._workspaces: dict[int, WorkspacePage] = {
            TAB_LIFE: self._life_workspace,
            TAB_RECORDS: self._records_workspace,
            TAB_SETTINGS: self._settings_project_workspace,
        }
        for index, workspace in self._workspaces.items():
            workspace.segment_clicked.connect(
                lambda _key, tab_index=index: self.tabs.setCurrentIndex(tab_index)
            )
            workspace.page_changed.connect(self._on_workspace_page_changed)
        self.tabs.currentChanged.connect(self._on_top_tab_changed)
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
        self._selfdev_page.refresh(snapshot)
        view = snapshot.cognition_settings or CognitionSettingsView()
        self._model_card.refresh(view)
        self._settings_help_page.refresh(view)
        self._settings_help_page.refresh_activity(snapshot.user_activity)
        self._settings_help_page.refresh_agency(snapshot.agency)
        self._settings_help_page.refresh_persona(snapshot.persona)
        self._settings_help_page.refresh_companion(snapshot.companion)

    def select_tab(self, tab: str | int) -> None:
        """按语义键或页签序号切换；托盘/宠物“模型与对话”走同一入口。

        四个顶层工作区是「决策与成长」「生活与探索」「记忆与足迹」「设置与项目」。
        传入 ``workshop`` / ``web`` / ``memory`` / ``log`` / ``settings`` / ``manual`` /
        ``selfdev`` 时会同时切到对应子页；``growth`` 仍是决策页的历史别名，旧版顶层序号
        4/5/6 也分别兼容为上网 / 生活工坊 / 自改工坊。未知键抛 ValueError。
        """

        if isinstance(tab, bool):
            raise ValueError("未知的页签")
        if isinstance(tab, int):
            legacy = {4: "web", 5: "workshop", 6: "selfdev"}
            if tab in legacy:
                self.select_tab(legacy[tab])
                return
            index = tab
            subpage: str | None = None
        elif isinstance(tab, str):
            key = tab.strip().lower()
            if key not in TAB_KEYS:
                raise ValueError(f"未知的页签：{tab}")
            index, subpage = TAB_ROUTES.get(key, (TAB_KEYS[key], None))
        else:
            raise TypeError("tab 必须是字符串或整数")
        if not 0 <= index < self.tabs.count():
            raise ValueError("页签序号超出范围")
        self.tabs.setCurrentIndex(index)
        if subpage is not None:
            workspace = self._workspaces.get(index)
            if workspace is not None and subpage in workspace.pages:
                workspace.select(subpage)

    def _on_workspace_page_changed(self, key: str) -> None:
        """子页切换后执行页面自己的延迟刷新钩子。"""

        if key == "log":
            self._log_page._on_tab_changed(TAB_LOG)

    def _on_top_tab_changed(self, index: int) -> None:
        """重新进入「记忆与足迹」且停在日志子页时，继续跟随最新记录。"""

        workspace = self._workspaces.get(index) if hasattr(self, "_workspaces") else None
        if workspace is self._records_workspace and workspace.current_key == "log":
            self._log_page._on_tab_changed(TAB_LOG)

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
