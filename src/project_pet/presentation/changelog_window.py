"""只读更新日志窗口：内容来自 release_notes.py，每个阶段随版本更新。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStyleFactory,
    QVBoxLayout,
    QWidget,
)

from project_pet.presentation.observer_style import OBSERVER_STYLESHEET
from project_pet.presentation.windowing import centered_window_geometry
from project_pet.release_notes import CURRENT_VERSION, RELEASES, ReleaseNote


def _label(text: str, role: str = "body", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


class ChangelogWindow(QWidget):
    """展示所有已完成阶段的版本记录；当前版本置顶并高亮。"""

    def __init__(self, *, icon: QIcon | None = None) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("observerRoot")
        self.setWindowTitle("Project Pet · 更新日志")
        self.setStyle(QStyleFactory.create("Fusion"))
        self.setStyleSheet(OBSERVER_STYLESHEET)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if icon is not None and not icon.isNull():
            self.setWindowIcon(icon)
        self.setMinimumSize(760, 540)
        self.resize(1000, 840)
        self._positioned = False
        self.release_cards: list[QFrame] = []
        self._build_ui()

    @property
    def displayed_versions(self) -> tuple[str, ...]:
        return tuple(note.version for note in RELEASES)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 14)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(16)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        titles.addWidget(_label("版本记录", "kicker"))
        titles.addWidget(_label("更新日志", "h1"))
        titles.addWidget(
            _label("每个阶段都在这里留下可回看的版本记录，功能与已知边界一起更新。", "subtitle")
        )
        header.addLayout(titles, 1)
        right = QVBoxLayout()
        right.setSpacing(4)
        right.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._current_badge = _label(f"当前版本 v{CURRENT_VERSION}", "pill")
        self._current_badge.setStyleSheet(
            "color: #1D4ED8; background-color: #EEF4FF; border: 1px solid #D3E2FB; "
            "border-radius: 9px; padding: 4px 11px; font-weight: 500; font-size: 12px;"
        )
        right.addWidget(self._current_badge, 0, Qt.AlignmentFlag.AlignRight)
        self._count_label = _label(f"从阶段 0 到现在 · 共 {len(RELEASES)} 个版本", "tiny")
        right.addWidget(self._count_label, 0, Qt.AlignmentFlag.AlignRight)
        header.addLayout(right)
        root.addLayout(header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("scrollContent")
        self._timeline = QVBoxLayout(content)
        self._timeline.setContentsMargins(0, 2, 10, 2)
        self._timeline.setSpacing(10)
        for note in RELEASES:
            card = self._make_release_card(note)
            self.release_cards.append(card)
            self._timeline.addWidget(card)
        self._timeline.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        root.addWidget(
            _label(
                "更新日志由本机版本数据统一生成 · 只读窗口 · 后续每个阶段都必须同步更新这里与项目文档",
                "tiny",
                wrap=True,
            )
        )

    def _make_release_card(self, note: ReleaseNote) -> QFrame:
        current = note.version == CURRENT_VERSION
        card = QFrame()
        card.setObjectName("releaseCard")
        if current:
            card.setStyleSheet(
                "QFrame#releaseCard { background-color: #FFFFFF; border: 1px solid #CFE0FB; "
                "border-left: 3px solid #2F6FED; border-radius: 10px; }"
            )
        else:
            card.setProperty("role", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 17, 20, 18)
        layout.setSpacing(9)

        top = QHBoxLayout()
        top.setSpacing(9)
        version = _label(
            f"v{note.version}",
            "body",
        )
        version.setStyleSheet(
            f"font-size: 19px; font-weight: 600; color: {'#1D4ED8' if current else '#1F2937'};"
        )
        top.addWidget(version)
        stage = _label(note.stage, "pill")
        stage.setStyleSheet(
            f"color: {'#1D4ED8' if current else '#5B6675'}; "
            f"background-color: {'#EEF4FF' if current else '#F3F5F8'}; "
            f"border: 1px solid {'#D3E2FB' if current else '#E3E8EF'}; "
            "border-radius: 8px; padding: 3px 8px; font-size: 12px; font-weight: 500;"
        )
        top.addWidget(stage, 0, Qt.AlignmentFlag.AlignVCenter)
        title = _label(note.title, "cardTitle")
        if current:
            title.setStyleSheet("font-size: 18px; font-weight: 600; color: #111827;")
        top.addWidget(title, 1)
        status = _label("当前版本" if current else "历史版本", "pill")
        status.setStyleSheet(
            f"color: {'#1F9D7A' if current else '#6B7785'}; "
            f"background-color: {'#EDF8F4' if current else '#F3F5F8'}; "
            f"border: 1px solid {'#CDE8DF' if current else '#E3E8EF'}; "
            "border-radius: 8px; padding: 3px 8px; font-size: 12px; font-weight: 500;"
        )
        top.addWidget(status, 0, Qt.AlignmentFlag.AlignVCenter)
        date = _label(note.date, "tiny")
        top.addWidget(date, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)

        summary = _label(note.summary, "body", wrap=True)
        if current:
            summary.setStyleSheet("font-size: 14px; color: #374151;")
        layout.addWidget(summary)

        bullets = QVBoxLayout()
        bullets.setSpacing(5)
        for text in note.highlights:
            line = _label(f"•  {text}", "body", wrap=True)
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            bullets.addWidget(line)
        layout.addLayout(bullets)

        if note.next_focus:
            follow = QFrame()
            follow.setProperty("role", "softCard")
            follow_layout = QVBoxLayout(follow)
            follow_layout.setContentsMargins(12, 9, 12, 9)
            follow_label = _label(f"下一阶段  ·  {note.next_focus}", "muted", wrap=True)
            follow_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            follow_layout.addWidget(follow_label)
            layout.addWidget(follow)
        return card

    def show_changelog(self) -> None:
        if not self._positioned:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                x, y, width, height = centered_window_geometry(
                    self, area, preferred=(1000, 840), margin=96
                )
                self.setGeometry(x, y, width, height)
            self._positioned = True
        self.show()
        self.raise_()
        self.activateWindow()
