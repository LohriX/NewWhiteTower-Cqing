"""「设置与帮助」页的上半区块：只读展示单套模型配置与硬性护栏。

原独立的「模型与对话」页签已并入「设置与帮助」，这里保留为可复用的区块容器，
由 ``SettingsHelpPage`` 嵌进同一个 QScrollArea；``SettingsPage`` 作为历史别名继续可用。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.settings import CognitionSettingsView
from project_pet.application.activity_settings import ActivitySettings
from project_pet.application.companion import NOTE_MAX_CHARS, CompanionSnapshot
from project_pet.application.persona import (
    DEFAULT_PERSONA_CARD,
    MAX_PERSONA_CHARS,
    PERSONA_EXAMPLES,
    PersonaSnapshot,
)
from project_pet.application.user_activity import ActivitySnapshot
from project_pet.domain.agency import AgencySnapshot

from .common import _card, _label

if TYPE_CHECKING:
    from .window import InspectorWindow


class SettingsSection(QWidget):
    """渲染只读的 CognitionSettingsView；导出用量与快捷方式只发出意图信号。"""

    def __init__(self, host: InspectorWindow) -> None:
        super().__init__()
        self._host = host
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)
        banner = _card()
        banner_layout = QVBoxLayout(banner)
        banner_layout.setContentsMargins(19, 16, 19, 16)
        banner_layout.setSpacing(7)
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(1)
        titles.addWidget(_label("本机设置", "kicker"))
        titles.addWidget(_label("单套模型配置与硬性护栏", "cardTitle"))
        top.addLayout(titles, 1)
        self._settings_mode_pill = _label("本地模式", "pill")
        top.addWidget(self._settings_mode_pill, 0, Qt.AlignmentFlag.AlignTop)
        banner_layout.addLayout(top)
        self._settings_detail = _label("尚未配置模型 · 桌宠完全在本地自主运行。", "body", wrap=True)
        banner_layout.addWidget(self._settings_detail)
        self._settings_config_label = _label("配置文件：cognition.json", "tiny")
        banner_layout.addWidget(self._settings_config_label)
        self._settings_notice_label = _label("", "accent", wrap=True)
        self._settings_notice_label.hide()
        banner_layout.addWidget(self._settings_notice_label)
        entry_row = QHBoxLayout()
        self._open_chat_button = QPushButton("和宠物聊聊…")
        self._open_chat_button.clicked.connect(
            lambda _checked=False: self._host.chat_requested.emit()
        )
        entry_row.addWidget(self._open_chat_button)
        entry_row.addStretch(1)
        banner_layout.addLayout(entry_row)
        layout.addWidget(banner)

        persona_card = _card()
        persona_layout = QVBoxLayout(persona_card)
        persona_layout.setContentsMargins(19, 16, 19, 16)
        persona_layout.setSpacing(8)
        persona_layout.addWidget(_label("人格与成长", "section"))
        persona_layout.addWidget(
            _label(
                f"人设卡是你给它的起点（最多 {MAX_PERSONA_CHARS} 字）；"
                "下面五条倾向会随真实经历、上网见闻和与你的真实对话慢慢变化，不是固定标签。"
                "对话只在本机按主题与情绪做有界加分，不额外调用模型。",
                "muted",
                wrap=True,
            )
        )
        self._persona_status = _label("人设层尚未接入。", "tiny", wrap=True)
        persona_layout.addWidget(self._persona_status)
        self._persona_editor = QTextEdit()
        self._persona_editor.setAcceptRichText(False)
        self._persona_editor.setFixedHeight(108)
        self._persona_editor.setPlaceholderText("用几句话写写它是什么样的性格…")
        self._persona_editor.textChanged.connect(self._mark_persona_dirty)
        persona_layout.addWidget(self._persona_editor)
        persona_buttons = QHBoxLayout()
        self._persona_save_button = QPushButton("保存人设")
        self._persona_save_button.clicked.connect(
            lambda _checked=False: self._emit_persona_save()
        )
        persona_buttons.addWidget(self._persona_save_button)
        self._persona_example_button = QPushButton("填入示例")
        self._persona_example_button.clicked.connect(
            lambda _checked=False: self._fill_persona_example()
        )
        persona_buttons.addWidget(self._persona_example_button)
        self._persona_reset_button = QPushButton("恢复默认")
        self._persona_reset_button.clicked.connect(
            lambda _checked=False: self._reset_persona_default()
        )
        persona_buttons.addWidget(self._persona_reset_button)
        persona_buttons.addStretch(1)
        persona_layout.addLayout(persona_buttons)
        self._persona_traits = _label("", "body", wrap=True)
        self._persona_traits.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        persona_layout.addWidget(self._persona_traits)
        self._persona_influences = _label("", "tiny", wrap=True)
        persona_layout.addWidget(self._persona_influences)
        layout.addWidget(persona_card)
        self._persona_dirty = False
        self._persona_example_index = 1

        companion_card = _card()
        companion_layout = QVBoxLayout(companion_card)
        companion_layout.setContentsMargins(19, 16, 19, 16)
        companion_layout.setSpacing(8)
        companion_layout.addWidget(_label("互动与陪伴", "section"))
        companion_layout.addWidget(
            _label(
                "右键宠物也能找到这些动作；不调用模型。留的纸条会在它下一次空闲时被读到，并记进长期记忆。",
                "muted",
                wrap=True,
            )
        )
        quick_row = QHBoxLayout()
        self._praise_button = QPushButton("夸夸它")
        self._praise_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("praise")
        )
        quick_row.addWidget(self._praise_button)
        self._treat_button = QPushButton("递口零食")
        self._treat_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("treat")
        )
        quick_row.addWidget(self._treat_button)
        self._call_name_button = QPushButton("叫叫它")
        self._call_name_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("call_name")
        )
        quick_row.addWidget(self._call_name_button)
        self._rps_button = QPushButton("玩猜拳")
        self._rps_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("rps")
        )
        quick_row.addWidget(self._rps_button)
        quick_row.addStretch(1)
        companion_layout.addLayout(quick_row)
        focus_row = QHBoxLayout()
        self._focus15_button = QPushButton("陪我专注 15 分钟")
        self._focus15_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("focus15")
        )
        focus_row.addWidget(self._focus15_button)
        self._focus25_button = QPushButton("25 分钟")
        self._focus25_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("focus25")
        )
        focus_row.addWidget(self._focus25_button)
        self._focus_stop_button = QPushButton("结束专注")
        self._focus_stop_button.setEnabled(False)
        self._focus_stop_button.clicked.connect(
            lambda _checked=False: self._host.companion_action_requested.emit("focus_stop")
        )
        focus_row.addWidget(self._focus_stop_button)
        focus_row.addStretch(1)
        companion_layout.addLayout(focus_row)
        self._companion_status = _label("互动服务尚未接入。", "tiny", wrap=True)
        companion_layout.addWidget(self._companion_status)
        note_row = QHBoxLayout()
        self._note_input = QLineEdit()
        self._note_input.setMaxLength(NOTE_MAX_CHARS)
        self._note_input.setPlaceholderText(f"给它留一张小纸条（最多 {NOTE_MAX_CHARS} 字）")
        note_row.addWidget(self._note_input, 1)
        self._note_leave_button = QPushButton("放好纸条")
        self._note_leave_button.clicked.connect(
            lambda _checked=False: self._emit_note_leave()
        )
        note_row.addWidget(self._note_leave_button)
        companion_layout.addLayout(note_row)
        self._note_status = _label("", "tiny", wrap=True)
        companion_layout.addWidget(self._note_status)
        layout.addWidget(companion_card)

        config_card = _card()
        config_layout = QVBoxLayout(config_card)
        config_layout.setContentsMargins(19, 16, 19, 16)
        config_layout.setSpacing(8)
        config_layout.addWidget(_label("当前模型（只读）", "section"))
        self._settings_provider_model = _label("尚未配置", "strong", wrap=True)
        config_layout.addWidget(self._settings_provider_model)
        self._settings_roles = _label("", "muted", wrap=True)
        config_layout.addWidget(self._settings_roles)
        self._settings_credential = _label("", "muted", wrap=True)
        config_layout.addWidget(self._settings_credential)
        self._settings_request_policy = _label("", "muted", wrap=True)
        config_layout.addWidget(self._settings_request_policy)
        config_layout.addWidget(_label("配置为单套 OpenAI-compatible 服务：chat 必选，reflect / vision 可选；Key 从环境变量、已有 Windows 凭据或本机 DPAPI 文件只读获取。界面不维护多供应商、模型发现或凭据写入。", "tiny", wrap=True))
        layout.addWidget(config_card)

        budget_card = _card()
        budget_layout = QVBoxLayout(budget_card)
        budget_layout.setContentsMargins(19, 16, 19, 16)
        budget_layout.setSpacing(8)
        budget_layout.addWidget(_label("低频与预算护栏（不可提高）", "section"))
        self._settings_budget = _label("", "body", wrap=True)
        budget_layout.addWidget(self._settings_budget)
        self._settings_usage = _label("", "accent", wrap=True)
        budget_layout.addWidget(self._settings_usage)
        self._settings_roles_usage = _label("", "muted", wrap=True)
        self._settings_roles_usage.setTextFormat(Qt.TextFormat.PlainText)
        budget_layout.addWidget(self._settings_roles_usage)
        self._settings_proactive = _label("", "muted", wrap=True)
        budget_layout.addWidget(self._settings_proactive)
        export_row = QHBoxLayout()
        self._export_usage_button = QPushButton("导出今日用量 CSV…")
        self._export_usage_button.clicked.connect(lambda _checked=False: self._host.usage_export_requested.emit())
        export_row.addWidget(self._export_usage_button)
        self._shortcut_button = QPushButton("创建桌面快捷方式")
        self._shortcut_button.clicked.connect(lambda _checked=False: self._host.shortcut_requested.emit())
        export_row.addWidget(self._shortcut_button)
        export_row.addStretch(1)
        budget_layout.addLayout(export_row)
        layout.addWidget(budget_card)

        activity_card = _card()
        activity_layout = QVBoxLayout(activity_card)
        activity_layout.setContentsMargins(19, 16, 19, 16)
        activity_layout.setSpacing(8)
        activity_layout.addWidget(_label("用户活动感知", "section"))
        self._activity_summary = _label("", "body", wrap=True)
        activity_layout.addWidget(self._activity_summary)
        self._activity_enabled = QCheckBox("感知我在做什么（关闭后只读取空闲时长）")
        activity_layout.addWidget(self._activity_enabled)
        self._activity_titles = QCheckBox("读取窗口标题用于分类（标题只在本机内存里分类）")
        activity_layout.addWidget(self._activity_titles)
        self._activity_comment = QCheckBox("允许宠物评论我在做的事")
        activity_layout.addWidget(self._activity_comment)
        self._activity_audio = QCheckBox(
            "跟着系统声音动（只读取音量/低频/节拍，不录音、不上传）"
        )
        activity_layout.addWidget(self._activity_audio)
        numbers = QHBoxLayout()
        numbers.addWidget(_label("会话最短", "muted"))
        self._activity_minutes = QSpinBox()
        self._activity_minutes.setRange(1, 120)
        self._activity_minutes.setSuffix(" 分钟")
        numbers.addWidget(self._activity_minutes)
        numbers.addWidget(_label("保留", "muted"))
        self._activity_retain = QSpinBox()
        self._activity_retain.setRange(1, 365)
        self._activity_retain.setSuffix(" 天")
        numbers.addWidget(self._activity_retain)
        numbers.addStretch(1)
        activity_layout.addLayout(numbers)
        activity_row = QHBoxLayout()
        self._activity_save_button = QPushButton("保存活动感知设置")
        self._activity_save_button.clicked.connect(
            lambda _checked=False: self._emit_activity_save()
        )
        activity_row.addWidget(self._activity_save_button)
        activity_row.addStretch(1)
        activity_layout.addLayout(activity_row)
        activity_layout.addWidget(
            _label(
                "落盘的是「类别 + 应用名 + 至多 28 字的主题」；原始窗口标题不写库、不写日志，"
                "发给模型的上下文只含活动类别与应用名。",
                "tiny",
                wrap=True,
            )
        )
        layout.addWidget(activity_card)
        self._activity_settings = ActivitySettings()

        agency_card = _card()
        agency_layout = QVBoxLayout(agency_card)
        agency_layout.setContentsMargins(19, 16, 19, 16)
        agency_layout.setSpacing(8)
        agency_layout.addWidget(_label("能力与权限", "section"))
        self._agency_level = _label("", "strong", wrap=True)
        agency_layout.addWidget(self._agency_level)
        self._agency_limits = _label("", "body", wrap=True)
        agency_layout.addWidget(self._agency_limits)
        self._agency_caps = _label("", "muted", wrap=True)
        agency_layout.addWidget(self._agency_caps)
        self._agency_recent = _label("", "tiny", wrap=True)
        agency_layout.addWidget(self._agency_recent)
        agency_row = QHBoxLayout()
        self._agency_undo_button = QPushButton("撤销最近一次")
        self._agency_undo_button.setEnabled(False)
        self._agency_undo_button.clicked.connect(
            lambda _checked=False: self._emit_agency_undo()
        )
        agency_row.addWidget(self._agency_undo_button)
        agency_row.addStretch(1)
        agency_layout.addLayout(agency_row)
        self._agency_notice = _label("", "accent", wrap=True)
        self._agency_notice.hide()
        agency_layout.addWidget(self._agency_notice)
        agency_layout.addWidget(
            _label(
                "权限只作用于本机白名单动作，不含键鼠注入、任意文件读写、shell 或模型工具调用。"
                "每次执行和撤销都会写审计；配置文件是数据目录下的 agency.json。",
                "tiny",
                wrap=True,
            )
        )
        layout.addWidget(agency_card)
        self._last_undoable_id: int | None = None

    def refresh(self, view: CognitionSettingsView) -> None:
        """刷新只读设置文案；侧栏“认知链路”卡由窗口另行同步。"""

        self._settings_mode_pill.setText(view.status_text)
        self._settings_detail.setText(view.detail_text)
        self._settings_config_label.setText(f"配置文件：{Path(view.config_path).name if view.config_path else 'cognition.json'}")
        self._settings_config_label.setToolTip(view.config_path)
        self._settings_provider_model.setText(view.provider_model_text or "尚未配置")
        self._settings_roles.setText(view.roles_text)
        self._settings_roles.setVisible(bool(view.roles_text))
        self._settings_credential.setText("凭据来源：" + view.credential_text if view.credential_text else "")
        self._settings_request_policy.setText(view.request_policy_text)
        self._settings_budget.setText(view.budget_text)
        self._settings_usage.setText(view.usage_text or "今日无云端用量；本地自主运行不消耗 Token。")
        self._settings_roles_usage.setText(view.roles_usage_text)
        self._settings_roles_usage.setVisible(bool(view.roles_usage_text))
        self._settings_proactive.setText(view.proactive_text)
        self._export_usage_button.setEnabled(bool(view.usage_text))
        notice = view.notice
        self._settings_notice_label.setText(notice)
        self._settings_notice_label.setVisible(bool(notice))

    def refresh_activity(self, activity: ActivitySnapshot | None) -> None:
        """把活动设置回填到控件，并给出当前感知状态的一句话摘要。"""

        if activity is None:
            self._activity_summary.setText("用户活动感知未接入；这一块暂时只读。")
            self._activity_save_button.setEnabled(False)
            return
        settings = activity.settings
        self._activity_settings = settings
        self._activity_save_button.setEnabled(True)
        self._activity_enabled.setChecked(settings.enabled)
        self._activity_titles.setChecked(settings.read_titles)
        self._activity_comment.setChecked(settings.comment)
        self._activity_audio.setChecked(settings.follow_audio)
        self._activity_minutes.setValue(settings.min_session_minutes)
        self._activity_retain.setValue(settings.retain_days)
        if not settings.enabled:
            self._activity_summary.setText("当前已关闭：只读取系统空闲时长。")
        elif activity.kind is None:
            self._activity_summary.setText("当前没有可用的窗口信号。")
        else:
            where = f"（{activity.app}）" if activity.app else ""
            self._activity_summary.setText(
                f"当前判断：{activity.label}{where} · 今天累计 "
                f"{int(activity.today_seconds // 60)} 分钟"
            )

    def _emit_activity_save(self) -> None:
        payload = ActivitySettings(
            enabled=self._activity_enabled.isChecked(),
            read_titles=self._activity_titles.isChecked(),
            comment=self._activity_comment.isChecked(),
            follow_audio=self._activity_audio.isChecked(),
            retain_days=self._activity_retain.value(),
            min_session_minutes=self._activity_minutes.value(),
        )
        self._host.activity_settings_save_requested.emit(payload)

    def refresh_agency(self, view: AgencySnapshot | None) -> None:
        """刷新权限卡；没有接入时明确显示不可用，而不是假装已受控。"""

        if view is None:
            self._agency_level.setText("权限层未接入")
            self._agency_limits.setText("这个运行实例没有 AgencyService。")
            self._agency_caps.setText("")
            self._agency_recent.setText("")
            self._last_undoable_id = None
            self._agency_undo_button.setEnabled(False)
            self._agency_notice.hide()
            return
        state = "已启用" if view.enabled else "已关闭"
        self._agency_level.setText(
            f"当前等级：{view.level_label}（{view.level}） · {state}"
        )
        self._agency_limits.setText(view.limits_text)
        self._agency_caps.setText("已开放：" + view.capabilities_text)
        if view.actions:
            lines = [
                f"{action.created_at.astimezone():%m-%d %H:%M} · "
                f"{action.capability_label} · {action.status_label} · {action.summary}"
                for action in view.actions[:5]
            ]
            self._agency_recent.setText("最近动作：\n" + "\n".join(lines))
        else:
            self._agency_recent.setText("最近动作：暂无。")
        self._last_undoable_id = next(
            (action.id for action in view.actions if action.can_undo), None
        )
        self._agency_undo_button.setEnabled(self._last_undoable_id is not None)
        self._agency_notice.setText(view.notice)
        self._agency_notice.setVisible(bool(view.notice))

    def _emit_agency_undo(self) -> None:
        if self._last_undoable_id is None:
            return
        self._host.agency_undo_requested.emit(self._last_undoable_id)

    # ------------------------------------------------------------------ 人设与互动

    def _mark_persona_dirty(self) -> None:
        self._persona_dirty = True

    def _set_persona_text(self, text: str) -> None:
        self._persona_editor.blockSignals(True)
        self._persona_editor.setPlainText(text)
        self._persona_editor.blockSignals(False)
        self._persona_dirty = True

    def _emit_persona_save(self) -> None:
        self._persona_dirty = False
        self._host.persona_save_requested.emit(self._persona_editor.toPlainText())

    def _fill_persona_example(self) -> None:
        examples = PERSONA_EXAMPLES
        self._set_persona_text(examples[self._persona_example_index % len(examples)])
        self._persona_example_index = (self._persona_example_index + 1) % len(examples)

    def _reset_persona_default(self) -> None:
        self._set_persona_text(DEFAULT_PERSONA_CARD)

    def refresh_persona(self, persona: PersonaSnapshot | None) -> None:
        if persona is None:
            self._persona_status.setText("人设层未接入；当前使用默认起点。")
            self._persona_editor.setEnabled(False)
            self._persona_save_button.setEnabled(False)
            self._persona_example_button.setEnabled(False)
            self._persona_reset_button.setEnabled(False)
            self._persona_traits.setText("")
            self._persona_influences.setText("")
            return
        self._persona_editor.setEnabled(True)
        self._persona_save_button.setEnabled(True)
        self._persona_example_button.setEnabled(True)
        self._persona_reset_button.setEnabled(True)
        if not self._persona_dirty and (
            not self._persona_editor.hasFocus()
            or not self._persona_editor.toPlainText().strip()
        ):
            self._persona_editor.blockSignals(True)
            self._persona_editor.setPlainText(persona.base_card)
            self._persona_editor.blockSignals(False)
        mode = "已保存的自定义起点" if persona.is_custom else "默认起点"
        self._persona_status.setText(
            f"人设卡：{mode}（{len(persona.base_card)}/{MAX_PERSONA_CHARS} 字，仅保存在本机）。"
        )
        self._persona_traits.setText(
            "\n".join(
                f"{trait.label} {trait.value}/100 · {trait.descriptor} — {trait.evidence}"
                for trait in persona.traits
            )
        )
        if persona.recent_influences:
            self._persona_influences.setText(
                "最近留下影响的事：\n" + "\n".join(persona.recent_influences)
            )
        else:
            self._persona_influences.setText("最近还没有足够多的互动；性子会随经历慢慢长出来。")

    def _emit_note_leave(self) -> None:
        text = self._note_input.text().strip()
        if not text:
            self._note_status.setText("先写一句想留给它的话吧。")
            return
        self._note_input.clear()
        self._host.note_leave_requested.emit(text)

    def refresh_companion(self, companion: CompanionSnapshot | None) -> None:
        if companion is None:
            self._companion_status.setText("互动服务未接入；快捷互动暂不可用。")
            self._focus_stop_button.setEnabled(False)
            self._note_status.setText("")
            return
        parts = [f"今天已经递过 {companion.treats_today}/3 次小零食。"]
        if companion.focus_active:
            seconds = companion.focus_remaining_seconds
            parts.append(f"陪伴专注中：还剩 {seconds // 60} 分 {seconds % 60} 秒。")
        else:
            parts.append("当前没有陪伴专注。")
        self._companion_status.setText(" ".join(parts))
        self._focus_stop_button.setEnabled(companion.focus_active)
        if companion.pending_note is not None and companion.pending_note_at is not None:
            self._note_status.setText(
                "已留一张纸条（"
                + companion.pending_note_at.astimezone().strftime("%H:%M")
                + "）：等它下一次空闲时发现。"
            )
        else:
            self._note_status.setText("当前没有等待发现的纸条。")


# 历史别名：原「模型与对话」页签的导入路径保持不变。
SettingsPage = SettingsSection
