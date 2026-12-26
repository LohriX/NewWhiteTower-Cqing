"""纯本地中文检索特征与排序；不调用嵌入模型或外部服务。"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from datetime import datetime, timezone

from project_pet.memory.models import Memory, MemoryHit

_CJK = r"\u3400-\u4dbf\u4e00-\u9fff"
_TOKEN_RE = re.compile(rf"[0-9a-zA-Z]+|[{_CJK}]+")
_COMPARE_RE = re.compile(rf"[0-9a-zA-Z{_CJK}]")


def normalize_text(value: str) -> str:
    """用于展示匹配的规范化：兼容全角、忽略大小写和多余空白。"""

    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def normalize_for_compare(value: str) -> str:
    """用于判断是否同一句话：去空白与标点，只保留文字和数字。"""

    return "".join(_COMPARE_RE.findall(normalize_text(value)))


def _tokens(value: str) -> tuple[str, ...]:
    return tuple(_TOKEN_RE.findall(normalize_text(value)))


def lexical_features(query: str, *, max_features: int = 32) -> tuple[str, ...]:
    """中文双字词片段与英文词，用于在候选记忆中衡量关键词覆盖。"""

    features: list[str] = []
    seen: set[str] = set()
    for token in _tokens(query):
        if token.isascii():
            items = (token,) if len(token) >= 2 else ()
        elif len(token) <= 2:
            items = (token,)
        else:
            items = tuple(token[index : index + 2] for index in range(len(token) - 1))
        for item in items:
            if item not in seen:
                seen.add(item)
                features.append(item)
                if len(features) >= max_features:
                    return tuple(features)
    return tuple(features)


def fts_trigram_query(query: str, *, max_terms: int = 40) -> str | None:
    """SQLite FTS5 trigram 只索引三个字符片段；短查询交给 LIKE 兜底。"""

    terms: list[str] = []
    seen: set[str] = set()
    for token in _tokens(query):
        if token.isascii():
            items = (token,) if len(token) >= 3 else ()
        elif len(token) >= 3:
            items = tuple(token[index : index + 3] for index in range(len(token) - 2))
        else:
            items = ()
        for item in items:
            if item not in seen:
                seen.add(item)
                terms.append(item)
                if len(terms) >= max_terms:
                    break
        if len(terms) >= max_terms:
            break
    if not terms:
        return None
    return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)


def memory_lexical_score(query: str, memory: Memory) -> float:
    features = lexical_features(query)
    if not features:
        return 0.0
    haystack = normalize_for_compare(
        " ".join(
            value
            for value in (memory.content, memory.topic, memory.subject, memory.stance)
            if value
        )
    )
    if not haystack:
        return 0.0
    matched = sum(1 for feature in features if normalize_for_compare(feature) in haystack)
    return matched / len(features)


def recency_score(
    moment: datetime,
    now: datetime,
    *,
    half_life_days: float = 14.0,
) -> float:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("记忆时间必须带时区")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("检索时间必须带时区")
    if not math.isfinite(half_life_days) or half_life_days <= 0:
        raise ValueError("half_life_days 必须是正数")
    age_seconds = max(0.0, (now - moment.astimezone(timezone.utc)).total_seconds())
    age_days = age_seconds / 86400.0
    return max(0.0, min(1.0, 0.5 ** (age_days / half_life_days)))


def rank_memories(
    candidates: Sequence[Memory],
    *,
    query: str = "",
    now: datetime,
    context_terms: Sequence[str] = (),
    half_life_days: float = 14.0,
) -> tuple[MemoryHit, ...]:
    """按关键词覆盖、重要度、新近度与当前情境综合排序；只返回生效中的记忆。"""

    context_text = " ".join(term for term in context_terms if term and term.strip())
    context_features = lexical_features(context_text)
    hits: list[MemoryHit] = []
    for memory in candidates:
        if memory.status.value != "active":
            continue
        lexical = memory_lexical_score(query, memory)
        importance = float(memory.importance)
        recency = recency_score(memory.updated_at, now, half_life_days=half_life_days)
        if context_features:
            haystack = normalize_for_compare(
                " ".join(
                    value
                    for value in (memory.content, memory.topic, memory.subject, memory.stance)
                    if value
                )
            )
            context = sum(
                1 for feature in context_features if normalize_for_compare(feature) in haystack
            ) / len(context_features)
        else:
            context = 0.0
        score = (
            0.55 * lexical
            + 0.20 * importance
            + 0.15 * recency
            + 0.10 * context
        )
        hits.append(
            MemoryHit(
                memory=memory,
                score=round(score, 6),
                lexical=round(lexical, 6),
                importance=round(importance, 6),
                recency=round(recency, 6),
                context=round(context, 6),
            )
        )
    hits.sort(key=lambda hit: (-hit.score, -hit.memory.updated_at.timestamp(), -hit.memory.id))
    return tuple(hits)
