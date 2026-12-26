"""低频反思：让模型只负责"把已经发生的事说得更像自己"。

分工是刻意划死的：

* 每日自述与长期记忆都由本地规则先写好，任何时刻都可用；
* 只在配置了 ``reflect`` 角色、且该角色预算可用时，才额外请求一次或两次模型；
* 调用失败、超预算、返回不可解析，一律静默回退到本地结果，自主循环不受影响。

这样模型永远不会决定桌宠做什么——它只是把事实换一种说法，或者从当天的事件里
挑出值得长期记住的几条。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone

from project_pet.application.narrative import NarrativeService, local_day_bounds
from project_pet.autonomy.goals import GOAL_TEMPLATES
from project_pet.autonomy.models import GoalWish
from project_pet.cognition.service import CognitionService
from project_pet.domain.models import ActivityLogEntry, SelfDay
from project_pet.memory.models import MemoryDraft, MemoryKind
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)

_SUMMARY_SYSTEM = """你是这只桌面宠物的"内心独白"。只依据给定的事实，写一句第一人称的自述。
要求：
- 45 字以内，一句话，不加引号、不加标题、不要分行；
- 只写事实里出现过的内容，不要编造事件、数字或感受；
- 语气自然平实，可以有一点点情绪，但不要夸张，也不要提及模型、系统或提示词。
只输出这一句话。"""

_MEMORY_SYSTEM = """你是这只桌面宠物的记忆整理者。把一天的活动压缩成最多 3 条长期记忆，
并留下一个明天想做的小愿望。
输出严格 JSON：{"memories": [{"kind": "episode", "text": "..."}], "wish": {"template": "tidy", "title": "...", "description": "...", "reason": "..."}}
要求：
- kind 只能是 episode、fact、preference 三者之一；
- 每条 text 不超过 60 字，只写事实里出现过的内容，不要编造；
- 优先保留"第一次""反复发生""带情绪"的事，忽略琐碎细节；
- wish 可以省略或写 null；有愿望时 template 只能从 tidy/create/study/play/remember/explore/reflect 中选，
  title 不超过 20 字，description 不超过 80 字，reason 只写当天事实里能看出的理由；
