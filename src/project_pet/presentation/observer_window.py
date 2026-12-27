"""兼容入口：观察窗已拆分到 ``presentation.observer`` 包，这里只做 re-export。"""

from __future__ import annotations

from project_pet.presentation.observer import (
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
    InspectorWindow,
    SelfDevPage,
    WorkshopPage,
    WorkspacePage,
    event_category,
)
