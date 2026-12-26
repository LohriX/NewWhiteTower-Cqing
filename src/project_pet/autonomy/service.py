"""目标驱动的本地自主循环。

核心决策不需要 LLM、Qt 或网络。Qt 运行时只负责提供只读环境快照、显示活动、
平滑移动窗口，并在用户手动接管时通知本服务。
"""

from __future__ import annotations

import logging
import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from project_pet.autonomy.behaviors import (
    BEHAVIORS,
    NORMAL_BEHAVIORS,
    BehaviorSpec,
    Candidate,
    score_candidates,
)
from project_pet.autonomy.config import AutonomyConfig, DEFAULT_CONFIG, is_night_hour
from project_pet.autonomy.goals import (
    GOAL_TEMPLATES,
    UserGoalDraft,
    choose_goal_template,
    goal_title,
)
from project_pet.autonomy.intents import IntentLedger, optional_store_method
from project_pet.autonomy.models import (
    ActionIdea,
    ActiveBehavior,
    Behavior,
    BehaviorContextStat,
    BehaviorStat,
    Goal,
    GoalWish,
    GoalStatus,
    Intent,
    IntentKind,
    PlanStep,
    ZonePreference,
    context_bucket,
    hour_bucket,
)
from project_pet.domain.models import Activity, InternalState, MemoryEcho, UserSignal
from project_pet.domain.ports import AutonomyStore
from project_pet.environment.world import (
    ZONE_NAMES,
    WorldView,
    choose_exploration_target,
    zone_for_point,
)
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

INTEREST_GAINS: dict[Behavior, dict[str, float]] = {
    Behavior.EXPLORE: {"探索新事物": 0.012},
    Behavior.OBSERVE: {"观察四周": 0.008},
    Behavior.REVIEW: {"观察四周": 0.004},
    Behavior.TIDY: {"整理收藏": 0.010},
    Behavior.CREATE: {"探索新事物": 0.010},
    Behavior.STUDY: {"探索新事物": 0.012},
    Behavior.WEB_SEARCH: {"探索新事物": 0.014},
    Behavior.PLAY: {"整理收藏": 0.006},
    Behavior.REMEMBER: {"观察四周": 0.008},
}

CURIOSITY_SATISFACTION: dict[Behavior, float] = {
    Behavior.EXPLORE: -4.0,
    Behavior.OBSERVE: -2.0,
    Behavior.REVIEW: -1.2,
    Behavior.PLAN: -0.4,
    Behavior.TIDY: -1.0,
    Behavior.CREATE: -2.5,
    Behavior.STUDY: -3.0,
    Behavior.WEB_SEARCH: -3.5,
    Behavior.PLAY: -1.5,
    Behavior.REMEMBER: -0.8,
}

BASE_REWARDS: dict[Behavior, float] = {
    Behavior.REST: 0.10,
    Behavior.OBSERVE: 0.18,
    Behavior.EXPLORE: 0.34,
    Behavior.REVIEW: 0.20,
    Behavior.PLAN: 0.24,
    Behavior.CELEBRATE: 0.35,
    Behavior.RECONSIDER: -0.15,
    Behavior.TIDY: 0.22,
    Behavior.CREATE: 0.30,
    Behavior.STUDY: 0.28,
    Behavior.WEB_SEARCH: 0.30,
    Behavior.PLAY: 0.26,
    Behavior.REMEMBER: 0.18,
}

# 完成行为后对"社交需要"和"注意力完整度"的固定影响（被看见会额外降低社交需要）。
SOCIAL_DELTAS: dict[Behavior, float] = {
    Behavior.REST: 0.5,
    Behavior.SLEEP: -1.0,
    Behavior.OBSERVE: 0.5,
    Behavior.EXPLORE: 0.8,
    Behavior.REVIEW: 0.5,
    Behavior.PLAN: 0.8,
    Behavior.CELEBRATE: -2.0,
    Behavior.RECONSIDER: 0.6,
    Behavior.TIDY: 0.3,
    Behavior.CREATE: 0.4,
    Behavior.STUDY: 0.2,
    Behavior.WEB_SEARCH: 0.2,
    Behavior.PLAY: -1.5,
    Behavior.REMEMBER: 0.4,
    # 真的过来看了一眼，社交需要被满足得最多。
    Behavior.CHECK_USER: -6.0,
}

FOCUS_DELTAS: dict[Behavior, float] = {
    Behavior.REST: 3.0,
    Behavior.SLEEP: 6.0,
    Behavior.OBSERVE: 0.5,
    Behavior.EXPLORE: -1.0,
    Behavior.REVIEW: 1.0,
    Behavior.PLAN: 2.0,
    Behavior.CELEBRATE: 0.0,
    Behavior.RECONSIDER: -2.0,
    Behavior.TIDY: 2.5,
    Behavior.CREATE: 1.5,
    Behavior.STUDY: 2.0,
    Behavior.WEB_SEARCH: 1.5,
    Behavior.PLAY: -0.5,
    Behavior.REMEMBER: 1.0,
    Behavior.CHECK_USER: 1.5,
}

WATCHED_SOCIAL_RELIEF = 3.0
INTERRUPT_FOCUS_PENALTY = 5.0

# 行为的一句话动作意图：理由句的最后一段，保证"说法"和"做法"一致。
ACTION_PHRASES: dict[Behavior, str] = {
    Behavior.REST: "先安静歇一会儿",
    Behavior.SLEEP: "想睡一会儿",
    Behavior.OBSERVE: "想看看周围",
    Behavior.EXPLORE: "想去个最近没去过的角落",
    Behavior.REVIEW: "想把刚才的事理一理",
    Behavior.PLAN: "想把接下来要做的排一排",
    Behavior.CELEBRATE: "想为刚做完的事高兴一下",
    Behavior.RECONSIDER: "想先把思路理清",
    Behavior.CHECK_USER: "想过来看看你在忙什么",
    Behavior.TIDY: "想把身边收拾一下",
    Behavior.CREATE: "想做点小东西",
    Behavior.STUDY: "想弄明白一件好奇的事",
    Behavior.WEB_SEARCH: "想上网查点资料",
    Behavior.PLAY: "想自己玩一会儿",
    Behavior.REMEMBER: "想翻翻以前的事",
}

# 被打断后值得记成"没做完"的行为；一次性的转场行为不记。
INTENT_WORTHY: frozenset[Behavior] = frozenset(
    {
        Behavior.REST,
        Behavior.OBSERVE,
        Behavior.EXPLORE,
        Behavior.REVIEW,
        Behavior.PLAN,
        Behavior.TIDY,
        Behavior.CREATE,
        Behavior.STUDY,
        Behavior.WEB_SEARCH,
        Behavior.PLAY,
        Behavior.REMEMBER,
        Behavior.CHECK_USER,
    }
)


def closeness(margin: float, close_margin: float) -> float:
    """两个候选的分差 → 0..1 的"难分程度"；分差越小越接近 1。

    考虑时长与"是否改主意"都以它为唯一依据，避免两处各写一套阈值。
    """

    if close_margin <= 0:
        return 0.0
    ratio = 1.0 - (max(0.0, float(margin)) / float(close_margin))
    return max(0.0, min(1.0, ratio))


def minutes_phrase(minutes: float) -> str:
    """把分钟数写成"1 小时 20 分钟"这类中文短语。"""

    total = int(max(0.0, float(minutes)))
    if total < 60:
        return f"{max(1, total)} 分钟"
    hours, rest = divmod(total, 60)
    return f"{hours} 小时" if rest < 5 else f"{hours} 小时 {rest} 分钟"


