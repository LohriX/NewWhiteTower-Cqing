"""“决策与成长”页签：决定、评分拆解、候选比较、自定义目标与成长区块。

原「目标与成长」页签（目标足迹、行为统计、情境学习、记忆回响）已并入本页，
统一放在同一个 QScrollArea 里，顺序见 ``__init__`` 的组装顺序。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
)

from project_pet.application.inspector import DecisionView, InspectorSnapshot
from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.goals import GOAL_TEMPLATES, UserGoalDraft

from .common import (
    _ACCENT,
    _RED,
    _bar,
    _card,
    _clear_layout,
    _label,
    _local_time,
    prepare_scroll_page,
)
from .growth_page import GrowthSections
from .cards import SelfhoodCard

if TYPE_CHECKING:
    from .window import InspectorWindow


class DecisionPage(QScrollArea):
    """只读渲染最近一次自主决定与成长区块；自定义目标只发草稿信号，由运行层决定是否创建。"""

    def __init__(self, host: InspectorWindow) -> None:
        super().__init__()
        self._host = host
        self._score_sig: object = None
        self._alternatives_sig: object = None
        self._feedback_behavior: str | None = None
        layout = prepare_scroll_page(self)

        self_card = _card()
        self_layout = QVBoxLayout(self_card)
        self_layout.setContentsMargins(19, 16, 19, 17)
        self_layout.setSpacing(7)
        self_layout.addWidget(_label("它现在怎么想", "kicker"))
        self._self_headline = _label("正在整理自己的经历…", "section", wrap=True)
        self_layout.addWidget(self._self_headline)
        self._self_detail = _label("", "body", wrap=True)
        self._self_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self_layout.addWidget(self._self_detail)
        layout.addWidget(self_card)
        self._selfhood_card = SelfhoodCard()
        layout.addWidget(self._selfhood_card)

        hero = _card()
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(19, 17, 19, 17)
        hero_layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(_label("最近一次自主决定", "muted"))
        self._decision_title = _label("等待第一个自主选择", "hero", wrap=True)
        titles.addWidget(self._decision_title)
        top.addLayout(titles, 1)
        self._decision_score = _label("—", "bigNumber")
        self._decision_score.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        top.addWidget(self._decision_score)
        hero_layout.addLayout(top)
        self._decision_reason = _label("", "reason", wrap=True)
        hero_layout.addWidget(self._decision_reason)
        self._decision_meta = _label("", "muted", wrap=True)
        hero_layout.addWidget(self._decision_meta)
        feedback_row = QHBoxLayout()
        feedback_row.setSpacing(8)
        feedback_row.addWidget(_label("对这次自主决定：", "muted"))
        self._like_button = QPushButton("我喜欢这次")
        self._like_button.setEnabled(False)
        self._like_button.clicked.connect(
            lambda _checked=False: self._emit_feedback("like")
        )
        feedback_row.addWidget(self._like_button)
        self._differ_button = QPushButton("下次换换")
        self._differ_button.setEnabled(False)
        self._differ_button.clicked.connect(
            lambda _checked=False: self._emit_feedback("differ")
        )
        feedback_row.addWidget(self._differ_button)
        feedback_row.addStretch(1)
        hero_layout.addLayout(feedback_row)
        hero_layout.addWidget(
            _label(
                "你的回应会影响它慢慢长成的性情；不会改写这次行为的真实结果。",
                "tiny",
                wrap=True,
            )
        )
        layout.addWidget(hero)

        scores = _card()
        scores_layout = QVBoxLayout(scores)
        scores_layout.setContentsMargins(19, 16, 19, 17)
        scores_layout.setSpacing(6)
        scores_layout.addWidget(_label("评分拆解", "section"))
        scores_layout.addWidget(
            _label(
                "这些是本地评分器实际加总的分项。目标、状态、兴趣和过去的结果都会改变它们。",
                "muted",
                wrap=True,
            )
        )
        self._score_rows_layout = QVBoxLayout()
        self._score_rows_layout.setSpacing(7)
        scores_layout.addLayout(self._score_rows_layout)
        scores_layout.addSpacing(3)
        layout.addWidget(scores)

        alternatives = _card()
        alts_layout = QVBoxLayout(alternatives)
        alts_layout.setContentsMargins(19, 16, 19, 17)
        alts_layout.setSpacing(8)
        alts_layout.addWidget(_label("它还比较了哪些选项", "section"))
        header = QHBoxLayout()
        header.setSpacing(10)
        for caption, width in (("排名", 42), ("候选行为", 0), ("综合得分", 84), ("与首选差距", 94)):
            label = _label(caption, "tableHead")
            if width:
                label.setFixedWidth(width)
                label.setAlignment(Qt.AlignmentFlag.AlignRight)
            header.addWidget(label, 0 if width else 1)
        alts_layout.addLayout(header)
        self._alternatives_layout = QVBoxLayout()
        self._alternatives_layout.setSpacing(5)
        alts_layout.addLayout(self._alternatives_layout)
        layout.addWidget(alternatives)

        # 自定义目标卡在原页里紧跟决定卡；合并后按“决定 → 评分拆解 → 候选 → 自定义目标”
        # 的顺序排在候选比较之后，再接原成长页的四个区块。
        layout.addWidget(self._build_custom_goal_card())
        self._growth = GrowthSections()
        layout.addWidget(self._growth)
        layout.addStretch(1)

    def _build_custom_goal_card(self) -> QFrame:
        goal_card = _card()
        goal_layout = QVBoxLayout(goal_card)
        goal_layout.setContentsMargins(19, 16, 19, 16)
        goal_layout.setSpacing(9)
        goal_top = QHBoxLayout()
        goal_titles = QVBoxLayout()
        goal_titles.setSpacing(1)
        goal_titles.addWidget(_label("来自固定模板", "kicker"))
        goal_titles.addWidget(_label("自定义目标", "cardTitle"))
        goal_top.addLayout(goal_titles)
        goal_top.addStretch(1)
        self._create_goal_button = QPushButton("创建并开始这个目标")
        self._create_goal_button.setObjectName("primaryButton")
        self._create_goal_button.clicked.connect(
            lambda _checked=False: self._emit_goal_create()
        )
        goal_top.addWidget(self._create_goal_button, 0, Qt.AlignmentFlag.AlignTop)
        goal_layout.addLayout(goal_top)
        goal_layout.addWidget(
            _label(
                "目标标题、描述和优先级可自定义，但步骤只能来自三个固定本地模板，"
                "不能注入任意动作或模型生成的计划；已有进行中目标时需先等它完成。",
                "muted",
                wrap=True,
            )
        )
        goal_fields = QGridLayout()
        goal_fields.setHorizontalSpacing(10)
        goal_fields.setVerticalSpacing(6)
        self._goal_template_combo = QComboBox()
        for key, template in GOAL_TEMPLATES.items():
            self._goal_template_combo.addItem(template.title, key)
        self._goal_template_combo.currentIndexChanged.connect(
            self._on_goal_template_changed
        )
        self._goal_title_edit = QLineEdit()
        self._goal_title_edit.setMaxLength(60)
        self._goal_title_edit.setPlaceholderText("给这个目标起个名字（1–60 字）")
        self._goal_desc_edit = QLineEdit()
        self._goal_desc_edit.setMaxLength(240)
        self._goal_desc_edit.setPlaceholderText("想让它怎么做（可选，最多 240 字）")
        self._goal_priority = QDoubleSpinBox()
        self._goal_priority.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._goal_priority.setRange(0.0, 1.0)
        self._goal_priority.setDecimals(2)
        self._goal_priority.setSingleStep(0.05)
        self._goal_priority.setValue(0.5)
        goal_fields.addWidget(_label("模板", "muted"), 0, 0)
        goal_fields.addWidget(self._goal_template_combo, 0, 1)
        goal_fields.addWidget(_label("优先级", "muted"), 0, 2)
        goal_fields.addWidget(self._goal_priority, 0, 3)
        goal_fields.addWidget(_label("目标标题", "muted"), 1, 0)
        goal_fields.addWidget(self._goal_title_edit, 1, 1, 1, 3)
        goal_fields.addWidget(_label("目标描述", "muted"), 2, 0)
        goal_fields.addWidget(self._goal_desc_edit, 2, 1, 1, 3)
        goal_fields.setColumnStretch(1, 2)
        goal_layout.addLayout(goal_fields)
        self._goal_steps_label = _label("", "tiny", wrap=True)
        goal_layout.addWidget(self._goal_steps_label)
        self._goal_editor_hint = _label("", "tiny", wrap=True)
        goal_layout.addWidget(self._goal_editor_hint)
        self._goal_action_notice = _label("", "tiny", wrap=True)
        self._goal_action_notice.hide()
        goal_layout.addWidget(self._goal_action_notice)
        self._update_goal_template_preview()
        return goal_card

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        """刷新决策与成长：先重画决定，再刷新自定义目标反馈与成长区块。"""

        self._update_self_view(snapshot)
        self._selfhood_card.refresh(snapshot.life_context)
        self._update_decision(snapshot.decision)
        self._update_goal_notice(snapshot)
        self._growth.refresh(snapshot)

    def _update_self_view(self, snapshot: InspectorSnapshot) -> None:
        view = snapshot.self_view
        if view is None:
            self._self_headline.setText("还没有可用的自我连续性记录")
            self._self_detail.setText("")
            return
        self._self_headline.setText(view.headline())
        self._self_detail.setText("\n".join(view.detail_lines()[1:]))

    def __getattr__(self, name: str) -> Any:
        """把成长区块的属性（如 ``_goals_layout``、``_stats_grid``）转发出去。

        合并页签后这些控件挂在 ``GrowthSections`` 上，窗口层的旧访问方式
        （``window._goals_layout`` 等）与测试仍需可用，因此这里做一次转发。
        """

        if name.startswith("__"):
            raise AttributeError(name)
        growth = self.__dict__.get("_growth")
        if growth is not None:
            try:
                return getattr(growth, name)
            except AttributeError:
                pass
        raise AttributeError(f"{type(self).__name__!s} 对象没有属性 {name!r}")

    def _on_goal_template_changed(self, _index: int) -> None:
        self._update_goal_template_preview()

    def _update_goal_template_preview(self) -> None:
        key = self._goal_template_combo.currentData()
        template = GOAL_TEMPLATES.get(str(key))
        if template is None:
            self._goal_steps_label.setText("")
            return
        steps = " → ".join(step_title for _behavior, step_title in template.steps)
        self._goal_steps_label.setText(
            f"固定步骤：{steps}（模板：{template.description}）"
        )

    def _emit_goal_create(self) -> None:
        if not self._create_goal_button.isEnabled():
            return
        title = self._goal_title_edit.text().strip()
        if not title:
            self._goal_editor_hint.setText("请先填写目标标题（1–60 字）。")
            return
        self._host.goal_create_requested.emit(
            UserGoalDraft(
                title=title,
                description=self._goal_desc_edit.text().strip(),
                template=str(self._goal_template_combo.currentData() or "explore"),
                priority=round(self._goal_priority.value(), 2),
            )
        )

    def _update_goal_notice(self, snapshot: InspectorSnapshot) -> None:
        """决策现场的自定义目标成功/失败反馈；成功后清空本次输入。"""

        notice = snapshot.goal_notice
        self._goal_action_notice.setText(notice)
        self._goal_action_notice.setVisible(bool(notice))
        if notice.startswith(
            ("创建目标未生效", "当前运行模式没有自主引擎", "自定义目标草稿无效", "无法创建目标")
        ):
            self._goal_action_notice.setStyleSheet("color: #B7791F;")
        elif notice.startswith("已创建自定义目标"):
            self._goal_action_notice.setStyleSheet("color: #1F9D7A;")
        else:
            self._goal_action_notice.setStyleSheet("")
        if (
            notice.startswith("已创建自定义目标")
            and snapshot.current_goal is not None
            and self._goal_title_edit.text().strip() == snapshot.current_goal.title
        ):
            self._goal_title_edit.clear()
            self._goal_desc_edit.clear()

    def _emit_feedback(self, kind: str) -> None:
        if self._feedback_behavior is None:
            return
        self._host.behavior_feedback_requested.emit(self._feedback_behavior, kind)

    def _update_decision(self, decision: DecisionView | None) -> None:
        if decision is None:
            self._feedback_behavior = None
            self._like_button.setEnabled(False)
            self._differ_button.setEnabled(False)
            self._decision_title.setText("等待第一个自主选择")
            self._decision_score.setText("—")
            self._decision_score.setStyleSheet("color: #8A94A3;")
            self._decision_reason.setText(
                "还没有保存过自主决策。恢复自主活动后，它下一次选择时会留下真实依据。"
            )
            self._decision_meta.setText("")
            score_sig: object = ("none",)
            if score_sig != self._score_sig:
                self._score_sig = score_sig
                _clear_layout(self._score_rows_layout)
                self._score_rows_layout.addWidget(
                    _label("第一项自主行为开始后，这里会出现评分分项。", "muted", wrap=True)
                )
            alt_sig: object = ("none",)
            if alt_sig != self._alternatives_sig:
                self._alternatives_sig = alt_sig
                _clear_layout(self._alternatives_layout)
                self._alternatives_layout.addWidget(
                    _label("还没有候选比较记录。", "muted", wrap=True)
                )
            return

        valid_behavior = decision.behavior in BEHAVIORS
        self._feedback_behavior = decision.behavior if valid_behavior else None
        self._like_button.setEnabled(valid_behavior)
        self._differ_button.setEnabled(valid_behavior)
        self._decision_title.setText(decision.label)
        if decision.score is None:
            self._decision_score.setText("直接触发")
            self._decision_score.setStyleSheet("color: #7C6FE8;")
        else:
            self._decision_score.setText(f"综合 {decision.score:+.3f}")
            self._decision_score.setStyleSheet("color: #1D4ED8;")
        self._decision_reason.setText(f"它这样做的原因：{decision.reason}")
        parts = [f"决定时间 {_local_time(decision.decided_at)}"]
        if decision.planned_seconds is not None:
            parts.append(f"计划用时 {decision.planned_seconds:.1f} 秒")
        if decision.goal_title:
            parts.append(f"服务于目标「{decision.goal_title}」")
        elif decision.score is None:
            parts.append("由刚刚发生的结果直接触发")
        self._decision_meta.setText(" · ".join(parts))

        score_sig = (
            decision.behavior,
            decision.score,
            tuple((part.key, part.label, part.value) for part in decision.components),
        )
        if score_sig != self._score_sig:
            self._score_sig = score_sig
            _clear_layout(self._score_rows_layout)
            if not decision.components:
                note = (
                    "这一次由上一个结果直接触发（例如目标完成后的庆祝），不需要在候选中竞争。"
                    if decision.score is None
                    else "这条较早的记录没有保存分项明细；下一次选择会自动显示完整评分。"
                )
                self._score_rows_layout.addWidget(_label(note, "muted", wrap=True))
            # 0 值因素不占行：页面只解释"真正推动了这次判断"的东西。
            visible = [part for part in decision.components if part.value != 0.0]
            if not visible and decision.components:
                self._score_rows_layout.addWidget(
                    _label(
                        "这次没有明显的驱动因素：各项分数都很接近，最后靠微小扰动打破平局。",
                        "muted",
                        wrap=True,
                    )
                )
            for part in visible:
                row = QHBoxLayout()
                row.setSpacing(11)
                name = _label(part.label, "body")
                name.setFixedWidth(190)
                row.addWidget(name)
                color = _ACCENT if part.value > 0 else (_RED if part.value < 0 else "#A5AFBA")
                bar = _bar(color)
                bar.setFixedWidth(190)
                bar.setRange(0, 1000)
                bar.setValue(min(1000, int(round(abs(part.value) * 1000))))
                row.addWidget(bar)
                row.addStretch(1)
                value = _label(
                    f"{part.value:+.3f}",
                    "accent" if part.value > 0 else ("strong" if part.value == 0 else "body"),
                )
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                value.setFixedWidth(74)
                if part.value < 0:
                    value.setStyleSheet("color: #D9534F; font-weight: 600;")
                elif part.value == 0:
                    value.setStyleSheet("color: #8A94A3;")
                row.addWidget(value)
                self._score_rows_layout.addLayout(row)

        alt_sig = (
            decision.behavior,
            decision.label,
            decision.score,
            tuple((alt.behavior, alt.label, alt.score) for alt in decision.alternatives),
        )
        if alt_sig == self._alternatives_sig:
            return
        self._alternatives_sig = alt_sig
        _clear_layout(self._alternatives_layout)
        if decision.score is None:
            self._alternatives_layout.addWidget(
                _label("这次是过渡行为，没有参与普通候选的排名。", "muted", wrap=True)
            )
            return
        self._alternatives_layout.addWidget(
            self._alternative_row("首选", decision.label, decision.score, "—", chosen=True)
        )
        for rank, alt in enumerate(decision.alternatives, start=2):
            gap = alt.score - decision.score
            self._alternatives_layout.addWidget(
                self._alternative_row(str(rank), alt.label, alt.score, f"{gap:+.3f}", chosen=False)
            )
        if not decision.alternatives:
            self._alternatives_layout.addWidget(
                _label("当时没有其他可用候选。", "muted", wrap=True)
            )

    def _alternative_row(
        self, rank: str, name: str, score: float, gap: str, *, chosen: bool
    ) -> QFrame:
        frame = _card("softCard")
        if chosen:
            frame.setStyleSheet(
                "QFrame { background-color: #F3F7FF; border: 1px solid #D3E2FB; border-radius: 8px; }"
            )
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(11, 7, 12, 7)
        layout.setSpacing(10)
        rank_label = _label(rank, "accent" if chosen else "muted")
        rank_label.setFixedWidth(42)
        layout.addWidget(rank_label)
        name_label = _label(name, "strong" if chosen else "body")
        layout.addWidget(name_label, 1)
        score_label = _label(f"{score:+.3f}", "accent" if chosen else "body")
        score_label.setFixedWidth(84)
        score_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(score_label)
        gap_label = _label(gap, "muted")
        gap_label.setFixedWidth(94)
        gap_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(gap_label)
        return frame
