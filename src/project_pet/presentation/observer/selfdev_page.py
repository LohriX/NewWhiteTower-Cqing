"""观察窗「自改工坊」页：审阅聊天触发、仍需用户确认的代码改动提案。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from project_pet.domain.selfdev import ProposalStatus, SelfDevProposal

from .common import (
    _GREEN,
    _PURPLE,
    _RED,
    _card,
    _clear_layout,
    _label,
    _local_datetime,
    prepare_scroll_page,
)

_STATUS_COLORS: dict[ProposalStatus, tuple[str, str]] = {
    ProposalStatus.PROPOSED: ("#92400E", "#FEF3C7"),
    ProposalStatus.APPLYING: ("#1D4ED8", "#EEF4FF"),
    ProposalStatus.APPLIED: (_GREEN, "#EDF8F4"),
    ProposalStatus.REJECTED: ("#6B7785", "#F3F5F8"),
    ProposalStatus.FAILED: (_RED, "#FDF1F1"),
    ProposalStatus.REVERTED: (_PURPLE, "#F3F0FF"),
}


def _plain(text: str, role: str = "body", *, wrap: bool = False) -> QLabel:
    widget = _label("", role, wrap=wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def _pill(text: str, *, foreground: str, background: str) -> QLabel:
    widget = _label(text, "pill")
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setStyleSheet(
        f"color: {foreground}; background-color: {background}; "
        "border: 1px solid #E3E8EF; border-radius: 8px; "
        "padding: 2px 8px; font-size: 11px; font-weight: 500;"
    )
    return widget


class SelfDevPage(QWidget):
    """只读展示提案；应用/放弃/撤销都由用户点按钮后发给运行时执行。"""

    def __init__(self, host: QWidget) -> None:
        super().__init__()
        self._host = host
        self.setObjectName("selfdevPage")
        self._signature: object = None
        self._proposal_cards: list[QFrame] = []
        self._diff_views: list[QPlainTextEdit] = []
        self._apply_buttons: list[QPushButton] = []
        self._reject_buttons: list[QPushButton] = []
        self._revert_buttons: list[QPushButton] = []
        self._status_label: QLabel | None = None
        self._notice_label: QLabel | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(_label("自改工坊", "section"))
        header.addStretch(1)
        header.addWidget(_label("聊天触发提案 · 你确认后隔离测试 · 失败不改真实文件", "tiny"))
        outer.addLayout(header)

        self._scroll = QScrollArea()
        outer.addWidget(self._scroll, 1)
        self._body = prepare_scroll_page(self._scroll)
        self._body.setContentsMargins(0, 0, 8, 0)
        self._show_placeholder("正在读取自改提案…")

    @property
    def proposal_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._proposal_cards)

    @property
    def diff_views(self) -> tuple[QPlainTextEdit, ...]:
        return tuple(self._diff_views)

    @property
    def apply_buttons(self) -> tuple[QPushButton, ...]:
        return tuple(self._apply_buttons)

    @property
    def reject_buttons(self) -> tuple[QPushButton, ...]:
        return tuple(self._reject_buttons)

    @property
    def revert_buttons(self) -> tuple[QPushButton, ...]:
        return tuple(self._revert_buttons)

    @property
    def status_label(self) -> QLabel | None:
        return self._status_label

    @property
    def notice_label(self) -> QLabel | None:
        return self._notice_label

    def _show_placeholder(self, text: str) -> None:
        self._body.addWidget(_plain(text, "muted", wrap=True))
        self._body.addStretch(1)

    def refresh(self, snapshot: object) -> None:
        proposals = tuple(getattr(snapshot, "selfdev_proposals", ()) or ())
        status = str(getattr(snapshot, "selfdev_status", "") or "")
        notice = str(getattr(snapshot, "selfdev_notice", "") or "")
        signature = (status, notice, proposals)
        if signature == self._signature:
            return
        self._signature = signature
        self._proposal_cards = []
        self._diff_views = []
        self._apply_buttons = []
        self._reject_buttons = []
        self._revert_buttons = []
        self._status_label = None
        self._notice_label = None
        _clear_layout(self._body)
        self._build(status, notice, proposals)

    def _build(
        self,
        status: str,
        notice: str,
        proposals: tuple[SelfDevProposal, ...],
    ) -> None:
        card = _card("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(_label("受控的自我修改", "cardTitle"))
        header.addStretch(1)
        self._status_label = _pill(
            "等待改动提案" if not proposals else f"{len(proposals)} 项记录",
            foreground="#1D4ED8",
            background="#EEF4FF",
        )
        header.addWidget(self._status_label)
        layout.addLayout(header)
        layout.addWidget(_plain(status or "自改工坊未启用。", "body", wrap=True))
        layout.addWidget(
            _plain(
                "安全边界：只允许源码、测试、文档和示例配置；启动、自改、预算、权限、网络、数据库护栏与敏感文件永不自动修改。模型只能提出小范围精确替换；只有你点“应用”后，本地执行器才会先在隔离副本运行 compileall 与全量 pytest，全部通过才写回，并保留可撤销备份。",
                "muted",
                wrap=True,
            )
        )
        if notice:
            self._notice_label = _plain(notice, "strong", wrap=True)
            layout.addWidget(self._notice_label)
        self._body.addWidget(card)

        if not proposals:
            self._body.addWidget(
                _plain(
                    "还没有改动提案。在聊天里明确说“给项目加一个… / 修改… / 修复…”后，它会把想法整理成待确认提案放在这里。",
                    "muted",
                    wrap=True,
                )
            )
            self._body.addStretch(1)
            return

        for proposal in proposals:
            self._body.addWidget(self._proposal_card(proposal))
        self._body.addStretch(1)

    def _proposal_card(self, proposal: SelfDevProposal) -> QFrame:
        card = _card("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(_plain(f"#{proposal.id} 《{proposal.title}》", "cardTitle", wrap=True), 1)
        foreground, background = _STATUS_COLORS[proposal.status]
        header.addWidget(_pill(proposal.status.label, foreground=foreground, background=background))
        layout.addLayout(header)
        layout.addWidget(
            _plain(
                f"来自聊天：{proposal.source_message[:180]} · {_local_datetime(proposal.created_at)}",
                "tiny",
                wrap=True,
            )
        )
        if proposal.summary:
            layout.addWidget(_plain(proposal.summary, "body", wrap=True))
        if proposal.rationale:
            layout.addWidget(_plain(f"它的理由：{proposal.rationale}", "muted", wrap=True))
        layout.addWidget(_plain("改动文件：" + "、".join(proposal.files), "strong", wrap=True))

        diff_view = QPlainTextEdit()
        diff_view.setReadOnly(True)
        diff_view.setPlainText(_clip_diff(proposal.diff))
        diff_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        diff_view.setFixedHeight(min(240, max(90, 18 * (proposal.diff.count("\n") + 1) + 18)))
        diff_view.setStyleSheet(
            "QPlainTextEdit { background: #F8FAFC; color: #334155; border: 1px solid #E3E8EF; "
            "border-radius: 6px; padding: 8px; font-family: Consolas, 'Microsoft YaHei UI'; font-size: 12px; }"
        )
        layout.addWidget(diff_view)
        self._diff_views.append(diff_view)

        if proposal.status is ProposalStatus.FAILED and proposal.error:
            layout.addWidget(_plain(f"未应用原因：{proposal.error}", "muted", wrap=True))
        if proposal.status is ProposalStatus.APPLIED and proposal.error:
            layout.addWidget(_plain(f"撤销未完成：{proposal.error}", "muted", wrap=True))
        if proposal.test_output:
            layout.addWidget(_plain("隔离测试记录：" + proposal.test_output[-420:], "tiny", wrap=True))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        if proposal.pending:
            reject = QPushButton("放弃")
            reject.clicked.connect(
                lambda _checked=False, pid=proposal.id: self._host.selfdev_reject_requested.emit(pid)
            )
            apply = QPushButton("应用改动（先跑测试）")
            apply.setProperty("role", "primary")
            apply.clicked.connect(
                lambda _checked=False, pid=proposal.id: self._host.selfdev_apply_requested.emit(pid)
            )
            buttons.addWidget(reject)
            buttons.addWidget(apply)
            self._reject_buttons.append(reject)
            self._apply_buttons.append(apply)
        elif proposal.applied:
            revert = QPushButton("撤销应用")
            revert.clicked.connect(
                lambda _checked=False, pid=proposal.id: self._host.selfdev_revert_requested.emit(pid)
            )
            buttons.addWidget(revert)
            self._revert_buttons.append(revert)
        layout.addLayout(buttons)
        self._proposal_cards.append(card)
        return card


def _clip_diff(diff: str, limit: int = 18_000) -> str:
    if len(diff) <= limit:
        return diff
    return diff[:limit] + "\n…差异较长，这里只预览前 18000 个字符。"


__all__ = ["SelfDevPage"]
