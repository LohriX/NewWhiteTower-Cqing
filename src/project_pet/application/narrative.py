"""每日自述：把当天确实发生过的事压成一句话，留给之后的自己和对话引用。

刻意只做本地规则：不调用模型、不编造内容，读的都是已经落库的事件。
这一层补的是"跨天的自我"，而不是又一个瞬时推导出来的状态。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

from project_pet.domain.models import ActivityLogEntry, Mood, SelfDay
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)

# 算作"做过的事"的事件类型；其余事件只计入总量，不进自述。
_WORK_KINDS = frozenset({"behavior_completed", "behavior_misstep"})
_GOAL_DONE_KIND = "goal_completed"
_GOAL_DONE_PREFIX = "完成了目标："


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    """本地自然日 → UTC 半开区间，左闭右开。"""

    start = datetime.combine(day, time.min).astimezone()
    end = datetime.combine(day + timedelta(days=1), time.min).astimezone()
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


# 兼容旧名字：正文里已经多处引用，保留别名避免改一遍调用点。
_local_bounds = local_day_bounds


class NarrativeService:
    """同一天只结算一次；跨过零点后把昨天写进 ``self_days`` 并记一条事件。"""

    def __init__(
        self, state: PetStateService, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_day: date | None = None

    @property
    def last_day(self) -> date | None:
        return self._last_day

    def maybe_close_day(self, *, now: datetime | None = None) -> SelfDay | None:
        """跨过本地零点后为昨天补一条自述；没跨天、已经写过或当天无记录时什么都不做。"""

        moment = (now or self._clock()).astimezone()
        today = moment.date()
        if self._last_day == today:
            return None
        self._last_day = today
        yesterday = today - timedelta(days=1)
        try:
            if self._state.load_self_day(yesterday) is not None:
                return None
            start, end = _local_bounds(yesterday)
            events = self._state.events_between(start, end, limit=2000)
            if not events:
                return None
            day = self._compose(yesterday, events, moment.astimezone(timezone.utc))
            self._state.save_self_day(day)
        except Exception:
            logger.exception("写每日自述失败；桌宠继续运行")
            return None
        self._state.record_event(
            "day_summary",
            f"给昨天写了句自述：{day.summary}",
            {
                "day": day.day.isoformat(),
                "mood": day.mood,
                "behavior_count": day.behavior_count,
                "goal_completed": day.goal_completed,
            },
        )
        return day

    def recent(self, limit: int = 3) -> tuple[SelfDay, ...]:
        """最近几天的自述，按日期倒序；读取失败按"没有自述"处理。"""

        try:
            return self._state.recent_self_days(limit)
        except Exception:
            logger.exception("读取每日自述失败；按没有自述处理")
            return ()

    def replace_summary(self, day: SelfDay, summary: str, *, max_length: int = 120) -> SelfDay | None:
        """用模型润色后的句子替换自述正文；为空或过长时不改动。"""

        if not isinstance(day, SelfDay):
            raise TypeError("day 必须是 SelfDay")
        text = " ".join(summary.split())
        if not text:
            return None
        if len(text) > max_length:
            text = text[: max_length - 1] + "…"
        if text == day.summary:
            return day
        updated = replace(day, summary=text)
        try:
            self._state.save_self_day(updated)
        except Exception:
            logger.exception("替换每日自述失败；保留原来的本地版本")
            return None
        self._state.record_event(
            "day_reflection",
            f"把自己的一天写成了：{text}",
            {"day": day.day.isoformat(), "source": "reflect"},
        )
        return updated

    def _compose(
        self, day: date, events: tuple[ActivityLogEntry, ...], created_at: datetime
    ) -> SelfDay:
        behaviors = [event for event in events if event.kind in _WORK_KINDS]
        done = [event for event in behaviors if event.kind == "behavior_completed"]
        goals = [event for event in events if event.kind == _GOAL_DONE_KIND]
        zones: list[str] = []
        for event in done:
            zone = event.metadata.get("zone")
            if isinstance(zone, str) and zone and zone not in zones:
                zones.append(zone)
        parts: list[str] = []
        if behaviors:
            parts.append(f"做了 {len(behaviors)} 件事")
            parts.append(f"做成 {len(done)} 次")
            if len(behaviors) > len(done):
                parts.append(f"没做成 {len(behaviors) - len(done)} 次")
        if goals:
            parts.append(f"完成了 {len(goals)} 个目标")
        if zones:
            parts.append("去过" + "、".join(zones[:3]))
        if not parts:
            parts.append(f"留下了 {len(events)} 条动静")
        summary = "昨天" + "，".join(parts) + "。"
        if len(summary) > 400:
            summary = summary[:399] + "…"
        rate = len(done) / len(behaviors) if behaviors else 0.5
        if rate >= 0.75:
            mood = Mood.CHEERFUL
        elif rate <= 0.35:
            mood = Mood.TIRED
        else:
            mood = Mood.CALM
        highlights: list[str] = []
        for event in goals:
            title = event.message
            if title.startswith(_GOAL_DONE_PREFIX):
                title = title[len(_GOAL_DONE_PREFIX) :]
            title = title.strip()
            if title and title not in highlights:
                highlights.append(title)
            if len(highlights) >= 2:
                break
        if not highlights and zones:
            highlights.append("去过" + "、".join(zones[:3]))
        return SelfDay(
            day=day,
            summary=summary,
            mood=mood.value,
            highlights=tuple(highlights),
            behavior_count=len(behaviors),
            goal_completed=len(goals),
            created_at=created_at,
        )
