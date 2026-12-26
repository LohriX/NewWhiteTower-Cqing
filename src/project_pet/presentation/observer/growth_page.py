"""「决策与成长」页里的成长区块：目标足迹、行为统计、情境学习与记忆回响。

原独立「目标与成长」页签已并入「决策与成长」，这里保留为可复用的区块容器，
由 ``DecisionPage`` 嵌进同一个 QScrollArea；控件属性名与 objectName 保持原样，
窗口层的兼容转发（``window._goals_layout`` 等）与测试都能继续访问。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from project_pet.application.inspector import (
    BehaviorStatView,
    ContextStatView,
    GoalView,
    InspectorSnapshot,
)
from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.models import Behavior
from project_pet.domain.models import MOOD_LABELS, SelfDay

from .common import (
    _ACCENT,
    _GREEN,
    _MUTED,
    _RED,
    _bar,
    _card,
    _clear_layout,
    _label,
)


def _behavior_name(value: str) -> str:
    """把行为值映射成界面里的中文名；未知值原样显示。"""

    try:
        behavior = Behavior(value)
    except ValueError:
        return value
    spec = BEHAVIORS.get(behavior)
    return spec.label if spec is not None else value


class GrowthSections(QWidget):
    """目标足迹、行为统计、情境学习与记忆回响；都用签名比较避免无谓重建。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._goals_sig: object = None
        self._stats_sig: object = None
        self._context_sig: object = None
        self._echo_sig: object = None
        self._self_days_sig: object = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)
        layout.addWidget(_label("自我叙事", "section"))
        layout.addWidget(
            _label(
                "每天收尾时把当天真实发生的事压成一句话，跨天之后它还能被自己和对话引用。"
                "内容只来自已经落库的记录，规则在本地，不调用模型。",
                "muted",
                wrap=True,
            )
        )
        self._self_days_card = _card("softCard")
        self._self_days_card.setObjectName("selfDaysCard")
        self._self_days_layout = QVBoxLayout(self._self_days_card)
        self._self_days_layout.setContentsMargins(15, 12, 15, 13)
        self._self_days_layout.setSpacing(6)
        layout.addWidget(self._self_days_card)
        layout.addSpacing(7)
        layout.addWidget(_label("目标足迹", "section"))
        layout.addWidget(
            _label(
                "目标由本地规则根据精力、好奇心和兴趣创建；每个步骤都对应程序真正会做的行为。",
                "muted",
                wrap=True,
            )
        )
        self._goals_layout = QVBoxLayout()
        self._goals_layout.setSpacing(8)
        layout.addLayout(self._goals_layout)
        layout.addSpacing(7)
        layout.addWidget(_label("行为统计", "section"))
        layout.addWidget(
            _label(
                "完成或被打断都会留下回报记录。偏好修正 = 平均回报 × 0.22，始终限制在 ±0.22，"
                "只会温和影响下一次选择，不会无限放大。",
                "muted",
                wrap=True,
            )
        )
        self._stats_card = _card()
        self._stats_grid = QGridLayout(self._stats_card)
        self._stats_grid.setContentsMargins(15, 12, 15, 13)
        self._stats_grid.setHorizontalSpacing(12)
        self._stats_grid.setVerticalSpacing(7)
        layout.addWidget(self._stats_card)

        layout.addSpacing(7)
        layout.addWidget(_label("情境学习", "section"))
        layout.addWidget(
            _label(
                "同一行为在不同时段与场合下的结果会被单独记住，只影响下一次遇到相似情境时的选择。",
                "muted",
                wrap=True,
            )
        )
        self._context_list = _card("softCard")
        self._context_list.setObjectName("contextStatsList")
        self._context_layout = QVBoxLayout(self._context_list)
        self._context_layout.setContentsMargins(15, 12, 15, 13)
        self._context_layout.setSpacing(6)
        layout.addWidget(self._context_list)

        layout.addSpacing(7)
        layout.addWidget(_label("记忆回响", "section"))
        layout.addWidget(
            _label(
                "长期记忆对行为与区域的温和修正：有相关记忆时略微提高，反之略微降低。",
                "muted",
                wrap=True,
            )
        )
        self._echo_behavior_label = _label("", "body", wrap=True)
        self._echo_behavior_label.setObjectName("echoBehaviorLabel")
        layout.addWidget(self._echo_behavior_label)
        self._echo_zone_label = _label("", "body", wrap=True)
        self._echo_zone_label.setObjectName("echoZoneLabel")
        layout.addWidget(self._echo_zone_label)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        self._update_self_days(snapshot.self_days)
        self._update_goals(snapshot.goals)
        self._update_stats(snapshot.stats)
        self._update_context(snapshot.context_stats)
        self._update_echo(snapshot.echo_behavior_bias, snapshot.echo_zone_bias)

    def _update_self_days(self, days: Sequence[SelfDay]) -> None:
        signature = tuple(
            (day.day, day.summary, day.mood, day.highlights) for day in days
        )
        if signature == self._self_days_sig:
            return
        self._self_days_sig = signature
        _clear_layout(self._self_days_layout)
        if not days:
            empty = _label("还没有写过自述。跨过第一个零点后，它会先补上昨天。", "muted", wrap=True)
            empty.setObjectName("selfDaysEmpty")
            self._self_days_layout.addWidget(empty)
            return
        for index, day in enumerate(days):
            mood = MOOD_LABELS.get(day.mood, day.mood)
            line = _label(f"{day.day:%m-%d} · {mood} · {day.summary}", "body", wrap=True)
            line.setObjectName(f"selfDayRow{index}")
            self._self_days_layout.addWidget(line)
            if day.highlights:
                detail = _label("记得：" + " · ".join(day.highlights), "muted", wrap=True)
                detail.setObjectName(f"selfDayHighlights{index}")
                self._self_days_layout.addWidget(detail)

    def _update_goals(self, goals: Sequence[GoalView]) -> None:
        signature = tuple(
            (
                goal.id,
                goal.title,
                goal.status.value,
                goal.progress,
                tuple(step.completed for step in goal.steps),
            )
            for goal in goals
        )
        if signature == self._goals_sig:
            return
        self._goals_sig = signature
        _clear_layout(self._goals_layout)
        if not goals:
            self._goals_layout.addWidget(
                _label("还没有目标记录。恢复自主活动后，它会创建第一个小目标。", "muted", wrap=True)
            )
            return
        for goal in goals:
            self._goals_layout.addWidget(self._make_goal_card(goal))

    def _make_goal_card(self, goal: GoalView) -> QFrame:
        card = _card("softCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(15, 12, 15, 13)
        layout.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(9)
        top.addWidget(_label(goal.title, "cardTitle", wrap=True), 1)
        active = goal.status.value == "active"
        status = _label(goal.status_label, "pill")
        status.setStyleSheet(
            f"color: {'#1D4ED8' if active else '#1F9D7A'}; "
            f"background-color: {'#EEF4FF' if active else '#EDF8F4'}; "
            f"border: 1px solid {'#D3E2FB' if active else '#CDE8DF'}; "
            "border-radius: 8px; padding: 3px 9px; font-size: 12px; font-weight: 500;"
        )
        top.addWidget(status, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        meta = f"#{goal.id} · {goal.template_label} · {goal.source_label}"
        if goal.completed_at is not None:
            meta += f" · 完成于 {goal.completed_at.astimezone():%m-%d %H:%M}"
        layout.addWidget(_label(meta, "muted"))
        bar = _bar(_GREEN if not active else _ACCENT, 7)
        bar.setValue(int(round(goal.progress * 1000)))
        layout.addWidget(bar)
        done = sum(step.completed for step in goal.steps)
        layout.addWidget(_label(f"{done} / {len(goal.steps)} 步 · {goal.progress * 100:.0f}%", "muted"))
        next_index = next((i for i, step in enumerate(goal.steps) if not step.completed), None)
        for index, step in enumerate(goal.steps):
            if step.completed:
                text, role = f"✓  {step.title}  ·  {step.behavior_label}", "green"
            elif active and index == next_index:
                text, role = f"○  {step.title}  ·  {step.behavior_label}  ·  下一步", "accent"
            else:
                text, role = f"○  {step.title}  ·  {step.behavior_label}", "muted"
            layout.addWidget(_label(text, role, wrap=True))
        return card

    def _update_stats(self, stats: Sequence[BehaviorStatView]) -> None:
        signature = tuple(
            (item.behavior, item.attempts, item.successes, item.avg_reward, item.learned_bias)
            for item in stats
        )
        if signature == self._stats_sig:
            return
        self._stats_sig = signature
        _clear_layout(self._stats_grid)
        headers = ("行为", "尝试", "完成", "平均回报", "偏好修正")
        for column, title in enumerate(headers):
            alignment = Qt.AlignmentFlag.AlignLeft if column == 0 else Qt.AlignmentFlag.AlignRight
            label = _label(title, "tableHead")
            label.setAlignment(alignment | Qt.AlignmentFlag.AlignVCenter)
            self._stats_grid.addWidget(label, 0, column)
        self._stats_grid.setColumnStretch(0, 1)
        if not stats:
            empty = _label("还没有行为结果。每完成或打断一次行为，这里都会更新。", "muted", wrap=True)
            self._stats_grid.addWidget(empty, 1, 0, 1, 5)
            return
        for row_index, item in enumerate(stats, start=1):
            values = (
                item.label,
                str(item.attempts),
                str(item.successes),
                f"{item.avg_reward:+.3f}",
                f"{item.learned_bias:+.3f}",
            )
            for column, text in enumerate(values):
                role = "strong" if column == 0 else "body"
                label = _label(text, role)
                if column == 4:
                    color = _GREEN if item.learned_bias > 0 else (_RED if item.learned_bias < 0 else _MUTED)
                    label.setStyleSheet(f"color: {color}; font-weight: 600;")
                label.setAlignment(
                    (Qt.AlignmentFlag.AlignLeft if column == 0 else Qt.AlignmentFlag.AlignRight)
                    | Qt.AlignmentFlag.AlignVCenter
                )
                if column == 0 and item.last_occurred_at is not None:
                    label.setToolTip(
                        f"最近一次：{item.last_occurred_at.astimezone():%m-%d %H:%M:%S}"
                    )
                self._stats_grid.addWidget(label, row_index, column)

    def _update_context(self, stats: Sequence[ContextStatView]) -> None:
        signature = tuple(
            (
                item.bucket,
                item.bucket_label,
                item.behavior_label,
                item.attempts,
                item.avg_reward,
                item.learned_bias,
            )
            for item in stats
        )
        if signature == self._context_sig:
            return
        self._context_sig = signature
        _clear_layout(self._context_layout)
        rows = sorted(
            stats, key=lambda item: (-item.attempts, item.bucket, item.behavior_label)
        )[:8]
        if not rows:
            empty = _label("还没有情境学习记录", "muted")
            empty.setObjectName("contextStatsEmpty")
            self._context_layout.addWidget(empty)
            return
        for index, item in enumerate(rows):
            text = (
                f"{item.bucket_label} · {item.behavior_label} · 尝试 {item.attempts} 次"
                f" · 平均回报 {item.avg_reward:+.2f} · 修正 {item.learned_bias:+.2f}"
            )
            row = _label(text, "body", wrap=True)
            row.setObjectName(f"contextStatRow{index}")
            self._context_layout.addWidget(row)

    def _update_echo(
        self,
        behavior_bias: Sequence[tuple[str, float]],
        zone_bias: Sequence[tuple[str, float]],
    ) -> None:
        signature = (tuple(behavior_bias), tuple(zone_bias))
        if signature == self._echo_sig:
            return
        self._echo_sig = signature
        if not behavior_bias and not zone_bias:
            self._echo_behavior_label.setText("暂无记忆回响")
            self._echo_behavior_label.setVisible(True)
            self._echo_zone_label.setText("")
            self._echo_zone_label.setVisible(False)
            return
        self._echo_behavior_label.setVisible(bool(behavior_bias))
        self._echo_behavior_label.setText(self._format_echo(behavior_bias, _behavior_name))
        self._echo_zone_label.setVisible(bool(zone_bias))
        self._echo_zone_label.setText(self._format_echo(zone_bias, str))

    @staticmethod
    def _format_echo(
        items: Sequence[tuple[str, float]], labeler: Callable[[str], str]
    ) -> str:
        return " · ".join(f"{labeler(name)} {bias:+.2f}" for name, bias in items)


# 历史别名：旧代码仍可能 ``from ...observer import GrowthPage``；原页签已并入决策页。
GrowthPage = GrowthSections
