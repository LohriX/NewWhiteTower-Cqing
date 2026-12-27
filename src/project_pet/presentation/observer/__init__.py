"""观察窗的拆分实现：共享小部件、侧栏卡片、四个工作区与主窗口。"""

from __future__ import annotations

from project_pet.presentation.observer.cards import (
    ActiveCard,
    GoalCard,
    ModelCard,
    StateCard,
    UserActivityCard,
)
from project_pet.presentation.observer.common import (
    EVENT_FILTERS,
    TAB_DECISION,
    TAB_GROWTH,
    TAB_KEYS,
    TAB_LABELS,
    TAB_LIFE,
    TAB_LOG,
    TAB_MANUAL,
    TAB_MEMORY,
    TAB_RECORDS,
    TAB_ROUTES,
    TAB_SELFDEV,
    TAB_SETTINGS,
    TAB_WEB,
    TAB_WORKSHOP,
    event_category,
)
from project_pet.presentation.observer.decisions_page import DecisionPage
from project_pet.presentation.observer.growth_page import GrowthPage, GrowthSections
from project_pet.presentation.observer.log_page import LogPage
from project_pet.presentation.observer.manual_page import ManualPage, ManualSection
from project_pet.presentation.observer.memory_page import MemoryPage
from project_pet.presentation.observer.settings_help_page import SettingsHelpPage
from project_pet.presentation.observer.settings_page import SettingsPage, SettingsSection
from project_pet.presentation.observer.selfdev_page import SelfDevPage
from project_pet.presentation.observer.web_page import WebPage
from project_pet.presentation.observer.workspace_page import WorkspacePage
from project_pet.presentation.observer.workshop_page import (
    PixelArtWidget,
    RoomCanvas,
    WorkshopPage,
)
from project_pet.presentation.observer.window import InspectorWindow

__all__ = [
    "EVENT_FILTERS",
    "TAB_DECISION",
    "TAB_GROWTH",
    "TAB_KEYS",
    "TAB_LABELS",
    "TAB_LIFE",
    "TAB_LOG",
    "TAB_MANUAL",
    "TAB_MEMORY",
    "TAB_RECORDS",
    "TAB_ROUTES",
    "TAB_SELFDEV",
    "TAB_SETTINGS",
    "TAB_WEB",
    "TAB_WORKSHOP",
    "ActiveCard",
    "DecisionPage",
    "GoalCard",
    "GrowthPage",
    "GrowthSections",
    "InspectorWindow",
    "LogPage",
    "ManualPage",
    "ManualSection",
    "MemoryPage",
    "ModelCard",
    "SettingsHelpPage",
    "SettingsPage",
    "SettingsSection",
    "SelfDevPage",
    "StateCard",
    "UserActivityCard",
    "WebPage",
    "WorkspacePage",
    "WorkshopPage",
    "PixelArtWidget",
    "RoomCanvas",
    "event_category",
]
