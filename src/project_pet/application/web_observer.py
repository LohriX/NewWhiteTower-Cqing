"""把活动日志里的自主上网记录整理成观察窗可用的只读视图。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from project_pet.domain.web_impressions import WEB_PROMOTION_LABELS
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)

_WEB_HISTORY_KINDS = ("web_search", "web_search_failed", "web_read", "web_read_failed")
_WEB_HISTORY_LIMIT = 80


@dataclass(frozen=True)
class WebResultView:
    """一条搜索结果的清洗文本；不保存也不展示可点击链接。"""

    title: str
    summary: str


@dataclass(frozen=True)
class WebSearchRecordView:
    occurred_at: datetime
    query: str
    topic: str
    source: str
    ok: bool
    results: tuple[WebResultView, ...] = ()
    reason: str = ""
    details_available: bool = True
    read_mode: str = "title_only"
    article_chars: int = 0
    article_excerpt: str = ""
    interest_note: str = ""


@dataclass(frozen=True)
class WebReadingRecordView:
    occurred_at: datetime
    source: str
    title: str
    summary: str
    ok: bool
    item_count: int = 0
    reason: str = ""
    details_available: bool = True
    read_mode: str = "title_only"
    article_chars: int = 0
    article_excerpt: str = ""
    interest_note: str = ""


@dataclass(frozen=True)
class WebAccessStatusView:
    reading_enabled: bool = False
    reading_reads_today: int = 0
    reading_daily_limit: int = 0
    search_enabled: bool = False
    search_searches_today: int = 0
    search_daily_limit: int = 0
    search_topics: tuple[str, ...] = ()


@dataclass(frozen=True)
class WebImpressionView:
    id: int
    kind: str
    kind_label: str
    topic: str
    query: str
    source: str
    title: str
    summary: str
    seen_at: datetime
    expires_at: datetime
    spoken: bool = False
    engaged: bool = False
    promoted: bool = False
    promotion_label: str = ""
    memory_id: int | None = None


def build_web_impressions(
    impressions: object | None, *, now: datetime, limit: int = 24
) -> tuple[WebImpressionView, ...]:
    """读取未到期的见闻卡；维修/未注入服务时按空列表展示。"""

    if impressions is None:
        return ()
    try:
        cards = impressions.list_active(now=now)
    except Exception:
        logger.exception("读取网上见闻卡失败；页面按暂无见闻显示")
        return ()
    views: list[WebImpressionView] = []
    for card in tuple(cards)[:limit]:
        reason = getattr(card, "promotion_reason", None)
        views.append(
            WebImpressionView(
                id=int(card.id),
                kind=str(card.kind),
                kind_label="搜索" if card.kind == "search" else "阅读",
                topic=_short_text(card.topic, "", 60),
                query=_short_text(card.query, "", 120),
                source=_short_text(card.source, "", 70),
                title=_short_text(card.title, "（无标题）", 160),
                summary=_short_text(card.summary, "", 500),
                seen_at=card.seen_at,
                expires_at=card.expires_at,
                spoken=card.spoken_at is not None,
                engaged=card.engaged_at is not None,
                promoted=card.memory_id is not None,
                promotion_label=WEB_PROMOTION_LABELS.get(reason, "") if reason else "",
                memory_id=int(card.memory_id) if card.memory_id is not None else None,
            )
        )
    return tuple(views)


def build_web_history(
    state: PetStateService,
) -> tuple[tuple[WebSearchRecordView, ...], tuple[WebReadingRecordView, ...]]:
    """从持久日志整理最近的上网与搜索记录；坏元数据不让观察窗崩溃。"""

    try:
        entries = state.recent_events_by_kinds(_WEB_HISTORY_KINDS, limit=_WEB_HISTORY_LIMIT)
    except Exception:
        logger.exception("读取自主上网历史失败；页面按暂无记录显示")
        return (), ()
    searches: list[WebSearchRecordView] = []
    readings: list[WebReadingRecordView] = []
    for entry in entries:
        metadata: Mapping[str, object] = (
            entry.metadata if isinstance(entry.metadata, Mapping) else {}
        )
        if entry.kind in {"web_search", "web_search_failed"}:
            query = _short_text(metadata.get("query"), "未记录查询词", 80)
            topic = _short_text(metadata.get("topic"), "", 40)
            source = _short_text(metadata.get("source"), "必应 RSS 搜索", 60)
            if entry.kind == "web_search":
                results, stored = _web_results(metadata)
                searches.append(
                    WebSearchRecordView(
                        occurred_at=entry.occurred_at,
                        query=query,
                        topic=topic,
                        source=source,
                        ok=True,
                        results=results,
                        details_available=stored,
                        read_mode=(
                            "full" if metadata.get("read_mode") == "full" else "title_only"
                        ),
                        article_chars=_non_negative_int(metadata.get("article_chars")),
                        article_excerpt=_short_text(metadata.get("article_excerpt"), "", 560),
                        interest_note=_short_text(metadata.get("interest_note"), "", 120),
                    )
                )
            else:
                searches.append(
                    WebSearchRecordView(
                        occurred_at=entry.occurred_at,
                        query=query,
                        topic=topic,
                        source=source,
                        ok=False,
                        reason=_short_text(metadata.get("reason"), "未知原因", 120),
                    )
                )
            continue
        source = _short_text(metadata.get("source"), "未知来源", 60)
        if entry.kind == "web_read":
            summary_raw = metadata.get("summary")
            readings.append(
                WebReadingRecordView(
                    occurred_at=entry.occurred_at,
                    source=source,
                    title=_short_text(metadata.get("title"), "", 160),
                    summary=_short_text(summary_raw, "", 320),
                    ok=True,
                    item_count=_non_negative_int(metadata.get("item_count")),
                    details_available=isinstance(summary_raw, str),
                    read_mode=(
                        "full" if metadata.get("read_mode") == "full" else "title_only"
                    ),
                    article_chars=_non_negative_int(metadata.get("article_chars")),
                    article_excerpt=_short_text(metadata.get("article_excerpt"), "", 560),
                    interest_note=_short_text(metadata.get("interest_note"), "", 120),
                )
            )
        elif entry.kind == "web_read_failed":
            readings.append(
                WebReadingRecordView(
                    occurred_at=entry.occurred_at,
                    source=source,
                    title="",
                    summary="",
                    ok=False,
                    reason=_short_text(metadata.get("reason"), "未知原因", 120),
                )
            )
    return tuple(searches), tuple(readings)


def build_web_status(
    reading: object | None, search: object | None
) -> WebAccessStatusView:
    """只读服务实时状态；未注入服务时按未启用展示。"""

    topics_raw = getattr(getattr(search, "config", None), "topics", ())
    topics = (
        tuple(str(topic) for topic in topics_raw[:12])
        if isinstance(topics_raw, (tuple, list))
        else ()
    )
    return WebAccessStatusView(
        reading_enabled=bool(getattr(reading, "enabled", False)),
        reading_reads_today=_safe_service_int(reading, "reads_today"),
        reading_daily_limit=_safe_config_int(reading, "max_reads_per_day"),
        search_enabled=bool(getattr(search, "enabled", False)),
        search_searches_today=_safe_service_int(search, "searches_today"),
        search_daily_limit=_safe_config_int(search, "max_searches_per_day"),
        search_topics=topics,
    )


def _short_text(value: object, default: str, limit: int) -> str:
    """把外部文本压成单行只读文本；控制字符和多余空白不进入界面。"""

    if not isinstance(value, str):
        return default
    cleaned = " ".join(value.split())
    if not cleaned:
        return default
    return cleaned if len(cleaned) <= limit else cleaned[:limit].rstrip() + "…"


def _web_results(metadata: Mapping[str, object]) -> tuple[tuple[WebResultView, ...], bool]:
    raw = metadata.get("results")
    if isinstance(raw, list):
        results: list[WebResultView] = []
        for item in raw[:8]:
            if not isinstance(item, Mapping):
                continue
            title = _short_text(item.get("title"), "", 160)
            summary = _short_text(item.get("summary"), "", 320)
            if title or summary:
                results.append(WebResultView(title=title, summary=summary))
        if results:
            return tuple(results), True
    # 0.31 增量前的旧记录只有 headline，没有完整结果列表。
    headline = _short_text(metadata.get("title"), "", 160)
    if headline:
        return (WebResultView(title=headline, summary=""),), False
    return (), True


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _safe_service_int(service: object | None, attribute: str) -> int:
    try:
        return _non_negative_int(getattr(service, attribute, 0))
    except Exception:
        return 0


def _safe_config_int(service: object | None, attribute: str) -> int:
    try:
        return _non_negative_int(getattr(getattr(service, "config", None), attribute, 0))
    except Exception:
        return 0
