"""观察窗的「生活工坊」页：兴趣轨迹、自主活动、作品收藏与自己的小房间。"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.workshop import WorkshopSnapshot
from project_pet.workshop.models import (
    ArtifactKind,
    RoomItem,
    RoomSlot,
)

from .common import (
    _AMBER,
    _BLUE,
    _GREEN,
    _PURPLE,
    _bar,
    _card,
    _clear_layout,
    _label,
    _local_datetime,
    prepare_scroll_page,
)

_ROOM_ITEM_COLORS: dict[str, tuple[str, str]] = {
    "artwork": ("#FDE68A", "#92400E"),
    "book": ("#DBEAFE", "#1E40AF"),
    "creation": ("#FCE7F3", "#9D174D"),
    "experiment": ("#D1FAE5", "#065F46"),
    "collectible": ("#EDE9FE", "#5B21B6"),
    "plant": ("#DCFCE7", "#166534"),
    "decor": ("#FEF3C7", "#92400E"),
}


def _plain(text: str, role: str = "body", *, wrap: bool = False) -> QLabel:
    """工坊里的文本一律按纯文本显示，避免把外部见闻误当成富文本。"""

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


def _short(text: str, limit: int) -> str:
    cleaned = " ".join(str(text).split())
    return cleaned if len(cleaned) <= limit else cleaned[: max(1, limit - 1)] + "…"


def _preview_text(text: str, limit: int = 46) -> str:
    """折叠状态下只留一行摘要；后续还有内容或首行过长时用省略号提示。"""

    lines = [" ".join(line.split()) for line in str(text).splitlines() if line.strip()]
    if not lines:
        return "（没有正文）"
    first = lines[0]
    if len(lines) > 1 or len(first) > limit:
        return first[: max(1, limit - 1)] + "…"
    return first


class PixelArtWidget(QWidget):
    """把作品里的 8×8 像素网格真正画出来，而不是只显示一段文字。"""

    def __init__(
        self,
        pattern: Sequence[str],
        palette: Sequence[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._pattern = tuple(str(row) for row in pattern)
        self._palette = tuple(str(color) for color in palette)
        self.setFixedSize(132, 132)
        self.setToolTip("它自己画的像素画")

    @property
    def pattern(self) -> tuple[str, ...]:
        return self._pattern

    @property
    def palette(self) -> tuple[str, ...]:
        return self._palette

    def paintEvent(self, _event: object) -> None:
        rows = len(self._pattern)
        cols = max((len(row) for row in self._pattern), default=0)
        if rows == 0 or cols == 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        cell = min(self.width() / cols, self.height() / rows)
        for row_index, row in enumerate(self._pattern):
            for col_index, char in enumerate(row):
                index = int(char) if char.isdigit() else 0
                color = (
                    self._palette[index % len(self._palette)]
                    if self._palette
                    else "#FFFFFF"
                )
                painter.fillRect(
                    QRectF(
                        col_index * cell,
                        row_index * cell,
                        cell + 0.5,
                        cell + 0.5,
                    ),
                    QColor(color),
                )
        painter.end()


class RoomCanvas(QWidget):
    """它的小房间：按墙上、书架、书桌、地板、窗台五个位置摆放收藏。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: tuple[RoomItem, ...] = ()
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip("房间里的东西都是它自己玩、创作、实验或整理出来的")

    @property
    def items(self) -> tuple[RoomItem, ...]:
        return self._items

    def set_items(self, items: Sequence[RoomItem]) -> None:
        self._items = tuple(items)
        self.update()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = max(1, self.width())
        height = max(1, self.height())
        floor_y = int(height * 0.68)
        # 墙面与地板
        painter.fillRect(0, 0, width, height, QColor("#F8F1E7"))
        painter.fillRect(0, floor_y, width, height - floor_y, QColor("#E8D7C3"))
        painter.setPen(QPen(QColor("#D8C3A8"), 2))
        painter.drawLine(0, floor_y, width, floor_y)

        # 窗
        window = QRectF(width * 0.06, height * 0.08, width * 0.20, height * 0.34)
        painter.setPen(QPen(QColor("#FFFFFF"), 5))
        painter.setBrush(QColor("#BFE3F7"))
        painter.drawRoundedRect(window, 8, 8)
        painter.setPen(QPen(QColor("#FFFFFF"), 3))
        painter.drawLine(
            int(window.center().x()), int(window.top()), int(window.center().x()), int(window.bottom())
        )
        painter.drawLine(
            int(window.left()), int(window.center().y()), int(window.right()), int(window.center().y())
        )
        painter.setPen(QPen(QColor("#8A6F55"), 2))
        painter.drawLine(
            int(window.left() - 8), int(window.bottom() + 4), int(window.right() + 8), int(window.bottom() + 4)
        )

        # 书桌
        desk = QRectF(width * 0.07, floor_y - 46, width * 0.34, 14)
        painter.setPen(QPen(QColor("#B08968"), 1))
        painter.setBrush(QColor("#D6A77A"))
        painter.drawRoundedRect(desk, 4, 4)
        painter.drawRect(QRectF(desk.left() + 12, desk.bottom(), 8, 46))
        painter.drawRect(QRectF(desk.right() - 20, desk.bottom(), 8, 46))

        # 书架
        shelf = QRectF(width * 0.62, height * 0.16, width * 0.31, height * 0.46)
        painter.setPen(QPen(QColor("#B08968"), 2))
        painter.setBrush(QColor("#E7C9A9"))
        painter.drawRoundedRect(shelf, 6, 6)
        painter.setPen(QPen(QColor("#B08968"), 2))
        for index in range(1, 4):
            y = shelf.top() + shelf.height() * index / 4
            painter.drawLine(int(shelf.left() + 6), int(y), int(shelf.right() - 6), int(y))

        # 地毯
        rug = QRectF(width * 0.40, floor_y + 22, width * 0.24, height * 0.22)
        painter.setPen(QPen(QColor("#D6B89C"), 1))
        painter.setBrush(QColor("#F1DCC8"))
        painter.drawEllipse(rug)

        # 房间里的固定小标签
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.setPen(QColor("#9A7B61"))
        painter.drawText(QRectF(desk.left(), desk.top() - 20, desk.width(), 18), Qt.AlignmentFlag.AlignCenter, "小书桌")
        painter.drawText(QRectF(shelf.left(), shelf.top() - 20, shelf.width(), 18), Qt.AlignmentFlag.AlignCenter, "旧书架")
        painter.drawText(QRectF(rug.left(), rug.bottom() - 18, rug.width(), 16), Qt.AlignmentFlag.AlignCenter, "软垫")

        groups: dict[RoomSlot, list[RoomItem]] = {slot: [] for slot in RoomSlot}
        for item in self._items:
            if item.kind == "furniture":
                continue
            groups[item.slot].append(item)

        # 窗台：小盆栽和风铃
        window_items = groups[RoomSlot.WINDOW]
        for index, item in enumerate(window_items[:4]):
            x = window.left() + 4 + index * (window.width() - 8) / max(1, min(4, len(window_items)))
            rect = QRectF(x, window.bottom() - 22, max(24, (window.width() - 8) / max(1, min(4, len(window_items))) - 4), 26)
            self._draw_item(painter, rect, item)

        # 墙上：像素画和挂饰
        wall_items = groups[RoomSlot.WALL]
        wall_left = width * 0.31
        wall_right = width * 0.60
        for index, item in enumerate(wall_items[:4]):
            rect = QRectF(wall_left + index * (wall_right - wall_left) / max(1, min(4, len(wall_items))), height * 0.10, max(42, (wall_right - wall_left) / max(1, min(4, len(wall_items))) - 8), 52)
            self._draw_item(painter, rect, item, framed=True)

        # 书桌：笔记、诗、实验报告
        desk_items = groups[RoomSlot.DESK]
        for index, item in enumerate(desk_items[:4]):
            rect = QRectF(desk.left() + 4 + index * (desk.width() - 8) / max(1, min(4, len(desk_items))), desk.top() - 30, max(38, (desk.width() - 8) / max(1, min(4, len(desk_items))) - 4), 28)
            self._draw_item(painter, rect, item)

        # 书架：游戏记录、故事、知识卡
        shelf_items = groups[RoomSlot.SHELF]
        for index, item in enumerate(shelf_items[:8]):
            row = index // 4
            col = index % 4
            rect = QRectF(
                shelf.left() + 8 + col * (shelf.width() - 16) / 4,
                shelf.top() + 8 + row * (shelf.height() / 2),
                (shelf.width() - 16) / 4 - 5,
                shelf.height() / 2 - 16,
            )
            self._draw_item(painter, rect, item)

        # 地板：地毯、装饰
        floor_items = groups[RoomSlot.FLOOR]
        for index, item in enumerate(floor_items[:3]):
            rect = QRectF(rug.left() + 10 + index * (rug.width() - 20) / max(1, min(3, len(floor_items))), rug.top() + 18, max(40, (rug.width() - 20) / max(1, min(3, len(floor_items))) - 6), 30)
            self._draw_item(painter, rect, item)

        # 每类放不下的数量用 +N 提示，避免画布被挤满。
        overflow = []
        for slot, items in groups.items():
            limit = 4 if slot is not RoomSlot.SHELF else 8
            if len(items) > limit:
                overflow.append(f"{slot.value}+{len(items) - limit}")
        if overflow:
            painter.setPen(QColor("#8A6F55"))
            painter.drawText(
                QRectF(width - 150, height - 22, 140, 18),
                Qt.AlignmentFlag.AlignRight,
                "还有 " + " · ".join(overflow),
            )
        painter.end()

    @staticmethod
    def _draw_item(
        painter: QPainter,
        rect: QRectF,
        item: RoomItem,
        *,
        framed: bool = False,
    ) -> None:
        fill, foreground = _ROOM_ITEM_COLORS.get(item.kind, ("#E5E7EB", "#374151"))
        painter.setPen(QPen(QColor("#FFFFFF" if framed else foreground), 2 if framed else 1))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(rect, 5, 5)
        painter.setPen(QColor(foreground))
        painter.setFont(QFont("Microsoft YaHei UI", 7))
        painter.drawText(rect.adjusted(2, 1, -2, -1), Qt.AlignmentFlag.AlignCenter, _short(item.name, 7))


