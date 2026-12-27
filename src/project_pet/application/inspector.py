"""把真实的状态、决策评分、目标和日志整理成观察窗可直接显示的只读快照。"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone

from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.models import (
    GOAL_TEMPLATE_LABELS,
    ActiveBehavior,
    Behavior,
    Goal,
    GoalStatus,
    Intent,
    context_bucket_label,
)
from project_pet.autonomy.service import AutonomyService, PendingDecision
from project_pet.application.companion import CompanionSnapshot
from project_pet.application.persona import PersonaSnapshot
from project_pet.application.self_model import SelfModelService, SelfSnapshot
from project_pet.application.settings import CognitionSettingsView
from project_pet.application.user_activity import ActivitySnapshot
from project_pet.application.web_observer import (
    WebAccessStatusView,
    WebImpressionView,
    WebReadingRecordView,
    WebResultView,
    WebSearchRecordView,
    build_web_history,
    build_web_impressions,
    build_web_status,
)
from project_pet.application.workshop import WorkshopSnapshot
from project_pet.cognition.models import ChatMessage
from project_pet.domain.agency import AgencySnapshot
from project_pet.domain.models import ActivityLogEntry, InternalState, SelfDay, UserSignal
from project_pet.domain.selfdev import SelfDevProposal
from project_pet.memory.models import (
    Memory,
    MemoryDeletionSchedule,
    MemoryOverview,
    MemoryRetentionPolicy,
)
from project_pet.memory.service import MemoryService
from project_pet.selfhood.models import LifeContext
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)

_COMPONENT_LABELS: tuple[tuple[str, str], ...] = (
    ("base", "状态、兴趣与情境"),
    ("user", "你正在做什么"),
    ("goal", "当前目标的推进加分"),
    ("learned", "过去结果形成的偏好"),
    ("context", "这个时段与场合下的经验"),
    ("echo", "长期记忆的回响"),
    ("intent", "惦记着没做完的事"),
    ("mood", "当前情绪惯性"),
    ("temperament", "慢慢长成的性情"),
    ("idea", "自己刚想到的行动念头"),
    ("repeat", "刚做过类似的事，避免重复"),
    ("jitter", "打破平局的微小扰动"),
)

_GOAL_STATUS_LABELS = {
    GoalStatus.ACTIVE: "进行中",
    GoalStatus.COMPLETED: "已完成",
    GoalStatus.ABANDONED: "已放弃",
}

_GOAL_SOURCE_LABELS = {
    "self": "它自己创建",
    "starter": "初始目标",
    "user": "用户设置",
}

@dataclass(frozen=True)
class ScorePartView:
    """决策评分中的一个可解释组成部分。"""

    key: str
    label: str
    value: float


@dataclass(frozen=True)
class CandidateView:
    """参与比较的另一个候选行为。"""

    behavior: str
    label: str
    score: float


@dataclass(frozen=True)
class DecisionView:
    """最近一次自主行为开始的真实记录；不是语言模型生成的内心独白。"""

    behavior: str
    label: str
    reason: str
    goal_title: str | None
    score: float | None
    components: tuple[ScorePartView, ...]
    alternatives: tuple[CandidateView, ...]
    decided_at: datetime
    planned_seconds: float | None


@dataclass(frozen=True)
class GoalStepView:
    title: str
    behavior_label: str
    completed: bool


@dataclass(frozen=True)
class GoalView:
    id: int
    title: str
    description: str
    status: GoalStatus
    status_label: str
    source_label: str
    template_label: str
    progress: float
    steps: tuple[GoalStepView, ...]
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True)
class BehaviorStatView:
    behavior: str
    label: str
    attempts: int
    successes: int
    avg_reward: float
    learned_bias: float
    last_occurred_at: datetime | None


@dataclass(frozen=True)
class ContextStatView:
    """同一行为在某个情境桶里的学习结果（只读展示）。"""

    bucket: str
    bucket_label: str
    behavior_label: str
    attempts: int
    avg_reward: float
    learned_bias: float


@dataclass(frozen=True)
class PendingDecisionView:
    """一次"正在想"的决策：候选与理由都已确定，只是还没真的去做。"""

    behavior: str
    label: str
    score: float
    components: tuple[ScorePartView, ...]
    elapsed_seconds: float
    planned_seconds: float
    changed_mind: bool


@dataclass(frozen=True)
class IntentView:
    """它心里惦记着、但还没做完的一件事。"""

    kind: str
    kind_label: str
    label: str
    behavior_label: str
    priority: float
    attempts: int
    expires_at: datetime


@dataclass(frozen=True)
class InspectorSnapshot:
    """一次界面刷新所需的全部数据；由运行时提供，不要求界面直接访问数据库。"""

    captured_at: datetime
    state: InternalState
    paused: bool
    autonomy_enabled: bool
    active_behavior: ActiveBehavior | None
    decision: DecisionView | None
    current_goal: GoalView | None
    goals: tuple[GoalView, ...]
    stats: tuple[BehaviorStatView, ...]
    events: tuple[ActivityLogEntry, ...]
    # 最近的真实对话；与活动日志一起在“行动日志”页按时间展示。
    messages: tuple[ChatMessage, ...] = ()
    memory_overview: MemoryOverview | None = None
    memories: tuple[Memory, ...] = ()
    memory_scores: tuple[tuple[int, float], ...] = ()
    memory_query: str = ""
    cognition_settings: CognitionSettingsView | None = None
    memory_deletion_schedules: tuple[MemoryDeletionSchedule, ...] = ()
    memory_retention_policy: MemoryRetentionPolicy | None = None
    memory_retention_due_count: int = 0
    memory_notice: str = ""
    goal_notice: str = ""
    context_stats: tuple[ContextStatView, ...] = ()
    archived_event_count: int = 0
    archived_day_count: int = 0
    echo_behavior_bias: tuple[tuple[str, float], ...] = ()
    echo_zone_bias: tuple[tuple[str, float], ...] = ()
    pending_decision: PendingDecisionView | None = None
    intents: tuple[IntentView, ...] = ()
    user_signal: UserSignal | None = None
    # 最近几天的自述；没有写过时为空，"成长"页会显示一句占位。
    self_days: tuple[SelfDay, ...] = ()
    # 用户活动感知的只读快照；未启用感知时为 None，卡片显示"暂时看不到"。
    user_activity: ActivitySnapshot | None = None
    # 从真实行为、收据与互动派生出的自我连续性；不保存人格、不调用模型。
    self_view: SelfSnapshot | None = None
    # 行动权限等级、最近受控动作与可撤销状态。
    agency: AgencySnapshot | None = None
    # 自主只读上网与固定模板搜索的历史；旧记录缺少摘要时 details_available=False。
    web_search_history: tuple[WebSearchRecordView, ...] = ()
    web_reading_history: tuple[WebReadingRecordView, ...] = ()
    web_status: WebAccessStatusView = field(default_factory=WebAccessStatusView)
    web_impressions: tuple[WebImpressionView, ...] = ()
    persona: PersonaSnapshot | None = None
    companion: CompanionSnapshot | None = None
    # 统一生命上下文：核心情绪、长期项目、信念、章节、好奇与关系记忆。
    life_context: LifeContext | None = None
    # 生活工坊：兴趣轨迹、最近活动、作品收藏与自己的小房间。
    workshop: WorkshopSnapshot | None = None
    # 自改工坊：聊天触发的待确认提案；只有用户点“应用”后才会进入隔离测试。
    selfdev_proposals: tuple[SelfDevProposal, ...] = ()
    selfdev_status: str = ""
    selfdev_notice: str = ""


class InspectorService:
    """只读聚合层。只读取现有服务与活动日志，不改变宠物行为。"""

    def __init__(
        self,
        state: PetStateService,
        autonomy: AutonomyService | None = None,
        *,
        memory: MemoryService | None = None,
        self_model: SelfModelService | None = None,
        agency: object | None = None,
        web_reading: object | None = None,
        web_search: object | None = None,
        web_impressions: object | None = None,
        persona: object | None = None,
        companion: object | None = None,
        selfhood: object | None = None,
        workshop: object | None = None,
        messages_provider: Callable[[int], Sequence[ChatMessage]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._state = state
        self._autonomy = autonomy
        self._memory = memory
        self._self_model = self_model
        self._agency = agency
        self._web_reading = web_reading
        self._web_search = web_search
        self._web_impressions = web_impressions
        self._persona = persona
        self._companion = companion
        self._selfhood = selfhood
        self._workshop = workshop
        self._messages_provider = messages_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        # 增量刷新复用：日志只追加，按游标读新条目；记忆块按短时间窗重算。
        self._events: tuple[ActivityLogEntry, ...] = ()
        self._memory_cache: tuple[datetime, tuple[str, int], tuple[object, ...]] | None = None
        self._self_days_cache: tuple[datetime, tuple[SelfDay, ...]] | None = None
        self._memory_ttl_seconds = 5.0

    def invalidate(self) -> None:
        """用户操作后丢掉可复用的记忆块；日志游标保留，因为它只依赖追加顺序。"""

        self._memory_cache = None
        self._self_days_cache = None

    def snapshot(
        self,
        *,
        autonomy_enabled: bool = True,
        event_limit: int = 250,
        goal_limit: int = 30,
        memory_query: str = "",
        memory_limit: int = 50,
        incremental: bool = False,
    ) -> InspectorSnapshot:
        if isinstance(event_limit, bool) or not isinstance(event_limit, int) or not 1 <= event_limit <= 500:
            raise ValueError("event_limit 必须是 1 到 500 的整数")
        if isinstance(goal_limit, bool) or not isinstance(goal_limit, int) or not 1 <= goal_limit <= 100:
            raise ValueError("goal_limit 必须是 1 到 100 的整数")
        if not isinstance(memory_query, str):
            raise TypeError("memory_query 必须是字符串")
        if isinstance(memory_limit, bool) or not isinstance(memory_limit, int) or not 1 <= memory_limit <= 50:
            raise ValueError("memory_limit 必须是 1 到 50 的整数")
        moment = self._clock()
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("观察快照的时钟必须返回带时区的时间")

        events = self._load_events(event_limit, incremental=incremental)
        messages = self._load_messages()
        try:
            archived_total, archived_days = self._state.archived_log_totals()
        except Exception:
            archived_total, archived_days = 0, 0
        decision = self._build_decision(events)
        goals: tuple[GoalView, ...] = ()
        stats: tuple[BehaviorStatView, ...] = ()
        context_stats: tuple[ContextStatView, ...] = ()
        echo_behavior: tuple[tuple[str, float], ...] = ()
        echo_zone: tuple[tuple[str, float], ...] = ()
        pending_decision: PendingDecisionView | None = None
        intents: tuple[IntentView, ...] = ()
        user_signal: UserSignal | None = None
        current_goal_id: int | None = None
        if self._autonomy is not None:
            goals = tuple(self._goal_view(goal) for goal in self._autonomy.goal_history(goal_limit))
            active_goal = self._autonomy.goal
            current_goal_id = active_goal.id if active_goal is not None else None
            sorted_stats = sorted(
                self._autonomy.stats.values(),
                key=lambda stat: (-stat.attempts, -stat.successes, stat.behavior.value),
            )
            stats = tuple(
                BehaviorStatView(
                    behavior=stat.behavior.value,
                    label=BEHAVIORS[stat.behavior].label if stat.behavior in BEHAVIORS else stat.behavior.value,
                    attempts=stat.attempts,
                    successes=stat.successes,
                    avg_reward=float(stat.avg_reward),
                    learned_bias=float(stat.bias),
                    last_occurred_at=stat.last_occurred_at,
                )
                for stat in sorted_stats
            )
            context_stats = tuple(
                ContextStatView(
                    bucket=bucket,
                    bucket_label=context_bucket_label(bucket),
                    behavior_label=(
                        BEHAVIORS[behavior].label
                        if behavior in BEHAVIORS
                        else behavior.value
                    ),
                    attempts=stat.attempts,
                    avg_reward=float(stat.avg_reward),
                    learned_bias=float(stat.bias),
                )
                for (behavior, bucket), stat in sorted(
                    self._autonomy.context_stats.items(),
                    key=lambda item: (
                        item[1].bucket,
                        -item[1].attempts,
                        item[1].behavior.value,
                    ),
                )
            )
            echo = self._autonomy.echo_hints
            echo_behavior = tuple(sorted(echo.behavior_bias.items()))
            echo_zone = tuple(sorted(echo.zone_bias.items()))
            pending_decision = self._pending_view(moment)
            intents = tuple(
                self._intent_view(item) for item in self._autonomy.intents
            )
            user_signal = self._autonomy.user_signal
        current_goal = next((goal for goal in goals if goal.id == current_goal_id), None)
        memory_overview: MemoryOverview | None = None
        memories: tuple[Memory, ...] = ()
        memory_scores: tuple[tuple[int, float], ...] = ()
        memory_schedules: tuple[MemoryDeletionSchedule, ...] = ()
        retention_policy: MemoryRetentionPolicy | None = None
        retention_due_count = 0
        query = memory_query.strip()[:200]
        if self._memory is not None:
            cached = self._memory_cache
            reusable = (
                incremental
                and cached is not None
                and cached[1] == (query, memory_limit)
                and 0.0 <= (moment - cached[0]).total_seconds() < self._memory_ttl_seconds
            )
            if reusable and cached is not None:
                (
                    memory_overview,
                    memory_schedules,
                    retention_policy,
                    retention_due_count,
                    memories,
                    memory_scores,
                ) = cached[2]  # type: ignore[misc]
            else:
                memory_overview = self._memory.overview(now=moment)
                memory_schedules = self._memory.list_scheduled_deletions()
                retention_policy = self._memory.get_retention_policy()
                retention_due_count = len(
                    self._memory.list_expired_memories(
                        policy=retention_policy, now=moment, limit=500
                    )
                )
                if query:
                    goal_context = (self._state.current.current_goal or "",)
                    hits = self._memory.retrieve(
                        query,
                        limit=min(memory_limit, 20),
                        context_terms=goal_context,
                        record_access=False,
                        now=moment,
                    )
                    memories = tuple(hit.memory for hit in hits)
                    memory_scores = tuple((hit.memory.id, hit.score) for hit in hits)
                else:
                    memories = self._memory.list_memories(limit=memory_limit)
                self._memory_cache = (
                    moment,
                    (query, memory_limit),
                    (
                        memory_overview,
                        memory_schedules,
                        retention_policy,
                        retention_due_count,
                        memories,
                        memory_scores,
                    ),
                )
        agency_snapshot: AgencySnapshot | None = None
        if self._agency is not None:
            try:
                agency_snapshot = self._agency.snapshot()
            except Exception:
                logger.exception("读取行动权限快照失败；按未接入处理")
        web_search_history, web_reading_history = build_web_history(self._state)
        web_impressions = build_web_impressions(
            self._web_impressions, now=moment.astimezone(timezone.utc)
        )
        persona_snapshot: PersonaSnapshot | None = None
        if self._persona is not None:
            try:
                persona_snapshot = self._persona.snapshot(now=moment)
            except Exception:
                logger.exception("读取人设成长快照失败；按未接入处理")
        companion_snapshot: CompanionSnapshot | None = None
        if self._companion is not None:
            try:
                companion_snapshot = self._companion.snapshot(now=moment)
            except Exception:
                logger.exception("读取互动状态快照失败；按未接入处理")
        life_context: LifeContext | None = None
        if self._selfhood is not None:
            try:
                life_context = self._selfhood.life_context(now=moment)
            except Exception:
                logger.exception("读取内在生活快照失败；按未接入处理")
        workshop_snapshot: WorkshopSnapshot | None = None
        if self._workshop is not None:
            try:
                workshop_snapshot = self._workshop.snapshot(now=moment)
            except Exception:
                logger.exception("读取生活工坊快照失败；按未接入处理")
        return InspectorSnapshot(
            captured_at=moment.astimezone(timezone.utc),
            state=self._state.current,
            paused=self._state.paused,
            autonomy_enabled=bool(autonomy_enabled) and self._autonomy is not None,
            active_behavior=self._autonomy.active if self._autonomy is not None else None,
            decision=decision,
            current_goal=current_goal,
            goals=goals,
            stats=stats,
            events=events,
            messages=messages,
            memory_overview=memory_overview,
            memories=memories,
            memory_scores=memory_scores,
            memory_query=query,
            memory_deletion_schedules=memory_schedules,
            memory_retention_policy=retention_policy,
            memory_retention_due_count=retention_due_count,
            context_stats=context_stats,
            archived_event_count=archived_total,
            archived_day_count=archived_days,
            echo_behavior_bias=echo_behavior,
            echo_zone_bias=echo_zone,
            pending_decision=pending_decision,
            intents=intents,
            user_signal=user_signal,
            self_days=self._self_days(moment, incremental=incremental),
            self_view=(
                None if self._self_model is None else self._self_model.snapshot(now=moment)
            ),
            agency=agency_snapshot,
            web_search_history=web_search_history,
            web_reading_history=web_reading_history,
            web_status=build_web_status(self._web_reading, self._web_search),
            web_impressions=web_impressions,
            persona=persona_snapshot,
            companion=companion_snapshot,
            life_context=life_context,
            workshop=workshop_snapshot,
        )

    def _self_days(self, moment: datetime, *, incremental: bool) -> tuple[SelfDay, ...]:
        """最近几天的自述；增量刷新时与记忆块共用同一个时间窗。"""

        cached = self._self_days_cache
        if (
            incremental
            and cached is not None
            and 0.0 <= (moment - cached[0]).total_seconds() < self._memory_ttl_seconds
        ):
            return cached[1]
        try:
            days = tuple(self._state.recent_self_days(7))
        except Exception:
            logger.exception("读取每日自述失败；按没有自述处理")
            return ()
        self._self_days_cache = (moment, days)
        return days

    def _load_events(self, event_limit: int, *, incremental: bool) -> tuple[ActivityLogEntry, ...]:
        """日志只追加：增量刷新只读游标之后的新条目，避免每秒重建 250 个对象。

        ``recent_history`` 是最新在前；界面日志按时间向上增长，方便从底部持续跟随。
        """

        if incremental and self._events:
            fresh = self._state.events_after(self._events[-1].id, limit=event_limit)
            merged = self._events + fresh
        else:
            merged = tuple(reversed(self._state.recent_history(event_limit)))
        events = merged[-event_limit:]
        self._events = events
        return events

    def _load_messages(self, limit: int = 80) -> tuple[ChatMessage, ...]:
        """读取最近的对话原文；提供方缺失或失败时只隐藏消息，不影响活动日志。"""

        if self._messages_provider is None:
            return ()
        try:
            items = tuple(self._messages_provider(limit=limit))
        except Exception:
            logger.exception("读取最近对话失败；行动日志仍展示活动事件")
            return ()
        return tuple(
            item for item in items if isinstance(item, ChatMessage)
        )[-limit:]

    def _pending_view(self, moment: datetime) -> PendingDecisionView | None:
        """把"正在想"的内部状态整理成只读视图；没有在想时返回 None。"""

        if self._autonomy is None:
            return None
        pending: PendingDecision | None = self._autonomy.pending_decision
        if pending is None:
            return None
        parts: list[ScorePartView] = []
        for key, title in _COMPONENT_LABELS:
            value = self._number(pending.candidate.components.get(key))
            if value is not None and value != 0.0:
                parts.append(ScorePartView(key=key, label=title, value=value))
        components = tuple(parts)
        behavior = pending.candidate.behavior
        planned = (pending.ready_at - pending.started_at).total_seconds()
        return PendingDecisionView(
            behavior=behavior.value,
            label=(
                pending.candidate.label
                or (BEHAVIORS[behavior].label if behavior in BEHAVIORS else behavior.value)
            ),
            score=float(pending.candidate.score),
            components=components,
            elapsed_seconds=round(pending.elapsed_seconds(moment), 2),
            planned_seconds=round(max(0.0, planned), 2),
            changed_mind=pending.changed_mind,
        )

    @staticmethod
    def _intent_view(intent: Intent) -> IntentView:
        behavior = intent.behavior
        return IntentView(
            kind=intent.kind.value,
            kind_label=intent.kind_label,
            label=intent.label,
            behavior_label=(
                BEHAVIORS[behavior].label if behavior in BEHAVIORS else behavior.value
            ),
            priority=float(intent.priority),
            attempts=int(intent.attempts),
            expires_at=intent.expires_at,
        )

    @staticmethod
    def _number(value: object) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    def _build_decision(self, events: tuple[ActivityLogEntry, ...]) -> DecisionView | None:
        for entry in reversed(events):
            if entry.kind != "behavior_started":
                continue
            metadata = entry.metadata
            raw_behavior = metadata.get("behavior")
            try:
                behavior = Behavior(str(raw_behavior))
            except ValueError:
                behavior = None
            label = str(metadata.get("label") or (BEHAVIORS[behavior].label if behavior else "自主行为"))
            reason = str(metadata.get("reason") or entry.message)
            goal_title_raw = metadata.get("goal_title")
            goal_title = str(goal_title_raw) if isinstance(goal_title_raw, str) and goal_title_raw else None
            raw_components = metadata.get("components")
            parts: list[ScorePartView] = []
            score = self._number(metadata.get("score"))
            if isinstance(raw_components, dict):
                for key, title in _COMPONENT_LABELS:
                    value = self._number(raw_components.get(key))
                    if value is not None:
                        parts.append(ScorePartView(key=key, label=title, value=value))
                if score is None:
                    score = self._number(raw_components.get("total"))

            alternatives: list[CandidateView] = []
            raw_alternatives = metadata.get("alternatives")
            if isinstance(raw_alternatives, list):
                for item in raw_alternatives:
                    if not isinstance(item, dict):
                        continue
                    candidate_score = self._number(item.get("score"))
                    if candidate_score is None:
                        continue
                    candidate_id = str(item.get("behavior") or "")
                    raw_label = item.get("label")
                    try:
                        candidate_behavior = Behavior(candidate_id)
                        candidate_label = BEHAVIORS[candidate_behavior].label
                    except ValueError:
                        candidate_label = candidate_id or "未知候选"
                    if isinstance(raw_label, str) and raw_label.strip():
                        candidate_label = raw_label.strip()[:40]
                    alternatives.append(
                        CandidateView(behavior=candidate_id, label=candidate_label, score=candidate_score)
                    )
            planned_seconds = self._number(metadata.get("planned_seconds"))
            return DecisionView(
                behavior=behavior.value if behavior is not None else str(raw_behavior or ""),
                label=label,
                reason=reason,
                goal_title=goal_title,
                score=score,
                components=tuple(parts),
                alternatives=tuple(alternatives),
                decided_at=entry.occurred_at,
                planned_seconds=planned_seconds,
            )
        return None

    @staticmethod
    def _goal_view(goal: Goal) -> GoalView:
        return GoalView(
            id=goal.id,
            title=goal.title,
            description=goal.description,
            status=goal.status,
            status_label=_GOAL_STATUS_LABELS[goal.status],
            source_label=_GOAL_SOURCE_LABELS.get(goal.source, goal.source),
            template_label=GOAL_TEMPLATE_LABELS.get(goal.template, goal.template),
            progress=float(goal.progress),
            steps=tuple(
                GoalStepView(
                    title=step.title,
                    behavior_label=(
                        BEHAVIORS[step.behavior].label
                        if step.behavior in BEHAVIORS
                        else step.behavior.value
                    ),
                    completed=step.completed,
                )
                for step in goal.plan
            ),
            created_at=goal.created_at,
            completed_at=goal.completed_at,
        )
