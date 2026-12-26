"""本地主动邀请：不调用模型，也能在想你的时候开口并给出可点的回应。

主动邀请只发生在宠物自己的气泡里，不改用户的键鼠、不打开外部程序。
它由社交需要、用户在场、静音状态与持久化的冷却共同约束；“聊两句”按钮
是唯一会打开聊天窗口的动作，而且仍然由用户点击触发。
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from project_pet.application.narrative import local_day_bounds
from project_pet.environment.world import WorldView
from project_pet.presentation.lines import SOCIAL_BID_ACTIONS, SOCIAL_BID_LINES
from project_pet.state.service import PetStateService


@dataclass(frozen=True)
class SocialBid:
    """一条待说出口的邀请；动作按钮与文案一起交给运行时呈现。"""

    text: str
    actions: tuple[tuple[str, str], ...] = SOCIAL_BID_ACTIONS


class SocialBidController:
    """决定“现在适不适合主动邀请”，并记录已经发出的邀请。"""

    def __init__(
        self,
        state: PetStateService,
        *,
        rng: random.Random | None = None,
        clock: Callable[[], datetime] | None = None,
        min_social: float = 68.0,
        cooldown_minutes: float = 25.0,
        daily_limit: int = 3,
        away_seconds: float = 300.0,
    ) -> None:
        if not 0.0 <= min_social <= 100.0:
            raise ValueError("min_social 必须在 0 到 100 之间")
        if cooldown_minutes <= 0:
            raise ValueError("cooldown_minutes 必须大于 0")
        if isinstance(daily_limit, bool) or not isinstance(daily_limit, int) or daily_limit < 1:
            raise ValueError("daily_limit 必须是正整数")
        if away_seconds <= 0:
            raise ValueError("away_seconds 必须大于 0")
        self._state = state
        self._rng = rng or random.Random()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._min_social = float(min_social)
        self._cooldown = timedelta(minutes=float(cooldown_minutes))
        self._daily_limit = daily_limit
        self._away_seconds = float(away_seconds)
        self._last_offer_at: datetime | None = None
        self._used_today = 0
        self._day = None

    @property
    def used_today(self) -> int:
        return self._used_today

    def _load_history(self, moment: datetime) -> None:
        local_day = moment.astimezone().date()
        if self._day != local_day:
            self._day = local_day
            self._used_today = 0
            self._last_offer_at = None
        try:
            events = self._state.recent_history(300)
        except Exception:
            events = ()
        start, end = local_day_bounds(moment.astimezone().date())
        bids = [event for event in events if event.kind == "social_bid"]
        self._used_today = sum(start <= event.occurred_at < end for event in bids)
        if bids:
            latest = max(event.occurred_at for event in bids)
            if self._last_offer_at is None or latest > self._last_offer_at:
                self._last_offer_at = latest

    def offer(
        self,
        *,
        world: WorldView | None,
        paused: bool,
        visible: bool,
        quiet: bool,
        now: datetime | None = None,
    ) -> SocialBid | None:
        """条件全部满足时返回一条邀请；不写库，由 ``mark`` 在气泡真的显示后记录。"""

        if paused or not visible or quiet or world is None:
            return None
        if not world.has_presence or world.user_away(self._away_seconds):
            return None
        if self._state.current.social < self._min_social:
            return None
        moment = (self._clock() if now is None else now)
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("主动邀请的时钟必须带时区")
        moment = moment.astimezone(timezone.utc)
        self._load_history(moment)
        if self._used_today >= self._daily_limit:
            return None
        if self._last_offer_at is not None and moment - self._last_offer_at < self._cooldown:
            return None
        return SocialBid(text=self._rng.choice(SOCIAL_BID_LINES))

    def mark(self, bid: SocialBid, *, now: datetime | None = None) -> None:
        """气泡显示成功后记一条事件，让冷却与每日上限跨重启仍然生效。"""

        moment = (self._clock() if now is None else now).astimezone(timezone.utc)
        self._load_history(moment)
        self._state.record_event(
            "social_bid",
            "主动向用户发出了邀请：" + bid.text,
            {"text": bid.text, "actions": [key for key, _label in bid.actions]},
        )
        self._last_offer_at = moment
        self._used_today += 1
        self._day = moment.astimezone().date()