class WorkshopPage(QWidget):
    """只读展示生活工坊；不调用模型、不修改任何状态。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("workshopPage")
        self._signature: WorkshopSnapshot | None = None
        self._thread_cards: list[QFrame] = []
        self._activity_cards: list[QFrame] = []
        self._artifact_cards: list[QFrame] = []
        self._artifact_toggles: list[QPushButton] = []
        self._artifact_bodies: list[QWidget] = []
        self._artifact_previews: list[QLabel] = []
        self._artifact_metas: list[QLabel] = []
        self._pixel_widgets: list[PixelArtWidget] = []
        self._status_label: QLabel | None = None
        self._room_canvas: RoomCanvas | None = None
        self._room_items: tuple[RoomItem, ...] = ()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 12, 12)
        outer.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_label("生活工坊", "section"))
        header.addStretch(1)
        header.addWidget(_label("兴趣轨迹 · 小游戏/创作/实验 · 作品收藏与小房间", "tiny"))
        outer.addLayout(header)

        self._scroll = QScrollArea()
        outer.addWidget(self._scroll, 1)
        self._body = prepare_scroll_page(self._scroll)
        self._body.setContentsMargins(0, 0, 8, 0)
        self._show_placeholder("正在读取它的小房间…")

    @property
    def thread_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._thread_cards)

    @property
    def activity_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._activity_cards)

    @property
    def artifact_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._artifact_cards)

    @property
    def artifact_toggles(self) -> tuple[QPushButton, ...]:
        return tuple(self._artifact_toggles)

    @property
    def artifact_bodies(self) -> tuple[QWidget, ...]:
        return tuple(self._artifact_bodies)

    @property
    def artifact_previews(self) -> tuple[QLabel, ...]:
        return tuple(self._artifact_previews)

    @property
    def pixel_widgets(self) -> tuple[PixelArtWidget, ...]:
        return tuple(self._pixel_widgets)

    @property
    def status_label(self) -> QLabel | None:
        return self._status_label

    @property
    def room_canvas(self) -> RoomCanvas | None:
        return self._room_canvas

    @property
    def room_items(self) -> tuple[RoomItem, ...]:
        return self._room_items

    def _show_placeholder(self, text: str) -> None:
        self._body.addWidget(_plain(text, "muted", wrap=True))
        self._body.addStretch(1)

    def refresh(self, snapshot: object) -> None:
        workshop = getattr(snapshot, "workshop", None)
        if workshop == self._signature:
            return
        self._signature = workshop
        self._thread_cards = []
        self._activity_cards = []
        self._artifact_cards = []
        self._artifact_toggles = []
        self._artifact_bodies = []
        self._artifact_previews = []
        self._artifact_metas = []
        self._pixel_widgets = []
        self._status_label = None
        self._room_canvas = None
        self._room_items = ()
        _clear_layout(self._body)
        if not isinstance(workshop, WorkshopSnapshot) or not workshop.has_data:
            self._show_placeholder("生活工坊还没有接入，或者它还没有开始自己的小生活。")
            return
        self._build(workshop)

    def _build(self, workshop: WorkshopSnapshot) -> None:
        self._build_status(workshop)
        # 作品是它自己的“成果”，放在最前面，打开页签就能看到全文。
        self._build_artifacts(workshop)
        self._build_room(workshop)
        self._build_threads(workshop)
        self._build_activities(workshop)
        self._body.addStretch(1)

    def _build_status(self, workshop: WorkshopSnapshot) -> None:
        card = _card("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(_label("它现在最惦记的事", "cardTitle"))
        header.addStretch(1)
        self._status_label = _pill(workshop.status_line, foreground=_PURPLE, background="#F3F0FF")
        header.addWidget(self._status_label)
        layout.addLayout(header)
        thread = workshop.active_thread
        if thread is None:
            layout.addWidget(_plain("现在没有正在进行的兴趣，它可能正在休息，或者准备重新翻翻以前的收藏。", "muted", wrap=True))
        else:
            layout.addWidget(_plain(f"「{thread.title}」", "hero"))
            meta = f"{thread.category} · {thread.stage_label} · {thread.status_label}"
            layout.addWidget(_plain(meta, "muted"))
            layout.addWidget(_plain(f"当前问题：{thread.question}", "body", wrap=True))
            if thread.next_question:
                layout.addWidget(_plain(f"下一个问题：{thread.next_question}", "muted", wrap=True))
            for label, value, color in (
                ("好奇", thread.curiosity, _BLUE),
                ("熟悉", thread.familiarity, _GREEN),
                ("无聊", thread.boredom, _AMBER),
            ):
                row = QHBoxLayout()
                row.setSpacing(8)
                name = _label(label, "tiny")
                name.setFixedWidth(30)
                row.addWidget(name)
                bar = _bar(color, 7)
                bar.setValue(int(round(value * 1000)))
                row.addWidget(bar, 1)
                percent = _label(f"{value * 100:.0f}%", "tiny")
                percent.setFixedWidth(36)
                row.addWidget(percent)
                layout.addLayout(row)
            layout.addWidget(
                _plain(
                    f"研究 {thread.explorations} 次 · 作品 {thread.artifacts} 件 · 重访 {thread.revisits} 次",
                    "tiny",
                )
            )
            for note in thread.notes[-2:]:
                layout.addWidget(_plain(f"· {note}", "muted", wrap=True))
        if workshop.artifacts:
            latest = workshop.artifacts[0]
            layout.addWidget(
                _plain(
                    f"最新作品：{latest.kind_label}《{latest.title}》 · 点开下面「作品收藏」的「展开正文」看全文",
                    "strong",
                    wrap=True,
                )
            )
        self._body.addWidget(card)

    def _build_room(self, workshop: WorkshopSnapshot) -> None:
        header = QHBoxLayout()
        header.addWidget(_label("它的小房间", "section"))
        header.addStretch(1)
        header.addWidget(_label("作品和装饰会慢慢把这里填满", "tiny"))
        self._body.addLayout(header)
        self._room_canvas = RoomCanvas()
        self._room_canvas.set_items(workshop.room_items)
        self._room_items = workshop.room_items
        self._body.addWidget(self._room_canvas)
        if workshop.room_items:
            names = "、".join(item.name for item in workshop.room_items)
            self._body.addWidget(_plain(f"房间里的东西：{names}", "muted", wrap=True))

    def _build_threads(self, workshop: WorkshopSnapshot) -> None:
        header = QHBoxLayout()
        header.addWidget(_label("兴趣轨迹", "section"))
        header.addStretch(1)
        header.addWidget(_label(f"{len(workshop.threads)} 条线索", "tiny"))
        self._body.addLayout(header)
        if not workshop.threads:
            self._body.addWidget(_plain("还没有兴趣线索。", "muted"))
            return
        for thread in workshop.threads[:8]:
            card = _card("softCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 10, 12, 10)
            layout.setSpacing(5)
            top = QHBoxLayout()
            top.addWidget(_plain(thread.title, "strong"))
            top.addStretch(1)
            top.addWidget(_pill(thread.stage_label, foreground=_PURPLE, background="#F3F0FF"))
            top.addWidget(_pill(thread.status_label, foreground=_GREEN, background="#EDF8F4"))
            layout.addLayout(top)
            layout.addWidget(
                _plain(
                    f"{thread.category} · 好奇 {thread.curiosity * 100:.0f}% · 熟悉 {thread.familiarity * 100:.0f}% · 无聊 {thread.boredom * 100:.0f}%",
                    "tiny",
                )
            )
            layout.addWidget(_plain(f"问题：{thread.question}", "body", wrap=True))
            if thread.next_question:
                layout.addWidget(_plain(f"接下来想问：{thread.next_question}", "muted", wrap=True))
            if thread.notes:
                layout.addWidget(_plain(f"最近记下：{thread.notes[-1]}", "muted", wrap=True))
            layout.addWidget(
                _plain(
                    f"研究 {thread.explorations} 次 · 作品 {thread.artifacts} 件 · 重访 {thread.revisits} 次 · 更新于 {_local_datetime(thread.updated_at)}",
                    "tiny",
                )
            )
            self._thread_cards.append(card)
            self._body.addWidget(card)

    def _build_activities(self, workshop: WorkshopSnapshot) -> None:
        header = QHBoxLayout()
        header.addWidget(_label("最近的活动", "section"))
        header.addStretch(1)
        header.addWidget(_label(f"共 {workshop.total_activities} 次", "tiny"))
        self._body.addLayout(header)
        if not workshop.activities:
            self._body.addWidget(_plain("还没有工坊活动，等它下一次自己玩、做东西或研究时就会出现在这里。", "muted", wrap=True))
            return
        for activity in workshop.activities[:8]:
            card = _card("softCard")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 10, 12, 10)
            layout.setSpacing(4)
            top = QHBoxLayout()
            top.addWidget(_pill(activity.kind_label, foreground=_BLUE, background="#EEF4FF"))
            top.addWidget(_plain(activity.title, "strong"))
            top.addStretch(1)
            if activity.success:
                top.addWidget(_pill("做成了", foreground=_GREEN, background="#EDF8F4"))
            else:
                top.addWidget(_pill("没做成", foreground=_AMBER, background="#FBF4E6"))
            layout.addLayout(top)
            layout.addWidget(_plain(activity.summary, "body", wrap=True))
            layout.addWidget(
                _plain(
                    f"{_local_datetime(activity.created_at)} · 来自「{activity.details.get('thread_title', '工坊')}」",
                    "tiny",
                )
            )
            self._activity_cards.append(card)
            self._body.addWidget(card)

    def _build_artifacts(self, workshop: WorkshopSnapshot) -> None:
        header = QHBoxLayout()
        header.addWidget(_label("作品收藏", "section"))
        header.addStretch(1)
        header.addWidget(_label(f"共 {workshop.total_artifacts} 件 · 正文默认折叠", "tiny"))
        self._body.addLayout(header)
        if not workshop.artifacts:
            self._body.addWidget(_plain("还没有作品。等它下一次自己玩、做东西或做实验，就会把成果收进这里。", "muted", wrap=True))
            return
        for artifact in workshop.artifacts[:12]:
            card = _card("card")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(14, 12, 14, 12)
            layout.setSpacing(6)
            top = QHBoxLayout()
            top.addWidget(_pill(artifact.kind_label, foreground=_PURPLE, background="#F3F0FF"))
            top.addWidget(_plain(artifact.title, "strong"))
            top.addStretch(1)
            if artifact.in_room:
                top.addWidget(_pill("已摆进房间", foreground=_GREEN, background="#EDF8F4"))
            toggle = QPushButton("展开正文 ▾")
            toggle.setCheckable(True)
            toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            toggle.setStyleSheet(
                "QPushButton { color: #2457A6; background: transparent; "
                "border: 1px solid #C7D7F2; border-radius: 8px; padding: 2px 8px; "
                "font-size: 11px; font-weight: 500; }"
                "QPushButton:hover { background: #EEF4FF; }"
                "QPushButton:checked { color: #1F3F73; background: #E4EDFF; }"
            )
            top.addWidget(toggle)
            layout.addLayout(top)

            preview = _plain(_preview_text(artifact.content), "muted")
            preview.setToolTip("展开正文后查看完整内容")
            layout.addWidget(preview)

            body: QWidget
            if artifact.kind is ArtifactKind.PIXEL_ART:
                pattern = artifact.details.get("pattern")
                palette = artifact.details.get("palette")
                if isinstance(pattern, (list, tuple)) and isinstance(palette, (list, tuple)):
                    body = QWidget(card)
                    row = QHBoxLayout(body)
                    row.setContentsMargins(0, 0, 0, 0)
                    row.setSpacing(10)
                    pixel = PixelArtWidget(pattern, palette)
                    self._pixel_widgets.append(pixel)
                    row.addWidget(pixel)
                    text = _plain(artifact.content, "body", wrap=True)
                    row.addWidget(text, 1)
                else:
                    body = _plain(artifact.content, "body", wrap=True)
            else:
                body = _plain(artifact.content, "body", wrap=True)
            body.setVisible(False)
            layout.addWidget(body)
            meta = _plain(
                f"{_local_datetime(artifact.created_at)} · {artifact.kind_label}",
                "tiny",
            )
            meta.setVisible(False)
            layout.addWidget(meta)

            def _toggle(
                checked: bool,
                *,
                _body: QWidget = body,
                _preview: QLabel = preview,
                _meta: QLabel = meta,
                _toggle_button: QPushButton = toggle,
            ) -> None:
                _body.setVisible(checked)
                _meta.setVisible(checked)
                _preview.setVisible(not checked)
                _toggle_button.setText("收起正文 ▴" if checked else "展开正文 ▾")

            toggle.toggled.connect(_toggle)
            self._artifact_cards.append(card)
            self._artifact_toggles.append(toggle)
            self._artifact_bodies.append(body)
            self._artifact_previews.append(preview)
            self._artifact_metas.append(meta)
            self._body.addWidget(card)
