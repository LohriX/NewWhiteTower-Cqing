"""自主只读上网：在用户允许的订阅源里挑一个，先看标题摘要，感兴趣才读正文。

它不调用 LLM、不运行脚本、不执行网页里的任何文字；只有通过公网 HTTPS 校验且
不跳转的链接才会被打开。次数和冷却从既有活动日志恢复，重启不能绕过每日上限。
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
from project_pet.memory.retrieval import normalize_for_compare
from project_pet.environment.article import (
    ArticleClient,
    ArticleFetcher,
    ArticleFetchConfig,
)
from project_pet.environment.web import (
    FeedItem,
    FeedSource,
    WebAccessConfig,
    WebFetchError,
    FeedFetcher,
)
from project_pet.infrastructure.paths import user_data_dir
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

_ATTEMPT_KINDS = frozenset({"web_read", "web_read_failed"})
_MAX_SOURCE_ATTEMPTS = 4
_SEEN_HISTORY_LIMIT = 240
_FAILURE_BACKOFF_MINUTES = (15, 30, 60, 120, 360)


def web_config_path() -> Path:
    return user_data_dir() / "web.json"


class FeedClient(Protocol):
    async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]: ...


@dataclass(frozen=True)
class WebReading:
    """一次自主阅读的结果；只含清洗后的文本，原文链接不落入对象或数据库。"""

    source: str
    title: str
    summary: str
    item_count: int
    fetched_at: datetime
    impression_id: int = 0
    full_text: str = ""
    full_read: bool = False
    interest_score: float = 0.0
    interest_matches: tuple[str, ...] = ()
    read_note: str = ""

    @property
    def spoken_line(self) -> str:
        return f"刚刚自己上网看到：{self.title}"


class WebReadingService:
    """按冷却与每日上限自主阅读配置的只读源；默认关闭。"""

    def __init__(
        self,
        state: PetStateService,
        config: WebAccessConfig,
        *,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
        fetcher: FeedClient | None = None,
        impressions: ImpressionRecorder | None = None,
        article_fetcher: ArticleClient | None = None,
    ) -> None:
        self._state = state
        self._config = config
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._fetcher: FeedClient = fetcher if fetcher is not None else FeedFetcher(config)
        self._impressions = impressions
        self._article_fetcher: ArticleClient = article_fetcher or ArticleFetcher(
            ArticleFetchConfig(
                timeout_seconds=min(10.0, float(config.timeout_seconds)),
                max_bytes=min(512 * 1024, int(config.max_bytes)),
            )
        )
        self._last_reading: WebReading | None = None
        self._last_attempt_at: datetime | None = None
        self._day: date | None = None
        self._reads_today = 0
        self._source_cursor: int | None = None
        self._source_failures: dict[str, int] = {}
        self._source_skip_until: dict[str, datetime] = {}
        self._seen_title_keys: set[str] = set()

    @property
    def config(self) -> WebAccessConfig:
        return self._config

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled and self._config.sources)

    @property
    def last_reading(self) -> WebReading | None:
        return self._last_reading

    @property
    def reads_today(self) -> int:
        self._sync_day(self._now())
        return self._reads_today

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("自主上网的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _sync_day(self, moment: datetime) -> None:
        """跨日或首次访问时，从既有日志恢复当天的尝试次数和最近一次时间。"""

        day = moment.astimezone().date()
        if day == self._day:
            return
        self._day = day
        self._reads_today = 0
        self._last_attempt_at = None
        try:
            start, end = local_day_bounds(day)
            entries = self._state.events_between(start, end, limit=5000)
        except Exception:
            logger.exception("读取自主上网历史失败；本次按今日尚未尝试处理")
            return
        attempts = [
            entry
            for entry in entries
            if entry.kind in _ATTEMPT_KINDS
            and entry.occurred_at.astimezone().date() == day
        ]
        self._reads_today = len(attempts)
        if attempts:
            self._last_attempt_at = max(entry.occurred_at for entry in attempts).astimezone(
                timezone.utc
            )

    def due(self, *, now: datetime | None = None) -> bool:
        """现在是否适合发起一次自主阅读；不执行任何网络请求。"""

        if not self.enabled:
            return False
        moment = self._now(now)
        self._sync_day(moment)
        if self._reads_today >= self._config.max_reads_per_day:
            return False
        if self._last_attempt_at is None:
            pass
        elif moment - self._last_attempt_at < timedelta(
            minutes=self._config.cooldown_minutes
        ):
            return False
        return bool(self._ready_sources(moment))

    def _ordered_sources(self) -> list[FeedSource]:
        sources = self._config.sources
        if not sources:
            return []
        if self._source_cursor is None:
            self._source_cursor = self._rng.randrange(len(sources))
        cursor = self._source_cursor
        return [*sources[cursor:], *sources[:cursor]]

    def _ready_sources(self, moment: datetime) -> list[FeedSource]:
        return [
            source
            for source in self._ordered_sources()
            if self._source_skip_until.get(source.url, moment) <= moment
        ]

    def _advance_cursor(self) -> None:
        if self._config.sources and self._source_cursor is not None:
            self._source_cursor = (self._source_cursor + 1) % len(self._config.sources)

    def _rotate_after(self, source: FeedSource) -> None:
        """下一次从刚读成的源之后开始，避免健康源因前一个源失败而连读两次。"""

        try:
            index = self._config.sources.index(source)
        except ValueError:
            self._advance_cursor()
            return
        self._source_cursor = (index + 1) % len(self._config.sources)

    def _recent_seen_titles(self) -> set[str]:
        """从既有阅读日志和本次进程内已读记录汇总归一化标题，重启后仍然去重。"""

        seen = set(self._seen_title_keys)
        try:
            entries = self._state.recent_events_by_kinds(
                ("web_read",), limit=_SEEN_HISTORY_LIMIT
            )
        except Exception:
            logger.exception("读取近期订阅标题失败；至少使用本次进程内已读记录")
            return seen
        for entry in entries:
            title = entry.metadata.get("title") if isinstance(entry.metadata, dict) else None
            if isinstance(title, str) and title.strip():
                key = normalize_for_compare(title)
                if key:
                    seen.add(key)
        return seen

    @staticmethod
    def _fresh_items(
        items: tuple[FeedItem, ...], seen: set[str]
    ) -> tuple[FeedItem, ...]:
        """过滤已读标题与同源内重复标题；标题是纯文本，不会执行任何内容。"""

        fresh: list[FeedItem] = []
        local: set[str] = set()
        for item in items:
            key = normalize_for_compare(item.title)
            if not key or key in seen or key in local:
                continue
            local.add(key)
            fresh.append(item)
        return tuple(fresh)

    def _mark_source_failure(self, source: FeedSource, moment: datetime) -> None:
        failures = self._source_failures.get(source.url, 0) + 1
        self._source_failures[source.url] = failures
        delay = max(
            self._config.cooldown_minutes,
            _FAILURE_BACKOFF_MINUTES[min(failures - 1, len(_FAILURE_BACKOFF_MINUTES) - 1)],
        )
        self._source_skip_until[source.url] = moment + timedelta(minutes=delay)
        logger.info("订阅源暂时退避：%s，%d 分钟后重试", source.name, delay)

    def _mark_source_success(self, source: FeedSource) -> None:
        self._source_failures.pop(source.url, None)
        self._source_skip_until.pop(source.url, None)

    def _record(
        self, kind: str, message: str, metadata: dict[str, object]
    ) -> ActivityLogEntry | None:
        try:
            return self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("写入自主上网活动日志失败；不影响主循环")
            return None

    async def maybe_browse(self, *, now: datetime | None = None) -> WebReading | None:
        """到期时尝试读一个源；所有可预期失败都转成一条日志并安静返回。"""

        if not self.enabled:
            return None
        moment = self._now(now)
        self._sync_day(moment)
        if self._reads_today >= self._config.max_reads_per_day:
            return None
        if self._last_attempt_at is not None and moment - self._last_attempt_at < timedelta(
            minutes=self._config.cooldown_minutes
        ):
            return None
        ready = self._ready_sources(moment)
        if not ready:
            return None
        # 先占用一次额度：失败也会计入冷却与每日上限，避免错误时连续重试。
        self._last_attempt_at = moment
        self._reads_today += 1
        items: tuple[FeedItem, ...] = ()
        seen = self._recent_seen_titles()
        fresh_items: tuple[FeedItem, ...] = ()
        errors: list[tuple[FeedSource, str, str]] = []
        stale_sources: list[FeedSource] = []
        succeeded = False
        source = ready[0]
        last_attempted = ready[0]
        for candidate in ready[:_MAX_SOURCE_ATTEMPTS]:
            source = candidate
            last_attempted = candidate
            try:
                items = await self._fetcher.fetch(candidate)
            except asyncio.CancelledError:
                raise
            except WebFetchError as exc:
                self._mark_source_failure(candidate, moment)
                logger.warning(
                    "自主上网没读成（%s，原因码 %s）：%s", candidate.name, exc.code, exc
                )
                errors.append((candidate, str(exc), exc.code))
                continue
            except Exception:
                self._mark_source_failure(candidate, moment)
                logger.exception("自主上网出现未预期错误（%s）", candidate.name)
                errors.append((candidate, "unexpected_error", "unexpected_error"))
                continue
            self._mark_source_success(candidate)
            fresh_items = self._fresh_items(items, seen)
            if not fresh_items:
                # 这个源还能连上，但拿到的条目最近都看过；不记成源故障，换下一个源。
                stale_sources.append(candidate)
                continue
            succeeded = True
            break
        self._rotate_after(source if succeeded else last_attempted)
        if not succeeded:
            if errors:
                first_source, reason, code = errors[0]
                if code == "unexpected_error":
                    message = f"想自己上网看看「{first_source.name}」，这次出了点意外"
                    safe_reason = "unexpected_error"
                else:
                    tried = f"，试了 {len(errors)} 个源" if len(errors) > 1 else ""
                    message = (
                        f"想自己上网看看「{first_source.name}」{tried}，这次没读成：{reason}"
                    )
                    safe_reason = reason
                metadata: dict[str, object] = {
                    "source": first_source.name,
                    "host": first_source.host,
                    "reason": safe_reason,
                    "reason_code": code,
                    "attempted_sources": [item[0].name for item in errors],
                }
                if stale_sources:
                    metadata["stale_sources"] = [item.name for item in stale_sources]
            else:
                tried = f"，试了 {len(stale_sources)} 个源" if len(stale_sources) > 1 else ""
                message = f"想自己上网看看「{source.name}」{tried}，这次没有读到新内容"
                metadata = {
                    "source": source.name,
                    "host": source.host,
                    "reason": "no_unseen_items",
                    "reason_code": "no_unseen_items",
                    "attempted_sources": [item.name for item in stale_sources],
                }
            self._record("web_read_failed", message, metadata)
            return None
        item = self._rng.choice(fresh_items)
        self._seen_title_keys.add(normalize_for_compare(item.title))
        interest = await maybe_read_article(
            self._state.current,
            item,
            fetcher=self._article_fetcher,
            rng=self._rng,
        )
        article = interest.article
        reading_summary = (
            compose_web_summary(item.summary, article.text) if article is not None else item.summary
        )
        reading = WebReading(
            source=source.name,
            title=item.title,
            summary=reading_summary,
            item_count=len(items),
            fetched_at=moment,
            full_text=article.text if article is not None else "",
            full_read=article is not None,
            interest_score=interest.decision.score,
            interest_matches=interest.decision.matches,
            read_note=interest.read_note,
        )
        self._last_reading = reading
        logger.info(
            "自主上网读到：%s（%s，共 %d 条，%s）",
            reading.title,
            source.name,
            len(items),
            "读了正文" if reading.full_read else "只看标题摘要",
        )
        metadata: dict[str, object] = {
            "source": source.name,
            "host": source.host,
            "title": reading.title,
            "summary": reading.summary,
            "item_count": len(items),
            "summary_chars": len(reading.summary),
            "fresh_item_count": len(fresh_items),
            **interest_metadata(interest),
        }
        if errors:
            metadata["failed_sources"] = [item[0].name for item in errors]
        if stale_sources:
            metadata["stale_sources"] = [item.name for item in stale_sources]
        event = self._record(
            "web_read",
            (
                f"自己上网翻了翻「{source.name}」，看到「{reading.title}」，还点进去读了正文"
                if reading.full_read
                else f"自己上网翻了翻「{source.name}」，看到「{reading.title}」"
            ),
            metadata,
        )
        if event is not None and self._impressions is not None:
            try:
                card = self._impressions.record(
                    "reading",
                    topic=reading.source,
                    query=f"阅读「{reading.source}」",
                    source=reading.source,
                    title=reading.title,
                    summary=reading.summary,
                    event=event,
                    now=moment,
                )
                if card is not None:
                    reading = replace(reading, impression_id=card.id)
                    self._last_reading = reading
            except Exception:
                logger.exception("保存阅读见闻卡失败；阅读结果与审计仍在")
        return reading
