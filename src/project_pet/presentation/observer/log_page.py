"""“行动日志”页签：筛选、增量刷新与跟随滚动。"""

from __future__ import annotations

import html
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.inspector import InspectorSnapshot
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole
from project_pet.domain.models import ACTIVITY_LABELS, ActivityLogEntry

from .common import (
    EVENT_FILTERS,
    TAB_LOG,
    _EVENT_BADGES,
    _clear_layout,
    _label,
    _local_datetime,
    event_category,
)

_DIALOGUE_AUDIT_KINDS = frozenset(
    {
        "chat_user_message",
        "chat_reply",
        "chat_failed",
        "proactive_message",
        "vision_reply",
        "vision_not_configured",
        "vision_capture_failed",
    }
)


@dataclass(frozen=True)
class _LogRow:
    """界面行：来源不同的活动事件与真实对话，共用一套排序、筛选和渲染。"""

    source: str
    id: int
    occurred_at: datetime
    kind: str
    message: str
    badge: tuple[str, str, str]
    tooltip: str

    @property
    def key(self) -> tuple[str, int]:
        return (self.source, self.id)


class LogPage(QWidget):
    """按分类筛选活动日志；只有确实追加了新事件时才做增量插入。"""

    def __init__(self) -> None:
        super().__init__()
        self._snapshot: InspectorSnapshot | None = None
        self._events_in_view: list[_LogRow] = []
        self._log_filter = "all"
        self._log_follow_next = True
        self._log_follow_pending = False
        self._log_visited = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 12, 12)
        layout.setSpacing(10)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        self._log_count = _label("行动日志", "section")
        controls.addWidget(self._log_count)
        self._log_archive = _label("", "muted")
        self._log_archive.setObjectName("logArchiveHint")
        self._log_archive.setVisible(False)
        controls.addWidget(self._log_archive)
        controls.addStretch(1)
        controls.addWidget(_label("筛选", "muted"))
        self.event_filter = QComboBox()
        for text, key in EVENT_FILTERS:
            self.event_filter.addItem(text, key)
        self.event_filter.currentIndexChanged.connect(self._on_filter_changed)
        controls.addWidget(self.event_filter)
        layout.addLayout(controls)
        self._log_scroll = QScrollArea()
        self._log_scroll.setWidgetResizable(True)
        self._log_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._log_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        content = QWidget()
        content.setObjectName("scrollContent")
        self._log_layout = QVBoxLayout(content)
        self._log_layout.setContentsMargins(0, 0, 8, 0)
        self._log_layout.setSpacing(6)
        self._log_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._log_scroll.setWidget(content)
        layout.addWidget(self._log_scroll, 1)

    @property
    def visible_event_ids(self) -> tuple[int, ...]:
        return tuple(row.id for row in self._events_in_view if row.source == "event")

    @property
    def visible_log_keys(self) -> tuple[tuple[str, int], ...]:
        return tuple(row.key for row in self._events_in_view)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        self._snapshot = snapshot
        if snapshot.archived_event_count:
            self._log_archive.setText(
                f"（更早的 {snapshot.archived_day_count} 天共 "
                f"{snapshot.archived_event_count} 条已折叠为按日计数）"
            )
            self._log_archive.setVisible(True)
        else:
            self._log_archive.setVisible(False)
        self._update_logs(snapshot.events, snapshot.messages)

    def set_filter(self, key: str) -> None:
        keys = [item[1] for item in EVENT_FILTERS]
        if key not in keys:
            raise ValueError(f"未知的日志筛选：{key}")
        self.event_filter.setCurrentIndex(keys.index(key))

    def _filtered_rows(
        self, events: Sequence[ActivityLogEntry], messages: Sequence[ChatMessage]
    ) -> list[_LogRow]:
        """真实消息优先：已能取到原文的聊天审计占位不再重复显示。"""

        message_ids = {message.id for message in messages}
        rows: list[_LogRow] = []
        for entry in events:
            if (
                entry.kind in _DIALOGUE_AUDIT_KINDS
                and entry.metadata.get("message_id") in message_ids
            ):
                continue
            rows.append(self._activity_row(entry))
        rows.extend(self._message_row(message) for message in messages)
        rows.sort(key=lambda row: (row.occurred_at, row.source != "event", row.id))
        if self._log_filter != "all":
            rows = [row for row in rows if event_category(row.kind) == self._log_filter]
        return rows

    def _on_filter_changed(self, _index: int) -> None:
        self._log_filter = str(self.event_filter.currentData() or "all")
        self._log_follow_next = True
        if self._snapshot is not None:
            self._events_in_view = []
            self._update_logs(self._snapshot.events, self._snapshot.messages)

    def _update_logs(
        self, events: Sequence[ActivityLogEntry], messages: Sequence[ChatMessage] = ()
    ) -> None:
        filtered = self._filtered_rows(events, messages)
        old_keys = [row.key for row in self._events_in_view]
        new_keys = [row.key for row in filtered]
        if old_keys == new_keys:
            return
        following = self._log_follow_next or self._is_log_at_bottom()
        self._log_follow_next = False
        incremental = (
            bool(old_keys)
            and len(new_keys) > len(old_keys)
            and new_keys[: len(old_keys)] == old_keys
        )
        if incremental:
            added = filtered[len(self._events_in_view) :]
            insert_at = max(0, self._log_layout.count() - 1)
            for offset, row in enumerate(added):
                self._log_layout.insertWidget(insert_at + offset, self._make_event_row(row))
        else:
            _clear_layout(self._log_layout)
            for row in filtered:
                self._log_layout.addWidget(self._make_event_row(row))
            if not filtered:
                self._log_layout.addWidget(
                    _label("这个分类暂时没有记录。", "muted", wrap=True)
                )
            self._log_layout.addStretch(1)
            following = True
        self._events_in_view = filtered
        self._log_count.setText(f"行动日志  ·  显示 {len(filtered)} 条")
        if following:
            self.follow_latest()

    def _is_log_at_bottom(self) -> bool:
        bar = self._log_scroll.verticalScrollBar()
        return bar.maximum() - bar.value() <= 28

    def follow_latest(self) -> None:
        """在当前布局完成后跟随到底部；重建大量行后布局会晚一拍才更新滚动范围。"""

        self._log_follow_pending = True
        QTimer.singleShot(0, self._scroll_log_to_bottom)

    def _scroll_log_to_bottom(self) -> None:
        bar = self._log_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        if self._log_follow_pending:
            self._log_follow_pending = False
            # 第一拍可能仍读到旧 maximum；等滚动内容布局稳定后再落到底。
            QTimer.singleShot(30, self._scroll_log_to_bottom)

    def _on_tab_changed(self, index: int) -> None:
        if index == TAB_LOG:
            first_visit = not self._log_visited
            self._log_visited = True
            if first_visit or self._log_follow_next:
                self.follow_latest()

    def _activity_row(self, entry: ActivityLogEntry) -> _LogRow:
        badge = _EVENT_BADGES.get(entry.kind, ("记录", "#4B5563", "#F1F3F6"))
        return _LogRow(
            source="event",
            id=entry.id,
            occurred_at=entry.occurred_at,
            kind=entry.kind,
            message=str(entry.message),
            badge=badge,
            tooltip=self._event_tooltip(entry),
        )

    def _message_row(self, message: ChatMessage) -> _LogRow:
        if message.role is MessageRole.USER:
            kind = "chat_user_message"
        elif message.kind is MessageKind.PROACTIVE:
            kind = "proactive_message"
        elif message.kind is MessageKind.ERROR:
            kind = "chat_failed"
        else:
            kind = "chat_reply"
        content = str(message.content).strip() or "（空消息）"
        return _LogRow(
            source="message",
            id=message.id,
            occurred_at=message.created_at,
            kind=kind,
            message=content,
            badge=_EVENT_BADGES.get(kind, ("对话", "#4B5563", "#F1F3F6")),
            tooltip=self._message_tooltip(message),
        )

    def _make_event_row(self, row: _LogRow) -> QFrame:
        label_text, foreground, background = row.badge
        frame = QFrame()
        frame.setProperty("role", "softCard")
        frame.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: 1px solid #E7ECF3; border-radius: 8px; }"
        )
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(11, 8, 12, 8)
        layout.setSpacing(10)
        time_label = _label(_local_datetime(row.occurred_at), "tiny")
        time_label.setFixedWidth(108)
        layout.addWidget(time_label)
        badge = _label(label_text, "pill")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedWidth(62)
        badge.setStyleSheet(
            f"color: {foreground}; background-color: {background}; "
            f"border: 1px solid #E3E8EF; border-radius: 8px; "
            "padding: 2px 6px; font-size: 11px; font-weight: 500;"
        )
        layout.addWidget(badge)
        message = _label(row.message, "body", wrap=True)
        # 用户输入与模型回复都按纯文本显示，避免被尖括号内容误判为富文本。
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(message, 1)
        frame.setToolTip(row.tooltip)
        return frame

    @staticmethod
    def _event_tooltip(entry: ActivityLogEntry) -> str:
        lines = [
            f"类型：{entry.kind}",
            f"时间：{entry.occurred_at.astimezone().isoformat(timespec='seconds')}",
            f"当时活动：{ACTIVITY_LABELS.get(entry.activity.value, entry.activity.value)}",
        ]
        for key, value in entry.metadata.items():
            rendered = (
                json.dumps(value, ensure_ascii=False)
                if isinstance(value, (dict, list))
                else str(value)
            )
            lines.append(f"{key}: {rendered}")
        return "<br>".join(html.escape(line) for line in lines[:28])[:3500]

    @staticmethod
    def _message_tooltip(message: ChatMessage) -> str:
        role = "你" if message.role is MessageRole.USER else "宠物"
        kind_label = {
            MessageKind.CHAT: "普通对话",
            MessageKind.PROACTIVE: "主动开口",
            MessageKind.ERROR: "发送失败",
        }.get(message.kind, message.kind.value)
        lines = [
            f"对话：{role} · {kind_label}",
            f"时间：{message.created_at.astimezone().isoformat(timespec='seconds')}",
        ]
        if message.provider:
            lines.append(f"provider: {message.provider}")
        if message.model:
            lines.append(f"model: {message.model}")
        return "<br>".join(html.escape(line) for line in lines)[:3500]
