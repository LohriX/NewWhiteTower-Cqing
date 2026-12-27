"""观察窗共享的调色常量、控件工厂与时间格式化辅助。"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QLayout,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from project_pet.memory.models import MemoryKind

_MUTED = "#6B7785"
_ACCENT = "#2563EB"
_GREEN = "#1F9D7A"
_BLUE = "#3B82F6"
_PINK = "#7C6FE8"
_RED = "#D9534F"
_PURPLE = "#7C6FE8"
_AMBER = "#B7791F"
_TEXT = "#1F2937"

TAB_DECISION = 0
TAB_LIFE = 1
TAB_RECORDS = 2
TAB_SETTINGS = 3
# 历史别名：原独立的「目标与成长」页签已并入「决策与成长」，两者指向同一页。
TAB_GROWTH = TAB_DECISION
# 历史别名：上网与工坊并入「生活与探索」；记忆与日志并入「记忆与足迹」；
# 手册与自改并入「设置与项目」。语义键仍可直达对应子页。
TAB_WEB = TAB_LIFE
TAB_WORKSHOP = TAB_LIFE
TAB_MEMORY = TAB_RECORDS
TAB_LOG = TAB_RECORDS
TAB_MANUAL = TAB_SETTINGS
TAB_SELFDEV = TAB_SETTINGS
TAB_LABELS: tuple[str, ...] = (
    "决策与成长",
    "生活与探索",
    "记忆与足迹",
    "设置与项目",
)
TAB_KEYS: dict[str, int] = {
    "decision": TAB_DECISION,
    "growth": TAB_DECISION,
    "life": TAB_LIFE,
    "workshop": TAB_LIFE,
    "web": TAB_WEB,
    "web_search": TAB_WEB,
    "records": TAB_RECORDS,
    "memory": TAB_RECORDS,
    "log": TAB_RECORDS,
    "settings": TAB_SETTINGS,
    "manual": TAB_MANUAL,
    "selfdev": TAB_SELFDEV,
    "settings_project": TAB_SETTINGS,
}
# 语义键 → (顶层页签序号, 工作区子页 key)。子页为 None 时只切顶层，保留上次停留的子页。
TAB_ROUTES: dict[str, tuple[int, str | None]] = {
    "decision": (TAB_DECISION, None),
    "growth": (TAB_DECISION, None),
    "life": (TAB_LIFE, None),
    "workshop": (TAB_LIFE, "workshop"),
    "web": (TAB_LIFE, "web"),
    "web_search": (TAB_LIFE, "web"),
    "records": (TAB_RECORDS, None),
    "memory": (TAB_RECORDS, "memory"),
    "log": (TAB_RECORDS, "log"),
    "settings": (TAB_SETTINGS, "settings"),
    "manual": (TAB_SETTINGS, "settings"),
    "selfdev": (TAB_SETTINGS, "selfdev"),
    "settings_project": (TAB_SETTINGS, None),
}

_MEMORY_KIND_COLORS = {
    MemoryKind.EPISODE: (_PURPLE, "#F1EFFC"),
    MemoryKind.ACTIVITY_SUMMARY: (_BLUE, "#EEF4FF"),
    MemoryKind.PREFERENCE: (_AMBER, "#FBF4E6"),
    MemoryKind.FACT: (_GREEN, "#EDF8F4"),
}

_MOOD_COLORS = {
    "calm": ("#1D4ED8", "#EEF4FF"),
    "cheerful": (_GREEN, "#EDF8F4"),
    "tired": (_PURPLE, "#F1EFFC"),
    "curious": (_BLUE, "#EEF4FF"),
    "focused": (_AMBER, "#FBF4E6"),
    "confused": (_RED, "#FDF1F1"),
}

EVENT_FILTERS: tuple[tuple[str, str], ...] = (
    ("全部记录", "all"),
    ("自主行动", "autonomy"),
    ("目标变化", "goal"),
    ("对话消息", "chat"),
    ("系统与交互", "system"),
)

_GOAL_EVENT_KINDS = {
    "goal_created",
    "goal_step_completed",
    "goal_completed",
    "goal_abandoned",
    "goal_idea_generated",
}
_AUTONOMY_EVENT_KINDS = {
    "behavior_started",
    "behavior_completed",
    "behavior_interrupted",
    "workshop_activity",
    "workshop_interest_rested",
    "workshop_web_note",
}
_CHAT_EVENT_KINDS = {
    "chat_user_message",
    "chat_reply",
    "chat_failed",
    "proactive_message",
    "vision_reply",
    "vision_not_configured",
    "vision_capture_failed",
}

_EVENT_BADGES: dict[str, tuple[str, str, str]] = {
    "behavior_started": ("开始", "#1D4ED8", "#EEF4FF"),
    "behavior_completed": ("完成", _GREEN, "#EDF8F4"),
    "behavior_interrupted": ("打断", _AMBER, "#FBF4E6"),
    "goal_created": ("新目标", _PURPLE, "#F1EFFC"),
    "goal_step_completed": ("进展", _BLUE, "#EEF4FF"),
    "goal_completed": ("达成", _GREEN, "#EDF8F4"),
    "goal_abandoned": ("放弃", _RED, "#FDF1F1"),
    "goal_idea_generated": ("新想法", _PURPLE, "#F1EFFC"),
    "action_ideas": ("行动念头", _PURPLE, "#F3F0FF"),
    "project_started": ("新项目", _PURPLE, "#F1EFFC"),
    "project_advanced": ("项目进展", _BLUE, "#EEF4FF"),
    "project_completed": ("项目完成", _GREEN, "#EDF8F4"),
    "solitude_thought": ("独处随想", _PURPLE, "#F3F0FF"),
    "self_belief_updated": ("认识自己", _AMBER, "#FBF4E6"),
    "curiosity_question": ("小好奇", _BLUE, "#EEF4FF"),
    "curiosity_explored": ("去查查", _BLUE, "#EEF4FF"),
    "relationship_memory_saved": ("记住你", _GREEN, "#EDF8F4"),
    "life_chapter_written": ("生活章节", _PURPLE, "#F1EFFC"),
    "activity_changed": ("手动", _BLUE, "#EEF4FF"),
    "paused": ("暂停", "#4B5563", "#F1F3F6"),
    "resumed": ("继续", _GREEN, "#EDF8F4"),
    "pet_moved": ("移动", "#4B5563", "#F1F3F6"),
    "app_started": ("启动", "#4B5563", "#F1F3F6"),
    "app_stopped": ("退出", "#4B5563", "#F1F3F6"),
    "state_initialized": ("初始", "#4B5563", "#F1F3F6"),
    "cognition_local_fallback": ("本地", _AMBER, "#FBF4E6"),
    "desktop_shortcut_created": ("快捷", "#1D4ED8", "#EEF4FF"),
    "web_read": ("上网", _BLUE, "#EEF4FF"),
    "web_read_failed": ("上网失败", _AMBER, "#FBF4E6"),
    "web_search": ("搜一下", _BLUE, "#EEF4FF"),
    "web_search_failed": ("搜索失败", _AMBER, "#FBF4E6"),
    "web_impression_promoted": ("记住见闻", "#7C6FE8", "#F3F0FF"),
    "workshop_activity": ("工坊", "#7C6FE8", "#F3F0FF"),
    "workshop_interest_rested": ("歇一歇", _AMBER, "#FBF4E6"),
    "workshop_web_note": ("新线索", _BLUE, "#EEF4FF"),
    "chat_user_message": ("你说", "#1D4ED8", "#EEF4FF"),
    "chat_reply": ("它说", _PURPLE, "#F3F0FF"),
    "proactive_message": ("它主动", _GREEN, "#EDF8F4"),
    "chat_failed": ("未送达", _RED, "#FDF1F1"),
    "vision_reply": ("它说", _PURPLE, "#F3F0FF"),
    "vision_not_configured": ("未送达", _RED, "#FDF1F1"),
    "vision_capture_failed": ("未送达", _RED, "#FDF1F1"),
}


def event_category(kind: str) -> str:
    if kind in _AUTONOMY_EVENT_KINDS:
        return "autonomy"
    if kind in _GOAL_EVENT_KINDS:
        return "goal"
    if kind in _CHAT_EVENT_KINDS:
        return "chat"
    return "system"


def _label(text: str = "", role: str = "body", *, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def _plain(text: str, role: str = "body", *, wrap: bool = False) -> QLabel:
    """把动态或外部文本强制按纯文本显示，绝不解释为富文本或链接。"""

    widget = _label("", role, wrap=wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def _pill(text: str, *, foreground: str = _BLUE, background: str = "#EEF4FF") -> QLabel:
    widget = _label(text, "pill")
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setStyleSheet(
        f"color: {foreground}; background-color: {background}; "
        "border: 1px solid #E3E8EF; border-radius: 8px; "
        "padding: 2px 8px; font-size: 11px; font-weight: 500;"
    )
    return widget


def _card(role: str = "card") -> QFrame:
    frame = QFrame()
    frame.setProperty("role", role)
    return frame


def _bar(color: str, height: int = 8) -> QProgressBar:
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.setValue(0)
    bar.setTextVisible(False)
    bar.setFixedHeight(height)
    bar.setStyleSheet(
        "QProgressBar { background-color: #E8EDF3; border: none; border-radius: 3px; }"
        f"QProgressBar::chunk {{ background-color: {color}; border-radius: 3px; }}"
    )
    return bar


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _local_time(value: datetime) -> str:
    return value.astimezone().strftime("%H:%M:%S")


def _local_datetime(value: datetime) -> str:
    return value.astimezone().strftime("%m-%d %H:%M:%S")


def prepare_scroll_page(scroll: QScrollArea) -> QVBoxLayout:
    """把页签的 QScrollArea 配成统一的滚动内容区，返回其纵向布局。"""

    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content = QWidget()
    content.setObjectName("scrollContent")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(13)
    scroll.setWidget(content)
    return layout
