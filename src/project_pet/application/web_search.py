"""固定模板的自主搜索：用户给主题，本地模板生成查询，先读 RSS 标题与摘要。

只有本地兴趣判断觉得足够感兴趣时，才会把第一条结果的链接交给安全抓取器读取正文；
它不调用 LLM、不执行脚本或登录，也不接触本机权限。次数、冷却与失败退避都落在
既有活动日志上，重启不能绕过每日上限。
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from project_pet.application.narrative import local_day_bounds
from project_pet.application.web_interest import (
    compose_web_summary,
    interest_metadata,
    maybe_read_article,
)
from project_pet.application.web_impressions import ImpressionRecorder
from project_pet.domain.models import ActivityLogEntry
from project_pet.environment.article import (
    ArticleClient,
    ArticleFetcher,
    ArticleFetchConfig,
)
from project_pet.environment.search import (
    CURIOSITY_TEMPLATE,
    LOCAL_TEMPLATES,
    SEARCH_SOURCE_NAME,
    SearchConfig,
    SearchFetcher,
    SearchQuery,
    make_search_query,
)
from project_pet.environment.web import FeedItem, WebFetchError
from project_pet.infrastructure.paths import user_data_dir
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

_ATTEMPT_KINDS = frozenset({"web_search", "web_search_failed"})


def search_config_path() -> Path:
    return user_data_dir() / "search.json"


class SearchClient(Protocol):
    async def search(self, query: SearchQuery) -> tuple[FeedItem, ...]: ...


@dataclass(frozen=True)
class SearchReading:
    """一次自主搜索的结果；结果只留清洗文本，链接只在内存里按需校验打开。"""

    query: str
    topic: str
    template: str
    results: tuple[FeedItem, ...]
    fetched_at: datetime
    impression_id: int = 0
    full_text: str = ""
    full_read: bool = False
    interest_score: float = 0.0
    interest_matches: tuple[str, ...] = ()
    read_note: str = ""
    reading_summary: str = ""

    @property
    def headline(self) -> str:
        return self.results[0].title if self.results else ""

    @property
    def summary(self) -> str:
        if self.reading_summary:
            return self.reading_summary
        return self.results[0].summary if self.results else ""

    @property
    def spoken_line(self) -> str:
        if not self.results:
            return f"刚刚自己查了「{self.query}」，没找到什么结果"
        line = f"刚刚自己查了「{self.query}」：{self.headline}"
        if self.summary:
            line += f"。{self.summary[:48]}"
        return line


class WebSearchService:
    """按冷却与每日上限自主搜索；默认关闭，主题来自用户配置。"""

    def __init__(
        self,
        state: PetStateService,
        config: SearchConfig,
        *,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
        fetcher: SearchClient | None = None,
        impressions: ImpressionRecorder | None = None,
        article_fetcher: ArticleClient | None = None,
        curiosity_provider: Callable[[], SearchQuery | None] | None = None,
        curiosity_used: Callable[[SearchQuery], None] | None = None,
    ) -> None:
        self._state = state
        self._config = config
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._fetcher: SearchClient = fetcher if fetcher is not None else SearchFetcher(config)
        self._impressions = impressions
        self._curiosity_provider = curiosity_provider
        self._curiosity_used = curiosity_used
        self._article_fetcher: ArticleClient = article_fetcher or ArticleFetcher(
            ArticleFetchConfig(timeout_seconds=min(10.0, float(config.timeout_seconds)))
        )
        self._last_reading: SearchReading | None = None
        self._last_attempt_at: datetime | None = None
        self._day: date | None = None
        self._searches_today = 0

    @property
    def config(self) -> SearchConfig:
        return self._config

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled and self._config.topics)

    @property
    def last_reading(self) -> SearchReading | None:
        return self._last_reading

    @property
    def searches_today(self) -> int:
        self._sync_day(self._now())
        return self._searches_today

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("自主搜索的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _sync_day(self, moment: datetime) -> None:
        """跨日或首次访问时，从既有日志恢复当日搜索次数与冷却锚点。"""

        day = moment.astimezone().date()
        if day == self._day:
            return
        self._day = day
        self._searches_today = 0
        self._last_attempt_at = None
        try:
            start, end = local_day_bounds(day)
            entries = self._state.events_between(start, end, limit=5000)
        except Exception:
            logger.exception("读取自主搜索历史失败；本次按今日尚未尝试处理")
            return
        attempts = [
            entry
            for entry in entries
            if entry.kind in _ATTEMPT_KINDS
            and entry.occurred_at.astimezone().date() == day
        ]
        self._searches_today = len(attempts)
        if attempts:
            self._last_attempt_at = max(entry.occurred_at for entry in attempts).astimezone(
                timezone.utc
            )

    def due(self, *, now: datetime | None = None) -> bool:
        """现在是否适合发起一次自主搜索；不执行任何网络请求。"""

        if not self.can_search_now(now=now):
            return False
        moment = self._now(now)
        if self._last_attempt_at is None:
            return True
        return moment - self._last_attempt_at >= timedelta(
            minutes=self._config.cooldown_minutes
        )

    def can_search_now(self, *, now: datetime | None = None) -> bool:
        """是否还有今日额度；不检查普通冷却，供主动选择的行动使用。"""

        if not self.enabled:
            return False
        moment = self._now(now)
        self._sync_day(moment)
        return self._searches_today < self._config.max_searches_per_day

    def _record(
        self, kind: str, message: str, metadata: dict[str, object]
    ) -> ActivityLogEntry | None:
        try:
            return self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("写入自主搜索活动日志失败；不影响主循环")
            return None

    def _next_query(self) -> SearchQuery:
        if self._curiosity_provider is not None:
            try:
                own = self._curiosity_provider()
                if isinstance(own, SearchQuery):
                    return own
            except Exception:
                logger.exception("读取自己的好奇问题失败；改用本地主题模板")
        topic = self._rng.choice(self._config.topics)
        # 同一主题按可用次数轮换本地模板，避免每次只查同一个词。
        template_index = self._searches_today % len(LOCAL_TEMPLATES)
        return make_search_query(topic, template_index)

    async def maybe_search(
        self, *, now: datetime | None = None, force: bool = False
    ) -> SearchReading | None:
        """到期时用本地模板搜一次；``force`` 只跳过普通冷却，不突破每日上限。"""

        if not self.enabled:
            return None
        moment = self._now(now)
        self._sync_day(moment)
        if self._searches_today >= self._config.max_searches_per_day:
            return None
        if (
            not force
            and self._last_attempt_at is not None
            and moment - self._last_attempt_at
            < timedelta(minutes=self._config.cooldown_minutes)
        ):
            return None
        query = self._next_query()
        # 先占用额度：失败也计入冷却与每日上限，避免网络错误时反复重试。
        self._last_attempt_at = moment
        self._searches_today += 1
        try:
            results = await self._fetcher.search(query)
        except asyncio.CancelledError:
            raise
        except WebFetchError as exc:
            logger.warning(
                "自主搜索没成（查询 %s，原因码 %s）：%s", query.text, exc.code, exc
            )
            self._record(
                "web_search_failed",
                f"想自己搜一下「{query.text}」，这次没查成：{exc}",
                {
                    "query": query.text,
                    "topic": query.topic,
                    "source": SEARCH_SOURCE_NAME,
                    "reason": str(exc),
                    "reason_code": exc.code,
                },
            )
            return None
        except Exception:
            logger.exception("自主搜索出现未预期错误（主题 %s）", query.topic)
            self._record(
                "web_search_failed",
                f"想自己搜一下「{query.text}」，这次出了点意外",
                {
                    "query": query.text,
                    "topic": query.topic,
                    "source": SEARCH_SOURCE_NAME,
                    "reason": "unexpected_error",
                },
            )
            return None
        if query.template == CURIOSITY_TEMPLATE and self._curiosity_used is not None:
            try:
                self._curiosity_used(query)
            except Exception:
                logger.exception("标记好奇问题已探索失败；不影响本次搜索结果")
        if not results:
            self._record(
                "web_search_failed",
                f"想自己搜一下「{query.text}」，这次没找到结果",
                {
                    "query": query.text,
                    "topic": query.topic,
                    "source": SEARCH_SOURCE_NAME,
                    "reason": "empty_results",
                },
            )
            return None
        focus = results[0]
        interest = await maybe_read_article(
            self._state.current,
            focus,
            fetcher=self._article_fetcher,
            rng=self._rng,
            topic=query.topic,
        )
        article = interest.article
        reading_summary = (
            compose_web_summary(focus.summary, article.text) if article is not None else focus.summary
        )
        reading = SearchReading(
            query=query.text,
            topic=query.topic,
            template=query.template,
            results=tuple(results),
            fetched_at=moment,
            full_text=article.text if article is not None else "",
            full_read=article is not None,
            interest_score=interest.decision.score,
            interest_matches=interest.decision.matches,
            read_note=interest.read_note,
            reading_summary=reading_summary,
        )
        self._last_reading = reading
        logger.info(
            "自主搜索「%s」看到：%s（共 %d 条，%s）",
            reading.query,
            reading.headline,
            len(reading.results),
            "读了正文" if reading.full_read else "只看标题摘要",
        )
        event = self._record(
            "web_search",
            (
                f"自己搜了搜「{reading.query}」，看到「{reading.headline}」，还点进去读了正文"
                if reading.full_read
                else f"自己搜了搜「{reading.query}」，看到「{reading.headline}」"
            ),
            {
                "query": reading.query,
                "topic": reading.topic,
                "template": reading.template,
                "curiosity": reading.template == CURIOSITY_TEMPLATE,
                "source": SEARCH_SOURCE_NAME,
                "title": reading.headline,
                "result_count": len(reading.results),
                "summary_chars": len(reading.summary),
                "results": [
                    {"title": item.title, "summary": item.summary}
                    for item in reading.results
                ],
                **interest_metadata(interest),
            },
        )
        if event is not None and self._impressions is not None:
            try:
                card = self._impressions.record(
                    "search",
                    topic=query.topic,
                    query=reading.query,
                    source=SEARCH_SOURCE_NAME,
                    title=reading.headline,
                    summary=reading.summary,
                    event=event,
                    now=moment,
                )
                if card is not None:
                    reading = replace(reading, impression_id=card.id)
                    self._last_reading = reading
            except Exception:
                logger.exception("保存搜索见闻卡失败；搜索结果与审计仍在")
        return reading