@dataclass(frozen=True)
class PendingDecision:
    """一次"正在想"的决策：候选已算好，但要过一会儿才真的去做。"""

    candidate: Candidate
    reason: str
    alternatives: list[dict[str, Any]]
    started_at: datetime
    ready_at: datetime
    changed_mind: bool = False

    @property
    def behavior(self) -> str:
        return self.candidate.behavior.value

    def elapsed_seconds(self, now: datetime) -> float:
        return max(0.0, (now - self.started_at).total_seconds())


@dataclass(frozen=True)
class _GoalAdvance:
    """一次行为完成对当前目标的推进结果，避免用四个平行变量在函数间传递。"""

    advanced: bool = False
    completed: bool = False
    progress: float = 0.0
    completed_title: str | None = None


class AutonomyService:
    def __init__(
        self,
        state: PetStateService,
        store: AutonomyStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
        config: AutonomyConfig = DEFAULT_CONFIG,
        memory_echo: Callable[[], MemoryEcho] | None = None,
        user_signal: Callable[[], UserSignal | None] | None = None,
        wish_provider: Callable[[], GoalWish | None] | None = None,
        trait_bias_provider: Callable[[], Mapping[str, float]] | None = None,
        action_idea_provider: Callable[[], Sequence[ActionIdea]] | None = None,
        action_idea_used: Callable[[str], None] | None = None,
        web_search_available: Callable[[], bool] | None = None,
    ) -> None:
        self._state = state
        self._store = store
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._config = config
        self._memory_echo = memory_echo
        self._user_signal = user_signal
        self._wish_provider = wish_provider
        self._trait_bias_provider = trait_bias_provider
        self._action_idea_provider = action_idea_provider
        self._action_idea_used = action_idea_used
        self._web_search_available = web_search_available
        self._started = False
        self._active_goal: Goal | None = None
        self._active: ActiveBehavior | None = None
        self._stats: dict[Behavior, BehaviorStat] = {}
        self._context_stats: dict[tuple[Behavior, str], BehaviorContextStat] = {}
        self._zone_prefs: dict[tuple[str, str], ZonePreference] = {}
        self._zone_loaded: set[str] = set()
        self._echo = MemoryEcho()
        self._last_context: tuple[bool, bool] = (False, False)
        self._last_watched = False
        self._last_behavior: Behavior | None = None
        self._last_completed_template: str | None = None
        self._goal_project_ids: dict[int, int] = {}
        self._last_tick_at: datetime | None = None
        # 迟疑：先做一次很短的“想一想”，随后再去做原本要做的那件事。
        self._hesitation_target: Behavior | None = None
        # 探索到达目的地后只切换一次显示活动，纯内存标记，不写库。
        self._arrived = False
        # 最近一次行为结果摘要，供界面气泡使用；读取后清空。
        self._last_outcome: dict[str, Any] | None = None
        # 阶段 14：正在考虑的决策、跨行为存活的念头，以及上一次"关切"的时间。
        self._pending: PendingDecision | None = None
        self._ledger = IntentLedger(state=state, store=store, config=self._config)

    @property
    def last_outcome(self) -> dict[str, Any] | None:
        """最近一次结束的行为摘要（读取即清空），用于桌面气泡等一次性提示。"""

        outcome = self._last_outcome
        self._last_outcome = None
        return outcome

    @property
    def started(self) -> bool:
        return self._started

    @property
    def goal(self) -> Goal | None:
        return self._active_goal

    @property
    def active(self) -> ActiveBehavior | None:
        return self._active

    @property
    def stats(self) -> Mapping[Behavior, BehaviorStat]:
        return dict(self._stats)

    @property
    def context_stats(self) -> Mapping[tuple[Behavior, str], BehaviorContextStat]:
        """按情境分桶的学习结果，供观察窗只读展示。"""

        return dict(self._context_stats)

    @property
    def echo_hints(self) -> MemoryEcho:
        """最近一次决策使用的记忆回响（只读展示）。"""

        return self._echo

    @property
    def pending_decision(self) -> PendingDecision | None:
        """正在考虑的决策；``None`` 表示此刻没有在权衡。"""

        return self._pending

    @property
    def intents(self) -> tuple[Intent, ...]:
        """尚未完成或过期的念头（只读展示）。"""

        return tuple(self._ledger.items)

    @property
    def _intents(self) -> list[Intent]:
        """兼容旧测试/脚本的只读列表视图；新代码走 ``IntentLedger``。"""

        return self._ledger.items

    @_intents.setter
    def _intents(self, value: list[Intent]) -> None:
        self._ledger.replace(value)

    @property
    def user_signal(self) -> UserSignal | None:
        """最近一次读取到的用户活动信号；没有信号或读取失败时为 ``None``。"""

        return self._read_user_signal()

    def goal_history(self, limit: int = 30) -> tuple[Goal, ...]:
        """最近的目标及完成情况，供观察窗等只读视图使用。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit 必须是 1 到 100 的整数")
        return self._store.list_goals(limit=limit)

    @property
    def motion_target(self) -> tuple[int, int] | None:
        active = self._active
        if active is None or active.target_x is None or active.target_y is None:
            return None
        if not active.is_moving:
            return None
        return active.target_x, active.target_y

    @property
    def config(self) -> AutonomyConfig:
        return self._config

    def set_trait_bias_provider(
        self, provider: Callable[[], Mapping[str, float]] | None
    ) -> None:
        """接入由经历派生的性情倾向；只在候选评分里加很小、有界的权重。"""

        self._trait_bias_provider = provider

    def set_action_idea_provider(
        self,
        provider: Callable[[], Sequence[ActionIdea]] | None,
        on_used: Callable[[str], None] | None = None,
    ) -> None:
        """接入模型提出的具体行动候选；只作为本地候选的标签与有界加分。"""

        self._action_idea_provider = provider
        self._action_idea_used = on_used

    def set_web_search_available_provider(
        self, provider: Callable[[], bool] | None
    ) -> None:
        """接入“内置搜索现在是否还能用”；不可用时不上网候选。"""

        self._web_search_available = provider

    def _web_search_ready(self) -> bool:
        if self._web_search_available is None:
            return True
        try:
            return bool(self._web_search_available())
        except Exception:
            logger.exception("检查上网搜索可用性失败；本次不生成上网候选")
            return False

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("自主引擎的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def start(self) -> InternalState:
        if self._started:
            return self._state.current
        if not self._state.is_started:
            raise RuntimeError("状态服务尚未启动")
        self._stats = self._store.load_behavior_stats()
        self._context_stats = self._store.load_behavior_context_stats()
        self._zone_prefs = {}
        self._zone_loaded = set()
        self._active_goal = self._store.load_active_goal()
        goals = self._store.list_goals(limit=50)
        self._last_completed_template = next(
            (goal.template for goal in goals if goal.status is GoalStatus.COMPLETED),
            None,
        )
        self._last_behavior = self._latest_stat_behavior()
        loaded = self._store.load_active_behavior()
        if loaded is not None and loaded.remaining_seconds <= 0:
            self._store.save_active_behavior(None)
            loaded = None
        if loaded is not None and loaded.behavior not in BEHAVIORS:
            logger.warning("忽略无法识别的未完成行为：%s", loaded.behavior)
            self._store.save_active_behavior(None)
            loaded = None
        self._active = loaded
        self._started = True
        self._last_tick_at = None
        self._pending = None
        self._ledger.reload()
        if self._active_goal is not None:
            self._state.set_goal_context(
                self._active_goal.title, self._active_goal.pending_plan
            )
        else:
            self._state.set_goal_context(None, ())
        if loaded is not None:
            spec = BEHAVIORS[loaded.behavior]
            if self._state.current.activity is not spec.activity:
                self._state.set_activity(
                    spec.activity,
                    reason=f"继续未完成的行为：{loaded.label}",
                    source="autonomy",
                    metadata={
                        "behavior": loaded.behavior.value,
                        "resumed": True,
                        "goal_id": loaded.goal_id,
                        "step_index": loaded.step_index,
                        "reason": loaded.reason,
                    },
                )
            logger.info(
                "自主引擎恢复未完成行为：%s，剩余 %.1f 秒",
                loaded.label,
                loaded.remaining_seconds,
            )
        logger.info(
            "自主引擎就绪：%s，历史行为统计 %d 项",
            self._active_goal.title if self._active_goal is not None else "尚无目标",
            len(self._stats),
        )
        return self._state.current

    def create_user_goal(
        self, draft: UserGoalDraft, *, now: datetime | None = None
    ) -> Goal:
        """用户在观察窗创建目标；标题、描述、优先级可自定义，步骤仍只来自固定模板。"""

        if not isinstance(draft, UserGoalDraft):
            raise TypeError("draft 必须是 UserGoalDraft")
        return self._create_goal_from_template(
            title=draft.title,
            description=draft.description,
            template=draft.template,
            priority=draft.priority,
            event_prefix="创建了自定义目标：",
            metadata={"source": "user_editor"},
            log_label="创建自定义目标",
            now=now,
        )

    def _create_goal_from_template(
        self,
        *,
        title: str,
        description: str,
        template: str,
        priority: float,
        event_prefix: str,
        metadata: dict[str, object],
        log_label: str,
        now: datetime | None,
    ) -> Goal:
        if not self._started:
            raise RuntimeError("自主引擎尚未启动，不能创建目标")
        if self._active_goal is not None and self._active_goal.status is GoalStatus.ACTIVE:
            raise ValueError("当前已有进行中的目标，等它完成后再创建新目标")
        if template not in GOAL_TEMPLATES:
            raise ValueError("目标只能使用现有的 explore、reflect 或 recharge 模板")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 60:
            raise ValueError("目标标题必须是 1 到 60 个字符")
        if not isinstance(description, str) or len(description.strip()) > 240:
            raise ValueError("目标描述不能超过 240 个字符")
        if (
            isinstance(priority, bool)
            or not isinstance(priority, (int, float))
            or not math.isfinite(float(priority))
            or not 0.0 <= float(priority) <= 1.0
        ):
            raise ValueError("目标优先级必须在 0 到 1 之间")
        moment = self._now(now)
        template_spec = GOAL_TEMPLATES[template]
        goal = self._store.create_goal(
            title=title.strip(),
            description=description.strip(),
            template=template,
            source="user",
            priority=round(float(priority), 4),
            plan=[PlanStep(title=step_title, behavior=behavior) for behavior, step_title in template_spec.steps],
            created_at=moment,
        )
        self._active_goal = goal
        self._state.set_goal_context(goal.title, goal.pending_plan)
        self._state.record_event(
            "goal_created",
            f"{event_prefix}{goal.title}",
            {
                "goal_id": goal.id,
                "template": goal.template,
                **metadata,
                "steps": [step.title for step in goal.plan],
            },
        )
        logger.info("%s，创建目标 #%d：%s", log_label, goal.id, goal.title)
        return goal

    def _latest_stat_behavior(self) -> Behavior | None:
        dated = [
            (stat.last_occurred_at, stat.behavior)
            for stat in self._stats.values()
            if stat.last_occurred_at is not None
        ]
        return max(dated, key=lambda item: item[0])[1] if dated else None

    def _local_hour(self, moment: datetime, world: WorldView | None) -> int:
        if world is not None and world.local_hour is not None:
            return world.local_hour
        return moment.astimezone().hour

    def _context(
        self, moment: datetime, world: WorldView | None
    ) -> tuple[bool, bool, str, str]:
        """返回（是否夜里、用户是否离开、学习桶、时段桶）。"""

        local_hour = self._local_hour(moment, world)
        night = is_night_hour(local_hour, self._config)
        away = world is not None and world.user_away(self._config.away_after_seconds)
        weekend = moment.astimezone().weekday() >= 5
        kind = world.foreground_kind if world is not None else None
        return (
            night,
            away,
            context_bucket(
                night=night, user_away=away, weekend=weekend, foreground_kind=kind
            ),
            hour_bucket(local_hour),
        )

    def _refresh_echo(self) -> MemoryEcho:
        """记忆回响是可选增强：取不到就按"没有回响"决策，绝不影响本地循环。"""

        if self._memory_echo is None:
            return MemoryEcho()
        try:
            echo = self._memory_echo()
        except Exception:
            logger.exception("读取记忆回响失败；本次按无回响处理")
            return MemoryEcho()
        return echo if isinstance(echo, MemoryEcho) else MemoryEcho()

    def _zone_preferences(self, bucket: str) -> dict[str, float]:
        if bucket not in self._zone_loaded:
            self._zone_loaded.add(bucket)
            for preference in self._store.load_zone_preferences(bucket).values():
                self._zone_prefs[(preference.zone, preference.hour_bucket)] = preference
        return {
            zone: preference.preference
            for (zone, key), preference in self._zone_prefs.items()
            if key == bucket
        }

    def _duration_for(
        self, behavior: Behavior, state: InternalState, *, night: bool
    ) -> float:
        c = self._config
        if behavior is Behavior.SLEEP:
            target = c.sleep_target_night if night else c.sleep_target_day
            deficit = max(3.0, target - float(state.energy))
            seconds = deficit / c.sleep_charge_per_minute * 60.0
            base = min(c.sleep_max_seconds, max(c.sleep_min_seconds, seconds))
        else:
            base = {
                Behavior.REST: c.rest_seconds,
                Behavior.EXPLORE: c.explore_seconds,
                Behavior.OBSERVE: c.observe_seconds,
                Behavior.REVIEW: c.review_seconds,
                Behavior.PLAN: c.plan_seconds,
                Behavior.CELEBRATE: c.celebrate_seconds,
                Behavior.RECONSIDER: c.reconsider_seconds,
                Behavior.CHECK_USER: c.check_user_seconds,
                Behavior.TIDY: c.tidy_seconds,
                Behavior.CREATE: c.create_seconds,
                Behavior.STUDY: c.study_seconds,
                Behavior.WEB_SEARCH: c.study_seconds,
                Behavior.PLAY: c.play_seconds,
                Behavior.REMEMBER: c.remember_seconds,
            }[behavior]
        # 每次都完全一样长会显得像机械定时器；小幅抖动让节奏更自然。
        if c.duration_jitter > 0:
            base *= 1.0 + self._rng.uniform(-c.duration_jitter, c.duration_jitter)
        return round(max(0.2, float(base)), 3)

    def _recent_explored_zones(self) -> tuple[str | None, ...]:
        zones: list[str | None] = []
        for entry in self._state.recent_history(160):
            if entry.kind != "behavior_completed":
                continue
            if entry.metadata.get("behavior") != Behavior.EXPLORE.value:
                continue
            zone = entry.metadata.get("zone")
            if isinstance(zone, str):
                zones.append(zone)
        return tuple(zones)

    @staticmethod
    def _screen_focus_zone(world: WorldView) -> str | None:
        """屏幕热点落在探索区域的哪一格；你离开了桌面就不算。"""

        point = world.screen_focus_point()
        if point is None:
            return None
        screen = world.screen
        return zone_for_point(
            point[0],
            point[1],
            (screen.x, screen.x + screen.width, screen.y, screen.y + screen.height),
        )

    def _ensure_goal(self, moment: datetime, state: InternalState, world: WorldView | None) -> Goal:
        if self._active_goal is not None and self._active_goal.status is GoalStatus.ACTIVE:
            return self._active_goal
        local_hour = self._local_hour(moment, world)
        wish = self._take_wish(state)
        if wish is not None:
            if wish.plan:
                template_key = "custom"
                steps = [
                    PlanStep(title=step_title, behavior=behavior)
                    for behavior, step_title in wish.plan
                ]
            else:
                template = GOAL_TEMPLATES[wish.template]
                template_key = template.key
                steps = [
                    PlanStep(title=step_title, behavior=behavior)
                    for behavior, step_title in template.steps
                ]
            title = wish.title
            description = wish.description
            trace = {"wish": 1.0}
        else:
            recent_templates = tuple(
                goal.template for goal in self.goal_history(limit=8)
            )
            template, trace = choose_goal_template(
                state,
                last_template=self._last_completed_template,
                recent_templates=recent_templates,
                local_hour=local_hour,
                rng=self._rng,
                config=self._config,
            )
            title = goal_title(template, self._rng)
            description = template.description
            template_key = template.key
            steps = [
                PlanStep(title=step_title, behavior=behavior)
                for behavior, step_title in template.steps
            ]
        goal = self._store.create_goal(
            title=title,
            description=description,
            template=template_key,
            source="self",
            priority=(
                round(min(1.0, max(0.0, max(trace.values()))), 4)
                if wish is None
                else 0.78
            ),
            plan=steps,
            created_at=moment,
        )
        self._active_goal = goal
        project_id = wish.project_id if wish is not None else 0
        if project_id > 0:
            self._goal_project_ids[goal.id] = project_id
        self._state.set_goal_context(goal.title, goal.pending_plan)
        self._state.record_event(
            "goal_created",
            f"给自己定了一个小目标：{goal.title}",
            {
                "goal_id": goal.id,
                "template": goal.template,
                "source": goal.source,
                "plan_origin": (
                    "model" if wish is not None and wish.plan else
                    "template_wish" if wish is not None else
                    "local_template"
                ),
                "reason_scores": trace,
                "wish": wish is not None,
                "wish_id": wish.id if wish is not None else None,
                "wish_reason": wish.reason if wish is not None else None,
                "project_id": project_id,
                "steps": [step.title for step in goal.plan],
            },
        )
        logger.info("自主创建目标 #%d：%s", goal.id, goal.title)
        return goal

    def _take_wish(self, state: InternalState) -> GoalWish | None:
        """取出模型留下的小愿望；跳过无法执行或已消费的旧愿望。"""

        if self._wish_provider is None or float(state.energy) < 32.0:
            return None
        consume = optional_store_method(self._store, "consume_goal_wish")
        # 新一批愿望按消费顺序倒序入库；遇到旧的无效记录时消费掉并继续找下一条。
        for _ in range(8):
            try:
                wish = self._wish_provider()
            except Exception:
                logger.exception("读取模型愿望失败；改用本地目标模板")
                return None
            if wish is None:
                return None
            if not isinstance(wish, GoalWish):
                return None
            valid = bool(wish.plan) or wish.template in GOAL_TEMPLATES
            if consume is not None and wish.id > 0:
                try:
                    if not consume(wish.id, self._now()):
                        return None
                except Exception:
                    logger.exception("消费模型愿望失败；本次不采用")
                    return None
            if valid:
                return wish
            logger.warning("跳过无法执行的模型愿望 #%d（模板 %s）", wish.id, wish.template)
        return None

    def _start_active(
        self,
        behavior: Behavior,
        *,
        reason: str,
        label: str | None = None,
        moment: datetime,
        state: InternalState,
        goal: Goal | None,
        world: WorldView | None,
        score: float | None = None,
        components: Mapping[str, float] | None = None,
        alternatives: list[dict[str, Any]] | None = None,
        deliberated_seconds: float = 0.0,
    ) -> ActiveBehavior:
        spec = BEHAVIORS[behavior]
        display_label = label.strip() if isinstance(label, str) and label.strip() else spec.label
        local_hour = self._local_hour(moment, world)
        night = is_night_hour(local_hour, self._config)
        duration = self._duration_for(behavior, state, night=night)
        goal_id: int | None = None
        step_index: int | None = None
        if goal is not None and goal.status is GoalStatus.ACTIVE:
            step = goal.next_step
            if step is not None and step.behavior is behavior:
                goal_id = goal.id
                step_index = goal.next_step_index
        target_x: int | None = None
        target_y: int | None = None
        target_zone: str | None = None
        if (
            behavior in (Behavior.EXPLORE, Behavior.CHECK_USER)
            and world is not None
            and world.can_explore
        ):
            preferences = dict(self._zone_preferences(hour_bucket(local_hour)))
            window_zone = world.foreground_zone()
            if window_zone is not None and not world.user_away(
                self._config.away_after_seconds
            ):
                # 你在用的大窗口在哪个角，它就更容易先去那个角附近待着。
                boost = 0.25 if world.foreground_is_large else 0.12
                preferences[window_zone] = max(
                    -1.0, min(1.0, preferences.get(window_zone, 0.0) + boost)
                )
            for zone in ZONE_NAMES:
                echo = self._echo.for_zone(zone)
                if echo:
                    preferences[zone] = max(
                        -1.0, min(1.0, preferences.get(zone, 0.0) + echo * 0.5)
                    )
            # 屏幕上正有动静的那一角最值得看：把热点区域抬高一点，它会凑过去。
            focus_zone = self._screen_focus_zone(world)
            target_x, target_y, target_zone = choose_exploration_target(
                world,
                recent_zones=self._recent_explored_zones(),
                rng=self._rng,
                preferences=preferences,
                focus_zone=focus_zone,
            )
        active = ActiveBehavior(
            behavior=behavior,
            label=display_label,
            reason=reason,
            goal_id=goal_id,
            step_index=step_index,
            duration_seconds=float(duration),
            remaining_seconds=float(duration),
            start_energy=float(state.energy),
            start_curiosity=float(state.curiosity),
            started_at=moment,
            target_x=target_x,
            target_y=target_y,
            target_zone=target_zone,
        )
        self._active = active
        self._arrived = False
        metadata: dict[str, Any] = {
            "behavior": behavior.value,
            "label": display_label,
            "reason": reason,
            "goal_id": goal_id,
            "step_index": step_index,
            "goal_title": goal.title if goal is not None else None,
            "planned_seconds": round(float(duration), 3),
            "target": (
                {"x": target_x, "y": target_y, "zone": target_zone}
                if target_x is not None and target_y is not None and target_zone is not None
                else None
            ),
        }
        if score is not None:
            metadata["score"] = score
        if components is not None:
            metadata["components"] = {key: round(float(value), 4) for key, value in components.items()}
        if alternatives is not None:
            metadata["alternatives"] = alternatives
        if deliberated_seconds > 0:
            metadata["deliberated_seconds"] = round(float(deliberated_seconds), 3)
        self._state.set_activity(
            spec.activity,
            reason=reason,
            source="autonomy",
            force_record=True,
            metadata=metadata,
        )
        self._store.save_active_behavior(active)
        logger.info(
            "开始自主行为：%s（%s，预计 %.1f 秒）",
            display_label,
            reason,
            duration,
        )
        return active

    def _choose_and_start(
        self, moment: datetime, state: InternalState, world: WorldView | None
    ) -> None:
        goal = self._ensure_goal(moment, state, world)
        next_behavior = None
        step = goal.next_step
        if step is not None:
            next_behavior = step.behavior
        local_hour = self._local_hour(moment, world)
        _night, _away, bucket, _hour_bucket = self._context(moment, world)
        self._echo = self._refresh_echo()
        signal = self._read_user_signal()
        candidates = score_candidates(
            state,
            next_behavior=next_behavior,
            stats=self._stats,
            world=world,
            local_hour=local_hour,
            last_behavior=self._last_behavior,
            recent_event_count=len(self._state.recent_history(30)),
            rng=self._rng,
            config=self._config,
            context_stats=self._context_stats,
            context_bucket=bucket,
            echo=dict(self._echo.behavior_bias),
            intent_bias=self._ledger.bias(),
            user_signal=signal,
            mood=float(state.mood_pressure),
            temperament=(
                self._trait_bias_provider()
                if self._trait_bias_provider is not None
                else None
            ),
            web_search_available=self._web_search_ready(),
        )
        candidates = self._merge_action_ideas(candidates, moment)
        if not candidates or candidates[0].score < self._config.fallback_threshold:
            fallback = (
                Behavior.RECONSIDER
                if self._last_behavior is not Behavior.RECONSIDER
                else Behavior.REST
            )
            reason = (
                "暂时没有足够想做的事，先理一理思绪"
                if fallback is Behavior.RECONSIDER
                else "还是先安静休息一下"
            )
            self._start_active(
                fallback,
                reason=reason,
                moment=moment,
                state=state,
                goal=None,
                world=world,
            )
            return
        chosen = candidates[0]
        goal_step = None
        if next_behavior is chosen.behavior and goal is not None:
            goal_step = goal.next_step
        if (
            goal_step is not None
            and goal is not None
            and goal.status is GoalStatus.ACTIVE
            and self._rng.random() < self._config.hesitation_chance
        ):
            # 迟疑：动手推进目标之前，先在原地停一下、理一理思路，然后再去做。
            self._hesitation_target = chosen.behavior
            self._start_active(
                Behavior.RECONSIDER,
                reason="准备动手前先停一下，整理一下思路",
                moment=moment,
                state=state,
                goal=None,
                world=world,
            )
            return
        # 分差越小越难决定：想得更久，极小时甚至会改主意。
        margin = (
            float(chosen.score) - float(candidates[1].score)
            if len(candidates) > 1
            else float(self._config.deliberation_close_margin)
        )
        hard_to_choose = closeness(margin, self._config.deliberation_close_margin)
        changed_mind = False
        if (
            len(candidates) > 1
            and hard_to_choose > 0.6
            and self._rng.random() < self._config.second_guess_chance
        ):
            runner_up = candidates[1]
            chosen = runner_up
            changed_mind = True
            goal_step = (
                goal.next_step
                if goal is not None and next_behavior is chosen.behavior
                else None
            )
            logger.info("想了半天改主意：改选 %s", BEHAVIORS[chosen.behavior].label)
        alternatives = [
            {
                "behavior": item.behavior.value,
                "label": item.label or BEHAVIORS[item.behavior].label,
                "score": item.score,
                "source": item.source,
            }
            for item in candidates
            if item is not chosen
        ][:5]
        reason = self._reason_for(
            chosen.behavior,
            state,
            world,
            goal,
            goal_step,
            chosen,
            signal,
            changed_mind=changed_mind,
        )
        deliberated = self._deliberation_seconds(hard_to_choose)
        decision = PendingDecision(
            candidate=chosen,
            reason=reason,
            alternatives=alternatives,
            started_at=moment,
            ready_at=moment + timedelta(seconds=deliberated),
            changed_mind=changed_mind,
        )
        if deliberated <= 0:
            # 考虑阶段被关掉时（测试、或用户把延迟调到 0）同一拍就提交，
            # 行为与阶段 13 完全一致，不会让既有断言变慢。
            self._commit_decision(decision, moment, world)
            return
        self._begin_deliberation(decision, moment)

    def _merge_action_ideas(
        self, candidates: tuple[Candidate, ...], moment: datetime
    ) -> tuple[Candidate, ...]:
        """把模型候选合并进本地候选：同一行为只保留一个，并加有界“念头”分。"""

        if self._action_idea_provider is None:
            return candidates
        try:
            raw = self._action_idea_provider()
        except Exception:
            logger.exception("读取行动念头失败；本次只用本地候选")
            return candidates
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            return candidates
        by_behavior = {candidate.behavior: candidate for candidate in candidates}
        best: dict[Behavior, ActionIdea] = {}
        for item in raw:
            if not isinstance(item, ActionIdea) or item.behavior not in by_behavior:
                continue
            if item.behavior not in best or item.confidence > best[item.behavior].confidence:
                best[item.behavior] = item
        if not best:
            return candidates
        merged: list[Candidate] = []
        for candidate in candidates:
            idea = best.get(candidate.behavior)
            if idea is None:
                merged.append(candidate)
                continue
            bonus = round(0.06 + 0.10 * max(0.0, min(1.0, idea.confidence)), 4)
            components = dict(candidate.components)
            components["idea"] = bonus
            components["total"] = round(candidate.score + bonus, 4)
            merged.append(
                Candidate(
                    behavior=candidate.behavior,
                    score=round(candidate.score + bonus, 4),
                    components=components,
                    label=idea.label,
                    reason=idea.reason,
                    source="llm",
                )
            )
        merged.sort(
            key=lambda item: (-item.score, NORMAL_BEHAVIORS.index(item.behavior))
        )
        return tuple(merged)

    def _deliberation_seconds(self, hard_to_choose: float) -> float:
        """按"难分程度"给出考虑时长；非正数表示不进入考虑阶段。"""

        config = self._config
        base = float(config.deliberation_base_seconds)
        extra = float(config.deliberation_extra_seconds)
        if base <= 0 and extra <= 0:
            return 0.0
        seconds = base + extra * max(0.0, min(1.0, float(hard_to_choose)))
        if seconds > 1.0:
            # 想多久也不必精确到毫秒，加一点抖动避免节拍感。
            seconds += self._rng.uniform(-0.2, 0.2)
        return max(0.0, round(seconds, 3))

    def _begin_deliberation(self, decision: PendingDecision, moment: datetime) -> None:
        """进入考虑态：只把显示切到"思考"，不创建行为、不写 active_behavior。"""

        self._pending = decision
        spec = BEHAVIORS[decision.candidate.behavior]
        display_label = decision.candidate.label or spec.label
        seconds = decision.elapsed_seconds(moment) + max(
            0.0, (decision.ready_at - moment).total_seconds()
        )
        try:
            self._state.set_activity(
                Activity.THINK,
                reason=f"在想：要不要{display_label}",
                source="autonomy",
                record_kind=None,
                metadata={
                    "deliberating": True,
                    "behavior": decision.candidate.behavior.value,
                    "label": display_label,
                    "score": decision.candidate.score,
                    "planned_seconds": round(seconds, 3),
                    "changed_mind": decision.changed_mind,
                },
            )
            self._state.record_event(
                "deliberation_started",
                f"正在考虑：要不要{display_label}",
                {
                    "behavior": decision.candidate.behavior.value,
                    "label": display_label,
                    "score": decision.candidate.score,
                    "components": {
                        key: round(float(value), 4)
                        for key, value in decision.candidate.components.items()
                    },
                    "alternatives": decision.alternatives,
                    "planned_seconds": round(seconds, 3),
                    "changed_mind": decision.changed_mind,
                },
            )
        except Exception:
            logger.exception("进入考虑态时更新状态失败；仍按原计划继续")

    def _commit_pending(self, moment: datetime, world: WorldView | None) -> None:
        decision = self._pending
        self._pending = None
        if decision is None:
            return
        self._commit_decision(decision, moment, world)

    def _commit_decision(
        self, decision: PendingDecision, moment: datetime, world: WorldView | None
    ) -> None:
        """把想了半天的结论真正做出来。"""

        self._pending = None
        deliberated = decision.elapsed_seconds(moment)
        self._start_active(
            decision.candidate.behavior,
            reason=decision.reason,
            label=decision.candidate.label,
            moment=moment,
            state=self._state.current,
            goal=self._active_goal,
            world=world,
            score=decision.candidate.score,
            components=decision.candidate.components,
            alternatives=decision.alternatives,
            deliberated_seconds=deliberated,
        )
        if (
            decision.candidate.source == "llm"
            and decision.candidate.label
            and self._action_idea_used is not None
        ):
            try:
                self._action_idea_used(decision.candidate.label)
            except Exception:
                logger.exception("标记行动念头已使用失败；不影响正在做的事")
        if decision.candidate.behavior is Behavior.CHECK_USER:
            self._ledger.note_care(moment)
        self._ledger.mark_attempted(decision.candidate.behavior, moment)

    def _reason_for(
        self,
        behavior: Behavior,
        state: InternalState,
        world: WorldView | None,
        goal: Goal | None,
        goal_step: PlanStep | None,
        candidate: Candidate | None = None,
        signal: UserSignal | None = None,
        *,
        changed_mind: bool = False,
    ) -> str:
        """用真实的评分组件拼理由，让"它说的"和"它算的"是同一件事。

        顺序：先列最强的两个驱动原因，再落到具体动作；改主意时把过程也说出来。
        """

        if candidate is not None and candidate.reason:
            prefix = "想了半天，还是换了主意：" if changed_mind else ""
            return prefix + candidate.reason
        if goal is not None and goal_step is not None:
            return f"推进目标「{goal.title}」：{goal_step.title}"
        drivers = self._reason_drivers(behavior, state, world, candidate, signal)
        action = ACTION_PHRASES.get(behavior, "跟随当下的需要")
        parts: list[str] = []
        if changed_mind:
            parts.append("想了半天，还是换个主意")
        parts.extend(drivers[:2])
        parts.append(action)
        return "，".join(parts)

    def _reason_drivers(
        self,
        behavior: Behavior,
        state: InternalState,
        world: WorldView | None,
        candidate: Candidate | None,
        signal: UserSignal | None,
    ) -> list[str]:
        """挑出这次决策里权重最大的几条原因，最多返回两条。"""

        weighted: list[tuple[float, str]] = []
        components = candidate.components if candidate is not None else {}
        if signal is not None and float(components.get("user", 0.0)) > 0.12:
            weighted.append(
                (
                    float(components.get("user", 0.0)),
                    f"你{signal.label}已经 {minutes_phrase(signal.focused_minutes)}了",
                )
            )
        if float(components.get("intent", 0.0)) > 0.10:
            weighted.append((float(components["intent"]), "刚才那件事还没做完"))
        if float(components.get("learned", 0.0)) > 0.06:
            weighted.append((float(components["learned"]), "以前这么做感觉还不错"))
        if float(components.get("context", 0.0)) > 0.06:
            weighted.append((float(components["context"]), "这个时段这么做挺合适"))
        if float(components.get("echo", 0.0)) > 0.06:
            weighted.append((float(components["echo"]), "想起之前的事"))
        mood_part = float(components.get("mood", 0.0))
        if mood_part > 0.035:
            mood_text = (
                "今天心情不错，想多做点事"
                if float(state.mood_pressure) > 0.0
                else "有点提不起劲，想先缓一缓"
            )
            weighted.append((mood_part, mood_text))
        temperament_part = float(components.get("temperament", 0.0))
        if temperament_part > 0.035:
            weighted.append((temperament_part, "按我一贯的性子，更想这样做"))
        # 状态类原因是"自己的感觉"，没有对应组件也要说得出来。
        if state.energy < 35.0:
            weighted.append((0.9, "有点累"))
        elif state.energy < 55.0 and behavior is not Behavior.EXPLORE:
            weighted.append((0.3, "没什么劲"))
        if is_night_hour(self._context_hour(world), self._config):
            weighted.append((0.5, "天也黑了"))
        if float(state.curiosity) >= 70.0 and behavior in (
            Behavior.EXPLORE,
            Behavior.OBSERVE,
            Behavior.STUDY,
            Behavior.CREATE,
        ):
            weighted.append((0.6, "好奇心上来了"))
        if float(state.social) >= 70.0:
            weighted.append((0.4, "有点想有人陪"))
        weighted.sort(key=lambda item: -item[0])
        return [text for _weight, text in weighted]

    def _context_hour(self, world: WorldView | None) -> int:
        return self._local_hour(self._now(), world)

    # ------------------------------------------------------------------ 念头（意图）

    def _intent_bias(self) -> dict[str, float]:
        """兼容旧调用：念头偏置已由 ``IntentLedger`` 计算。"""

        return self._ledger.bias()

    def _read_user_signal(self) -> UserSignal | None:
        """读取用户活动信号；任何异常都当作"没有这个信号"。"""

        if self._user_signal is None:
            return None
        try:
            signal = self._user_signal()
        except Exception:
            logger.exception("读取用户活动信号失败；本拍按没有信号处理")
            return None
        return signal if isinstance(signal, UserSignal) else None

    def _start_forced(
        self,
        behavior: Behavior,
        reason: str,
        moment: datetime,
        world: WorldView | None,
    ) -> None:
        self._start_active(
            behavior,
            reason=reason,
            moment=moment,
            state=self._state.current,
            goal=None,
            world=world,
        )

    def _finish_active(self, moment: datetime) -> str | None:
        """一次自主行为收尾：推进目标、结算回报、写入学习、记账事件。"""

        active = self._active
        if active is None:
            return None
        spec = BEHAVIORS[active.behavior]
        state = self._state.current
        # 小概率"没做成"：目标不推进、回报为负。有成败，个体才不像定时动画。
        misstep = self._rng.random() < self._config.misstep_chance
        if misstep:
            logger.info("自主行为没做成：%s", spec.label)
        advance = self._advance_goal(active, moment, misstep=misstep)
        reward = self._reward_for(active, state, misstep=misstep, advance=advance)
        self._settle_needs(active, misstep=misstep, advance=advance)
        night, away = self._last_context
        bucket = context_bucket(night=night, user_away=away)
        stat = self._learn_from(active, moment, misstep=misstep, reward=reward, bucket=bucket)
        self._record_finish_event(
            active,
            spec,
            misstep=misstep,
            reward=reward,
            advance=advance,
            stat=stat,
            bucket=bucket,
        )
        self._active = None
        self._store.save_active_behavior(None)
        if not misstep:
            # 做成了：把惦记着这件事的念头划掉（没做成则继续惦记，下次再试）。
            self._ledger.satisfy(active.behavior, moment)
        goal_abandoned = self._maybe_abandon_goal(active, moment) if misstep else False
        self._last_outcome = {
            "behavior": active.behavior.value,
            "label": spec.label,
            "misstep": misstep,
            "goal_abandoned": goal_abandoned,
            "goal_completed": advance.completed,
            "reward": reward,
        }
        logger.info(
            "%s自主行为：%s，回报 %.3f，累计平均 %.3f，修正 %+.3f",
            "没做成" if misstep else "完成",
            spec.label,
            reward,
            stat.avg_reward,
            stat.bias,
        )
        return advance.completed_title

    def _advance_goal(
        self, active: ActiveBehavior, moment: datetime, *, misstep: bool
    ) -> _GoalAdvance:
        """这一步是否算当前目标的进度；没做成时目标原地不动。"""

        if misstep:
            return _GoalAdvance()
        goal = self._active_goal
        if (
            goal is None
            or goal.status is not GoalStatus.ACTIVE
            or active.goal_id != goal.id
            or active.step_index is None
            or goal.next_step_index != active.step_index
        ):
            if active.goal_id is not None:
                logger.warning("忽略与当前目标不一致的步骤完成回报：%s", active.behavior.value)
            return _GoalAdvance()
        updated_goal = goal.complete_step(active.step_index, moment)
        self._store.save_goal(updated_goal)
        if updated_goal.status is GoalStatus.COMPLETED:
            self._active_goal = None
            self._last_completed_template = updated_goal.template
            project_id = self._goal_project_ids.pop(updated_goal.id, 0)
            if project_id <= 0:
                project_id = self._lookup_goal_project(updated_goal.id)
            self._state.set_goal_context(None, ())
            self._state.record_event(
                "goal_completed",
                f"完成了目标：{updated_goal.title}",
                {
                    "goal_id": updated_goal.id,
                    "template": updated_goal.template,
                    "project_id": project_id,
                    "steps": [step.title for step in updated_goal.plan],
                },
            )
            logger.info("目标 #%d 完成：%s", updated_goal.id, updated_goal.title)
            return _GoalAdvance(
                advanced=True,
                completed=True,
                progress=1.0,
                completed_title=updated_goal.title,
            )
        self._active_goal = updated_goal
        self._state.set_goal_context(updated_goal.title, updated_goal.pending_plan)
        self._state.record_event(
            "goal_progress",
            f"目标「{updated_goal.title}」完成一步：{updated_goal.plan[active.step_index].title}",
            {
                "goal_id": updated_goal.id,
                "completed_step_index": active.step_index,
                "progress": round(updated_goal.progress, 4),
                "pending": list(updated_goal.pending_plan),
            },
        )
        return _GoalAdvance(advanced=True, progress=updated_goal.progress)

    def _lookup_goal_project(self, goal_id: int) -> int:
        """重启后从目标创建事件恢复 project_id，不新增 goals 表列。"""

        loader = getattr(self._state, "recent_events_by_kinds", None)
        if not callable(loader):
            return 0
        try:
            events = tuple(loader(("goal_created",), limit=500))
        except Exception:
            logger.exception("读取目标创建事件失败；本次不推进长期项目")
            return 0
        for entry in reversed(events):
            metadata = getattr(entry, "metadata", {})
            if metadata.get("goal_id") != goal_id:
                continue
            raw = metadata.get("project_id")
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                return raw
        return 0

    def _reward_for(
        self,
        active: ActiveBehavior,
        state: InternalState,
        *,
        misstep: bool,
        advance: _GoalAdvance,
    ) -> float:
        """回报 = 行为本身的基础值 + 目标进度加成；没做成时用负回报。"""

        if misstep:
            base = self._config.misstep_reward
        elif active.behavior is Behavior.SLEEP:
            base = min(0.7, max(0.0, (state.energy - active.start_energy) / 6.0))
        else:
            base = BASE_REWARDS[active.behavior]
        reward = base + (0.32 if advance.advanced else 0.0) + (0.20 if advance.completed else 0.0)
        return round(min(1.0, max(-1.0, reward)), 4)

    def _settle_needs(
        self, active: ActiveBehavior, *, misstep: bool, advance: _GoalAdvance
    ) -> None:
        """把这次行为的得失写回四种需要（好奇、兴趣、社交、注意力）与情绪惯性。"""

        pressure = float(self._state.current.mood_pressure)
        # 情绪按 15% 衰减回中位，再由这次的结果推一把：好事留得久，挫败压得沉。
        mood_delta = -0.15 * pressure
        if misstep:
            mood_delta -= 0.18
        elif advance.completed:
            mood_delta += 0.25
        elif advance.advanced:
            mood_delta += 0.10
        if self._last_watched:
            mood_delta += 0.08
        deltas = {} if misstep else INTEREST_GAINS.get(active.behavior, {})
        curiosity_delta = (
            0.0
            if active.behavior is Behavior.SLEEP
            else CURIOSITY_SATISFACTION.get(active.behavior, 0.0)
        )
        if misstep:
            curiosity_delta *= 0.5
        social_delta = SOCIAL_DELTAS.get(active.behavior, 0.0)
        focus_delta = FOCUS_DELTAS.get(active.behavior, 0.0)
        if self._last_watched:
            social_delta -= WATCHED_SOCIAL_RELIEF
        if misstep:
            social_delta += 0.4
            focus_delta -= 1.0
        # 满足感由状态服务自己写回快照并落库，这里只发一次调整，不再接返回值。
        self._state.apply_experience(
            curiosity_delta=curiosity_delta,
            interest_deltas=deltas,
            social_delta=social_delta,
            focus_delta=focus_delta,
            mood_delta=mood_delta,
        )

    def _learn_from(
        self,
        active: ActiveBehavior,
        moment: datetime,
        *,
        misstep: bool,
        reward: float,
        bucket: str,
    ) -> BehaviorStat:
        """一套结算写三份统计：行为整体、行为×情境、探索到的区域偏好。"""

        rate = self._config.learning_rate
        stat = (
            self._stats.get(active.behavior) or BehaviorStat(behavior=active.behavior)
        ).with_outcome(completed=not misstep, reward=reward, now=moment, learning_rate=rate)
        self._stats[active.behavior] = stat
        self._store.save_behavior_stat(stat)
        context_stat = (
            self._context_stats.get((active.behavior, bucket))
            or BehaviorContextStat(behavior=active.behavior, bucket=bucket)
        ).with_outcome(completed=not misstep, reward=reward, now=moment, learning_rate=rate)
        self._context_stats[(active.behavior, bucket)] = context_stat
        self._store.save_behavior_context_stat(context_stat)
        if active.behavior is Behavior.EXPLORE and active.target_zone is not None:
            zone_key = (active.target_zone, hour_bucket(self._local_hour(moment, None)))
            preference = (
                self._zone_prefs.get(zone_key)
                or ZonePreference(zone=zone_key[0], hour_bucket=zone_key[1])
            ).with_visit(reward=reward, now=moment, learning_rate=rate)
            self._zone_prefs[zone_key] = preference
            self._store.save_zone_preference(preference)
        self._last_behavior = active.behavior
        return stat

    def _record_finish_event(
        self,
        active: ActiveBehavior,
        spec: BehaviorSpec,
        *,
        misstep: bool,
        reward: float,
        advance: _GoalAdvance,
        stat: BehaviorStat,
        bucket: str,
    ) -> None:
        """收尾事件是观察窗与理由表格的数据源，字段保持扁平、可直接展示。"""

        self._state.record_event(
            "behavior_misstep" if misstep else "behavior_completed",
            (
                f"这次没做成：{spec.label}（待了 {active.duration_seconds:.1f} 秒）"
                if misstep
                else f"完成行为：{spec.label}（用时 {active.duration_seconds:.1f} 秒）"
            ),
            {
                "behavior": active.behavior.value,
                "label": spec.label,
                "reason": active.reason,
                "duration_seconds": round(active.duration_seconds, 3),
                "goal_id": active.goal_id,
                "step_index": active.step_index,
                "zone": active.target_zone,
                "goal_advanced": advance.advanced,
                "goal_completed": advance.completed,
                "goal_progress": round(advance.progress, 4),
                "reward": reward,
                "learned_bias": stat.bias,
                "misstep": misstep,
                "context_bucket": bucket,
            },
        )
    def _maybe_abandon_goal(self, active: ActiveBehavior, moment: datetime) -> bool:
        """同一目标连续没做成太多次时，主动放一放——这是"有自己的判断"的关键一环。"""

        goal = self._active_goal
        if goal is None or goal.status is not GoalStatus.ACTIVE or active.goal_id != goal.id:
            return False
        failures = 0
        for entry in self._state.recent_history(200):
            kind = entry.kind
            if kind == "behavior_misstep" and entry.metadata.get("goal_id") == goal.id:
                failures += 1
            elif kind in {"behavior_completed", "goal_progress", "goal_completed"} and (
                entry.metadata.get("goal_id") == goal.id
            ):
                break
        if failures < self._config.goal_failure_limit:
            return False
        abandoned = goal.abandon(moment)
        self._store.save_goal(abandoned)
        self._active_goal = None
        self._state.set_goal_context(None, ())
        self._state.record_event(
            "goal_abandoned",
            f"先把目标放一放：{goal.title}",
            {
                "goal_id": goal.id,
                "template": goal.template,
                "failures": failures,
                "source": goal.source,
            },
        )
        logger.info("目标 #%d 暂时放弃：连续 %d 次没做成", goal.id, failures)
        return True

    def tick(
        self,
        *,
        world: WorldView | None = None,
        paused: bool = False,
        now: datetime | None = None,
    ) -> InternalState:
        """推进一次自主循环。

        运行中每次心跳调用。暂停时保留未完成行为的剩余时间并清空时间锚点，
        恢复后的第一拍不会把暂停期间算进行为时长。
        """

        if not self._started:
            raise RuntimeError("自主引擎尚未启动")
        moment = self._now(now)
        state = self._state.tick(moment)
        if paused:
            self._last_tick_at = None
            return self._state.current
        if self._last_tick_at is None:
            elapsed = 0.0
        else:
            elapsed = max(0.0, (moment - self._last_tick_at).total_seconds())
            elapsed = min(elapsed, self._config.max_elapsed_seconds)
        self._last_tick_at = moment
        night, away, _bucket, _hour = self._context(moment, world)
        self._last_context = (night, away)
        self._last_watched = world is not None and world.foreground_kind == "pet"

        if self._active is not None and elapsed > 0:
            remaining = max(0.0, self._active.remaining_seconds - elapsed)
            self._active = replace(self._active, remaining_seconds=remaining)
            if self._active.remaining_seconds <= 1e-9:
                completed_title = self._finish_active(moment)
                if completed_title is not None:
                    self._start_forced(
                        Behavior.CELEBRATE,
                        f"完成了目标「{completed_title}」，开心一下",
                        moment,
                        world,
                    )
                    return self._state.current
        # 念头先过期清理，再决定要不要因为"你在忙"而冒出一个新念头。
        self._ledger.prune(moment)
        self._ledger.raise_care(moment, self._read_user_signal())

        if self._active is None and self._hesitation_target is not None:
            pending = self._hesitation_target
            self._hesitation_target = None
            if pending in BEHAVIORS:
                self._start_active(
                    pending,
                    reason="想清楚了，还是去试试",
                    moment=moment,
                    state=self._state.current,
                    goal=self._active_goal,
                    world=world,
                )
                return self._state.current
        if self._active is None:
            if self._pending is not None:
                # 还在想：不提交行为，等想够时间再说。这一拍什么都不做才是对的。
                if moment < self._pending.ready_at:
                    return self._state.current
                self._commit_pending(moment, world)
                return self._state.current
            self._choose_and_start(moment, self._state.current, world)
        return self._state.current

    def interrupt_active(self, reason: str, *, now: datetime | None = None) -> bool:
        """用户手动预览、拖动或关闭自主时中断当前行为，并留下温和的负反馈。"""

        if not self._started or self._active is None:
            return False
        moment = self._now(now)
        active = self._active
        spec = BEHAVIORS[active.behavior]
        self._active = None
        self._pending = None
        self._last_tick_at = None
        self._hesitation_target = None
        self._arrived = False
        stat = self._stats.get(active.behavior) or BehaviorStat(behavior=active.behavior)
        stat = stat.with_outcome(
            completed=False,
            reward=self._config.interrupt_reward,
            now=moment,
            learning_rate=self._config.learning_rate,
        )
        self._stats[active.behavior] = stat
        self._store.save_behavior_stat(stat)
        self._store.save_active_behavior(None)
        self._last_behavior = active.behavior
        try:
            self._state.apply_experience(focus_delta=-INTERRUPT_FOCUS_PENALTY)
        except Exception:
            logger.exception("打断后的注意力结算失败；不影响其他状态")
        self._state.record_event(
            "behavior_interrupted",
            f"自主行为被打断：{spec.label}（{reason}）",
            {
                "behavior": active.behavior.value,
                "label": spec.label,
                "elapsed_seconds": round(active.elapsed_seconds, 3),
                "reason": reason,
                "reward": self._config.interrupt_reward,
                "learned_bias": stat.bias,
                "goal_id": active.goal_id,
            },
        )
        logger.info("自主行为被打断：%s（%s）", spec.label, reason)
        if active.behavior in INTENT_WORTHY:
            # 被打断不等于忘掉：先记成"没做完"，过一会儿它自己会想起来。
            self._ledger.create(
                IntentKind.FINISH_BEHAVIOR,
                active.behavior,
                f"刚才在{spec.label}，还没做完",
                0.5 if active.goal_id is None else 0.7,
                moment,
                zone=active.target_zone,
            )
        return True

    def mark_arrived(self) -> bool:
        """走到目标点后把显示活动从"走动"换成"张望"，避免原地踏步两分钟。

        只改显示用的活动，不改变行为的类型、剩余时间或目标进度；重复调用无副作用。
        """

        active = self._active
        if active is None or active.target_x is None or self._arrived:
            return False
        self._arrived = True
        spec = BEHAVIORS[active.behavior]
        if self._state.current.activity is not spec.activity:
            return False
        arrived_reason = (
            "走过来了，看看你在忙什么"
            if active.behavior is Behavior.CHECK_USER
            else f"到了{active.target_zone or '目的地'}，四处看看"
        )
        self._state.set_activity(
            Activity.THINK,
            reason=arrived_reason,
            source="autonomy",
            # 到达只是把“走动”换成“张望”，不是开始了一个新行为；否则决策历史里会多出一条
            # 没有评分分项、会和真正的 explore 开始混在一起的 started 事件。
            record_kind=None,
            metadata={
                "behavior": active.behavior.value,
                "label": BEHAVIORS[active.behavior].label,
                "arrived": True,
                "zone": active.target_zone,
            },
        )
        return True

    def flush(self) -> None:
        if self._started:
            self._store.save_active_behavior(self._active)

    def resume_after_pause(self) -> None:
        """恢复自主后重建时间锚点，避免把手动预览或暂停的时长算进行为。"""

        self._last_tick_at = None

    def prepare_shutdown(self) -> None:
        """退出前保存剩余行为时间；下次启动从这里继续，不扣掉关闭期间的时间。"""

        self.flush()
