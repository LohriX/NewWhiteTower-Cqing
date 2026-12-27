"""观察窗的分段工作区：一个顶层页签内承载 2–3 个清晰可见的子页面。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


class WorkspacePage(QWidget):
    """顶部是分段切换条，下面是原有页面；只切换可见性，不重建也不删改页面。"""

    segment_clicked = Signal(str)
    page_changed = Signal(str)

    def __init__(self, object_name: str) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self._pages: dict[str, QWidget] = {}
        self._buttons: dict[str, QPushButton] = {}
        self._order: list[str] = []
        self._current_key = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._nav = QFrame()
        self._nav.setObjectName("workspaceNav")
        self._nav_layout = QHBoxLayout(self._nav)
        self._nav_layout.setContentsMargins(5, 5, 5, 5)
        self._nav_layout.setSpacing(4)
        self._nav_layout.addStretch(1)
        outer.addWidget(self._nav)

        self._stack = QStackedWidget()
        outer.addWidget(self._stack, 1)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

    def add_page(self, key: str, label: str, page: QWidget) -> None:
        """按顺序添加子页；key 一旦注册不再改变。"""

        if not key or key in self._pages:
            raise ValueError("工作区子页 key 不能为空或重复")
        if not label.strip():
            raise ValueError("工作区子页名称不能为空")
        button = QPushButton(label)
        button.setObjectName("workspaceSegment")
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(f"切换到「{label}」")
        button.clicked.connect(
            lambda _checked=False, page_key=key: self._on_segment_clicked(page_key)
        )
        self._group.addButton(button)
        # 末尾留一个伸缩项，让分段按钮靠左紧凑排列。
        self._nav_layout.insertWidget(self._nav_layout.count() - 1, button)
        self._pages[key] = page
        self._buttons[key] = button
        self._order.append(key)
        self._stack.addWidget(page)

    @property
    def current_key(self) -> str:
        return self._current_key

    @property
    def page_keys(self) -> tuple[str, ...]:
        return tuple(self._order)

    @property
    def buttons(self) -> dict[str, QPushButton]:
        return dict(self._buttons)

    @property
    def pages(self) -> dict[str, QWidget]:
        return dict(self._pages)

    def select(self, key: str) -> None:
        """切到指定子页；重复选择不会重复触发 page_changed。"""

        if key not in self._pages:
            raise ValueError(f"未知的工作区子页：{key}")
        changed = key != self._current_key
        self._current_key = key
        self._buttons[key].setChecked(True)
        self._stack.setCurrentWidget(self._pages[key])
        if changed:
            self.page_changed.emit(key)

    def _on_segment_clicked(self, key: str) -> None:
        """先通知外层激活所属工作区，再切子页；隐藏状态下用脚本触发也一致。"""

        self.segment_clicked.emit(key)
        self.select(key)
