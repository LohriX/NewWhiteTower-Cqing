"""内心生活：把本机事实变成它自己的念头。

这一层解决的是"看起来像活物"里最难的一层。以前它也会说话，但句子来自
``lines.py`` 的随机模板：不管今天做过什么、惦记什么、你在忙什么，抽到的都是
同一批台词。这里换一种做法——每条念头都由一个明确的事实触发：

- 精力低、好奇心高、社交需要高；
- 今天同一个行为重复了四次以上（对自己重复的觉察）；
- 有没做完的念头、目标卡在最后一步；
- 你写了很久代码、你离开了很久、你还没回它刚才那句话；
- 它自己学出来的、做得顺的行为。

边界（与项目其它层一致）：

- 纯本地、0 token：不调用模型、不截图、不读键鼠、不写用户数据；
- 有间隔（默认 4–10 分钟）、每小时 3 条、每日 8 条上限；
- 暂停、隐藏、拖动、用户刚点过"等会儿"时全部静默；
- 每次真的说出口都落一条 ``inner_thought`` 事件：重启后不会立刻重复，
  自我连续性快照与观察窗也能看到它"刚才在心里想什么"。

它只描述处境，不宣称有意识——这既是产品边界，也避免把模板句包装成"人格"。
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum

from project_pet.application.narrative import local_day_bounds
from project_pet.application.user_portrait import UserPortrait
from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.models import Behavior
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import ActivityLogEntry, InternalState
from project_pet.environment.world import WorldView
from project_pet.presentation.lines import (
    INNER_LINES,
    INNER_QUESTIONS,
    INNER_RECALL_LINES,
    SOCIAL_BID_ACTIONS,
)
from project_pet.state.service import PetStateService
from project_pet.text import clip_text

logger = logging.getLogger(__name__)


class ThoughtTone(StrEnum):
    """念头的语气：自言自语、注意到外部、对自己状态的觉察。"""

    MURMUR = "murmur"
    NOTICE = "notice"
    SELF_CHECK = "self_check"


@dataclass(frozen=True)
class Thought:
    """一条准备说出口的念头；``rule`` 只用于去重与观察窗排查。"""

    text: str
    tone: ThoughtTone
    rule: str
    seconds: float = 4.6
    # 有些念头适合顺手给两个按钮（"聊两句 / 有点忙"），让用户不用打开聊天窗就能回应；
    # 其余念头保持纯自言自语，不索取回复。
    actions: tuple[tuple[str, str], ...] = ()
    # 非空表示这是一句"问用户"的话；说出口后会落 inner_question，等回答对上。
    question_key: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("念头不能为空")
        if not isinstance(self.tone, ThoughtTone):
            raise TypeError("tone 必须是 ThoughtTone")
        if not isinstance(self.rule, str) or not self.rule.strip():
            raise ValueError("rule 不能为空")
        if not 1.0 <= float(self.seconds) <= 12.0:
            raise ValueError("seconds 必须在 1 到 12 秒之间")
        if len(self.actions) > 3:
            raise ValueError("想法最多带 3 个按钮")
        for item in self.actions:
            if not isinstance(item, tuple) or len(item) != 2 or not all(
                isinstance(part, str) and part.strip() for part in item
            ):
                raise ValueError("按钮必须是 (键, 文案) 二元组")
        if self.question_key is not None and (
            not isinstance(self.question_key, str) or not self.question_key.strip()
        ):
            raise ValueError("question_key 必须是非空字符串或 None")


@dataclass(frozen=True)
class _Scene:
    """一次"想一想"能看到的全部事实；规则只读这里，不再各自去查库。"""

    moment: datetime
    state: InternalState
    behavior_key: str | None
    pending: bool
    goal_title: str | None
    goal_progress: float | None
    unfinished: tuple[tuple[str, int], ...]
    behaviors_today: tuple[tuple[str, str, int], ...]
    today_total: int
    learned_label: str | None
    user_phrase: str | None
    user_away: bool
    away_minutes: float
    unanswered_bid_minutes: float | None
    recent_user_line: str | None
    recent_texts: tuple[str, ...]
    last_key_at: Mapping[str, datetime]
    # 后台观察攒出来的画像；没有活动感知时是 None。
    portrait: UserPortrait | None = None

    @property
    def hour(self) -> int:
        return self.moment.astimezone().hour


@dataclass(frozen=True)
class _Rule:
    """一条念头规则：满足条件时给出一句话，否则返回 ``None``。"""

    key: str
    tone: ThoughtTone
    weight: float
    build: Callable[[_Scene, random.Random], str | None]
    away_ok: bool = True
    invites_reply: bool = False
    # 非空表示这条规则在问用户；值用于把回答对上号。
    question_key: str | None = None
    # 某些规则不该按全局 90 分钟节奏重复（比如"记得你上次说"）。
    cooldown_minutes: float | None = None


def _say(rng: random.Random, key: str, **values: object) -> str:
    """从文案表里取一条并填入本机事实；占位符只允许调用方给出的这几个。"""

    template = rng.choice(INNER_LINES[key])
    return template.format(**values)


def _ask(rng: random.Random, key: str, **values: object) -> str:
    template = rng.choice(INNER_QUESTIONS[key])
    return template.format(**values)


def _behavior_label(key: str) -> str | None:
    try:
        return BEHAVIORS[Behavior(key)].label
    except (ValueError, KeyError):
        return None


def _most_repeated(scene: _Scene) -> tuple[str, str, int] | None:
    for key, label, count in scene.behaviors_today:
        if count >= 4:
            return key, label, count
    return None


def _unfinished_first(scene: _Scene) -> tuple[str, int] | None:
    for label, attempts in scene.unfinished:
        if attempts <= 0:
            return label, attempts
    return None


def _build_tired(scene: _Scene, rng: random.Random) -> str | None:
    if scene.state.energy >= 32.0:
        return None
    return _say(rng, "tired")


def _build_restless(scene: _Scene, rng: random.Random) -> str | None:
    if scene.state.curiosity < 76.0:
        return None
    return _say(rng, "restless")


def _build_lonely(scene: _Scene, rng: random.Random) -> str | None:
    if scene.user_away or scene.state.social < 70.0:
        return None
    return _say(rng, "lonely")


def _build_repetition(scene: _Scene, rng: random.Random) -> str | None:
    repeated = _most_repeated(scene)
    if repeated is None:
        return None
    _key, label, count = repeated
    return _say(rng, "repetition", label=label, count=count)


def _build_unfinished(scene: _Scene, rng: random.Random) -> str | None:
    item = _unfinished_first(scene)
    if item is None:
        return None
    label, _attempts = item
    return _say(rng, "unfinished", label=clip_text(label, 16))


def _build_goal(scene: _Scene, rng: random.Random) -> str | None:
    if scene.goal_title is None or scene.goal_progress is None:
        return None
    if scene.goal_progress >= 1.0:
        return None
    return _say(rng, "goal", title=clip_text(scene.goal_title, 18))


def _build_late(scene: _Scene, rng: random.Random) -> str | None:
    if 6 <= scene.hour < 23:
        return None
    return _say(rng, "late")


def _build_user_busy(scene: _Scene, rng: random.Random) -> str | None:
    if scene.user_phrase is None or scene.user_away:
        return None
    head = scene.user_phrase.split("，", 1)[0].strip()
    if not head:
        return None
    return _say(rng, "user_busy", activity=clip_text(head, 18))


def _build_absence(scene: _Scene, rng: random.Random) -> str | None:
    if not scene.user_away or scene.away_minutes < 8.0:
        return None
    return _say(rng, "absence", minutes=int(scene.away_minutes))


def _build_learned(scene: _Scene, rng: random.Random) -> str | None:
    if scene.learned_label is None:
        return None
    return _say(rng, "learned", label=scene.learned_label)


def _build_unanswered_bid(scene: _Scene, rng: random.Random) -> str | None:
    if scene.unanswered_bid_minutes is None or scene.unanswered_bid_minutes < 12.0:
        return None
    if scene.user_away:
        return None
    return _say(rng, "unanswered_bid")


def _build_chat_echo(scene: _Scene, rng: random.Random) -> str | None:
    """用户刚说完的话，它还在心里过——只引用最近一小时、够长的一句。"""

    line = scene.recent_user_line
    if line is None or len(line.strip()) < 6:
        return None
    return _say(rng, "chat_echo", topic=clip_text(line, 22))


def _build_morning(scene: _Scene, rng: random.Random) -> str | None:
    if not 6 <= scene.hour < 9 or scene.state.energy < 55.0:
        return None
    return _say(rng, "morning")


def _build_idle(scene: _Scene, rng: random.Random) -> str | None:
    if scene.behavior_key is not None or scene.pending or scene.today_total > 0:
        return None
    return _say(rng, "idle")


def _build_self_check(scene: _Scene, rng: random.Random) -> str | None:
    if scene.today_total < 8:
        return None
    return _say(rng, "self_check")


def _build_ask_top_app(scene: _Scene, rng: random.Random) -> str | None:
    """在后台注意到你最常待的应用，然后自然问一句；不是问卷。"""

    portrait = scene.portrait
    if portrait is None or scene.user_away:
        return None
    if portrait.top_app_minutes < 120.0 or not portrait.top_app:
        return None
    if not portrait.can_ask("top_app"):
        return None
    return _ask(rng, "top_app", app=clip_text(portrait.top_app, 18))


def _build_ask_late_night(scene: _Scene, rng: random.Random) -> str | None:
    portrait = scene.portrait
    if portrait is None or scene.user_away:
        return None
    if portrait.late_night_days < 2 or not portrait.can_ask("late_night"):
        return None
    return _ask(rng, "late_night")


def _build_ask_topic(scene: _Scene, rng: random.Random) -> str | None:
    portrait = scene.portrait
    if portrait is None or scene.user_away:
        return None
    if portrait.frequent_topic is None or portrait.frequent_topic_count < 2:
        return None
    if not portrait.can_ask(f"topic:{portrait.frequent_topic}"):
        return None
    return _ask(rng, "topic", topic=clip_text(portrait.frequent_topic, 18))


def _build_recall_answer(scene: _Scene, rng: random.Random) -> str | None:
    """记得你上次回答过什么；只在一周内、且不是刚说完时提。"""

    portrait = scene.portrait
    if portrait is None or not portrait.last_answer or portrait.last_answer_at is None:
        return None
    if scene.moment - portrait.last_answer_at > timedelta(days=7):
        return None
    template = rng.choice(INNER_RECALL_LINES)
    return template.format(answer=clip_text(portrait.last_answer, 22))


# 规则表：新增一种"念头"只需要加一行；权重决定它出现的相对频率。
THOUGHT_RULES: tuple[_Rule, ...] = (
    _Rule("tired", ThoughtTone.SELF_CHECK, 1.0, _build_tired),
    _Rule("restless", ThoughtTone.MURMUR, 0.7, _build_restless),
    _Rule("lonely", ThoughtTone.MURMUR, 1.0, _build_lonely, away_ok=False, invites_reply=True),
    _Rule("repetition", ThoughtTone.SELF_CHECK, 1.3, _build_repetition),
    _Rule("unfinished", ThoughtTone.MURMUR, 1.1, _build_unfinished),
    _Rule("goal", ThoughtTone.MURMUR, 0.8, _build_goal),
    _Rule("late", ThoughtTone.NOTICE, 0.9, _build_late, away_ok=False),
    _Rule("user_busy", ThoughtTone.NOTICE, 0.7, _build_user_busy, away_ok=False),
    _Rule("absence", ThoughtTone.NOTICE, 1.0, _build_absence),
    _Rule("learned", ThoughtTone.SELF_CHECK, 0.6, _build_learned),
    _Rule("unanswered_bid", ThoughtTone.MURMUR, 1.2, _build_unanswered_bid, away_ok=False),
    _Rule("chat_echo", ThoughtTone.MURMUR, 0.9, _build_chat_echo, away_ok=False),
    _Rule("morning", ThoughtTone.NOTICE, 0.4, _build_morning, away_ok=False),
    _Rule("idle", ThoughtTone.SELF_CHECK, 0.5, _build_idle, invites_reply=True),
    _Rule("self_check", ThoughtTone.SELF_CHECK, 0.5, _build_self_check),
    _Rule(
        "ask_top_app",
        ThoughtTone.NOTICE,
        0.8,
        _build_ask_top_app,
        away_ok=False,
        question_key="top_app",
        cooldown_minutes=180.0,
    ),
    _Rule(
        "ask_late_night",
        ThoughtTone.NOTICE,
        0.6,
        _build_ask_late_night,
        away_ok=False,
        question_key="late_night",
        cooldown_minutes=240.0,
    ),
    _Rule(
        "ask_topic",
        ThoughtTone.NOTICE,
        0.5,
        _build_ask_topic,
        away_ok=False,
        question_key="topic",
        cooldown_minutes=240.0,
    ),
    _Rule(
        "recall_answer",
        ThoughtTone.MURMUR,
        0.9,
        _build_recall_answer,
        away_ok=False,
        cooldown_minutes=360.0,
    ),
)


@dataclass(frozen=True)
class _History:
    """从事件日志里读出来的一小块记忆：上次想什么、今天想了几次。"""

    last_at: datetime | None = None
    today_count: int = 0
    hour_count: int = 0
    last_key_at: Mapping[str, datetime] = field(default_factory=dict)
    recent_texts: tuple[str, ...] = ()
    behaviors_today: tuple[tuple[str, str, int], ...] = ()
    latest_bid_at: datetime | None = None
    responded_after_bid: bool = False


_RESPONSE_KINDS = frozenset({"chat_user_message", "bubble_action"})


class InnerLifeService:
    """决定"现在心里在想什么"，并保证它不会变成刷屏的复读机。"""

    def __init__(
        self,
        state: PetStateService,
        autonomy: AutonomyService | None = None,
        *,
        user_activity_provider: Callable[[], str | None] | None = None,
        recent_user_message_provider: Callable[[], str | None] | None = None,
        portrait_provider: Callable[[], UserPortrait | None] | None = None,
        on_question: Callable[[str, str], None] | None = None,
        rng: random.Random | None = None,
        clock: Callable[[], datetime] | None = None,
        away_seconds: float = 300.0,
        min_gap_seconds: float = 240.0,
        max_gap_seconds: float = 600.0,
        hourly_limit: int = 3,
        daily_limit: int = 8,
        initial_delay_seconds: float = 120.0,
        rule_cooldown_minutes: float = 90.0,
        recent_limit: int = 400,
    ) -> None:
        if away_seconds <= 0:
            raise ValueError("away_seconds 必须大于 0")
        if not 0 < min_gap_seconds <= max_gap_seconds:
            raise ValueError("念头间隔必须满足 0 < min_gap_seconds <= max_gap_seconds")
        if isinstance(hourly_limit, bool) or not isinstance(hourly_limit, int) or hourly_limit < 1:
            raise ValueError("hourly_limit 必须是正整数")
        if isinstance(daily_limit, bool) or not isinstance(daily_limit, int) or daily_limit < 1:
            raise ValueError("daily_limit 必须是正整数")
        if initial_delay_seconds < 0 or not isinstance(initial_delay_seconds, (int, float)):
            raise ValueError("initial_delay_seconds 必须是大于等于 0 的数字")
        if rule_cooldown_minutes < 0:
            raise ValueError("rule_cooldown_minutes 不能为负")
        if isinstance(recent_limit, bool) or not isinstance(recent_limit, int) or recent_limit < 50:
            raise ValueError("recent_limit 至少为 50")
        self._state = state
        self._autonomy = autonomy
        self._user_activity_provider = user_activity_provider
        self._recent_user_message_provider = recent_user_message_provider
        self._portrait_provider = portrait_provider
        self._on_question = on_question
        self._rng = rng or random.Random()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._away_seconds = float(away_seconds)
        self._min_gap = float(min_gap_seconds)
        self._max_gap = float(max_gap_seconds)
        self._hourly_limit = hourly_limit
        self._daily_limit = daily_limit
        self._initial_delay = float(initial_delay_seconds)
        self._rule_cooldown = timedelta(minutes=float(rule_cooldown_minutes))
        self._recent_limit = recent_limit
        self._history: _History | None = None
        self._history_at: datetime | None = None
        self._next_attempt_at: datetime | None = None
        self._last_thought_at: datetime | None = None
        self._thoughts_today = 0
        self.last_thought: Thought | None = None

    # ------------------------------------------------------------------ 只读状态

    @property
    def last_thought_at(self) -> datetime | None:
        return self._last_thought_at

    @property
    def thoughts_today(self) -> int:
        return self._thoughts_today

    @property
    def next_attempt_at(self) -> datetime | None:
        return self._next_attempt_at

    # ------------------------------------------------------------------ 主入口

    def propose(
        self,
        *,
        world: WorldView | None = None,
        paused: bool = False,
        visible: bool = True,
        dragging: bool = False,
        quiet: bool = False,
        now: datetime | None = None,
    ) -> Thought | None:
        """有空、不忙、场合也合适时，挑一条现在真的有依据的念头。"""

        if paused or not visible or dragging or quiet:
            return None
        if not getattr(self._state, "is_started", False):
            return None
        moment = self._now(now)
        if self._next_attempt_at is None:
            self._next_attempt_at = moment + timedelta(seconds=self._initial_delay)
            if self._initial_delay > 0:
                return None
        if moment < self._next_attempt_at:
            return None
        self._load_history(moment)
        history = self._history or _History()
        if history.today_count >= self._daily_limit or history.hour_count >= self._hourly_limit:
            self._next_attempt_at = moment + timedelta(minutes=10)
            return None
        scene = self._scene(moment, world, history)
        thought = self._choose(scene, moment)
        # 选不出来或调用方没能说出口时，别每一秒都重新算一遍。
        self._next_attempt_at = moment + timedelta(seconds=45)
        return thought

    def mark(self, thought: Thought, *, now: datetime | None = None) -> None:
        """真正说出口之后调用：落库、更新节奏，保证跨重启也不会立刻重复。"""

        moment = self._now(now)
        try:
            self._state.record_event(
                "inner_thought",
                f"心里想：{thought.text}",
                {
                    "text": thought.text,
                    "tone": thought.tone.value,
                    "rule": thought.rule,
                },
            )
        except Exception:
            # 写库失败不应该让桌宠停止说话，但节奏仍然要推进。
            logger.exception("记录内心念头失败；本次仍按已说出口处理")
        self.last_thought = thought
        self._last_thought_at = moment
        self._thoughts_today += 1
        if self._history is not None:
            keys = dict(self._history.last_key_at)
            keys[thought.rule] = moment
            self._history = _History(
                last_at=moment,
                today_count=self._history.today_count + 1,
                hour_count=self._history.hour_count + 1,
                last_key_at=keys,
                recent_texts=(thought.text, *self._history.recent_texts)[:5],
                behaviors_today=self._history.behaviors_today,
                latest_bid_at=self._history.latest_bid_at,
                responded_after_bid=self._history.responded_after_bid,
            )
            self._history_at = moment
        self._next_attempt_at = moment + timedelta(
            seconds=self._rng.uniform(self._min_gap, self._max_gap)
        )
        if thought.question_key is not None and self._on_question is not None:
            try:
                self._on_question(thought.text, thought.question_key)
            except Exception:
                logger.exception("记录内心提问失败；本次仍按已说出口处理")

    # ------------------------------------------------------------------ 事实整理

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("内心生活的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _load_history(self, moment: datetime) -> None:
        local_day = moment.astimezone().date()
        if (
            self._history is not None
            and self._history_at is not None
            and moment - self._history_at < timedelta(seconds=30)
            and self._history_at.astimezone().date() == local_day
        ):
            return
        try:
            events = tuple(self._state.recent_history(self._recent_limit))
        except Exception:
            logger.exception("读取内心生活所需的事件失败；按没有历史处理")
            events = ()
        self._history = self._build_history(events, moment)
        self._history_at = moment
        self._thoughts_today = self._history.today_count
        self._last_thought_at = self._history.last_at

    def _build_history(
        self, events: tuple[ActivityLogEntry, ...], moment: datetime
    ) -> _History:
        start, end = local_day_bounds(moment.astimezone().date())
        last_at: datetime | None = None
        today = 0
        hour = 0
        last_key_at: dict[str, datetime] = {}
        texts: list[str] = []
        counts: dict[str, int] = {}
        for entry in events:
            if entry.kind == "inner_thought":
                if last_at is None:
                    last_at = entry.occurred_at
                if start <= entry.occurred_at < end:
                    today += 1
                if moment - entry.occurred_at <= timedelta(hours=1):
                    hour += 1
                if len(texts) < 5:
                    text = entry.metadata.get("text")
                    if isinstance(text, str) and text.strip():
                        texts.append(text)
                rule = entry.metadata.get("rule")
                if isinstance(rule, str) and rule and rule not in last_key_at:
                    last_key_at[rule] = entry.occurred_at
            elif entry.kind in {"behavior_completed", "behavior_misstep"}:
                if start <= entry.occurred_at < end:
                    key = entry.metadata.get("behavior")
                    if isinstance(key, str) and key:
                        counts[key] = counts.get(key, 0) + 1
        # 事件是新到旧排列的，先找出最近一次主动邀请，再单独判断之后有没有回应。
        bid_times = [entry.occurred_at for entry in events if entry.kind == "social_bid"]
        latest_bid = max(bid_times) if bid_times else None
        responded = latest_bid is not None and any(
            entry.kind in _RESPONSE_KINDS and entry.occurred_at > latest_bid
            for entry in events
        )
        behaviors_today = tuple(
            (key, label, count)
            for key, count in sorted(counts.items(), key=lambda item: item[1], reverse=True)
            if (label := _behavior_label(key)) is not None
        )
        return _History(
            last_at=last_at,
            today_count=today,
            hour_count=hour,
            last_key_at=last_key_at,
            recent_texts=tuple(texts),
            behaviors_today=behaviors_today,
            latest_bid_at=latest_bid,
            responded_after_bid=responded,
        )

    def _scene(
        self,
        moment: datetime,
        world: WorldView | None,
        history: _History,
    ) -> _Scene:
        state = self._state.current
        active = None if self._autonomy is None else self._autonomy.active
        pending = False if self._autonomy is None else self._autonomy.pending_decision is not None
        goal = None if self._autonomy is None else self._autonomy.goal
        intents = () if self._autonomy is None else tuple(self._autonomy.intents)
        stats = None if self._autonomy is None else self._autonomy.stats
        behavior_key = None if active is None else active.behavior.value
        performed = sum(count for _key, _label, count in history.behaviors_today)
        unanswered: float | None = None
        if history.latest_bid_at is not None and not history.responded_after_bid:
            minutes = (moment - history.latest_bid_at).total_seconds() / 60.0
            if minutes >= 12.0:
                unanswered = minutes
        user_away = False
        away_minutes = 0.0
        if world is not None and world.has_presence:
            idle = float(world.idle_seconds or 0.0)
            user_away = idle >= self._away_seconds
            away_minutes = idle / 60.0 if user_away else 0.0
        return _Scene(
            moment=moment,
            state=state,
            behavior_key=behavior_key,
            pending=pending,
            goal_title=None if goal is None else goal.title,
            goal_progress=None if goal is None else float(goal.progress),
            unfinished=tuple((item.label, int(item.attempts)) for item in intents[:4]),
            behaviors_today=history.behaviors_today,
            today_total=performed,
            learned_label=self._learned_label(stats),
            user_phrase=self._user_phrase(),
            user_away=user_away,
            away_minutes=away_minutes,
            unanswered_bid_minutes=unanswered,
            recent_user_line=self._recent_user_line(),
            recent_texts=history.recent_texts,
            last_key_at=history.last_key_at,
            portrait=self._portrait(),
        )

    def _learned_label(self, stats: object) -> str | None:
        if not isinstance(stats, Mapping):
            return None
        best: tuple[float, Behavior] | None = None
        for behavior, stat in stats.items():
            attempts = int(getattr(stat, "attempts", 0) or 0)
            bias = float(getattr(stat, "bias", 0.0) or 0.0)
            if attempts < 6 or bias < 0.06:
                continue
            if best is None or bias > best[0]:
                best = (bias, behavior)
        if best is None:
            return None
        return _behavior_label(getattr(best[1], "value", str(best[1])))

    def _user_phrase(self) -> str | None:
        if self._user_activity_provider is None:
            return None
        try:
            phrase = self._user_activity_provider()
        except Exception:
            logger.exception("读取用户活动短语失败；内心生活按没有上下文处理")
            return None
        if not isinstance(phrase, str) or not phrase.strip():
            return None
        return clip_text(phrase, 80)

    def _recent_user_line(self) -> str | None:
        if self._recent_user_message_provider is None:
            return None
        try:
            line = self._recent_user_message_provider()
        except Exception:
            logger.exception("读取用户最近一句话失败；内心生活按没有对话处理")
            return None
        if not isinstance(line, str) or not line.strip():
            return None
        return clip_text(line, 80)

    def _portrait(self) -> UserPortrait | None:
        if self._portrait_provider is None:
            return None
        try:
            portrait = self._portrait_provider()
        except Exception:
            logger.exception("读取用户画像失败；内心生活按没有画像处理")
            return None
        return portrait if isinstance(portrait, UserPortrait) else None

    # ------------------------------------------------------------------ 选择

    def _rule_ready(self, rule: _Rule, moment: datetime, scene: _Scene) -> bool:
        cooldown = self._rule_cooldown
        if rule.cooldown_minutes is not None:
            cooldown = max(cooldown, timedelta(minutes=rule.cooldown_minutes))
        last = scene.last_key_at.get(rule.key)
        return last is None or moment - last >= cooldown

    def _choose(self, scene: _Scene, moment: datetime) -> Thought | None:
        options: list[tuple[_Rule, str]] = []
        fallback: list[tuple[_Rule, str]] = []
        for rule in THOUGHT_RULES:
            if scene.user_away and not rule.away_ok:
                continue
            if not self._rule_ready(rule, moment, scene):
                continue
            try:
                text = rule.build(scene, self._rng)
            except Exception:
                logger.exception("内心生活规则 %s 执行失败；跳过", rule.key)
                continue
            if not text:
                continue
            item = (rule, text)
            fallback.append(item)
            if text not in scene.recent_texts:
                options.append(item)
        pool = options or fallback
        if not pool:
            return None
        total = sum(rule.weight for rule, _text in pool)
        roll = self._rng.uniform(0.0, total)
        for rule, text in pool:
            roll -= rule.weight
            if roll <= 0:
                return self._make_thought(rule, text, scene)
        rule, text = pool[-1]
        return self._make_thought(rule, text, scene)

    def _make_thought(self, rule: _Rule, text: str, scene: _Scene) -> Thought:
        question_key = rule.question_key
        if (
            question_key == "topic"
            and scene.portrait is not None
            and scene.portrait.frequent_topic
        ):
            question_key = f"topic:{scene.portrait.frequent_topic}"
        return Thought(
            text=text,
            tone=rule.tone,
            rule=rule.key,
            actions=SOCIAL_BID_ACTIONS if rule.invites_reply else (),
            question_key=question_key,
        )
