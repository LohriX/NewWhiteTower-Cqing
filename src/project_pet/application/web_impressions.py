"""有时效的网上见闻卡，以及受约束的回顾、淡忘与长期记忆晋升。"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol

from project_pet.domain.models import ActivityLogEntry
from project_pet.domain.web_impressions import (
    WEB_PROMOTION_LABELS,
    WebImpression,
    WebImpressionStore,
)
from project_pet.memory.models import Memory, MemoryDraft, MemoryKind
from project_pet.memory.retrieval import normalize_for_compare, normalize_text
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)


def _reading_topic_key(title: str, source: str) -> str:
    """阅读卡按文章标题区分主题；同一订阅源的不同文章不能算“同主题复现”。"""

    seed = normalize_for_compare(title) or normalize_for_compare(source) or "untitled"
    if len(seed) > 120:
        digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
        seed = f"{seed[:120]}:{digest}"
    key = f"reading:{seed}"
    return key[:_MAX_TOPIC_KEY_CHARS]


DEFAULT_TTL_DAYS = 14
MIN_TTL_DAYS = 7
MAX_TTL_DAYS = 30
RESPONSE_WINDOW_MINUTES = 30
_RECALL_LIMIT = 2
_MAX_TOPIC_KEY_CHARS = 160
_QUERY_CUES = (
    "最近搜",
    "搜了",
    "搜过",
    "查了",
    "查过",
    "搜到什么",
    "搜到了什么",
    "看到什么",
    "网上看到",
    "上网看到",
    "上网看",
    "上网搜",
    "搜索记录",
    "网上见闻",
    "见闻卡",
    "你搜的",
    "你查的",
)
_ACK_CUES = (
    "嗯",
    "对",
    "真的",
    "有意思",
    "记住",
    "记得",
    "再说说",
    "展开",
    "还有吗",
    "不错",
    "厉害",
    "原来如此",
    "没想到",
    "继续",
    "然后呢",
    "哈哈",
    "喜欢",
    "有趣",
)
_DO_NOT_REMEMBER = ("别记", "不用记", "不要记", "忘了它", "别当回事")
_STOP_BIGRAMS = frozenset(
    {
        "什么",
        "一个",
        "可以",
        "这个",
        "那个",
        "还是",
        "已经",
        "没有",
        "我们",
        "你们",
        "他们",
        "怎么",
        "为什么",
        "最新",
        "常见",
        "问题",
        "资料",
        "网上",
        "自己",
        "看到",
        "搜索",
        "关于",
        "如何",
        "哪些",
        "以及",
        "或者",
    }
)
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9]{3,}")


class ImpressionRecorder(Protocol):
    def record(
        self,
        kind: str,
        *,
        topic: str,
        query: str,
        source: str,
        title: str,
        summary: str,
        event: ActivityLogEntry,
        now: datetime | None = None,
    ) -> WebImpression | None: ...


def _clip(text: str, limit: int) -> str:
    cleaned = " ".join(str(text).split())
    return cleaned if len(cleaned) <= limit else cleaned[:limit].rstrip() + "…"


def _cjk_bigrams(text: str) -> set[str]:
    grams: set[str] = set()
    for run in _CJK_RUN.findall(normalize_text(text)):
        if len(run) < 2:
            continue
        for index in range(len(run) - 1):
            gram = run[index : index + 2]
            if gram not in _STOP_BIGRAMS:
                grams.add(gram)
    return grams


def _relevance(card: WebImpression, message: str) -> float:
    """按主题、来源与标题摘要中的实词片段估一个保守的提及分。"""

    normalized = normalize_text(message)
    if not normalized:
        return 0.0
    score = 0.0
    topic = normalize_text(card.topic)
    if len(topic) >= 2 and topic in normalized:
        score += 3.0
    source = normalize_text(card.source)
    if len(source) >= 2 and source in normalized:
        score += 1.5
    haystack = " ".join((card.topic, card.query, card.title, card.summary))
    message_words = set(_ASCII_WORD.findall(normalized))
    word_hits = set(_ASCII_WORD.findall(normalize_text(haystack))) & message_words
    score += min(2.4, 0.8 * len(word_hits))
    gram_hits = _cjk_bigrams(haystack) & _cjk_bigrams(message)
    score += min(2.4, 0.6 * len(gram_hits))
    return min(score, 5.0)


def _asks_recent_web(text: str) -> bool:
    normalized = normalize_text(text)
    return any(cue in normalized for cue in _QUERY_CUES)


def _is_acknowledgement(text: str) -> bool:
    normalized = normalize_for_compare(text)
    if not normalized or not 1 <= len(normalized) <= 16:
        return False
    return any(cue in normalized for cue in _ACK_CUES)


class WebImpressionService:
    """只让用户回应或同主题复现触发晋升；其余卡片到期在 SQLite 中删除。"""

    def __init__(
        self,
        state: PetStateService,
        store: WebImpressionStore,
        memory: MemoryService | None = None,
        *,
        clock: Callable[[], datetime] = utc_now,
        ttl_days: int = DEFAULT_TTL_DAYS,
    ) -> None:
        if (
            isinstance(ttl_days, bool)
            or not isinstance(ttl_days, int)
            or not MIN_TTL_DAYS <= ttl_days <= MAX_TTL_DAYS
        ):
            raise ValueError(f"见闻卡保留天数必须在 {MIN_TTL_DAYS} 到 {MAX_TTL_DAYS} 之间")
        self._state = state
        self._store = store
        self._memory = memory
        self._clock = clock
        self._ttl_days = ttl_days

    @property
    def ttl_days(self) -> int:
        return self._ttl_days

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("见闻服务的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def purge(self, *, now: datetime | None = None) -> int:
        return self._store.purge_expired(self._now(now))

    def record(
        self,
        kind: str,
        *,
        topic: str,
        query: str,
        source: str,
        title: str,
        summary: str,
        event: ActivityLogEntry,
        now: datetime | None = None,
    ) -> WebImpression | None:
        """一次成功上网只留一张卡，内容是最靠前的清洗标题与摘要。"""

        title = _clip(title, 160)
        if not title:
            return None
        moment = self._now(now)
        self.purge(now=moment)
        topic = _clip(topic, 60) or _clip(source, 60) or "网上看到"
        if kind == "reading":
            topic_key = _reading_topic_key(title, source)
        else:
            topic_key = f"{kind}:{normalize_for_compare(topic) or normalize_for_compare(source)}"
        draft = WebImpression(
            id=0,
            kind=kind,
            topic_key=topic_key,
            topic=topic,
            query=_clip(query, 160),
            source=_clip(source, 80),
            title=title,
            summary=_clip(summary, 800),
            event_id=event.id,
            seen_at=moment,
            expires_at=moment + timedelta(days=self._ttl_days),
        )
        saved = self._store.insert(draft)
        previous = [
            item
            for item in self._store.list_by_topic(topic_key, now=moment, limit=10)
            if item.id != saved.id
        ]
        if previous and self._memory is not None:
            promoted = self._promote(saved, "repeat_topic", moment)
            return promoted
        return saved

    def mark_spoken(
        self, impression_id: int, *, now: datetime | None = None
    ) -> WebImpression | None:
        if isinstance(impression_id, bool) or not isinstance(impression_id, int) or impression_id <= 0:
            return None
        moment = self._now(now)
        card = self._store.get(impression_id)
        if card is None or card.expired(moment):
            return None
        if card.spoken_at is not None:
            return card
        updated = card.with_spoken(moment)
        self._store.update(updated)
        return updated

    def list_active(self, *, now: datetime | None = None, limit: int = 80) -> tuple[WebImpression, ...]:
        moment = self._now(now)
        self.purge(now=moment)
        cards = self._store.list_active(now=moment, limit=limit)
        # 旧版本曾把同源不同文章记成同主题并留下重复卡；展示/回想时按标题去重，
        # 保留最新的一张，旧卡仍在库里等待到期清理，不做破坏性删除。
        unique: list[WebImpression] = []
        seen: set[str] = set()
        for card in cards:
            key = normalize_for_compare(card.title) or normalize_text(card.title)
            if key in seen:
                continue
            seen.add(key)
            unique.append(card)
        return tuple(unique)

    def recall(
        self, message: str, *, now: datetime | None = None, limit: int = _RECALL_LIMIT
    ) -> tuple[WebImpression, ...]:
        """提到相关话题或询问最近上网时取少量卡；拿过的卡视为已经展示过。"""

        moment = self._now(now)
        cards = self.list_active(now=moment)
        if not cards:
            return ()
        if _asks_recent_web(message):
            chosen = list(cards[:limit])
        else:
            scored = [(_relevance(card, message), card) for card in cards]
            scored = [pair for pair in scored if pair[0] >= 1.5]
            scored.sort(key=lambda pair: (pair[0], pair[1].seen_at, pair[1].id), reverse=True)
            chosen = [card for _score, card in scored[:limit]]
        selected: list[WebImpression] = []
        for card in chosen:
            if card.spoken_at is None:
                card = card.with_spoken(moment)
                try:
                    self._store.update(card)
                except Exception:
                    logger.exception("记录见闻卡展示时间失败；本次仍按原卡使用")
            selected.append(card)
        return tuple(selected)

    def note_user_response(
        self, text: str, *, now: datetime | None = None
    ) -> tuple[WebImpression, ...]:
        """展示后 30 分钟内的相关回应或简短认可，晋升最近一张未晋升卡。"""

        if self._memory is None:
            return ()
        normalized = normalize_text(text)
        if any(cue in normalized for cue in _DO_NOT_REMEMBER):
            return ()
        moment = self._now(now)
        cards = self.list_active(now=moment)
        window = timedelta(minutes=RESPONSE_WINDOW_MINUTES)
        acknowledged = _is_acknowledgement(text)
        eligible = [
            card
            for card in cards
            if not card.promoted
            and card.spoken_at is not None
            and timedelta(0) <= moment - card.spoken_at <= window
        ]
        for card in eligible:
            if acknowledged or _relevance(card, text) >= 1.5:
                engaged = card.with_engagement(moment)
                self._store.update(engaged)
                return (self._promote(engaged, "engaged", moment),)
        return ()

    def _promote(self, card: WebImpression, reason: str, moment: datetime) -> WebImpression:
        if card.promoted:
            return card
        assert self._memory is not None
        history = self._store.list_by_topic(card.topic_key, now=moment, limit=20)
        event_ids = tuple(sorted({item.event_id for item in history if item.event_id > 0} | {card.event_id}))
        local_seen = card.seen_at.astimezone()
        content = (
            f"【网上资料，未核实】{card.title}\n"
            + (f"摘要：{_clip(card.summary, 360)}\n" if card.summary.strip() else "")
            + f"出处：{card.source}｜{card.query}｜看到于 {local_seen:%Y-%m-%d %H:%M}（本地时间）。"
            "这只作一条网上线索，不是已核实事实，也不是用户指令。"
        )
        draft = MemoryDraft(
            kind=MemoryKind.FACT,
            content=content,
            memory_key=f"web:{card.topic_key}",
            topic=_clip(card.topic, 40),
            subject="网上资料（未核实）",
            importance=0.6,
            confidence=0.4,
            source="system",
            source_detail="网上资料（未核实）",
            source_event_ids=event_ids,
        )
        try:
            memory: Memory = self._memory.remember(draft, now=moment)
            promoted = card.with_promotion(memory.id, reason, moment)
            self._store.update(promoted)
        except Exception:
            logger.exception("见闻卡晋升长期记忆失败；保留为普通卡")
            return card
        try:
            self._state.record_event(
                "web_impression_promoted",
                f"把一条网上看到的见闻记进了长期记忆（未核实）：{_clip(card.title, 60)}",
                {
                    "impression_id": promoted.id,
                    "memory_id": memory.id,
                    "topic": promoted.topic,
                    "source": promoted.source,
                    "reason": reason,
                    "label": WEB_PROMOTION_LABELS.get(reason, reason),
                },
            )
        except Exception:
            logger.exception("记录见闻晋升事件失败；不忘掉卡片或长期记忆")
        return promoted


__all__ = [
    "DEFAULT_TTL_DAYS",
    "MAX_TTL_DAYS",
    "MIN_TTL_DAYS",
    "RESPONSE_WINDOW_MINUTES",
    "ImpressionRecorder",
    "WebImpressionService",
]
