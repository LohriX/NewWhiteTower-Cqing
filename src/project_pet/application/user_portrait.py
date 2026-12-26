"""后台对你（用户）的观察：不靠你回答，也能慢慢攒出一份画像。

它只读三样已经存在的东西：

- ``UserActivityService`` 的活动会话（类别、应用名、短主题、起止时间）；
- 当前会话的实时时长（``ActivityTracker``）；
- 宠物自己的 ``inner_question`` / ``inner_answer`` 事件（只存问句、键与回答片段）。

因此这里**不抓屏、不读原始标题、不调用模型、不新增数据库表**。画像每 5 分钟
最多重算一次，聊天提交时只记一条"你回答过"的事件；跨重启后从会话与事件重建。

产品边界：它只描述"我注意到你……"，不宣称读心；问句是邀请，不是索取回应。
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from project_pet.application.user_activity import UserActivityService, format_duration
from project_pet.state.service import PetStateService
from project_pet.text import clip_text

logger = logging.getLogger(__name__)

# 画像窗口：一周足够看出"常做什么"，又不会把很久以前的习惯一直当现在。
PORTRAIT_WINDOW_DAYS = 7
# 画像不是实时数据：心跳每秒都问，但真正重算最多五分钟一次。
REFRESH_SECONDS = 300.0
# 一条问句发出后，多久内收到的聊天消息算作对它的回答。
ANSWER_WINDOW_MINUTES = 90.0
# 少于这个时长不值得一提，免得把"瞄了一眼"说成习惯。
MIN_FACT_MINUTES = 45.0
# 同一类问题最多问两次；问过两次还没聊到，就换别的切口。
MAX_ASKS_PER_KEY = 2
# 深夜：23 点以后或凌晨 5 点以前开始的会话。
LATE_NIGHT_HOURS = (23, 0, 1, 2, 3, 4)


@dataclass(frozen=True)
class UserPortrait:
    """一份只读的用户画像快照；所有字段都能追到本机会话或事件。"""

    captured_at: datetime
    current_app: str = ""
    current_minutes: float = 0.0
    top_app: str = ""
    top_app_minutes: float = 0.0
    late_night_days: int = 0
    frequent_topic: str | None = None
    frequent_topic_count: int = 0
    last_question: str | None = None
    last_question_key: str | None = None
    asked_counts: tuple[tuple[str, int], ...] = ()
    last_answer: str | None = None
    last_answer_at: datetime | None = None

    @property
    def has_facts(self) -> bool:
        return bool(
            (self.top_app and self.top_app_minutes >= MIN_FACT_MINUTES)
            or self.late_night_days >= 2
            or (self.frequent_topic and self.frequent_topic_count >= 2)
            or self._fresh_answer()
        )

    def summary(self) -> str | None:
        """给聊天提示词的一行背景；只写事实，不写推断。"""

        parts: list[str] = []
        if self.top_app and self.top_app_minutes >= MIN_FACT_MINUTES:
            parts.append(
                f"最近七天你常在{self.top_app}（{format_duration(self.top_app_minutes * 60)}）"
            )
        if self.late_night_days >= 2:
            parts.append(f"有 {self.late_night_days} 天过了 23 点还在电脑前")
        if self.frequent_topic and self.frequent_topic_count >= 2:
            parts.append(f"最近常看「{self.frequent_topic}」")
        if self._fresh_answer():
            parts.append(f"你上次回答我：「{self.last_answer}」")
        if not parts:
            return None
        return clip_text("；".join(parts), 160)

    def answer_line(self) -> str | None:
        """只给"我还记得你上次怎么回答"的那一行。"""

        if not self._fresh_answer():
            return None
        return f"你上次回答我：「{clip_text(self.last_answer, 60)}」"

    def _fresh_answer(self) -> bool:
        """一周内的回答才当作"上次"；更早的留在事件里，不反复提。"""

        if not self.last_answer or self.last_answer_at is None:
            return False
        return self.captured_at - self.last_answer_at <= timedelta(days=7)

    def asks_for(self, key: str) -> int:
        return dict(self.asked_counts).get(key, 0)

    def can_ask(self, key: str, *, limit: int = MAX_ASKS_PER_KEY) -> bool:
        """同一类问题最多问 ``limit`` 次；问过就换切口，不追着问。"""

        return self.asks_for(key) < limit


class UserPortraitService:
    """后台观察的派生层：重算画像、记下问句与回答，不写任何新表。"""

    def __init__(
        self,
        state: PetStateService,
        activity: UserActivityService | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        refresh_seconds: float = REFRESH_SECONDS,
        recent_event_limit: int = 300,
    ) -> None:
        if refresh_seconds < 0:
            raise ValueError("refresh_seconds 不能为负")
        if isinstance(recent_event_limit, bool) or not isinstance(
            recent_event_limit, int
        ) or recent_event_limit < 50:
            raise ValueError("recent_event_limit 至少为 50")
        self._state = state
        self._activity = activity
        self._clock = clock or (
            None if activity is None else activity.clock
        ) or (lambda: datetime.now(timezone.utc))
        self._refresh_seconds = float(refresh_seconds)
        self._recent_event_limit = recent_event_limit
        self._cached: UserPortrait | None = None
        self._cached_at: datetime | None = None
        self.last_error = ""

    # ---------------------------------------------------------------- 只读

    @property
    def cached(self) -> UserPortrait | None:
        return self._cached

    def refresh(
        self, *, now: datetime | None = None, force: bool = False
    ) -> UserPortrait:
        """重算画像；默认五分钟内复用上一份。任何失败都降级为空画像。"""

        moment = self._now(now)
        if (
            not force
            and self._cached is not None
            and self._cached_at is not None
            and (moment - self._cached_at).total_seconds() < self._refresh_seconds
        ):
            return self._cached
        try:
            portrait = self._build(moment)
        except Exception:
            self.last_error = "用户画像重算失败"
            logger.exception("用户画像重算失败；保留上一份")
            return self._cached or self._empty(moment)
        self._cached = portrait
        self._cached_at = moment
        return portrait

    def summary_line(self) -> str | None:
        portrait = self._cached
        return None if portrait is None else portrait.summary()

    def answer_line(self) -> str | None:
        portrait = self._cached
        return None if portrait is None else portrait.answer_line()

    # ---------------------------------------------------------------- 记录

    def note_question(
        self, text: str, key: str, *, now: datetime | None = None
    ) -> bool:
        """问出口后落一条 ``inner_question``，之后收到的聊天消息才能对上。"""

        if not isinstance(text, str) or not text.strip():
            return False
        cleaned = clip_text(text.strip(), 120)
        topic_key = key if isinstance(key, str) and key.strip() else "custom"
        try:
            self._state.record_event(
                "inner_question",
                f"问了你一句：{cleaned}",
                {"text": cleaned, "key": topic_key},
            )
        except Exception:
            logger.exception("记录内心提问失败；不影响说话")
            return False
        self._cached = None
        return True

    def note_user_message(self, text: str, *, now: datetime | None = None) -> bool:
        """用户发了聊天消息：若 90 分钟内它问过问题，把这条记成回答。"""

        if not isinstance(text, str) or not text.strip():
            return False
        moment = self._now(now)
        pending = self._pending_question(moment)
        if pending is None:
            return False
        answer = clip_text(" ".join(text.split()), 80)
        try:
            self._state.record_event(
                "inner_answer",
                f"你回答了：{answer}",
                {
                    "question": pending[0],
                    "key": pending[1],
                    "answer": answer,
                },
            )
        except Exception:
            logger.exception("记录你的回答失败；不影响聊天")
            return False
        self._cached = None
        return True

    # ---------------------------------------------------------------- 内部

    def _now(self, supplied: datetime | None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("用户画像的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _empty(self, moment: datetime) -> UserPortrait:
        return UserPortrait(captured_at=moment)

    def _build(self, moment: datetime) -> UserPortrait:
        sessions = ()
        if self._activity is not None:
            try:
                sessions = self._activity.history_since(
                    days=PORTRAIT_WINDOW_DAYS, now=moment
                )
            except Exception:
                logger.exception("读取活动历史失败；画像只保留问答部分")
                sessions = ()
        relevant = tuple(
            session
            for session in sessions
            if session.activity.kind not in {"away", "unknown", "pet"}
            and session.activity.app
            and session.duration_seconds > 0
        )
        app_seconds: Counter[str] = Counter()
        late_days: set[Any] = set()
        topics: Counter[str] = Counter()
        for session in relevant:
            app_seconds[session.activity.app] += session.duration_seconds
            local_start = session.started_at.astimezone()
            if local_start.hour in LATE_NIGHT_HOURS:
                late_days.add(local_start.date())
            topic = session.activity.topic
            if topic:
                topics[topic] += 1
        top_app = ""
        top_seconds = 0.0
        if app_seconds:
            top_app, seconds = app_seconds.most_common(1)[0]
            top_seconds = float(seconds)
        frequent_topic: str | None = None
        frequent_count = 0
        if topics:
            candidate, count = topics.most_common(1)[0]
            if count >= 2:
                frequent_topic = candidate
                frequent_count = int(count)
        current_app = ""
        current_minutes = 0.0
        if self._activity is not None:
            tracker = self._activity.tracker
            current = tracker.current
            if (
                current is not None
                and current.kind not in {"away", "unknown", "pet"}
                and tracker.started_at is not None
            ):
                current_app = current.app
                current_minutes = tracker.duration_seconds(moment) / 60.0
        events = self._events()
        latest_question, latest_question_key, asked_counts = self._questions(events, moment)
        last_answer, last_answer_at = self._latest_answer(events)
        return UserPortrait(
            captured_at=moment,
            current_app=current_app,
            current_minutes=current_minutes,
            top_app=top_app,
            top_app_minutes=top_seconds / 60.0,
            late_night_days=len(late_days),
            frequent_topic=frequent_topic,
            frequent_topic_count=frequent_count,
            last_question=latest_question,
            last_question_key=latest_question_key,
            asked_counts=asked_counts,
            last_answer=last_answer,
            last_answer_at=last_answer_at,
        )

    def _events(self) -> tuple[Any, ...]:
        try:
            return tuple(self._state.recent_history(self._recent_event_limit))
        except Exception:
            logger.exception("读取画像所需事件失败；按没有问答处理")
            return ()

    def _questions(
        self, events: tuple[Any, ...], moment: datetime
    ) -> tuple[str | None, str | None, tuple[tuple[str, int], ...]]:
        cutoff = moment - timedelta(days=3)
        asked: Counter[str] = Counter()
        latest_text: str | None = None
        latest_key: str | None = None
        for entry in events:
            if entry.kind != "inner_question":
                continue
            metadata = entry.metadata
            key = _meta_str(metadata, "key")
            text = _meta_str(metadata, "text")
            if latest_text is None:
                latest_text, latest_key = text, key
            if key and entry.occurred_at >= cutoff:
                asked[key] += 1
        return latest_text, latest_key, tuple(asked.items())

    def _latest_answer(self, events: tuple[Any, ...]) -> tuple[str | None, datetime | None]:
        for entry in events:
            if entry.kind != "inner_answer":
                continue
            answer = _meta_str(entry.metadata, "answer")
            if answer:
                return answer, entry.occurred_at
        return None, None

    def _pending_question(self, moment: datetime) -> tuple[str, str] | None:
        question: tuple[str, str, datetime] | None = None
        answered_at: datetime | None = None
        for entry in self._events():
            if entry.kind == "inner_question" and question is None:
                text = _meta_str(entry.metadata, "text")
                key = _meta_str(entry.metadata, "key") or "custom"
                if text:
                    question = (text, key, entry.occurred_at)
            elif entry.kind == "inner_answer" and answered_at is None:
                answered_at = entry.occurred_at
        if question is None:
            return None
        asked_at = question[2]
        if answered_at is not None and answered_at >= asked_at:
            return None
        if moment - asked_at > timedelta(minutes=ANSWER_WINDOW_MINUTES):
            return None
        return question[0], question[1]


def _meta_str(metadata: Mapping[str, Any], key: str) -> str | None:
    value = metadata.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None
