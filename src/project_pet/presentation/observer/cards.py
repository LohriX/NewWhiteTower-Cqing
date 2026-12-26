"""观察窗侧栏的四张卡片：此刻、认知链路、当前目标与正在行动。"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from project_pet.application.inspector import (
    IntentView,
    InspectorSnapshot,
    PendingDecisionView,
)
from project_pet.application.settings import CognitionSettingsView
from project_pet.domain.models import ACTIVITY_LABELS, MOOD_LABELS
from project_pet.selfhood.models import LifeContext

from .common import (
    _ACCENT,
    _BLUE,
    _GREEN,
    _MOOD_COLORS,
    _PINK,
    _bar,
    _clear_layout,
    _label,
)


class StateCard(QFrame):
    """“此刻”：活动、心情、精力、好奇心、社交、专注与慢慢养成的兴趣。"""

    def __init__(self) -> None:
        super().__init__()
        self._interest_rows: list[tuple[QLabel, QProgressBar]] = []
        self._interest_names: tuple[str, ...] = ()
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 15, 17, 16)
        layout.setSpacing(9)
        layout.addWidget(_label("此刻", "section"))
        hero = QHBoxLayout()
        hero.setSpacing(8)
        self._activity_label = _label("待机", "hero")
        hero.addWidget(self._activity_label)
        hero.addStretch(1)
        self._mood_pill = _label("心情 · 平静", "pill")
        hero.addWidget(self._mood_pill)
        layout.addLayout(hero)
        self._activity_caption = _label("当前动画 · idle", "muted")
        layout.addWidget(self._activity_caption)

        self._energy_value, self._energy_bar = self._metric(layout, "精力", _ACCENT)
        self._curiosity_value, self._curiosity_bar = self._metric(layout, "好奇心", _BLUE)
        self._social_value, self._social_bar = self._metric(
            layout, "社交", _PINK, key="social"
        )
        self._focus_value, self._focus_bar = self._metric(
            layout, "专注", _GREEN, key="focus"
        )
        divider = QFrame()
        divider.setProperty("role", "divider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addWidget(_label("慢慢养成的兴趣", "muted"))
        self._interests_layout = QVBoxLayout()
        self._interests_layout.setSpacing(7)
        layout.addLayout(self._interests_layout)

    def _metric(
        self, parent: QVBoxLayout, name: str, color: str, *, key: str | None = None
    ) -> tuple[QLabel, QProgressBar]:
        row = QVBoxLayout()
        row.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(_label(name, "body"))
        head.addStretch(1)
        value = _label("0 / 100", "strong")
        if key is not None:
            value.setObjectName(f"state{key.capitalize()}Value")
        head.addWidget(value)
        row.addLayout(head)
        bar = _bar(color)
        if key is not None:
            bar.setObjectName(f"state{key.capitalize()}Bar")
        row.addWidget(bar)
        parent.addLayout(row)
        return value, bar

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        state = snapshot.state
        activity = state.activity.value
        self._activity_label.setText(ACTIVITY_LABELS.get(activity, activity))
        self._activity_caption.setText(f"当前动画 · {activity}")
        mood = state.mood.value
        foreground, background = _MOOD_COLORS.get(mood, (_BLUE, "#EEF4FF"))
        self._mood_pill.setText(f"心情 · {MOOD_LABELS.get(mood, mood)}")
        self._mood_pill.setStyleSheet(
            f"color: {foreground}; background-color: {background}; "
            f"border: 1px solid #E3E8EF; border-radius: 9px; padding: 3px 9px;"
        )
        self._energy_value.setText(f"{state.energy:.0f} / 100")
        self._energy_bar.setValue(int(round(max(0.0, min(100.0, state.energy)) * 10)))
        self._curiosity_value.setText(f"{state.curiosity:.0f} / 100")
        self._curiosity_bar.setValue(
            int(round(max(0.0, min(100.0, state.curiosity)) * 10))
        )
        self._social_value.setText(f"{state.social:.0f} / 100")
        self._social_bar.setValue(int(round(max(0.0, min(100.0, state.social)) * 10)))
        self._focus_value.setText(f"{state.focus:.0f} / 100")
        self._focus_bar.setValue(int(round(max(0.0, min(100.0, state.focus)) * 10)))

        names = tuple(name for name, _value in state.interests)
        if names != self._interest_names:
            _clear_layout(self._interests_layout)
            self._interest_rows = []
            colors = (_ACCENT, _BLUE, _PINK)
            for index, name in enumerate(names):
                row = QVBoxLayout()
                row.setSpacing(3)
                head = QHBoxLayout()
                head.addWidget(_label(name, "muted"))
                head.addStretch(1)
                value = _label("0.0%", "muted")
                head.addWidget(value)
                row.addLayout(head)
                bar = _bar(colors[index % len(colors)], 5)
                row.addWidget(bar)
                self._interests_layout.addLayout(row)
                self._interest_rows.append((value, bar))
            self._interest_names = names
        for (value_label, bar), (_name, affinity) in zip(
            self._interest_rows, state.interests, strict=False
        ):
            value_label.setText(f"{affinity * 100:.1f}%")
            bar.setValue(int(round(max(0.0, min(1.0, affinity)) * 1000)))


class GoalCard(QFrame):
    """侧栏“当前目标”卡：标题、进度与固定模板步骤。"""

    def __init__(self) -> None:
        super().__init__()
        self._sidebar_goal_sig: object = None
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 15, 17, 16)
        layout.setSpacing(8)
        layout.addWidget(_label("当前目标", "section"))
        self._goal_title = _label("还没有目标", "cardTitle", wrap=True)
        layout.addWidget(self._goal_title)
        self._goal_meta = _label("", "muted", wrap=True)
        layout.addWidget(self._goal_meta)
        self._goal_bar = _bar(_GREEN)
        layout.addWidget(self._goal_bar)
        self._goal_progress = _label("", "muted")
        layout.addWidget(self._goal_progress)
        self._goal_plan_layout = QVBoxLayout()
        self._goal_plan_layout.setSpacing(5)
        layout.addLayout(self._goal_plan_layout)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        goal = snapshot.current_goal
        if goal is None:
            self._goal_title.setText("此刻没有进行中的目标")
            if snapshot.autonomy_enabled:
                self._goal_meta.setText("它正在准备下一个想做的事。")
                self._goal_progress.setText("目标通常会在庆祝之后自己出现。")
            else:
                self._goal_meta.setText("自主活动已暂停，已有目标仍被保存。")
                self._goal_progress.setText("恢复自主活动后继续推进。")
            self._goal_bar.setValue(0)
            if self._sidebar_goal_sig != ("none",):
                _clear_layout(self._goal_plan_layout)
                self._sidebar_goal_sig = ("none",)
            return
        done = sum(step.completed for step in goal.steps)
        self._goal_title.setText(goal.title)
        self._goal_meta.setText(f"目标 #{goal.id} · {goal.source_label} · {goal.status_label}")
        self._goal_bar.setValue(int(round(goal.progress * 1000)))
        self._goal_progress.setText(f"{done} / {len(goal.steps)} 步已完成 · {goal.progress * 100:.0f}%")
        signature = (goal.id, tuple((step.title, step.completed) for step in goal.steps))
        if signature == self._sidebar_goal_sig:
            return
        self._sidebar_goal_sig = signature
        _clear_layout(self._goal_plan_layout)
        next_index = next((i for i, step in enumerate(goal.steps) if not step.completed), None)
        for index, step in enumerate(goal.steps):
            if step.completed:
                text, role = f"✓  {step.title}", "green"
            elif index == next_index:
                text, role = f"○  {step.title}  ·  下一步", "accent"
            else:
                text, role = f"○  {step.title}", "muted"
            self._goal_plan_layout.addWidget(_label(text, role, wrap=True))


class ActiveCard(QFrame):
    """侧栏“正在行动”卡：行为、原因、进度、倒计时与去向提示。"""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 15, 17, 16)
        layout.setSpacing(7)
        layout.addWidget(_label("正在行动", "section"))
        self._active_label = _label("等待下一次行动", "cardTitle", wrap=True)
        layout.addWidget(self._active_label)
        self._active_reason = _label("", "body", wrap=True)
        layout.addWidget(self._active_reason)
        # 阶段 14：能看见"它正在想什么"与"它惦记着什么"，而不只是做完的结果。
        self._thinking = _label("", "body", wrap=True)
        layout.addWidget(self._thinking)
        self._active_bar = _bar(_PINK, 6)
        layout.addWidget(self._active_bar)
        self._active_countdown = _label("", "muted")
        layout.addWidget(self._active_countdown)
        self._active_hint = _label("", "tiny", wrap=True)
        layout.addWidget(self._active_hint)
        self._intents = _label("", "tiny", wrap=True)
        layout.addWidget(self._intents)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        active = snapshot.active_behavior
        pending = snapshot.pending_decision
        intents_text = _intents_text(snapshot.intents)
        self._intents.setText(intents_text)
        self._intents.setVisible(bool(intents_text))
        if active is None and pending is not None:
            self._show_pending(pending)
            return
        self._thinking.setVisible(False)
        self._thinking.setText("")
        if active is None:
            self._active_label.setText(
                "时间暂停，行动也暂停"
                if snapshot.paused
                else ("等待你恢复自主活动" if not snapshot.autonomy_enabled else "准备下一次行动")
            )
            if snapshot.paused:
                detail = "动画、状态与行为倒计时都被冻结。"
            elif not snapshot.autonomy_enabled:
                detail = "当前是手动预览。点“恢复自主活动”后，它会继续自己的节奏。"
            else:
                detail = "下一拍就会根据精力、好奇心和目标做出选择。"
            self._active_reason.setText(detail)
            self._active_reason.setVisible(True)
            self._active_bar.setVisible(False)
            self._active_countdown.setVisible(False)
            self._active_hint.setVisible(False)
            return
        self._active_label.setText(active.label)
        self._active_reason.setText(f"为什么：{active.reason}")
        self._active_reason.setVisible(True)
        ratio = max(0.0, min(1.0, active.elapsed_seconds / active.duration_seconds))
        self._active_bar.setValue(int(round(ratio * 1000)))
        self._active_bar.setVisible(True)
        self._active_countdown.setText(
            f"已进行 {active.elapsed_seconds:.1f} / {active.duration_seconds:.1f} 秒"
            f" · 还剩 {max(0.0, active.remaining_seconds):.1f} 秒"
        )
        self._active_countdown.setVisible(True)
        if active.target_x is not None and active.target_y is not None:
            hint = f"正在走向{active.target_zone or '目的地'} · 目标位置 ({active.target_x}, {active.target_y})"
        elif active.goal_id is not None:
            hint = f"正在推进目标 #{active.goal_id} 的一个步骤"
        else:
            hint = "这是根据当前状态与目标完成后的过渡自动选择的"
        self._active_hint.setText(hint)
        self._active_hint.setVisible(True)

    def _show_pending(self, pending: PendingDecisionView) -> None:
        """展示"正在考虑"：想什么、想了多久、主要在权衡什么。"""

        names = [part.label for part in pending.components[:2]]
        self._active_label.setText(f"正在考虑：要不要{pending.label}")
        self._active_reason.setText(
            f"已经想了 {pending.elapsed_seconds:.1f} 秒"
            f"（预计 {pending.planned_seconds:.1f} 秒）"
            + ("，刚才差点改了主意" if pending.changed_mind else "")
        )
        self._active_reason.setVisible(True)
        self._thinking.setText(
            "主要权衡：" + "、".join(names) if names else "还在权衡，没有明显的偏向"
        )
        self._thinking.setVisible(True)
        self._active_bar.setVisible(False)
        self._active_countdown.setVisible(False)
        self._active_hint.setText("想清楚之前它不会动手，这是有意留出的停顿。")
        self._active_hint.setVisible(True)


def _intents_text(intents: tuple[IntentView, ...]) -> str:
    """把念头列表压成一行；没有念头时返回空串。"""

    if not intents:
        return ""
    labels = "、".join(item.label for item in intents[:3])
    suffix = f"，还有 {len(intents) - 3} 件" if len(intents) > 3 else ""
    return f"惦记着：{labels}{suffix}"


class ModelCard(QFrame):
    """侧栏“认知链路”卡：只读摘要与跳到设置/手册的入口。"""

    def __init__(self, on_select_tab: Callable[[str], None]) -> None:
        super().__init__()
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 15, 17, 15)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.addWidget(_label("认知链路", "section"))
        head.addStretch(1)
        self._sidebar_model_mode = _label("本地模式", "pill")
        head.addWidget(self._sidebar_model_mode)
        layout.addLayout(head)
        self._sidebar_model_detail = _label("尚未配置模型", "muted", wrap=True)
        layout.addWidget(self._sidebar_model_detail)
        self._sidebar_usage = _label("今日用量 · 0 / 0 次", "tiny", wrap=True)
        layout.addWidget(self._sidebar_usage)
        actions = QHBoxLayout()
        actions.setSpacing(2)
        self._sidebar_settings_button = QPushButton("打开设置与帮助")
        self._sidebar_settings_button.setObjectName("linkButton")
        self._sidebar_settings_button.clicked.connect(
            lambda _checked=False: on_select_tab("settings")
        )
        actions.addWidget(self._sidebar_settings_button)
        actions.addStretch(1)
        layout.addLayout(actions)

    def refresh(self, view: CognitionSettingsView) -> None:
        self._sidebar_model_mode.setText(view.status_text)
        self._sidebar_model_detail.setText(view.provider_model_text or "尚未配置模型")
        self._sidebar_usage.setText(view.usage_text or "今日无云端用量")


class UserActivityCard(QFrame):
    """侧栏"你在做什么"卡：只读展示宠物感知到的用户活动与今日累计。

    数据来自 ``ActivitySnapshot``：类别、应用名、短主题与时长。原始窗口标题
    从不进入这张卡片，卡片也不会自己采样——一切以心跳缓存的快照为准。
    """

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 15, 17, 16)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.addWidget(_label("你在做什么", "section"))
        head.addStretch(1)
        self._mode_pill = _label("感知中", "pill")
        head.addWidget(self._mode_pill)
        layout.addLayout(head)
        self._activity_label = _label("暂时看不到", "cardTitle", wrap=True)
        layout.addWidget(self._activity_label)
        self._topic_label = _label("", "body", wrap=True)
        layout.addWidget(self._topic_label)
        self._duration_label = _label("", "muted")
        layout.addWidget(self._duration_label)
        self._today_label = _label("", "tiny", wrap=True)
        layout.addWidget(self._today_label)

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        activity = snapshot.user_activity
        if activity is None:
            self._mode_pill.setText("未启用")
            self._activity_label.setText("暂时看不到你在做什么")
            self._topic_label.setText("在设置与帮助里可以打开用户活动感知。")
            self._topic_label.setVisible(True)
            self._duration_label.setText("")
            self._today_label.setText("")
            return
        if not activity.enabled:
            self._mode_pill.setText("已关闭")
            self._activity_label.setText("用户活动感知已关闭")
            self._topic_label.setText("关闭后只读取空闲时长，不记录任何活动。")
            self._topic_label.setVisible(True)
            self._duration_label.setText("")
            self._today_label.setText("")
            return
        self._mode_pill.setText("读标题" if activity.read_titles else "只看进程")
        if activity.kind is None:
            self._activity_label.setText("暂时看不到")
            self._topic_label.setText("窗口采样不可用，或者你刚离开。")
            self._topic_label.setVisible(True)
            self._duration_label.setText("")
        else:
            where = f" · {activity.app}" if activity.app else ""
            self._activity_label.setText(f"{activity.label}{where}")
            topic = activity.topic or ""
            self._topic_label.setText(f"关于：{topic}" if topic else "")
            self._topic_label.setVisible(bool(topic))
            minutes = int(activity.duration_seconds // 60)
            self._duration_label.setText(
                f"这一段已经 {minutes} 分钟" if minutes >= 1 else "刚刚开始"
            )
        if activity.today_by_kind:
            parts = [
                f"{label} {int(seconds // 60)} 分钟"
                for _kind, label, seconds in activity.today_by_kind[:3]
                if seconds >= 60
            ]
            self._today_label.setText(
                "今天：" + " · ".join(parts) if parts else "今天还没有足够长的活动"
            )
        else:
            self._today_label.setText("今天还没有记录到活动")


def _plain_label(text: str, role: str, *, wrap: bool = True) -> QLabel:
    """自我层文本一律按纯文本显示，避免用户记忆或模型文字被当成富文本。"""

    label = _label(text, role, wrap=wrap)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class SelfhoodCard(QFrame):
    """“内在生活与自传”：情绪底色、长期项目、信念、章节、好奇与关系记忆。"""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("role", "card")
        self.setObjectName("selfhoodCard")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(19, 16, 19, 17)
        layout.setSpacing(7)
        layout.addWidget(_plain_label("内在生活与自传", "kicker", wrap=False))
        self._affect_label = _plain_label("正在整理此刻的情绪底色…", "section")
        self._affect_label.setObjectName("selfhoodAffectLabel")
        layout.addWidget(self._affect_label)
        self._project_title = _plain_label("", "cardTitle")
        self._project_title.setObjectName("selfhoodProjectTitle")
        layout.addWidget(self._project_title)
        self._project_bar = QProgressBar()
        self._project_bar.setObjectName("selfhoodProjectProgress")
        self._project_bar.setRange(0, 1000)
        self._project_bar.setTextVisible(False)
        self._project_bar.setFixedHeight(7)
        layout.addWidget(self._project_bar)
        self._project_detail = _plain_label("", "body")
        self._project_detail.setObjectName("selfhoodProjectDetail")
        layout.addWidget(self._project_detail)
        self._beliefs_label = _plain_label("", "body")
        self._beliefs_label.setObjectName("selfhoodBeliefsLabel")
        layout.addWidget(self._beliefs_label)
        self._chapter_label = _plain_label("", "body")
        self._chapter_label.setObjectName("selfhoodChapterLabel")
        layout.addWidget(self._chapter_label)
        self._thought_label = _plain_label("", "body")
        self._thought_label.setObjectName("selfhoodThoughtLabel")
        layout.addWidget(self._thought_label)
        self._curiosity_label = _plain_label("", "body")
        self._curiosity_label.setObjectName("selfhoodCuriosityLabel")
        layout.addWidget(self._curiosity_label)
        self._relationship_label = _plain_label("", "body")
        self._relationship_label.setObjectName("selfhoodRelationshipLabel")
        layout.addWidget(self._relationship_label)
        layout.addWidget(
            _plain_label(
                "这些是本地保存的自我状态；独处思考只写念头、问题与项目，不执行任何动作。",
                "tiny",
            )
        )

    def refresh(self, life: LifeContext | None) -> None:
        if life is None:
            self._affect_label.setText("还没有可用的内在生活记录")
            self._project_title.setText("长期项目：等待自我层启动")
            self._project_bar.setValue(0)
            self._project_detail.setText("")
            self._beliefs_label.setText("")
            self._chapter_label.setText("")
            self._thought_label.setText("")
            self._curiosity_label.setText("")
            self._relationship_label.setText("")
            return
        self._affect_label.setText("情绪底色：" + life.affect.summary_line())
        project = life.active_project
        if project is None:
            self._project_title.setText("长期项目：还没有确定")
            self._project_bar.setValue(0)
            self._project_detail.setText(
                "下一次安静的独处会尝试提出一个项目；没有模型时由本地种子兜底。"
            )
        else:
            self._project_title.setText(
                f"长期项目：{project.title}（{project.progress}/{len(project.milestones)}）"
            )
            self._project_bar.setValue(int(round(project.progress_ratio * 1000)))
            next_step = project.next_milestone or "这件事已经完成"
            self._project_detail.setText(
                f"下一步：{next_step} · {project.description}"
            )
        if life.beliefs:
            self._beliefs_label.setText(
                "我对自己的一些看法："
                + "；".join(
                    f"{item.statement}（信心 {round(item.confidence * 100)}%）"
                    for item in life.beliefs[:3]
                )
            )
        else:
            self._beliefs_label.setText("我对自己的一些看法：还在慢慢形成")
        chapter = life.latest_chapter
        if chapter is None:
            self._chapter_label.setText("最近的生活章节：跨过零点后会写下昨天")
        else:
            self._chapter_label.setText(
                f"最近的生活章节《{chapter.title}》：{chapter.summary}"
                f"（引用 {len(chapter.citations)} 条经历）"
            )
        thought_lines: list[str] = []
        if life.last_thought:
            thought_lines.append("上次独处时想：" + life.last_thought)
        if life.open_question:
            thought_lines.append("还留在心里的问题：" + life.open_question)
        self._thought_label.setText(
            "\n".join(thought_lines) if thought_lines else "独处时想：还没有留下私下的念头"
        )
        if life.open_questions:
            self._curiosity_label.setText(
                "想去弄明白的事："
                + "；".join(item.question for item in life.open_questions[:3])
            )
        else:
            self._curiosity_label.setText("想去弄明白的事：还没有")
        if life.relationship_memories:
            self._relationship_label.setText(
                "从相处里记住的："
                + "；".join(life.relationship_memories[:3])
            )
        else:
            self._relationship_label.setText("从相处里记住的：还没有")
