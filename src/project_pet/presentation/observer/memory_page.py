"""“长期记忆”页签：检索、按条定时删除与按类型保留策略。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDateTimeEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.inspector import InspectorSnapshot
from project_pet.memory.models import (
    MEMORY_KIND_LABELS,
    MEMORY_SOURCE_LABELS,
    Memory,
    MemoryDeletionSchedule,
    MemoryKind,
    MemoryRetentionPolicy,
    MemoryStatus,
)

from .common import (
    _BLUE,
    _MEMORY_KIND_COLORS,
    _card,
    _clear_layout,
    _label,
)

if TYPE_CHECKING:
    from .window import InspectorWindow


class MemoryPage(QWidget):
    """只读渲染记忆条目；删除、排期与保留策略都只发出意图信号，由运行层执行。"""

    def __init__(self, host: InspectorWindow) -> None:
        super().__init__()
        self._host = host
        self.snapshot: InspectorSnapshot | None = None
        self._memory_sig: object = None
        self._memory_buttons: dict[int, QPushButton] = {}
        self._memory_schedule_buttons: dict[int, QPushButton] = {}
        self._memory_cancel_buttons: dict[int, QPushButton] = {}
        self._pending_delete_id: int | None = None
        self._pending_schedule_id: int | None = None
        self._retention_sig: object = None
        self._pending_retention_cleanup = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 12, 12)
        layout.setSpacing(9)
        overview_row = QHBoxLayout()
        overview_row.setSpacing(8)
        self._memory_count_label = _label("长期记忆", "section")
        overview_row.addWidget(self._memory_count_label)
        overview_row.addStretch(1)
        self._memory_breakdown = _label("", "muted")
        overview_row.addWidget(self._memory_breakdown)
        layout.addLayout(overview_row)
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.memory_input = QLineEdit()
        self.memory_input.setPlaceholderText(
            "输入关键词，例如：咖啡、探索新角落、睡一觉…"
        )
        self.memory_input.setClearButtonEnabled(True)
        self.memory_input.setMaxLength(200)
        self.memory_input.returnPressed.connect(self._emit_memory_search)
        search_row.addWidget(self.memory_input, 1)
        self._memory_search_button = QPushButton("检索记忆")
        self._memory_search_button.setObjectName("primaryButton")
        self._memory_search_button.clicked.connect(
            lambda _checked=False: self._emit_memory_search()
        )
        search_row.addWidget(self._memory_search_button)
        self._memory_clear_button = QPushButton("清除")
        self._memory_clear_button.clicked.connect(self._clear_memory_search)
        search_row.addWidget(self._memory_clear_button)
        layout.addLayout(search_row)
        self._memory_hint = _label("", "tiny", wrap=True)
        layout.addWidget(self._memory_hint)
        schedule_card = _card("softCard")
        schedule_layout = QVBoxLayout(schedule_card)
        schedule_layout.setContentsMargins(15, 11, 15, 12)
        schedule_layout.setSpacing(6)
        schedule_top = QHBoxLayout()
        schedule_top.setSpacing(8)
        schedule_top.addWidget(_label("定时删除", "strong"))
        schedule_top.addWidget(_label("到期时间（本地）", "muted"))
        self._memory_delete_at = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self._memory_delete_at.setObjectName("memoryDeleteAt")
        self._memory_delete_at.setCalendarPopup(True)
        self._memory_delete_at.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self._memory_delete_at.setToolTip(
            "先在这里选择未来的本地日期与时间，再点某条记忆的“定时删除”并连续确认两次。"
        )
        schedule_top.addWidget(self._memory_delete_at)
        schedule_top.addStretch(1)
        schedule_layout.addLayout(schedule_top)
        schedule_layout.addWidget(
            _label(
                "选择时间后，在下方某条记忆上连续点两次“定时删除”确认排定；已排定的可改期或取消。"
                "到期时仅在程序运行中由本地心跳删除该条记忆与全文索引，错过则在下次启动后补删；"
                "不调用模型，不删除原始活动日志或其他记忆。",
                "muted",
                wrap=True,
            )
        )
        self._memory_action_notice = _label("", "tiny", wrap=True)
        self._memory_action_notice.hide()
        schedule_layout.addWidget(self._memory_action_notice)
        layout.addWidget(schedule_card)
        retention_card = _card("softCard")
        retention_layout = QVBoxLayout(retention_card)
        retention_layout.setContentsMargins(15, 11, 15, 12)
        retention_layout.setSpacing(6)
        retention_header = QHBoxLayout()
        retention_header.setSpacing(8)
        retention_header.addWidget(_label("全局保留策略（按类型）", "strong"))
        retention_header.addStretch(1)
        self._memory_retention_enabled = QCheckBox("启用自动过期")
        self._memory_retention_enabled.setToolTip(
            "启用后，本地心跳按下面各类型的保留天数自动删除长期记忆；关闭只停止自动过期，不恢复已删除内容。"
        )
        self._memory_retention_enabled.toggled.connect(self._on_memory_retention_edited)
        retention_header.addWidget(self._memory_retention_enabled)
        retention_layout.addLayout(retention_header)
        retention_layout.addWidget(
            _label(
                "按类型设置保留天数（0 表示永不过期）；以记忆最近一次更新/强化时间起算。"
                "到期时由本地心跳删除记忆、全文索引与关联计划，保留原始活动日志。"
                "本策略不影响已排定的按条定时删除，两者谁先到期谁先执行。",
                "muted",
                wrap=True,
            )
        )
        retention_grid = QGridLayout()
        retention_grid.setHorizontalSpacing(10)
        retention_grid.setVerticalSpacing(4)
        self._memory_retention_spins: dict[MemoryKind, QSpinBox] = {}
        retention_fields = (
            (MemoryKind.EPISODE, "episode_days", "目标经历", "memoryRetentionEpisodeDays"),
            (
                MemoryKind.ACTIVITY_SUMMARY,
                "activity_summary_days",
                "阶段纪要",
                "memoryRetentionSummaryDays",
            ),
            (MemoryKind.PREFERENCE, "preference_days", "偏好", "memoryRetentionPreferenceDays"),
            (MemoryKind.FACT, "fact_days", "事实", "memoryRetentionFactDays"),
        )
        for column, (kind, _field, title, object_name) in enumerate(retention_fields):
            retention_grid.addWidget(_label(title, "tiny"), 0, column)
            spin = QSpinBox()
            spin.setObjectName(object_name)
            spin.setRange(0, 36_500)
            spin.setSingleStep(1)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setSuffix(" 天")
            spin.setToolTip(f"{title}：0 表示永不按保留期删除；范围 0–36500 天。")
            spin.valueChanged.connect(self._on_memory_retention_edited)
            retention_grid.addWidget(spin, 1, column)
            self._memory_retention_spins[kind] = spin
            setattr(self, f"_memory_retention_{_field}", spin)
        retention_layout.addLayout(retention_grid)
        retention_controls = QHBoxLayout()
        retention_controls.setSpacing(8)
        self._memory_retention_due_label = _label("", "muted")
        retention_controls.addWidget(self._memory_retention_due_label)
        retention_controls.addStretch(1)
        self._memory_retention_run_button = QPushButton("立即清理到期记忆")
        self._memory_retention_run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._memory_retention_run_button.setToolTip(
            "需要连续点击两次确认：按已保存且启用的保留策略立即清理当前到期记忆；原始活动日志保留。"
        )
        self._memory_retention_run_button.clicked.connect(
            lambda _checked=False: self._on_memory_retention_run_clicked()
        )
        retention_controls.addWidget(self._memory_retention_run_button)
        self._memory_retention_save_button = QPushButton("保存保留策略")
        self._memory_retention_save_button.setObjectName("primaryButton")
        self._memory_retention_save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._memory_retention_save_button.clicked.connect(
            lambda _checked=False: self._emit_memory_retention_save()
        )
        retention_controls.addWidget(self._memory_retention_save_button)
        retention_layout.addLayout(retention_controls)
        layout.addWidget(retention_card)
        self._set_memory_retention_enabled(False)
        self._memory_scroll = QScrollArea()
        self._memory_scroll.setWidgetResizable(True)
        self._memory_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._memory_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        content = QWidget()
        content.setObjectName("scrollContent")
        self._memory_layout = QVBoxLayout(content)
        self._memory_layout.setContentsMargins(0, 0, 8, 0)
        self._memory_layout.setSpacing(8)
        self._memory_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._memory_scroll.setWidget(content)
        layout.addWidget(self._memory_scroll, 1)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        self.snapshot = snapshot
        self._update_memories(snapshot)

    def _emit_memory_search(self) -> None:
        query = self.memory_input.text().strip()[:200]
        self._host.memory_search_requested.emit(query)

    def _clear_memory_search(self) -> None:
        self.memory_input.clear()
        self._host.memory_search_requested.emit("")

    def _on_memory_delete_clicked(self, memory_id: int) -> None:
        button = self._memory_buttons.get(memory_id)
        if button is None:
            return
        self._clear_pending_schedule()
        if self._pending_delete_id == memory_id:
            self._pending_delete_id = None
            button.setText("删除这条记忆")
            self._host.memory_delete_requested.emit(memory_id)
            return
        previous = self._memory_buttons.get(self._pending_delete_id or -1)
        if previous is not None:
            previous.setText("删除这条记忆")
        self._pending_delete_id = memory_id
        button.setText("再点一次确认删除")

    def _clear_pending_schedule(self) -> None:
        previous_id = self._pending_schedule_id
        if previous_id is None:
            return
        self._pending_schedule_id = None
        previous = self._memory_schedule_buttons.get(previous_id)
        if previous is not None:
            previous.setText(self._schedule_button_text(previous_id))

    def _schedule_button_text(self, memory_id: int) -> str:
        scheduled = self.snapshot is not None and any(
            item.memory_id == memory_id for item in self.snapshot.memory_deletion_schedules
        )
        return "修改定时时间" if scheduled else "定时删除"

    def _on_memory_schedule_clicked(self, memory_id: int) -> None:
        button = self._memory_schedule_buttons.get(memory_id)
        if button is None or not self._memory_delete_at.isEnabled():
            return
        # 与手动删除的二次确认互斥，避免把上一条的待确认状态带过来。
        if self._pending_delete_id is not None:
            previous_delete = self._memory_buttons.get(self._pending_delete_id)
            if previous_delete is not None:
                previous_delete.setText("删除这条记忆")
            self._pending_delete_id = None
        if self._pending_schedule_id == memory_id:
            self._pending_schedule_id = None
            button.setText(self._schedule_button_text(memory_id))
            milliseconds = int(self._memory_delete_at.dateTime().toMSecsSinceEpoch())
            delete_after = datetime.fromtimestamp(milliseconds / 1000.0, tz=timezone.utc)
            self._host.memory_schedule_requested.emit(memory_id, delete_after)
            return
        self._clear_pending_schedule()
        self._pending_schedule_id = memory_id
        button.setText("再点一次确认排定")

    def _on_memory_schedule_cancel_clicked(self, memory_id: int) -> None:
        if self._pending_schedule_id == memory_id:
            self._clear_pending_schedule()
        self._host.memory_schedule_cancel_requested.emit(memory_id)

    def _set_memory_retention_enabled(self, enabled: bool) -> None:
        for widget in (
            self._memory_retention_enabled,
            *self._memory_retention_spins.values(),
            self._memory_retention_save_button,
        ):
            widget.setEnabled(enabled)
        if not enabled:
            self._memory_retention_run_button.setEnabled(False)
            self._memory_retention_due_label.setText("")
            self._reset_retention_cleanup_confirmation()

    def _reset_retention_cleanup_confirmation(self) -> None:
        self._pending_retention_cleanup = False
        self._memory_retention_run_button.setText("立即清理到期记忆")

    def _on_memory_retention_edited(self, *_args: object) -> None:
        self._reset_retention_cleanup_confirmation()

    def _emit_memory_retention_save(self) -> None:
        try:
            policy = MemoryRetentionPolicy(
                enabled=self._memory_retention_enabled.isChecked(),
                episode_days=self._memory_retention_episode_days.value(),
                activity_summary_days=self._memory_retention_activity_summary_days.value(),
                preference_days=self._memory_retention_preference_days.value(),
                fact_days=self._memory_retention_fact_days.value(),
            )
        except (TypeError, ValueError) as exc:
            self._update_memory_action_notice(f"无法保存保留策略：{exc}")
            return
        self._host.memory_retention_save_requested.emit(policy)

    def _on_memory_retention_run_clicked(self) -> None:
        if not self._memory_retention_run_button.isEnabled():
            return
        if self._pending_retention_cleanup:
            self._reset_retention_cleanup_confirmation()
            self._host.memory_retention_run_requested.emit()
            return
        self._pending_retention_cleanup = True
        self._memory_retention_run_button.setText("再点一次确认清理")

    def _update_memory_retention(self, snapshot: InspectorSnapshot) -> None:
        policy = snapshot.memory_retention_policy
        if snapshot.memory_overview is None or not isinstance(policy, MemoryRetentionPolicy):
            self._set_memory_retention_enabled(False)
            self._retention_sig = None
            return
        self._set_memory_retention_enabled(True)
        signature: object = (
            policy.enabled,
            policy.episode_days,
            policy.activity_summary_days,
            policy.preference_days,
            policy.fact_days,
            policy.updated_at.isoformat() if policy.updated_at is not None else None,
        )
        if signature != self._retention_sig:
            self._retention_sig = signature
            self._memory_retention_enabled.setChecked(policy.enabled)
            for kind, spin in self._memory_retention_spins.items():
                spin.setValue(policy.days_for(kind))
            self._reset_retention_cleanup_confirmation()
        due = snapshot.memory_retention_due_count
        if not policy.enabled:
            self._memory_retention_due_label.setText("未启用自动过期")
        elif due:
            self._memory_retention_due_label.setText(f"按已保存策略已到保留期：{due} 条")
        else:
            self._memory_retention_due_label.setText("当前没有超过保留期的记忆")
        can_run = policy.enabled and due > 0
        self._memory_retention_run_button.setEnabled(can_run)
        if not can_run:
            self._reset_retention_cleanup_confirmation()

    def _update_memory_action_notice(self, notice: str) -> None:
        self._memory_action_notice.setText(notice)
        self._memory_action_notice.setVisible(bool(notice))
        if notice.startswith(("无法", "未取消", "取消定时删除失败", "删除长期记忆", "排定定时删除失败", "执行保留策略失败")):
            self._memory_action_notice.setStyleSheet("color: #B7791F;")
        elif notice.startswith(("已排定", "已取消", "已删除", "定时删除已执行", "已保存记忆保留策略", "保留策略已清理", "当前没有超过保留期")):
            self._memory_action_notice.setStyleSheet("color: #1F9D7A;")
        else:
            self._memory_action_notice.setStyleSheet("")

    def _update_memories(self, snapshot: InspectorSnapshot) -> None:
        if self.memory_input.text().strip() != snapshot.memory_query and not self.memory_input.hasFocus():
            self.memory_input.setText(snapshot.memory_query)
        self._update_memory_action_notice(snapshot.memory_notice)
        self._update_memory_retention(snapshot)
        overview = snapshot.memory_overview
        if overview is None:
            self._memory_delete_at.setEnabled(False)
            signature: object = ("disabled",)
            if signature != self._memory_sig:
                self._memory_sig = signature
                self._memory_count_label.setText("长期记忆")
                self._memory_breakdown.setText("")
                self._memory_hint.setText("记忆服务尚未在这个运行模式中启用。")
                _clear_layout(self._memory_layout)
                self._memory_buttons = {}
                self._memory_schedule_buttons = {}
                self._memory_cancel_buttons = {}
                self._pending_delete_id = None
                self._pending_schedule_id = None
                self._memory_layout.addWidget(
                    _label("启用长期记忆服务后，这里会出现它的经历。", "muted", wrap=True)
                )
            return
        self._memory_delete_at.setEnabled(True)

        if overview.active_count or overview.superseded_count:
            self._memory_count_label.setText(f"长期记忆 · 生效 {overview.active_count} 条")
            if overview.superseded_count:
                self._memory_count_label.setText(
                    f"长期记忆 · 生效 {overview.active_count} 条 / 历史替代 {overview.superseded_count} 条"
                )
            breakdown = " · ".join(
                f"{MEMORY_KIND_LABELS[kind.value]} {count}"
                for kind, count in overview.counts_by_kind
                if count
            )
            self._memory_breakdown.setText(breakdown or "")
        else:
            self._memory_count_label.setText("长期记忆")
            self._memory_breakdown.setText("尚未形成记忆")

        scores = dict(snapshot.memory_scores)
        schedules = {item.memory_id: item for item in snapshot.memory_deletion_schedules}
        signature = (
            snapshot.memory_query,
            tuple(
                (
                    memory.id,
                    memory.status.value,
                    memory.content,
                    memory.occurrence_count,
                    memory.access_count,
                    memory.updated_at.isoformat(),
                    memory.superseded_by,
                    memory.supersedes_id,
                    scores.get(memory.id),
                    (
                        schedules[memory.id].delete_after.isoformat(),
                        schedules[memory.id].created_at.isoformat(),
                    )
                    if memory.id in schedules
                    else None,
                )
                for memory in snapshot.memories
            ),
        )
        if signature == self._memory_sig:
            return
        self._memory_sig = signature
        _clear_layout(self._memory_layout)
        self._memory_buttons = {}
        self._memory_schedule_buttons = {}
        self._memory_cancel_buttons = {}
        self._pending_delete_id = None
        self._pending_schedule_id = None

        if snapshot.memory_query:
            self._memory_hint.setText(
                f"搜索「{snapshot.memory_query}」 · 命中 {len(snapshot.memories)} 条生效记忆 · "
                "综合关键词覆盖、重要度、新近度与当前目标排序；被替代的旧版本不参与召回"
            )
        else:
            self._memory_hint.setText(
                f"最近更新的长期记忆 · 显示 {len(snapshot.memories)} 条 · "
                "生效中的在前，被替代的旧版本保留在后面供追溯"
            )
        if not snapshot.memories:
            message = (
                "没有找到相关的生效记忆。可以换个关键词，或点“清除”查看全部长期记忆。"
                if snapshot.memory_query
                else "还没有长期记忆。让它完成几个目标，或记录一条偏好；日志会由本地规则慢慢提炼成经历。"
            )
            self._memory_layout.addWidget(_label(message, "muted", wrap=True))
            return
        for memory in snapshot.memories:
            self._memory_layout.addWidget(
                self._make_memory_card(
                    memory, scores.get(memory.id), schedules.get(memory.id)
                )
            )

    def _make_memory_card(
        self,
        memory: Memory,
        score: float | None,
        schedule: MemoryDeletionSchedule | None = None,
    ) -> QFrame:
        card = _card("softCard")
        superseded = memory.status is MemoryStatus.SUPERSEDED
        if superseded:
            card.setStyleSheet(
                "QFrame { background-color: #F8FAFC; border: 1px dashed #DCE3EC; border-radius: 8px; }"
            )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(15, 11, 15, 12)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(7)
        foreground, background = _MEMORY_KIND_COLORS.get(
            memory.kind, (_BLUE, "#EEF4FF")
        )
        kind_label = _label(MEMORY_KIND_LABELS.get(memory.kind.value, memory.kind.value), "pill")
        kind_label.setStyleSheet(
            f"color: {foreground}; background-color: {background}; border: 1px solid #E3E8EF; "
            "border-radius: 8px; padding: 2px 9px; font-size: 11px; font-weight: 500;"
        )
        top.addWidget(kind_label)
        status_label = _label("生效中" if not superseded else "已被替代", "pill")
        status_label.setStyleSheet(
            f"color: {'#1F9D7A' if not superseded else '#6B7785'}; "
            f"background-color: {'#EDF8F4' if not superseded else '#F1F3F6'}; "
            f"border: 1px solid {'#CDE8DF' if not superseded else '#E3E8EF'}; "
            "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 500;"
        )
        top.addWidget(status_label)
        if memory.occurrence_count > 1:
            repeated = _label(f"被重申 ×{memory.occurrence_count}", "pill")
            repeated.setStyleSheet(
                "color: #8A5A12; background-color: #FBF4E6; border: 1px solid #EAD9B4; "
                "border-radius: 8px; padding: 2px 8px; font-size: 11px; font-weight: 500;"
            )
            top.addWidget(repeated)
        top.addStretch(1)
        if score is not None:
            score_label = _label(f"综合相关度 {score:.3f}", "accent")
            top.addWidget(score_label)
        updated = _label(f"更新于 {memory.updated_at.astimezone():%m-%d %H:%M}", "tiny")
        top.addWidget(updated)
        layout.addLayout(top)

        content = _label(memory.content, "body", wrap=True)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if superseded:
            content.setStyleSheet("font-size: 13px; color: #8A94A3;")
        else:
            content.setStyleSheet("font-size: 14px; color: #1F2937;")
        layout.addWidget(content)
        if schedule is not None:
            due_local = schedule.delete_after.astimezone()
            due_label = _label(
                f"定时删除：已排定于 {due_local:%Y-%m-%d %H:%M}（本地时间）自动删除；"
                "到期前可取消或改期，原始活动日志保留。",
                "tiny",
                wrap=True,
            )
            due_label.setStyleSheet("color: #8A5A12; font-weight: 500;")
            layout.addWidget(due_label)

        event_ids = memory.source_event_ids
        if event_ids:
            shown = "、".join(f"#{event_id}" for event_id in event_ids[:6])
            provenance = f"来源事件 {shown}" + (f" 等 {len(event_ids)} 条" if len(event_ids) > 6 else "")
        else:
            provenance = "无原始活动事件（直接表达的长期信息）"
        meta_parts = [
            f"重要度 {memory.importance * 100:.0f}%",
            f"置信度 {memory.confidence * 100:.0f}%",
            memory.source_detail or MEMORY_SOURCE_LABELS.get(memory.source, memory.source),
            provenance,
        ]
        if memory.access_count:
            meta_parts.append(f"被工作上下文调用 {memory.access_count} 次")
        meta = _label(" · ".join(meta_parts), "muted", wrap=True)
        meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(meta)

        if memory.supersedes_id is not None:
            layout.addWidget(_label(f"↳ 它替代了旧记忆 #{memory.supersedes_id}", "muted", wrap=True))
        if superseded:
            relation = (
                f"↳ 已被新记忆 #{memory.superseded_by} 替代，不再参与召回，仅保留历史追溯。"
                if memory.superseded_by is not None
                else "↳ 这条旧版本已停用；替代它的新记录后来被删除了。"
            )
            layout.addWidget(_label(relation, "muted", wrap=True))

        controls = QHBoxLayout()
        controls.addStretch(1)
        schedule_button = QPushButton("修改定时时间" if schedule is not None else "定时删除")
        schedule_button.setCursor(Qt.CursorShape.PointingHandCursor)
        schedule_button.setToolTip(
            "先在上方“定时删除”栏选择本地日期与时间，再连续点击两次确认排定或改期；"
            "只删除这一条长期记忆，到期前可取消，不删除原始活动日志。"
        )
        schedule_button.clicked.connect(
            lambda _checked=False, memory_id=memory.id: self._on_memory_schedule_clicked(
                memory_id
            )
        )
        controls.addWidget(schedule_button)
        self._memory_schedule_buttons[memory.id] = schedule_button
        if schedule is not None:
            cancel_button = QPushButton("取消定时删除")
            cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
            cancel_button.setToolTip("取消这条记忆的定时删除计划；记忆本身保持不变。")
            cancel_button.clicked.connect(
                lambda _checked=False, memory_id=memory.id: self._on_memory_schedule_cancel_clicked(
                    memory_id
                )
            )
            controls.addWidget(cancel_button)
            self._memory_cancel_buttons[memory.id] = cancel_button
        button = QPushButton("删除这条记忆")
        button.setObjectName("dangerButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip("需要连续点击两次确认；只删除这条长期记忆，不删除原始活动日志。")
        button.clicked.connect(
            lambda _checked=False, memory_id=memory.id: self._on_memory_delete_clicked(memory_id)
        )
        controls.addWidget(button)
        layout.addLayout(controls)
        self._memory_buttons[memory.id] = button
        return card
