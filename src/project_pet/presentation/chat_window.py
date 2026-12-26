"""原生非阻塞精简聊天窗口：只渲染运行时快照并发出用户意图。"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyleFactory,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.chat import ChatSnapshot
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole, ROLE_LABELS
from project_pet.presentation.observer_style import OBSERVER_STYLESHEET
from project_pet.presentation.windowing import centered_window_geometry

logger = logging.getLogger(__name__)

CHAT_STYLESHEET = """
QFrame#userBubble {
    background-color: #EAF2FF;
    border: 1px solid #D3E2FB;
    border-radius: 10px;
}
QFrame#assistantBubble {
    background-color: #FFFFFF;
    border: 1px solid #E3E8EF;
    border-radius: 10px;
}
QFrame#proactiveBubble {
    background-color: #EEF8F4;
    border: 1px solid #CDE8DF;
    border-radius: 10px;
}
QFrame#errorBubble {
    background-color: #FDF1F1;
    border: 1px solid #F0D4D4;
    border-radius: 10px;
}
QPushButton#muteButton {
    padding: 5px 11px;
    font-size: 12px;
    color: #4B5563;
}
QScrollArea#chatScroll {
    background-color: #FFFFFF;
    border: 1px solid #E3E8EF;
    border-radius: 10px;
}
QScrollArea#chatScroll QWidget#qt_scrollarea_viewport {
    background-color: #FFFFFF;
    border-radius: 10px;
}
"""


def _label(text: str, role: str = "body", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", role)
    label.setWordWrap(wrap)
    return label


class ChatWindow(QWidget):
    message_submitted = Signal(str)
    proactive_mute_requested = Signal()

    def __init__(self, *, icon: QIcon | None = None) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setObjectName("observerRoot")
        self.setWindowTitle("Project Pet · 和宠物聊聊")
        self.setStyle(QStyleFactory.create("Fusion"))
        self.setStyleSheet(OBSERVER_STYLESHEET + CHAT_STYLESHEET)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if icon is not None and not icon.isNull():
            self.setWindowIcon(icon)
        self.setMinimumSize(620, 480)
        self.resize(820, 700)
        self._positioned = False
        self._snapshot = ChatSnapshot()
        self._message_widgets: list[QWidget] = []
        self._build_ui()

    @property
    def snapshot(self) -> ChatSnapshot:
        return self._snapshot

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(14)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(_label("本机对话", "kicker"))
        titles.addWidget(_label("和宠物聊聊", "h1"))
        titles.addWidget(_label("每次只请求一次简短回复，不自动提炼记忆或反思；没有配置或预算用完时，它会安静地在本地生活。", "subtitle", wrap=True))
        header.addLayout(titles, 1)
        right = QVBoxLayout()
        right.setSpacing(5)
        right.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._status_badge = _label("本地自主运行中", "pill")
        self._status_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        right.addWidget(self._status_badge, 0, Qt.AlignmentFlag.AlignRight)
        self._mute_button = QPushButton("让它安静一天")
        self._mute_button.setObjectName("muteButton")
        self._mute_button.setToolTip("暂停主动交流 24 小时；你仍然可以主动找它聊天。")
        self._mute_button.clicked.connect(lambda _checked=False: self.proactive_mute_requested.emit())
        self._mute_button.hide()
        right.addWidget(self._mute_button, 0, Qt.AlignmentFlag.AlignRight)
        header.addLayout(right)
        root.addLayout(header)
        self._budget_label = _label("今日用量：本地模式，不产生模型费用", "tiny", wrap=True)
        root.addWidget(self._budget_label)
        self._vision_label = _label("视觉：说“看看这个”，我会读一次全部屏幕；平时不抓屏。", "tiny", wrap=True)
        self._vision_label.hide()
        root.addWidget(self._vision_label)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll_content = QWidget()
        self._scroll_content.setObjectName("scrollContent")
        self._messages_layout = QVBoxLayout(self._scroll_content)
        self._messages_layout.setContentsMargins(14, 12, 14, 12)
        self._messages_layout.setSpacing(10)
        self._scroll.setWidget(self._scroll_content)
        root.addWidget(self._scroll, 1)

        self._notice_label = _label("", "accent", wrap=True)
        self._notice_label.hide()
        root.addWidget(self._notice_label)

        composer = QHBoxLayout()
        composer.setSpacing(9)
        self._input = QLineEdit()
        self._input.setMaxLength(1200)
        self._input.setPlaceholderText("说点什么…（Enter 发送，最多 1200 字）")
        self._input.returnPressed.connect(self._submit)
        self._send_button = QPushButton("发送")
        self._send_button.setObjectName("primaryButton")
        self._send_button.clicked.connect(self._submit)
        composer.addWidget(self._input, 1)
        composer.addWidget(self._send_button)
        root.addLayout(composer)
        root.addWidget(_label("对话与用量只保存在本机 SQLite；API Key 从环境变量或系统安全存储读取，不写入数据库或日志。", "tiny", wrap=True))

    @property
    def message_count(self) -> int:
        return len(self._message_widgets)

    def _budget_summary(self, snapshot: ChatSnapshot) -> tuple[str, str]:
        if not snapshot.budgets and snapshot.overview is None:
            return "今日硬上限：调用 12 次 / 16000 tokens；当前本地模式，不产生模型费用", ""
        role_budgets = snapshot.overview.roles if snapshot.overview is not None else snapshot.budgets
        if snapshot.overview is not None:
            calls, call_budget = snapshot.overview.calls, snapshot.overview.call_budget
            tokens, token_budget = snapshot.overview.total_tokens, snapshot.overview.token_budget
            cost, cost_budget = snapshot.overview.cost_usd, snapshot.overview.cost_budget_usd
        else:
            calls = sum(item.calls for item in snapshot.budgets)
            call_budget = sum(item.call_budget for item in snapshot.budgets)
            tokens = sum(item.total_tokens for item in snapshot.budgets)
            token_budget = sum(item.token_budget for item in snapshot.budgets)
            cost = sum(item.cost_usd for item in snapshot.budgets)
            cost_budget = sum(item.cost_budget_usd for item in snapshot.budgets)
        text = f"今日用量 · 调用 {calls}/{call_budget} 次 · tokens {tokens}/{token_budget} · 估算费用 ${cost:.4f}/${cost_budget:.2f}"
        details = "\n".join(
            f"{ROLE_LABELS.get(item.role.value, item.role.value)}：{item.calls}/{item.call_budget} 次，{item.total_tokens}/{item.token_budget} tokens，${item.cost_usd:.4f}/${item.cost_budget_usd:.2f}"
            + ("（已用尽）" if item.exhausted else "")
            for item in role_budgets
        )
        return text, details

    def _set_status_style(self, snapshot: ChatSnapshot) -> None:
        if snapshot.available:
            style = "color: #1D4ED8; background-color: #EEF4FF; border: 1px solid #D3E2FB; border-radius: 9px; padding: 4px 11px; font-size: 12px; font-weight: 500;"
        else:
            style = "color: #8A5A12; background-color: #FBF4E6; border: 1px solid #EAD9B4; border-radius: 9px; padding: 4px 11px; font-size: 12px; font-weight: 500;"
        self._status_badge.setStyleSheet(style)

    def _clear_messages(self) -> None:
        while self._messages_layout.count():
            item = self._messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._message_widgets.clear()

    def _bubble_role(self, message: ChatMessage) -> tuple[str, str]:
        if message.kind is MessageKind.PROACTIVE:
            return "proactiveBubble", "Project Pet · 主动来打个招呼"
        if message.kind is MessageKind.ERROR:
            return "errorBubble", "Project Pet · 这次没连上模型"
        if message.role is MessageRole.USER:
            return "userBubble", "你"
        return "assistantBubble", "Project Pet"

    def _make_bubble(self, message: ChatMessage) -> QWidget:
        object_name, heading = self._bubble_role(message)
        bubble = QFrame()
        bubble.setObjectName(object_name)
        bubble.setMinimumWidth(220)
        bubble.setMaximumWidth(620)
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(13, 9, 13, 10)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(_label(heading, "strong"))
        top.addStretch(1)
        top.addWidget(_label(message.created_at.astimezone().strftime("%m-%d %H:%M"), "tiny"))
        layout.addLayout(top)
        body = _label(message.content, "body", wrap=True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(body)
        if message.model and message.kind is not MessageKind.ERROR:
            layout.addWidget(_label(f"模型：{message.provider or '未知供应商'} / {message.model}", "tiny"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if message.role is MessageRole.USER:
            row.addStretch(1)
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch(1)
        wrapper = QWidget()
        wrapper.setLayout(row)
        return wrapper

    def _render_messages(self, snapshot: ChatSnapshot) -> None:
        bar = self._scroll.verticalScrollBar()
        previous_value = bar.value()
        was_at_bottom = previous_value >= bar.maximum() - 4
        self._clear_messages()
        if not snapshot.messages:
            empty = _label("还没有对话。说点什么吧——即使没有配置模型，我仍会在本地自己生活。", "muted", wrap=True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._messages_layout.addStretch(1)
            self._messages_layout.addWidget(empty)
            self._messages_layout.addStretch(1)
            QTimer.singleShot(0, self._restore_scroll_position(previous_value, was_at_bottom))
            return
        for message in snapshot.messages:
            wrapper = self._make_bubble(message)
            self._message_widgets.append(wrapper)
            self._messages_layout.addWidget(wrapper)
        self._messages_layout.addStretch(1)
        self._scroll_content.adjustSize()
        QTimer.singleShot(0, self._restore_scroll_position(previous_value, was_at_bottom))

    def _restore_scroll_position(self, previous: int, was_at_bottom: bool):
        """重建气泡后恢复阅读位置；原本就在底部时才继续贴底。"""

        def _restore() -> None:
            bar = self._scroll.verticalScrollBar()
            if was_at_bottom:
                self._scroll_content.adjustSize()
                bar.setValue(bar.maximum())
                # 布局在下一拍才算出最终高度，再补一次，避免停在中段。
                QTimer.singleShot(30, lambda: bar.setValue(bar.maximum()))
            else:
                bar.setValue(min(previous, bar.maximum()))

        return _restore

    def _scroll_to_bottom(self) -> None:
        self._scroll_content.adjustSize()
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTimer.singleShot(30, lambda: bar.setValue(bar.maximum()))

    def set_snapshot(self, snapshot: ChatSnapshot) -> None:
        if not isinstance(snapshot, ChatSnapshot):
            raise TypeError("snapshot 必须是 ChatSnapshot")
        self._snapshot = snapshot
        self._status_badge.setText(snapshot.status_text)
        self._status_badge.setToolTip(snapshot.status_detail or snapshot.status_text)
        self._set_status_style(snapshot)
        budget_text, budget_details = self._budget_summary(snapshot)
        self._budget_label.setText(budget_text)
        self._budget_label.setToolTip(budget_details)
        self._vision_label.setVisible(snapshot.vision_available)
        self._render_messages(snapshot)
        notice = snapshot.notice
        if snapshot.busy and not notice:
            notice = "它正在想怎么回答…"
        self._notice_label.setText(notice)
        self._notice_label.setVisible(bool(notice))
        can_type = snapshot.available and not snapshot.busy
        self._input.setEnabled(can_type)
        self._send_button.setEnabled(can_type)
        if snapshot.busy:
            self._input.setPlaceholderText("它正在想怎么回答…")
        elif not snapshot.available:
            self._input.setPlaceholderText("当前为本地模式；配置认知模型后即可对话")
        else:
            self._input.setPlaceholderText("说点什么…（Enter 发送，最多 1200 字）")
        self._mute_button.setVisible(snapshot.proactive_enabled)
        if snapshot.proactive_enabled:
            if snapshot.proactive_muted_until is not None:
                until = snapshot.proactive_muted_until.astimezone().strftime("%m-%d %H:%M")
                self._mute_button.setText(f"主动交流已暂停至 {until}")
            else:
                self._mute_button.setText("让它安静一天")

    def _submit(self) -> None:
        snapshot = self._snapshot
        if not snapshot.available or snapshot.busy:
            return
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self.message_submitted.emit(text)

    def show_chat(self, snapshot: ChatSnapshot | None = None) -> None:
        if snapshot is not None:
            self.set_snapshot(snapshot)
        if not self._positioned:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                x, y, width, height = centered_window_geometry(
                    self, area, preferred=(820, 700), margin=96
                )
                self.setGeometry(x, y, width, height)
            self._positioned = True
        self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._scroll_to_bottom)
