"""上网时的兴趣判断：先看标题摘要，足够感兴趣才点开正文。

判断完全在本地完成，不调用模型；它只决定要不要多花一次网络请求，不改变额度、
权限或任何状态。真正的链接安全校验由 :mod:`project_pet.environment.article` 负责。
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from dataclasses import dataclass

from project_pet.domain.models import Activity, InternalState, Mood
from project_pet.environment.article import ArticleClient, ArticlePage, validate_article_link
from project_pet.environment.web import FeedItem, WebFetchError

logger = logging.getLogger(__name__)

DEFAULT_INTEREST_THRESHOLD = 0.55

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "科技": (
        "人工智能", "ai", "大模型", "模型", "机器人", "芯片", "编程", "代码", "软件",
        "电脑", "手机", "互联网", "算法", "科技", "数码", "开源", "python", "javascript",
        "linux", "github", "数据库", "应用", "程序员", "开发",
    ),
    "科学": (
        "科学", "物理", "化学", "生物", "天文", "宇宙", "太空", "研究", "实验", "数学",
        "医学", "健康", "量子", "为什么", "知识", "历史", "考古", "发现",
    ),
    "动物": (
        "猫", "狗", "动物", "宠物", "熊猫", "鲸", "昆虫", "海洋", "恐龙", "鸟", "鱼",
        "保护", "野生", "动物园", "习性",
    ),
    "自然": (
        "自然", "植物", "花", "森林", "山", "河", "旅行", "城市", "公园", "散步",
        "天气", "气候", "风景", "户外",
    ),
    "文化": (
        "书", "读书", "文学", "电影", "音乐", "艺术", "摄影", "设计", "建筑", "游戏",
        "动漫", "手工", "绘画", "写作", "故事", "诗", "文化", "创意",
    ),
    "生活": (
        "美食", "咖啡", "茶", "家居", "收纳", "整理", "工具", "效率", "工作", "学习",
        "阅读", "心情", "心理", "关系", "朋友", "睡眠", "生活", "日常",
    ),
    "社会": (
        "社会", "经济", "商业", "创业", "政策", "教育", "社区", "新闻", "城市", "旅行",
    ),
}

_INTEREST_CATEGORIES: dict[str, tuple[str, ...]] = {
    "探索新事物": ("科技", "科学", "动物", "自然", "社会"),
    "观察四周": ("科学", "动物", "自然", "文化", "社会", "生活"),
    "整理收藏": ("科技", "文化", "生活"),
}

_MOOD_BONUS: dict[Mood, float] = {
    Mood.CURIOUS: 0.14,
    Mood.CHEERFUL: 0.06,
    Mood.FOCUSED: 0.02,
    Mood.CALM: 0.0,
    Mood.CONFUSED: -0.08,
    Mood.TIRED: -0.16,
}


@dataclass(frozen=True)
class InterestDecision:
    score: float
    interested: bool
    matches: tuple[str, ...] = ()


@dataclass(frozen=True)
class InterestRead:
    """一次阅读选择的结果；没有请求正文时 article 必为 None。"""

    decision: InterestDecision
    article: ArticlePage | None = None
    attempted: bool = False
    failure_code: str = ""
    failure_reason: str = ""
    read_note: str = ""

    @property
    def full_read(self) -> bool:
        return self.article is not None


def _matches_keyword(text: str, keyword: str) -> bool:
    if keyword.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None
    return keyword in text


def _matched_categories(text: str) -> tuple[str, ...]:
    normalized = text.casefold()
    return tuple(
        category
        for category, keywords in _CATEGORY_KEYWORDS.items()
        if any(_matches_keyword(normalized, keyword.casefold()) for keyword in keywords)
    )


def assess_interest(
    state: InternalState,
    *,
    title: str,
    summary: str = "",
    topic: str = "",
    rng: random.Random | None = None,
    threshold: float = DEFAULT_INTEREST_THRESHOLD,
) -> InterestDecision:
    """按好奇心、精力、既有兴趣与当下心情估一个 0–1 的想不想深读分数。"""

    if not isinstance(state, InternalState):
        raise TypeError("state 必须是 InternalState")
    if state.activity is Activity.SLEEP or float(state.energy) < 20.0:
        return InterestDecision(score=0.0, interested=False)
    text = f"{title} {summary}".strip()
    matched = _matched_categories(text)
    topic_matched = _matched_categories(topic) if topic else ()
    score = (
        0.10
        + 0.32 * (float(state.curiosity) / 100.0)
        + 0.10 * (float(state.energy) / 100.0)
        + _MOOD_BONUS.get(state.mood, 0.0)
    )
    match_bonus = 0.0
    normalized = text.casefold()
    for name, value in state.interest_map.items():
        if value <= 0:
            continue
        categories = _INTEREST_CATEGORIES.get(name)
        if categories is not None:
            if any(category in matched for category in categories):
                match_bonus += float(value) * 0.22
        elif name and _matches_keyword(normalized, name.casefold()):
            match_bonus += float(value) * 0.25
    score += min(0.25, match_bonus)
    if matched and topic_matched and set(matched) & set(topic_matched):
        score += 0.12
    elif topic and topic.casefold() in normalized:
        score += 0.06
    if len(summary.strip()) >= 40:
        score += 0.04
    elif summary.strip():
        score += 0.02
    jitter = (rng if rng is not None else random).uniform(-0.12, 0.12)
    score = round(max(0.02, min(0.98, score + jitter)), 4)
    return InterestDecision(
        score=score,
        interested=score >= threshold,
        matches=matched,
    )


async def maybe_read_article(
    state: InternalState,
    item: FeedItem,
    *,
    fetcher: ArticleClient,
    rng: random.Random | None = None,
    topic: str = "",
) -> InterestRead:
    """只有足够感兴趣才校验并打开链接；不感兴趣时一次网络请求都不发。"""

    decision = assess_interest(
        state,
        title=item.title,
        summary=item.summary,
        topic=topic,
        rng=rng,
    )
    if not decision.interested:
        return InterestRead(
            decision=decision,
            read_note="这次只看了标题和摘要，没有特别想点进去。",
        )
    link = str(getattr(item, "link", "") or "").strip()
    if not link:
        return InterestRead(
            decision=decision,
            read_note="有点好奇，但这条没有可以打开的链接，只看了标题和摘要。",
        )
    try:
        validate_article_link(link)
    except WebFetchError as exc:
        return InterestRead(
            decision=decision,
            attempted=True,
            failure_code=exc.code,
            failure_reason=str(exc),
            read_note="想点进去看看，但链接没通过安全检查，只看了标题和摘要。",
        )
    try:
        article = await fetcher.fetch(link)
    except asyncio.CancelledError:
        raise
    except WebFetchError as exc:
        return InterestRead(
            decision=decision,
            attempted=True,
            failure_code=exc.code,
            failure_reason=str(exc),
            read_note=f"想点进去读正文，但这次没打开：{exc}",
        )
    except Exception:
        logger.exception("读取正文出现未预期错误；只保留标题和摘要")
        return InterestRead(
            decision=decision,
            attempted=True,
            failure_code="unexpected_error",
            failure_reason="正文读取出现未预期错误",
            read_note="想点进去读正文，但这次没打开。",
        )
    if not isinstance(article, ArticlePage):
        return InterestRead(
            decision=decision,
            attempted=True,
            failure_code="invalid_result",
            failure_reason="正文读取返回了无效结果",
            read_note="想点进去读正文，但这次没打开。",
        )
    return InterestRead(decision=decision, article=article, attempted=True)


def compose_web_summary(summary: str, article_text: str, *, limit: int = 760) -> str:
    """把摘要与正文摘录压成见闻卡可存的一段纯文本；没有正文时保持原摘要。"""

    base = " ".join(str(summary).split())
    body = " ".join(str(article_text).split())
    if not body:
        return base[:limit]
    prefix = (f"{base} " if base else "") + "正文摘录："
    available = max(40, limit - len(prefix))
    return (prefix + body[:available]).strip()


def interest_metadata(read: InterestRead) -> dict[str, object]:
    """写入活动日志的安全审计字段；原文链接与正文全文都不会落库。"""

    metadata: dict[str, object] = {
        "read_mode": "full" if read.full_read else "title_only",
        "interest_score": read.decision.score,
        "interest_matches": list(read.decision.matches),
    }
    if read.read_note:
        metadata["interest_note"] = read.read_note
    if read.article is not None:
        metadata.update(
            {
                "article_host": read.article.host,
                "article_chars": read.article.char_count,
                "article_excerpt": read.article.text[:1600],
                "article_truncated": read.article.truncated,
            }
        )
    if read.failure_code:
        metadata["full_read_failed"] = read.failure_code
        metadata["full_read_reason"] = read.failure_reason
    return metadata
