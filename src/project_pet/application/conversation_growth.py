"""把真实对话里的主题与情绪转成可解释、封顶的成长分。

只读最近 14 天的聊天记录，由本地关键词规则判断话题；不调用模型、不保存新的
人格计数器，也不会因为用户少聊或聊得普通而扣分。结果用于成长轴的小幅加分、
观察窗依据，以及目标灵感上下文里的“最近共同经历”。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

_WINDOW_DAYS = 14
_MAX_MESSAGES = 120
_AXIS_CAPS = {
    "curiosity": 3.0,
    "affinity": 3.2,
    "playfulness": 2.8,
    "orderliness": 2.6,
    "resilience": 2.8,
}


@dataclass(frozen=True)
class _TopicRule:
    name: str
    keywords: tuple[str, ...]
    weights: tuple[tuple[str, float], ...]


_TOPIC_RULES: tuple[_TopicRule, ...] = (
    _TopicRule(
        "科技与新知",
        ("人工智能", "ai", "模型", "编程", "代码", "软件", "电脑", "算法", "芯片", "机器人", "开源", "python", "科技", "程序员", "数据库"),
        (("curiosity", 0.25),),
    ),
    _TopicRule(
        "科学探索",
        ("科学", "宇宙", "太空", "天文", "物理", "生物", "研究", "实验", "数学", "为什么", "知识", "历史", "考古"),
        (("curiosity", 0.25),),
    ),
    _TopicRule(
        "阅读与创作",
        ("书", "文章", "写作", "写", "画", "音乐", "电影", "摄影", "设计", "创作", "诗", "故事", "灵感", "小说"),
        (("playfulness", 0.22), ("curiosity", 0.08)),
    ),
    _TopicRule(
        "动物与自然",
        ("猫", "狗", "动物", "宠物", "植物", "花", "鸟", "海洋", "山", "旅行", "散步", "公园", "自然"),
        (("curiosity", 0.18), ("affinity", 0.06)),
    ),
    _TopicRule(
        "玩耍与幽默",
        ("游戏", "玩", "笑话", "梗", "猜拳", "好玩", "玩具", "幽默", "哈哈", "逗"),
        (("playfulness", 0.28), ("affinity", 0.08)),
    ),
    _TopicRule(
        "陪伴与心情",
        ("喜欢你", "想你", "陪你", "抱抱", "摸摸", "谢谢", "辛苦", "晚安", "早安", "开心", "难过", "累", "孤单", "焦虑", "害怕", "委屈", "生气", "心里", "爱你", "朋友", "陪伴", "夸", "放心"),
        (("affinity", 0.28),),
    ),
    _TopicRule(
        "计划与整理",
        ("计划", "安排", "整理", "步骤", "复习", "学习", "工作", "项目", "任务", "待办", "时间表", "总结", "笔记", "复盘", "清单"),
        (("orderliness", 0.26),),
    ),
    _TopicRule(
        "鼓励与坚持",
        ("加油", "坚持", "别放弃", "没关系", "慢慢来", "你可以的", "再试一次", "失败了", "做不好", "难熬", "撑住", "继续", "试试"),
        (("resilience", 0.28), ("affinity", 0.06)),
    ),
)

@dataclass(frozen=True)
class ConversationGrowth:
    """最近对话对五条成长轴的贡献；全部为 0 表示还没有可用的对话。"""

    user_count: int = 0
    pet_count: int = 0
    active_days: int = 0
    curiosity: float = 0.0
    affinity: float = 0.0
    playfulness: float = 0.0
    orderliness: float = 0.0
    resilience: float = 0.0
    topics: tuple[str, ...] = ()
    evidence_items: tuple[tuple[str, str], ...] = ()
    prompt_lines: tuple[str, ...] = ()

    @property
    def active(self) -> bool:
        return self.user_count > 0

    def bonus(self, key: str) -> float:
        if key in _AXIS_CAPS:
            return float(getattr(self, key))
        return 0.0

    def evidence_for(self, key: str) -> str:
        for name, text in self.evidence_items:
            if name == key:
                return text
        return ""


def _matches_keyword(text: str, keyword: str) -> bool:
    if keyword.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None
    return keyword in text


def _role_value(message: Any) -> str:
    return str(getattr(getattr(message, "role", None), "value", getattr(message, "role", ""))).lower()


def _kind_value(message: Any) -> str:
    return str(getattr(getattr(message, "kind", None), "value", getattr(message, "kind", ""))).lower()


def _clean(text: object, limit: int) -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _aware(value: object) -> datetime | None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def analyze_conversations(
    messages: Iterable[Any] | None,
    *,
    now: datetime | None = None,
    window_days: int = _WINDOW_DAYS,
    limit: int = _MAX_MESSAGES,
) -> ConversationGrowth:
    """从最近消息里提取五轴加分与简短共同经历；坏消息会被跳过而不抛错。"""

    moment = now or datetime.now(timezone.utc)
    moment = _aware(moment)
    if moment is None:
        raise ValueError("对话成长分析的时间必须带时区")
    if not 1 <= int(window_days) <= 60 or not 1 <= int(limit) <= 500:
        raise ValueError("对话成长分析窗口不合法")
    cutoff = moment - timedelta(days=int(window_days))
    windowed: list[tuple[datetime, Any]] = []
    for message in messages or ():
        if message is None or _kind_value(message) == "error":
            continue
        created = _aware(getattr(message, "created_at", None))
        if created is None or created < cutoff or created > moment + timedelta(minutes=5):
            continue
        if _role_value(message) not in {"user", "assistant"}:
            continue
        windowed.append((created, message))
    windowed.sort(key=lambda pair: pair[0])
    windowed = windowed[-int(limit) :]

    points = {key: 0.0 for key in _AXIS_CAPS}
    topic_counts: Counter[str] = Counter()
    axis_topics: dict[str, Counter[str]] = {key: Counter() for key in _AXIS_CAPS}
    user_count = 0
    pet_count = 0
    active_days: set[object] = set()

    for created, message in windowed:
        role = _role_value(message)
        content = _clean(getattr(message, "content", ""), 2000)
        if not content:
            continue
        if role == "assistant":
            pet_count += 1
            continue
        if role != "user":
            continue
        user_count += 1
        active_days.add(created.astimezone().date())
        normalized = content.casefold()
        matched: list[_TopicRule] = []
        for rule in _TOPIC_RULES:
            if not any(_matches_keyword(normalized, keyword.casefold()) for keyword in rule.keywords):
                continue
            matched.append(rule)
            topic_counts[rule.name] += 1
            if topic_counts[rule.name] > 8:
                continue
            for axis, weight in rule.weights:
                points[axis] += weight
                axis_topics[axis][rule.name] += 1
        # 愿意坐下来认真聊，本身就是亲近；话题加成之外只给很小的一点。
        if user_count <= 8:
            points["affinity"] += 0.12
        if "?" in content or "？" in content or len(content) >= 24:
            points["affinity"] += 0.02

    rounded = {axis: round(min(cap, points[axis]), 2) for axis, cap in _AXIS_CAPS.items()}
    evidence_items: list[tuple[str, str]] = []
    for axis in ("curiosity", "affinity", "playfulness", "orderliness", "resilience"):
        bonus = rounded[axis]
        if bonus <= 0:
            continue
        top_topics = [name for name, _count in axis_topics[axis].most_common(2)]
        if top_topics:
            topics_text = "、".join(f"「{name}」" for name in top_topics)
            evidence_items.append((axis, f"最近和你的对话常聊到{topics_text}"))
        elif axis == "affinity":
            evidence_items.append((axis, f"最近认真聊了 {user_count} 次，让它更愿意亲近"))
    recent = windowed[-10:]
    lines: list[str] = []
    for created, message in recent:
        content = _clean(getattr(message, "content", ""), 72)
        if not content:
            continue
        speaker = "你说" if _role_value(message) == "user" else "它说"
        local = created.astimezone()
        lines.append(f"- {local:%m-%d %H:%M} {speaker}：{content}")
    topics = tuple(name for name, _count in topic_counts.most_common(4))
    return ConversationGrowth(
        user_count=user_count,
        pet_count=pet_count,
        active_days=len(active_days),
        curiosity=rounded["curiosity"],
        affinity=rounded["affinity"],
        playfulness=rounded["playfulness"],
        orderliness=rounded["orderliness"],
        resilience=rounded["resilience"],
        topics=topics,
        evidence_items=tuple(evidence_items),
        prompt_lines=tuple(lines[-4:]),
    )


__all__ = ["ConversationGrowth", "analyze_conversations"]