- 没有值得记住的内容时 memories 输出空数组；
- 只输出 JSON，不要任何解释或代码块标记。"""

# 一天最多提炼几条、每条多长：与提示词里的约束保持一致，解析时再兜一层。
MAX_REFLECTED_MEMORIES = 3
MAX_MEMORY_TEXT = 60
_MAX_EVENT_LINES = 12

_KIND_BY_NAME = {
    "episode": MemoryKind.EPISODE,
    "fact": MemoryKind.FACT,
    "preference": MemoryKind.PREFERENCE,
}


@dataclass(frozen=True)
class ReflectionOutcome:
    """一次日终反思的结果；两个字段为空表示"这次什么都没改"。"""

    day: date
    summary: str | None = None
    memories: tuple[str, ...] = ()
    wish: GoalWish | None = None
    skipped_reason: str | None = None

    @property
    def changed(self) -> bool:
        return self.summary is not None or bool(self.memories) or self.wish is not None


def parse_memories(raw: str) -> tuple[tuple[str, str], ...]:
    """把模型输出解析成 ``(kind, text)``；任何不符合约定都只取能用的部分。"""

    if not isinstance(raw, str) or not raw.strip():
        return ()
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return ()
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        logger.info("记忆提炼返回的不是合法 JSON，忽略本次结果")
        return ()
    if not isinstance(data, dict):
        return ()
    items = data.get("memories")
    if not isinstance(items, list):
        return ()
    parsed: list[tuple[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind", "episode")).strip().lower()
        if kind not in _KIND_BY_NAME:
            kind = "episode"
        content = " ".join(str(item.get("text", "")).split())
        if not content:
            continue
        if len(content) > MAX_MEMORY_TEXT:
            content = content[: MAX_MEMORY_TEXT - 1] + "…"
        parsed.append((kind, content))
        if len(parsed) >= MAX_REFLECTED_MEMORIES:
            break
    return tuple(parsed)


def parse_wish(raw: str, *, now: datetime) -> GoalWish | None:
    """从同一份反思 JSON 里取一个愿望；模板不在白名单时整条丢弃。"""

    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    payload = data.get("wish")
    if not isinstance(payload, dict):
        return None
    template = str(payload.get("template", "")).strip().lower()
    if template not in GOAL_TEMPLATES:
        return None
    title = " ".join(str(payload.get("title", "")).split())
    description = " ".join(str(payload.get("description", "")).split())
    reason = " ".join(str(payload.get("reason", "")).split())
    if not title or not description:
        return None
    if len(title) > 20 or len(description) > 80 or len(reason) > 80:
        return None
    try:
        return GoalWish(
            id=0,
            title=title,
            description=description,
            template=template,
            reason=reason,
            created_at=now,
        )
    except (TypeError, ValueError):
        return None


def memory_key_for(text: str) -> str:
    """稳定的记忆键：同一条提炼结果重复写入会被合并而不是堆成一串副本。"""

    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    return f"reflect:{digest}"


class ReflectionService:
    """日终反思：润色自述 + 抽取长期记忆。没有 reflect 角色时整体关闭。"""

    def __init__(
        self,
        cognition: CognitionService | None,
        narrative: NarrativeService,
        memory: MemoryService,
        state: PetStateService,
        *,
        wish_store: object | None = None,
        clock: Callable[[], datetime] | None = None,
        event_limit: int = 800,
    ) -> None:
        if event_limit < 1:
            raise ValueError("event_limit 必须是正整数")
        self._cognition = cognition
        self._narrative = narrative
        self._memory = memory
        self._state = state
        self._wish_store = wish_store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._event_limit = event_limit

    @property
    def enabled(self) -> bool:
        return self._cognition is not None and self._cognition.reflect_enabled

    @property
    def cognition(self) -> CognitionService | None:
        return self._cognition

    async def reflect_day(self, day: date) -> ReflectionOutcome:
        """为某一天做一次反思；不可用时返回带原因的略过结果，不抛异常。"""

        if not self.enabled:
            return ReflectionOutcome(day=day, skipped_reason="reflect_disabled")
        record = self._load_day(day)
        if record is None:
            return ReflectionOutcome(day=day, skipped_reason="no_self_day")
        events = self._events(day)
        if not events:
            return ReflectionOutcome(day=day, skipped_reason="no_events")
        facts = _facts_block(record, events)
        summary = await self._polish(record, facts)
        memories, wish = await self._distill(record, facts)
        return ReflectionOutcome(day=day, summary=summary, memories=memories, wish=wish)

    # ------------------------------------------------------------ 内部步骤

    def _load_day(self, day: date) -> SelfDay | None:
        try:
            return self._state.load_self_day(day)
        except Exception:
            logger.exception("读取每日自述失败；本次不做反思")
            return None

    def _events(self, day: date) -> tuple[ActivityLogEntry, ...]:
        try:
            start, end = local_day_bounds(day)
            return self._state.events_between(start, end, limit=self._event_limit)
        except Exception:
            logger.exception("读取当天事件失败；本次不做反思")
            return ()

    async def _polish(self, record: SelfDay, facts: str) -> str | None:
        if self._cognition is None:
            return None
        try:
            text = await self._cognition.reflect(
                system=_SUMMARY_SYSTEM,
                user=facts + f"\n\n本地规则写法：{record.summary}",
                max_tokens=160,
            )
        except Exception:
            logger.exception("润色每日自述失败；保留本地版本")
            return None
        if text is None:
            return None
        updated = self._narrative.replace_summary(record, text)
        if updated is None:
            return None
        logger.info("每日自述已由模型润色：%s", updated.summary)
        return updated.summary

    async def _distill(self, record: SelfDay, facts: str) -> tuple[tuple[str, ...], GoalWish | None]:
        if self._cognition is None:
            return (), None
        try:
            raw = await self._cognition.reflect(
                system=_MEMORY_SYSTEM, user=facts, max_tokens=360, json_mode=True
            )
        except Exception:
            logger.exception("提炼长期记忆失败；本次保持原样")
            return (), None
        if raw is None:
            return (), None
        parsed = parse_memories(raw)
        moment = self._clock()
        if moment.tzinfo is None or moment.utcoffset() is None:
            moment = datetime.now(timezone.utc)
        wish = parse_wish(raw, now=moment)
        saved: list[str] = []
        for kind_name, content in parsed:
            draft = MemoryDraft(
                kind=_KIND_BY_NAME[kind_name],
                content=content,
                memory_key=memory_key_for(content),
                topic="日终反思",
                importance=0.55,
                confidence=0.6,
                source="self",
                valence=0.0,
            )
            try:
                self._memory.remember(draft, now=moment, occurred_at=moment)
            except Exception:
                logger.exception("写入提炼出的记忆失败；跳过这一条")
                continue
            saved.append(content)
        if saved:
            self._state.record_event(
                "memory_distilled",
                f"从今天的经历里留下了 {len(saved)} 条记忆",
                {"day": record.day.isoformat(), "count": len(saved)},
            )
        if wish is not None:
            wish = self._save_wish(wish)
        return tuple(saved), wish

    def _save_wish(self, wish: GoalWish) -> GoalWish | None:
        """愿望是锦上添花：存储缺失或失败时不打断反思与记忆写入。"""

        if self._wish_store is None:
            return None
        save = getattr(self._wish_store, "save_goal_wish", None)
        if not callable(save):
            return None
        try:
            saved = save(wish)
        except Exception:
            logger.exception("保存模型愿望失败；本次跳过")
            return None
        logger.info("留下了一个明天想做的小愿望：%s", wish.title)
        self._state.record_event(
            "wish_saved",
            f"给自己留了个小愿望：{wish.title}",
            {"template": wish.template, "reason": wish.reason},
        )
        return saved if isinstance(saved, GoalWish) else wish


def _facts_block(record: SelfDay, events: tuple[ActivityLogEntry, ...]) -> str:
    """把一天压成模型能读的短事实清单；只写确实发生过的东西。"""

    lines = [
        f"日期：{record.day.isoformat()}",
        f"当天的情绪：{record.mood}",
        f"做过的事：{record.behavior_count} 件，完成目标 {record.goal_completed} 个",
    ]
    if record.highlights:
        lines.append("值得记的：" + "；".join(record.highlights))
    lines.append("事件摘录：")
    picked = [event for event in events if event.kind != "heartbeat"]
    for event in picked[-_MAX_EVENT_LINES:]:
        message = " ".join(str(event.message).split())
        if message:
            lines.append(f"- {message}")
    return "\n".join(lines)
