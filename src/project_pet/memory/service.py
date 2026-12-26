"""长期记忆服务：本地提炼压缩、去重强化、偏好替代、检索与有限工作上下文。"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from project_pet.domain.models import ActivityLogEntry, MemoryEcho, ZONE_NAMES
from project_pet.domain.ports import MemoryStore
from project_pet.memory.models import (
    ConsolidationResult,
    MAX_CONTEXT_MEMORIES,
    Memory,
    MemoryCursors,
    MemoryDeletionSchedule,
    MemoryDraft,
    MemoryHit,
    MemoryKind,
    MemoryOverview,
    MemoryRetentionPolicy,
    MemoryStatus,
    WorkingContext,
)
from project_pet.memory.retrieval import normalize_for_compare, rank_memories
from project_pet.state.service import PetStateService, utc_now
from project_pet.autonomy.models import GOAL_TEMPLATE_LABELS

logger = logging.getLogger(__name__)

# 记忆回响：把"记得自己常做什么/常去哪儿"折成很小的行为与位置偏置。
_ECHO_LABELS: tuple[tuple[str, str], ...] = (
    ("observe", "观察四周"),
    ("explore", "探索新角落"),
    ("review", "回顾经历"),
    ("plan", "梳理小计划"),
    ("sleep", "睡一觉"),
    ("rest", "放空休息"),
)

_ECHO_KIND_WEIGHTS: dict[MemoryKind, float] = {
    MemoryKind.PREFERENCE: 1.0,
    MemoryKind.FACT: 0.8,
    MemoryKind.ACTIVITY_SUMMARY: 0.5,
    MemoryKind.EPISODE: 0.35,
}

MAX_ECHO_BEHAVIOR_BIAS = 0.08
MAX_ECHO_ZONE_BIAS = 0.12
# 记忆回响的时间衰减：30 天半衰期，最低保留 10% 权重。
ECHO_HALF_LIFE_DAYS = 30.0
ECHO_MIN_WEIGHT = 0.1

_NEGATIVE_STANCE_HINTS = ("不喜欢", "讨厌", "不想", "不要", "避免", "no", "never")


def _decay_weight(
    updated_at: datetime,
    moment: datetime,
    *,
    half_life_days: float = ECHO_HALF_LIFE_DAYS,
    floor: float = ECHO_MIN_WEIGHT,
) -> float:
    """记忆越旧，对当下决策的影响越小；30 天减半，最低保留 floor。"""

    age_days = max(0.0, (moment - updated_at).total_seconds() / 86400.0)
    return max(floor, 0.5 ** (age_days / half_life_days))


def _stance_valence(stance: str | None) -> float:
    """从偏好立场推出情绪符号；没有立场时保持中性。"""

    text = (stance or "").strip().casefold()
    if not text:
        return 0.0
    if any(hint in text for hint in _NEGATIVE_STANCE_HINTS):
        return -0.6
    return 0.6


def _segment_valence(events: Sequence[ActivityLogEntry]) -> float:
    """一段日志的整体情绪：按"完成"与"没做成/被打断/放弃"的比例给符号。"""

    good = sum(
        1
        for event in events
        if event.kind in {"behavior_completed", "goal_completed", "goal_progress"}
    )
    bad = sum(
        1
        for event in events
        if event.kind in {"behavior_misstep", "behavior_interrupted", "goal_abandoned"}
    )
    total = good + bad
    if total == 0:
        return 0.0
    return round(max(-1.0, min(1.0, (good - bad) / total)), 4)


class MemoryService:
    """不调用 LLM 的长期记忆核心；未来认知层只能通过这里读写记忆。"""

    def __init__(
        self,
        state: PetStateService,
        store: MemoryStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        summary_batch_size: int = 24,
    ) -> None:
        if (
            isinstance(summary_batch_size, bool)
            or not isinstance(summary_batch_size, int)
            or not 4 <= summary_batch_size <= 100
        ):
            raise ValueError("summary_batch_size 必须是 4 到 100 的整数")
        self._state = state
        self._store = store
        self._clock = clock
        self._summary_batch_size = summary_batch_size

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("记忆服务的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    # ------------------------------------------------------------------ 写入、强化与替代

    def _remember(
        self,
        draft: MemoryDraft,
        *,
        moment: datetime,
        occurred_at: datetime | None = None,
    ) -> tuple[Memory, str]:
        if not isinstance(draft, MemoryDraft):
            raise TypeError("draft 必须是 MemoryDraft")
        if occurred_at is not None and (
            occurred_at.tzinfo is None or occurred_at.utcoffset() is None
        ):
            raise ValueError("occurred_at 必须带时区")
        normalized = replace(
            draft,
            memory_key=draft.memory_key.strip(),
            content=draft.content.strip(),
            source_event_ids=tuple(sorted(set(draft.source_event_ids))),
        )
        existing = self._store.find_active_by_key(normalized.memory_key)
        if existing is None:
            created_at = occurred_at if occurred_at is not None else moment
            memory = self._store.insert_draft(
                normalized, created_at=created_at, updated_at=created_at
            )
            return memory, "created"

        same_content = normalize_for_compare(existing.content) == normalize_for_compare(
            normalized.content
        )
        same_stance = normalize_for_compare(existing.stance or "") == normalize_for_compare(
            normalized.stance or ""
        )
        if existing.kind is not normalized.kind or not (same_content and same_stance):
            memory = self._store.supersede_with_new(existing.id, normalized, now=moment)
            return memory, "superseded"

        union_sources = tuple(
            sorted(set(existing.source_event_ids) | set(normalized.source_event_ids))
        )
        overlap = set(existing.source_event_ids) & set(normalized.source_event_ids)
        if overlap:
            # 同一来源被重新提炼是幂等的；只补充新增来源，不增加“经历次数”。
            if union_sources != existing.source_event_ids:
                merged = replace(
                    existing, source_event_ids=union_sources, updated_at=moment
                )
                self._store.update_memory(merged)
                return merged, "merged"
            return existing, "duplicate"

        reinforced = replace(
            existing,
            content=normalized.content,
            importance=min(1.0, round(max(existing.importance, normalized.importance) + 0.02, 4)),
            confidence=max(existing.confidence, normalized.confidence),
            source_event_ids=union_sources,
            updated_at=moment,
            occurrence_count=existing.occurrence_count + 1,
            # 强化不冲淡情绪：只有更强烈的感受才替换原来的符号。
            valence=(
                normalized.valence
                if abs(normalized.valence) > abs(existing.valence)
                else existing.valence
            ),
        )
        self._store.update_memory(reinforced)
        return reinforced, "reinforced"

    def remember(
        self,
        draft: MemoryDraft,
        *,
        now: datetime | None = None,
        occurred_at: datetime | None = None,
    ) -> Memory:
        """通用记忆入口：同键同内容强化、重复来源幂等、不同内容替代旧版本。"""

        memory, _action = self._remember(
            draft, moment=self._now(now), occurred_at=occurred_at
        )
        return memory

    def remember_preference(
        self,
        subject: str,
        stance: str,
        content: str,
        *,
        topic: str = "一般偏好",
        importance: float = 0.65,
        confidence: float = 0.9,
        source: str = "user",
        source_event_ids: tuple[int, ...] = (),
        now: datetime | None = None,
    ) -> Memory:
        """记录用户偏好；同一对象的立场/内容变化会替代旧生效版本，旧记录仍可追溯。"""

        for label, value in (("subject", subject), ("stance", stance), ("topic", topic)):
            if not isinstance(value, str) or not normalize_for_compare(value):
                raise ValueError(f"{label} 不能为空")
        memory_key = (
            f"preference:{normalize_for_compare(topic)}:{normalize_for_compare(subject)}"
        )
        draft = MemoryDraft(
            kind=MemoryKind.PREFERENCE,
            content=content,
            memory_key=memory_key,
            topic=topic.strip(),
            subject=subject.strip(),
            stance=stance.strip(),
            importance=importance,
            confidence=confidence,
            source=source,
            source_event_ids=source_event_ids,
            valence=_stance_valence(stance),
        )
        return self.remember(draft, now=now)

    def remember_fact(
        self,
        subject: str,
        content: str,
        *,
        topic: str = "一般事实",
        importance: float = 0.7,
        confidence: float = 0.85,
        source: str = "user",
        source_event_ids: tuple[int, ...] = (),
        now: datetime | None = None,
    ) -> Memory:
        """记录稳定事实；同键新内容替代旧版本，同内容只强化不重复新增。"""

        for label, value in (("subject", subject), ("topic", topic)):
            if not isinstance(value, str) or not normalize_for_compare(value):
                raise ValueError(f"{label} 不能为空")
        memory_key = f"fact:{normalize_for_compare(topic)}:{normalize_for_compare(subject)}"
        draft = MemoryDraft(
            kind=MemoryKind.FACT,
            content=content,
            memory_key=memory_key,
            topic=topic.strip(),
            subject=subject.strip(),
            importance=importance,
            confidence=confidence,
            source=source,
            source_event_ids=source_event_ids,
        )
        return self.remember(draft, now=now)

    # ------------------------------------------------------------------ 活动日志 → 长期记忆

    @staticmethod
    def _goal_episode_draft(event: ActivityLogEntry) -> MemoryDraft | None:
        metadata = event.metadata
        raw_goal_id = metadata.get("goal_id")
        if isinstance(raw_goal_id, bool) or not isinstance(raw_goal_id, int) or raw_goal_id <= 0:
            return None
        title_part = event.message.split("完成了目标：", 1)
        title = title_part[1].strip() if len(title_part) == 2 else f"目标 #{raw_goal_id}"
        steps_raw = metadata.get("steps")
        steps = (
            [str(step).strip() for step in steps_raw if str(step).strip()]
            if isinstance(steps_raw, list)
            else []
        )
        template = str(metadata.get("template") or "")
        if steps:
            content = f"我完成了目标「{title}」：{' → '.join(steps)}。"
        else:
            content = f"我完成了目标「{title}」。"
        return MemoryDraft(
            kind=MemoryKind.EPISODE,
            content=content,
            memory_key=f"goal:{raw_goal_id}:completed",
        topic=GOAL_TEMPLATE_LABELS.get(template, "目标经历"),
            subject=title,
            importance=0.72,
            confidence=0.96,
            source="self",
            source_event_ids=(event.id,),
            valence=0.6,
        )

    @staticmethod
    def _summary_text(events: Sequence[ActivityLogEntry]) -> tuple[str, float, str]:
        first, last = events[0].occurred_at.astimezone(), events[-1].occurred_at.astimezone()
        day = first.strftime("%m月%d日")
        if first.date() == last.date():
            span = f"{day} {first:%H:%M}–{last:%H:%M}"
            subject = first.strftime("%Y-%m-%d")
        else:
            span = f"{day} {first:%H:%M}–{last:%m月%d日} {last:%H:%M}"
            subject = f"{first:%Y-%m-%d}–{last:%Y-%m-%d}"

        behavior_counts: Counter[str] = Counter()
        goal_titles: list[str] = []
        interrupted = 0
        for event in events:
            if event.kind == "behavior_completed":
                label = str(event.metadata.get("label") or "").strip()
                if not label:
                    label = event.message.split("完成行为：", 1)[-1].split("（", 1)[0].strip()
                if label:
                    behavior_counts[label] += 1
            elif event.kind == "goal_completed":
                title_part = event.message.split("完成了目标：", 1)
                if len(title_part) == 2 and title_part[1].strip():
                    goal_titles.append(title_part[1].strip())
                else:
                    goal_titles.append("一个小目标")
            elif event.kind == "behavior_interrupted":
                interrupted += 1

        parts = [f"{span} 的活动纪要："]
        if goal_titles:
            shown = "、".join(f"「{title}」" for title in goal_titles[:4])
            if len(goal_titles) <= 4:
                parts.append(f"完成了 {len(goal_titles)} 个目标：{shown}；")
            else:
                parts.append(f"完成了 {len(goal_titles)} 个目标，包括{shown}等；")
        if behavior_counts:
            top = "、".join(f"{label}×{count}" for label, count in behavior_counts.most_common(5))
            parts.append(f"主要行为：{top}；")
        if not goal_titles and not behavior_counts:
            parts.append(f"记录了 {len(events)} 条日常活动；")
        if interrupted:
            parts.append(f"有 {interrupted} 次行为被打断；")
        content = "".join(parts).rstrip("；") + "。"
        importance = 0.35 + 0.06 * min(len(goal_titles), 3)
        if len(behavior_counts) >= 3:
            importance += 0.03
        if interrupted:
            importance += 0.02
        return content, round(min(0.65, max(0.30, importance)), 4), subject

    def _summarize_segment(self, events: Sequence[ActivityLogEntry]) -> MemoryDraft:
        content, importance, subject = self._summary_text(events)
        return MemoryDraft(
            kind=MemoryKind.ACTIVITY_SUMMARY,
            content=content,
            memory_key=f"activity:{events[0].id}:{events[-1].id}",
            topic="活动纪要",
            subject=subject,
            importance=importance,
            confidence=0.9,
            source="system",
            source_event_ids=tuple(event.id for event in events),
            valence=_segment_valence(events),
        )

    def consolidate(self, now: datetime | None = None) -> ConsolidationResult:
        """增量提炼：目标完成→经历记忆；连续日志→固定阶段纪要；可重复调用且幂等。"""

        if not self._state.is_started:
            raise RuntimeError("状态服务尚未启动，不能提炼记忆")
        moment = self._now(now)
        cursors = self._store.load_cursors()
        start = min(cursors.goal_cursor, cursors.summary_cursor)
        fetched = self._state.events_after(start, limit=1000)
        if not fetched:
            return ConsolidationResult(
                goal_cursor=cursors.goal_cursor, summary_cursor=cursors.summary_cursor
            )

        goals_extracted = 0
        summaries_created = 0
        duplicates = 0
        goal_cursor = cursors.goal_cursor
        for event in fetched:
            if event.id <= goal_cursor:
                continue
            if event.kind == "goal_completed":
                draft = self._goal_episode_draft(event)
                if draft is not None:
                    _memory, action = self._remember(
                        draft, moment=moment, occurred_at=event.occurred_at
                    )
                    if action in {"created", "superseded"}:
                        goals_extracted += 1
                    elif action in {"duplicate", "merged"}:
                        duplicates += 1
            goal_cursor = event.id

        summary_cursor = cursors.summary_cursor
        pending = [event for event in fetched if event.id > summary_cursor]
        batch = self._summary_batch_size
        take = (len(pending) // batch) * batch
        if take < len(pending):
            # 当天零散事件先留在原始日志，等攒成一批；已经过去的日期在下次整理时闭合。
            local_today = moment.astimezone().date()
            pending_day = pending[take].occurred_at.astimezone().date()
            if pending_day < local_today:
                end = take
                while (
                    end < len(pending)
                    and pending[end].occurred_at.astimezone().date() <= pending_day
                ):
                    end += 1
                take = end
        offset = 0
        while offset < take:
            segment = pending[offset : min(offset + batch, take)]
            draft = self._summarize_segment(segment)
            _memory, action = self._remember(
                draft, moment=moment, occurred_at=segment[-1].occurred_at
            )
            if action in {"created", "superseded"}:
                summaries_created += 1
            elif action in {"duplicate", "merged"}:
                duplicates += 1
            summary_cursor = segment[-1].id
            offset += len(segment)

        new_cursors = MemoryCursors(
            goal_cursor=goal_cursor, summary_cursor=summary_cursor, updated_at=moment
        )
        if (
            goal_cursor != cursors.goal_cursor
            or summary_cursor != cursors.summary_cursor
            or cursors.updated_at is None
        ):
            self._store.save_cursors(new_cursors)
        if goals_extracted or summaries_created:
            logger.info(
                "长期记忆提炼：新增 %d 条目标经历、%d 条阶段纪要（扫描 %d 条日志）",
                goals_extracted,
                summaries_created,
                len(fetched),
            )
        return ConsolidationResult(
            goals_extracted=goals_extracted,
            summaries_created=summaries_created,
            duplicates=duplicates,
            events_scanned=len(fetched),
            goal_cursor=goal_cursor,
            summary_cursor=summary_cursor,
        )

    # ------------------------------------------------------------------ 检索与工作上下文

    def retrieve(
        self,
        query: str = "",
        *,
        limit: int = 5,
        context_terms: Sequence[str] = (),
        record_access: bool = False,
        now: datetime | None = None,
    ) -> tuple[MemoryHit, ...]:
        """只检索生效中的记忆；关键词覆盖、重要度、新近度与情境加权，不把旧偏好当现状。"""

        if not isinstance(query, str):
            raise TypeError("query 必须是字符串")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit 必须是 1 到 20 的整数")
        moment = self._now(now)
        candidates = self._store.search_active_candidates(query, limit=200)
        ranked = rank_memories(
            candidates,
            query=query,
            now=moment,
            context_terms=context_terms,
        )
        hits = ranked[:limit]
        if not record_access:
            return hits
        updated_hits: list[MemoryHit] = []
        for hit in hits:
            self._store.mark_accessed(hit.memory.id, now=moment)
            accessed = replace(
                hit.memory,
                access_count=hit.memory.access_count + 1,
                last_accessed_at=moment,
            )
            updated_hits.append(replace(hit, memory=accessed))
        return tuple(updated_hits)

    def behavior_echo(self, *, now: datetime | None = None, limit: int = 40) -> MemoryEcho:
        """把长期记忆里"常做什么、常去哪儿"翻译成小幅偏置。

        只读最近生效记忆并做关键词扫描：不记访问、不改记忆、不调用 LLM、不做全文检索，
        因此开销固定且不会因 FTS 分词差异产生意外结果。
        """

        moment = self._now(now)
        memories = self.list_memories(status=MemoryStatus.ACTIVE, limit=limit)
        behavior: dict[str, float] = {}
        zones: dict[str, float] = {}
        for memory in memories:
            kind_weight = _ECHO_KIND_WEIGHTS.get(memory.kind, 0.3)
            valence = max(-1.0, min(1.0, float(memory.valence)))
            decay = _decay_weight(memory.updated_at, moment)
            # 熟悉度是很小的正向底噪；情绪符号决定它是靠近还是避开；越久越淡。
            behavior_weight = (0.008 + 0.020 * valence) * kind_weight * decay
            zone_weight = (0.012 + 0.030 * valence) * kind_weight * decay
            text = f"{memory.content} {memory.subject or ''}"
            for value, label in _ECHO_LABELS:
                if label in text:
                    behavior[value] = behavior.get(value, 0.0) + behavior_weight
            for zone in ZONE_NAMES:
                if zone in text:
                    zones[zone] = zones.get(zone, 0.0) + zone_weight
        return MemoryEcho(
            behavior_bias={
                key: round(max(-MAX_ECHO_BEHAVIOR_BIAS, min(MAX_ECHO_BEHAVIOR_BIAS, value)), 4)
                for key, value in behavior.items()
            },
            zone_bias={
                key: round(max(-MAX_ECHO_ZONE_BIAS, min(MAX_ECHO_ZONE_BIAS, value)), 4)
                for key, value in zones.items()
            },
        )

    def build_working_context(
        self,
        query: str = "",
        *,
        memory_limit: int = 3,
        recent_event_limit: int = 8,
        context_terms: Sequence[str] | None = None,
        now: datetime | None = None,
    ) -> WorkingContext:
        """每次任务重新组装有限上下文；默认最多 5 条记忆、20 条近期事件。"""

        if (
            isinstance(memory_limit, bool)
            or not isinstance(memory_limit, int)
            or not 1 <= memory_limit <= MAX_CONTEXT_MEMORIES
        ):
            raise ValueError(f"memory_limit 必须是 1 到 {MAX_CONTEXT_MEMORIES} 的整数")
        if (
            isinstance(recent_event_limit, bool)
            or not isinstance(recent_event_limit, int)
            or not 0 <= recent_event_limit <= 20
        ):
            raise ValueError("recent_event_limit 必须是 0 到 20 的整数")
        moment = self._now(now)
        state = self._state.current
        if context_terms is None:
            terms = [state.current_goal or "", *(name for name, _value in state.interests)]
        else:
            terms = list(context_terms)
        memories = self.retrieve(
            query,
            limit=memory_limit,
            context_terms=terms,
            record_access=True,
            now=moment,
        )
        recent = (
            tuple(reversed(self._state.recent_history(recent_event_limit)))
            if recent_event_limit
            else ()
        )
        return WorkingContext(
            query=query,
            memories=memories,
            recent_events=recent,
            current_goal=state.current_goal,
            captured_at=moment,
        )

    # ------------------------------------------------------------------ 查看、统计与删除

    def list_memories(
        self,
        *,
        status: MemoryStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Memory, ...]:
        if status is not None:
            status = MemoryStatus(status)
        return self._store.list_memories(status=status, limit=limit, offset=offset)

    def get_memory(self, memory_id: int) -> Memory | None:
        if isinstance(memory_id, bool) or not isinstance(memory_id, int) or memory_id <= 0:
            raise ValueError("memory_id 必须是正整数")
        return self._store.get_memory(memory_id)

    def overview(self, now: datetime | None = None) -> MemoryOverview:
        cursors = self._store.load_cursors()
        counts = self._store.counts_by_kind()
        ordered = tuple((kind, counts.get(kind, 0)) for kind in MemoryKind)
        return MemoryOverview(
            active_count=self._store.count_memories(MemoryStatus.ACTIVE),
            superseded_count=self._store.count_memories(MemoryStatus.SUPERSEDED),
            counts_by_kind=ordered,
            last_consolidated_event_id=min(cursors.goal_cursor, cursors.summary_cursor),
            last_run_at=cursors.updated_at,
        )

    def delete_memory(self, memory_id: int, *, now: datetime | None = None) -> bool:
        """删除长期记忆本身与全文索引；不悄悄清除原始活动日志。"""

        if isinstance(memory_id, bool) or not isinstance(memory_id, int) or memory_id <= 0:
            raise ValueError("memory_id 必须是正整数")
        existing = self._store.get_memory(memory_id)
        if existing is None:
            return False
        deleted = self._store.delete_memory(memory_id)
        if deleted:
            self._state.record_event(
                "memory_deleted",
                f"删除了长期记忆 #{memory_id}（{existing.kind.value}）",
                {"memory_id": memory_id, "kind": existing.kind.value},
            )
            logger.info("删除长期记忆 #%d（%s）", memory_id, existing.kind.value)
        return deleted

    # ------------------------------------------------------------------ 定时删除（持久化、可取消）

    @staticmethod
    def _validate_memory_id(memory_id: int) -> None:
        if isinstance(memory_id, bool) or not isinstance(memory_id, int) or memory_id <= 0:
            raise ValueError("memory_id 必须是正整数")

    def list_scheduled_deletions(self, *, limit: int = 500) -> tuple[MemoryDeletionSchedule, ...]:
        return self._store.list_deletion_schedules(limit=limit)

    def get_scheduled_deletion(self, memory_id: int) -> MemoryDeletionSchedule | None:
        self._validate_memory_id(memory_id)
        return self._store.get_deletion_schedule(memory_id)

    def schedule_deletion(
        self,
        memory_id: int,
        delete_after: datetime,
        *,
        now: datetime | None = None,
    ) -> MemoryDeletionSchedule:
        """为一条仍存在的记忆排定（或改期）未来删除；不立即删除，不调 LLM。"""

        self._validate_memory_id(memory_id)
        if not isinstance(delete_after, datetime):
            raise TypeError("delete_after 必须是带时区的 datetime")
        if delete_after.tzinfo is None or delete_after.utcoffset() is None:
            raise ValueError("delete_after 必须带时区")
        moment = self._now(now)
        delete_at = delete_after.astimezone(timezone.utc)
        if delete_at <= moment:
            raise ValueError("定时删除时间必须晚于当前时间")
        existing = self._store.get_memory(memory_id)
        if existing is None:
            raise KeyError(f"要定时删除的记忆不存在：{memory_id}")
        schedule = self._store.save_deletion_schedule(
            memory_id, delete_at, created_at=moment
        )
        self._state.record_event(
            "memory_delete_scheduled",
            f"排定定时删除长期记忆 #{memory_id}（{existing.kind.value}）："
            f"{delete_at.isoformat(timespec='seconds')}",
            {
                "memory_id": memory_id,
                "kind": existing.kind.value,
                "delete_after": delete_at.isoformat(timespec="seconds"),
            },
        )
        logger.info("排定定时删除长期记忆 #%d（%s）于 %s", memory_id, existing.kind.value, delete_at.isoformat())
        return schedule

    def cancel_scheduled_deletion(self, memory_id: int) -> bool:
        self._validate_memory_id(memory_id)
        existing = self._store.get_memory(memory_id)
        removed = self._store.delete_deletion_schedule(memory_id)
        if removed:
            kind = existing.kind.value if existing is not None else "unknown"
            self._state.record_event(
                "memory_delete_cancelled",
                f"取消长期记忆 #{memory_id}（{kind}）的定时删除",
                {"memory_id": memory_id, "kind": kind},
            )
            logger.info("取消长期记忆 #%d 的定时删除", memory_id)
        return removed

    def process_due_deletions(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> tuple[int, ...]:
        """删除到期的长期记忆（含重启后补删）；原始活动日志保留，返回本次删除的 id。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        moment = self._now(now)
        due = self._store.list_deletion_schedules(due_before=moment, limit=limit)
        deleted_ids: list[int] = []
        for schedule in due:
            existing = self._store.get_memory(schedule.memory_id)
            if existing is None:
                # 正常路径由外键级联清理；这里兜底清理任何遗留的无主计划。
                self._store.delete_deletion_schedule(schedule.memory_id)
                continue
            if not self._store.delete_memory(schedule.memory_id):
                continue
            metadata = {
                "memory_id": schedule.memory_id,
                "kind": existing.kind.value,
                "reason": "scheduled",
                "delete_after": schedule.delete_after.isoformat(timespec="seconds"),
            }
            self._state.record_event(
                "memory_deleted",
                f"定时删除到期：删除了长期记忆 #{schedule.memory_id}（{existing.kind.value}）",
                metadata,
            )
            logger.info(
                "定时删除到期：删除长期记忆 #%d（%s）", schedule.memory_id, existing.kind.value
            )
            deleted_ids.append(schedule.memory_id)
        return tuple(deleted_ids)

    # ------------------------------------------------------------------ 全局保留策略（按类型天数）

    def get_retention_policy(self) -> MemoryRetentionPolicy:
        return self._store.get_retention_policy()

    def set_retention_policy(
        self, policy: MemoryRetentionPolicy, *, now: datetime | None = None
    ) -> MemoryRetentionPolicy:
        """保存全局保留策略（启用开关与各类型天数）；不立即删除任何记忆。"""

        if not isinstance(policy, MemoryRetentionPolicy):
            raise TypeError("policy 必须是 MemoryRetentionPolicy")
        moment = self._now(now)
        saved = self._store.save_retention_policy(policy, now=moment)
        days = {
            kind.value: saved.days_for(kind)
            for kind in MemoryKind
        }
        detail = "、".join(f"{kind}={value}天" for kind, value in days.items())
        self._state.record_event(
            "memory_retention_updated",
            f"更新长期记忆保留策略：{'启用' if saved.enabled else '关闭'}（{detail}；0 表示永不按保留期删除）",
            {"enabled": saved.enabled, **days},
        )
        logger.info(
            "更新长期记忆保留策略：enabled=%s %s",
            saved.enabled,
            " ".join(f"{kind}={value}" for kind, value in days.items()),
        )
        return saved

    def list_expired_memories(
        self,
        *,
        policy: MemoryRetentionPolicy | None = None,
        now: datetime | None = None,
        limit: int = 500,
    ) -> tuple[Memory, ...]:
        """只读列出按当前策略已到保留期的记忆（按类型顺序、最旧更新在前）。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        active = self._store.get_retention_policy() if policy is None else policy
        if not isinstance(active, MemoryRetentionPolicy):
            raise TypeError("policy 必须是 MemoryRetentionPolicy 或 None")
        if not active.enabled:
            return ()
        moment = self._now(now)
        expired: list[Memory] = []
        for kind in MemoryKind:
            days = active.days_for(kind)
            if days <= 0:
                continue
            remaining = limit - len(expired)
            if remaining <= 0:
                break
            cutoff = moment - timedelta(days=days)
            expired.extend(
                self._store.list_memories_updated_before(
                    cutoff, kind=kind, limit=remaining
                )
            )
        return tuple(expired)

    def apply_retention_policy(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> tuple[int, ...]:
        """删除已到保留期的记忆与索引/关联计划；原始活动日志保留。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        moment = self._now(now)
        policy = self._store.get_retention_policy()
        due = self.list_expired_memories(policy=policy, now=moment, limit=limit)
        deleted_ids: list[int] = []
        for existing in due:
            if not self._store.delete_memory(existing.id):
                continue
            days = policy.days_for(existing.kind)
            self._state.record_event(
                "memory_deleted",
                f"保留策略到期：删除了长期记忆 #{existing.id}"
                f"（{existing.kind.value}，保留 {days} 天）",
                {
                    "memory_id": existing.id,
                    "kind": existing.kind.value,
                    "reason": "retention",
                    "retention_days": days,
                },
            )
            logger.info(
                "保留策略到期：删除长期记忆 #%d（%s，保留 %d 天）",
                existing.id,
                existing.kind.value,
                days,
            )
            deleted_ids.append(existing.id)
        return tuple(deleted_ids)
