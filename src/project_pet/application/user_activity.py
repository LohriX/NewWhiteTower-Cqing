"""用户活动服务：把采样拼成会话、落库、并在合适的时候写进长期记忆。

职责边界：

- 采样与"换了一段活动"的判定交给 ``environment.activity.ActivityTracker``；
- 本服务只负责"这段活动值不值得记"、怎么写进 SQLite、怎么变成一句可回忆的
  长期记忆，以及给观察窗一份只读快照；
- 全程不接触原始窗口标题：``UserActivity`` 已经是裁剪过的类别 + 应用名 + 短主题。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dtime

from project_pet.application.activity_settings import ActivitySettings
from project_pet.domain.models import UserSignal
from project_pet.domain.ports import UserActivityStore
from project_pet.environment.activity import (
    ACTIVITY_LABELS,
    ActivitySession,
    ActivityTracker,
    UserActivity,
)
from project_pet.memory.models import MemoryDraft, MemoryKind
from project_pet.memory.service import MemoryService

logger = logging.getLogger(__name__)

# 写记忆时的最小台阶：同一天同一类别跨过一整小时才重写一次，
# 既能让"今天写了 2 小时代码"说得准，也不会一天里反复替代同一条记忆。
MEMORY_BUCKET_SECONDS = 3600.0
# 活动会话本身的重要度：够真实，但不足以驱动宠物自己的行为决策。
ACTIVITY_MEMORY_IMPORTANCE = 0.42
ACTIVITY_MEMORY_CONFIDENCE = 0.75
# 自主循环每秒都会问一次"你在做什么"；当天累计只需每分钟重算一次。
SIGNAL_TOTALS_TTL_SECONDS = 60.0


@dataclass(frozen=True)
class ActivitySessionView:
    """观察窗用的单条会话视图。"""

    kind: str
    label: str
    app: str
    topic: str | None
    started_at: datetime
    duration_seconds: float


@dataclass(frozen=True)
class ActivitySnapshot:
    """观察窗"你在做什么"卡片的只读快照。"""

    settings: ActivitySettings
    kind: str | None
    label: str
    app: str
    topic: str | None
    started_at: datetime | None
    duration_seconds: float
    today_seconds: float
    today_by_kind: tuple[tuple[str, str, float], ...]
    recent: tuple[ActivitySessionView, ...]
    sampled_at: datetime

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    @property
    def read_titles(self) -> bool:
        return self.settings.read_titles


def format_duration(seconds: float) -> str:
    """把秒数写成"约 1 小时 20 分钟"这样的中文短语。"""

    total_minutes = int(max(0.0, float(seconds)) // 60)
    if total_minutes < 60:
        return f"约 {max(1, total_minutes)} 分钟"
    hours, minutes = divmod(total_minutes, 60)
    if minutes < 5:
        return f"约 {hours} 小时"
    return f"约 {hours} 小时 {minutes} 分钟"


class UserActivityService:
    """活动感知的应用层门面：采样进、会话与记忆出、快照给界面。"""

    def __init__(
        self,
        store: UserActivityStore | None = None,
        *,
        memory: MemoryService | None = None,
        settings: ActivitySettings | None = None,
        clock: Callable[[], datetime] | None = None,
        away_after_seconds: float = 300.0,
        tracker: ActivityTracker | None = None,
    ) -> None:
        self._store = store
        self._memory = memory
        self._settings = settings or ActivitySettings()
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._tracker = tracker or ActivityTracker(away_after_seconds=away_after_seconds)
        # 已写进记忆的"当天 类别 → 已记录的分钟台阶"；只在本进程内有效。
        self._written_buckets: dict[tuple[str, str], int] = {}
        self._totals_cache: tuple[float, str, float] | None = None
        self.last_error: str = ""

    # ---------------------------------------------------------------- 只读属性

    @property
    def settings(self) -> ActivitySettings:
        return self._settings

    @property
    def tracker(self) -> ActivityTracker:
        return self._tracker

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    @property
    def clock(self) -> Callable[[], datetime]:
        """给同一进程内其它只读派生服务一个统一的时间源。"""

        return self._clock

    def update_settings(self, settings: ActivitySettings) -> None:
        if not isinstance(settings, ActivitySettings):
            raise TypeError("settings 必须是 ActivitySettings")
        self._settings = settings

    def current_context(self) -> str | None:
        """给认知层的一句话上下文：在做什么、开着哪个窗口、已经多久。

        主题片段来自窗口标题去后缀、去掉网址/路径/长数字后的短主题；
        ``read_titles=False`` 时主题为空，上下文自然退回"类别 + 应用名"。
        用户明确要求让它"看得见我在干什么"，所以主题会进入对话提示词。
        """

        if not self._settings.enabled:
            return None
        current = self._tracker.current
        if current is None or current.kind in ("away", "unknown", "pet"):
            return None
        if current.kind in ("video", "music") and current.topic:
            # 影音场景把作品名放到自然语序里，模型更容易接住"你在看什么"。
            where = f"（{current.app}）" if current.app and current.app != "Project Pet" else ""
            text = f"正在{current.label}「{current.topic}」{where}"
        else:
            if current.app and current.app != "Project Pet":
                text = f"{current.label}（{current.app}）"
            else:
                text = current.label
            if current.topic:
                text = f"{text}，窗口是「{current.topic}」"
        started = self._tracker.started_at
        if started is not None:
            minutes = int(self._tracker.duration_seconds(self._clock()) // 60)
            if minutes >= 1:
                text = f"{text}，已经持续 {minutes} 分钟"
        earlier = self._earlier_windows(current)
        if earlier:
            text = f"{text}；刚才还看过：{earlier}"
        return text

    def _earlier_windows(self, current: UserActivity, *, limit: int = 2) -> str:
        """最近换过的窗口（与当前不同的最后两段），读不到就返回空串。"""

        if self._store is None:
            return ""
        try:
            sessions = self._store.recent_sessions(limit=limit + 2)
        except Exception:
            logger.exception("读取最近的窗口活动失败；本次上下文只含当前窗口")
            return ""
        seen: list[str] = []
        current_key = current.key
        for session in sessions:
            activity = session.activity
            if activity.key == current_key or activity.kind in ("away", "unknown", "pet"):
                continue
            text = activity.summary()
            if text not in seen:
                seen.append(text)
            if len(seen) >= limit:
                break
        return "、".join(seen)

    def signal(self, now: datetime | None = None) -> UserSignal | None:
        """给自主循环的只读信号：你这段在做什么、做了多久。

        关闭感知、没有当前会话、或当前会话不可用时返回 ``None``，让自主层
        自然退回到"没有用户信号"的行为分布。
        """

        if not self._settings.enabled:
            return None
        current = self._tracker.current
        if current is None or current.kind == "unknown":
            return None
        moment = now if now is not None else self._clock()
        minutes = self._tracker.duration_seconds(moment) / 60.0
        streak = max(minutes, self._today_minutes(current.kind, moment))
        return UserSignal(
            kind=current.kind,
            label=current.label,
            minutes=round(minutes, 3),
            streak_minutes=round(streak, 3),
            present=current.kind != "away",
        )

    def _today_minutes(self, kind: str, moment: datetime) -> float:
        """今天这一类活动累计多少分钟；查询结果按分钟缓存。"""

        if self._store is None:
            return 0.0
        stamp = moment.timestamp()
        cached = self._totals_cache
        if cached is not None and cached[1] == kind and stamp - cached[0] < SIGNAL_TOTALS_TTL_SECONDS:
            return cached[2]
        try:
            day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
            totals = self._store.totals_by_kind(day_start, day_start + timedelta(days=1))
            seconds = float(totals.get(kind, 0.0))
        except Exception:
            logger.exception("读取今日活动累计失败；本次只按当前会话计时")
            return 0.0
        self._totals_cache = (stamp, kind, seconds / 60.0)
        return seconds / 60.0

    # ---------------------------------------------------------------- 采样

    def observe(
        self,
        activity: UserActivity | None,
        *,
        now: datetime | None = None,
        idle_seconds: float | None = None,
    ) -> ActivitySession | None:
        """记录一次采样；结束的会话满足阈值就落库。返回本次结束的会话。"""

        if not self._settings.enabled:
            return None
        moment = now if now is not None else self._clock()
        finished = self._tracker.observe(
            activity, now=moment, idle_seconds=idle_seconds
        )
        if finished is None:
            return None
        if finished.duration_seconds < self._settings.min_session_minutes * 60:
            return None
        self._persist(finished)
        return finished

    def _persist(self, session: ActivitySession) -> None:
        if self._store is None:
            return
        try:
            self._store.append_session(session)
        except Exception:
            self.last_error = "写入用户活动会话失败"
            logger.exception("写入用户活动会话失败；宠物继续运行")

    def history_since(
        self,
        *,
        days: int = 7,
        now: datetime | None = None,
        limit: int = 1000,
    ) -> tuple[ActivitySession, ...]:
        """最近 N 天的已结束会话；把库里的与内存里刚结算的合并去重。

        后台画像只读这个方法的输出，不自己碰 SQLite。库不可用时退回内存会话，
        保证画像在最差情况下也只是变薄，而不是让心跳失败。
        """

        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
            raise ValueError("days 必须是 1 到 90 的整数")
        moment = now if now is not None else self._clock()
        cutoff = moment - timedelta(days=days)
        stored: tuple[ActivitySession, ...] = ()
        if self._store is not None:
            try:
                stored = self._store.sessions_between(cutoff, moment, limit=limit)
            except Exception:
                logger.exception("读取用户活动历史失败；画像退回内存会话")
        merged: dict[tuple[object, ...], ActivitySession] = {}
        for session in (*stored, *self._tracker.observed_sessions):
            if session.started_at < cutoff:
                continue
            key = (
                session.started_at,
                session.activity.kind,
                session.activity.app,
                round(session.duration_seconds, 3),
            )
            merged.setdefault(key, session)
        ordered = sorted(merged.values(), key=lambda item: item.started_at, reverse=True)
        return tuple(ordered[:limit])

    # ---------------------------------------------------------------- 快照

    def snapshot(self, now: datetime | None = None) -> ActivitySnapshot:
        """给观察窗的只读快照；关闭感知时也会返回一个 enabled=False 的快照。"""

        moment = now if now is not None else self._clock()
        current = self._tracker.current
        started_at = self._tracker.started_at
        duration = self._tracker.duration_seconds(moment) if started_at else 0.0
        day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        today_by_kind: list[tuple[str, str, float]] = []
        today_total = 0.0
        recent: tuple[ActivitySessionView, ...] = ()
        if self._store is not None:
            try:
                day_end = day_start + timedelta(days=1)
                totals = self._store.totals_by_kind(day_start, day_end)
                today_by_kind = [
                    (kind, ACTIVITY_LABELS.get(kind, kind), seconds)
                    for kind, seconds in sorted(
                        totals.items(), key=lambda item: (-item[1], item[0])
                    )
                ]
                today_total = sum(totals.values())
                recent = tuple(
                    ActivitySessionView(
                        kind=session.activity.kind,
                        label=session.activity.label,
                        app=session.activity.app,
                        topic=session.activity.topic,
                        started_at=session.started_at,
                        duration_seconds=session.duration_seconds,
                    )
                    for session in self._store.recent_sessions(limit=6)
                )
            except Exception:
                logger.exception("读取用户活动历史失败；卡片降级为只有当前活动")
        return ActivitySnapshot(
            settings=self._settings,
            kind=None if current is None else current.kind,
            label="" if current is None else current.label,
            app="" if current is None else current.app,
            topic=None if current is None else current.topic,
            started_at=started_at,
            duration_seconds=duration,
            today_seconds=today_total,
            today_by_kind=tuple(today_by_kind),
            recent=recent,
            sampled_at=moment,
        )

    # ---------------------------------------------------------------- 记忆与清理

    def flush_memories(self, now: datetime | None = None) -> int:
        """把当天到昨天的活动汇总成长期记忆；返回写入条数。

        只在跨过 30 分钟台阶时重写，避免一天里反复替代同一条记忆。
        """

        if self._store is None or self._memory is None or not self._settings.enabled:
            return 0
        moment = now if now is not None else self._clock()
        written = 0
        for offset in (0, 1):
            day = (moment - timedelta(days=offset)).date()
            day_start = datetime.combine(day, dtime.min, tzinfo=moment.tzinfo)
            day_end = day_start + timedelta(days=1)
            if offset == 0 and moment < day_start + timedelta(
                minutes=self._settings.min_session_minutes
            ):
                continue
            try:
                totals = self._store.totals_by_kind(day_start, day_end)
            except Exception:
                logger.exception("汇总用户活动失败；跳过本次记忆写入")
                continue
            for kind, seconds in totals.items():
                bucket = int(seconds // MEMORY_BUCKET_SECONDS) * 60
                if bucket <= 0:
                    continue
                key = (day.isoformat(), kind)
                if self._written_buckets.get(key) == bucket:
                    continue
                app = ""
                try:
                    apps = self._store.top_apps_for(kind, day_start, day_end, limit=1)
                    app = apps[0] if apps else ""
                except Exception:
                    app = ""
                if self._write_memory(day, kind, app, bucket, moment):
                    self._written_buckets[key] = bucket
                    written += 1
        return written

    def _write_memory(
        self,
        day: date,
        kind: str,
        app: str,
        bucket_minutes: int,
        moment: datetime,
    ) -> bool:
        if self._memory is None:
            return False
        label = ACTIVITY_LABELS.get(kind, kind)
        where = f"在 {app} " if app else ""
        hours, minutes = divmod(bucket_minutes, 60)
        if hours and minutes:
            span = f"约 {hours} 小时 {minutes} 分钟"
        elif hours:
            span = f"约 {hours} 小时"
        else:
            span = f"约 {minutes} 分钟"
        content = f"{day.isoformat()} 你{where}{label}，前后一共 {span}"
        draft = MemoryDraft(
            kind=MemoryKind.ACTIVITY_SUMMARY,
            content=content,
            memory_key=f"user-activity:{day.isoformat()}:{kind}",
            topic="用户活动",
            subject=app or None,
            importance=ACTIVITY_MEMORY_IMPORTANCE,
            confidence=ACTIVITY_MEMORY_CONFIDENCE,
            source="system",
        )
        try:
            self._memory.remember(draft, now=moment)
        except Exception:
            logger.exception("写入用户活动记忆失败；下次心跳会重试")
            return False
        return True

    def prune(self, now: datetime | None = None) -> int:
        """按 ``retain_days`` 清理过期会话；返回删除行数。"""

        if self._store is None:
            return 0
        moment = now if now is not None else self._clock()
        cutoff = moment - timedelta(days=self._settings.retain_days)
        try:
            return self._store.prune_before(cutoff)
        except Exception:
            logger.exception("清理过期的用户活动会话失败")
            return 0
