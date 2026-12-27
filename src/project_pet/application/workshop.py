"""自主生活工坊服务：把兴趣、活动、作品、房间与记忆串成一个闭环。"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from project_pet.autonomy.models import Behavior
from project_pet.environment.search import (
    CURIOSITY_TEMPLATE,
    SearchConfigError,
    SearchQuery,
    make_curiosity_query,
)
from project_pet.memory.models import MemoryDraft, MemoryKind
from project_pet.memory.retrieval import normalize_for_compare
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService, utc_now
from project_pet.workshop.engine import (
    TOPIC_SEEDS,
    ActivityDraft,
    apply_draft,
    generate_activity,
    initial_room_items,
    initial_threads,
    new_thread_from_seed,
    new_thread_from_web,
    seed_for,
)
from project_pet.workshop.models import (
    ROOM_SLOT_LABELS,
    Artifact,
    InterestThread,
    RoomItem,
    RoomSlot,
    ThreadStage,
    ThreadStatus,
    WorkshopActivity,
)

logger = logging.getLogger(__name__)

WORKSHOP_BEHAVIORS: frozenset[Behavior] = frozenset(
    {
        Behavior.PLAY,
        Behavior.CREATE,
        Behavior.STUDY,
        Behavior.TIDY,
        Behavior.REMEMBER,
    }
)

@dataclass(frozen=True)
class WorkshopSnapshot:
    """观察窗只读快照：当前兴趣、最近活动、作品收藏与房间。"""

    threads: tuple[InterestThread, ...] = ()
    activities: tuple[WorkshopActivity, ...] = ()
    artifacts: tuple[Artifact, ...] = ()
    room_items: tuple[RoomItem, ...] = ()
    active_thread: InterestThread | None = None
    total_activities: int = 0
    total_artifacts: int = 0

    @property
    def has_data(self) -> bool:
        return bool(self.threads or self.activities or self.artifacts or self.room_items)

    @property
    def status_line(self) -> str:
        if self.active_thread is None:
            return "还没有正在进行的兴趣"
        return f"正在惦记「{self.active_thread.title}」· {self.active_thread.stage_label}"


@dataclass(frozen=True)
class WorkshopOutcome:
    """一次工坊活动完成后的结果，供运行时播报与测试断言。"""

    activity: WorkshopActivity
    thread: InterestThread
    artifact: Artifact | None = None
    room_item: RoomItem | None = None
    spoken_line: str = ""


class WorkshopService:
    """本地优先的自主生活服务；没有模型、没有网络也能完整运行。"""

    def __init__(
        self,
        repo: object,
        state: PetStateService,
        *,
        memory: MemoryService | None = None,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
        seed: bool = True,
    ) -> None:
        self._repo = repo
        self._state = state
        self._memory = memory
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._seed = bool(seed)
        self._started = False

    # ------------------------------------------------------------------ 生命周期

    @property
    def started(self) -> bool:
        return self._started

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("工坊时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def start(self) -> None:
        """首次启动时种下兴趣和基本家具；已有数据时只补缺，不覆盖。"""

        if self._started:
            return
        moment = self._now()
        if self._seed:
            if self._repo.count_threads() == 0:
                for thread in initial_threads(moment):
                    self._repo.save_thread(thread)
            if self._repo.count_room_items() == 0:
                for item in initial_room_items(moment):
                    self._repo.save_room_item(item)
        self._started = True

    def _ensure_started(self) -> None:
        if not self._started:
            self.start()

    # ------------------------------------------------------------------ 选择兴趣

    def _thread_score(self, thread: InterestThread, behavior: Behavior, now: datetime) -> float:
        score = thread.curiosity - thread.boredom * 0.9 + thread.familiarity * 0.15
        if behavior is Behavior.PLAY and thread.category in {"游戏", "逻辑", "实验"}:
            score += 0.22
        elif behavior is Behavior.CREATE and thread.category in {"艺术", "文学", "音乐", "编程", "自然"}:
            score += 0.14
        elif behavior is Behavior.STUDY and thread.category in {"自然", "天文", "实验", "编程", "逻辑"}:
            score += 0.14
        elif behavior is Behavior.REMEMBER:
            if thread.status is not ThreadStatus.ACTIVE:
                score += 0.35
            if thread.last_explored_at is not None:
                age = (now - thread.last_explored_at).total_seconds()
                if age >= 12 * 3600:
                    score += 0.20
        if thread.last_explored_at is not None:
            age = (now - thread.last_explored_at).total_seconds()
            if 0 <= age < 2 * 3600:
                score += 0.08
        return score

    def _discover_seed(self, now: datetime) -> InterestThread | None:
        existing = {thread.title for thread in self._repo.list_threads(limit=200)}
        for index, seed in enumerate(TOPIC_SEEDS):
            if seed.title in existing:
                continue
            thread = new_thread_from_seed(seed, now, origin="seed", index=index)
            return self._repo.save_thread(thread)
        return None

    def _reactivate(self, thread: InterestThread, now: datetime) -> InterestThread:
        revived = replace(
            thread,
            status=ThreadStatus.ACTIVE,
            stage=ThreadStage.REVISITING,
            revisit_after=None,
            updated_at=now,
        )
        return self._repo.save_thread(revived)

    def _ensure_active_thread(self, now: datetime) -> InterestThread:
        active = self._repo.list_threads(status="active", limit=100)
        if active:
            return active[0]
        resting = self._repo.list_threads(status="resting", limit=100)
        due = [thread for thread in resting if thread.due_for_revisit(now)]
        if due:
            chosen = max(due, key=lambda item: (item.curiosity, -item.boredom, item.id))
            return self._reactivate(chosen, now)
        discovered = self._discover_seed(now)
        if discovered is not None:
            return discovered
        all_threads = self._repo.list_threads(limit=100)
        if all_threads:
            chosen = min(all_threads, key=lambda item: (item.updated_at, item.id))
            return self._reactivate(chosen, now)
        # 极端情况下（例如手工清空了线索表）也保证工坊还能继续生活。
        seed = TOPIC_SEEDS[0]
        return self._repo.save_thread(new_thread_from_seed(seed, now, origin="seed"))

    def _choose_thread(self, behavior: Behavior, now: datetime) -> InterestThread:
        if behavior is Behavior.REMEMBER:
            threads = self._repo.list_threads(limit=100)
            if not threads:
                return self._ensure_active_thread(now)
            chosen = max(threads, key=lambda item: (self._thread_score(item, behavior, now), -item.id))
            if chosen.status is not ThreadStatus.ACTIVE:
                chosen = self._reactivate(chosen, now)
            return chosen

        active = self._repo.list_threads(status="active", limit=100)
        if not active:
            self._ensure_active_thread(now)
            active = self._repo.list_threads(status="active", limit=100)
        if not active:
            return self._ensure_active_thread(now)
        # 先看“最近一直在琢磨的那条线索”：如果它已经没什么新发现，就主动歇一歇，
        # 而不是让评分悄悄换一条却从不承认自己腻了。
        current = max(
            active,
            key=lambda item: (item.last_explored_at or item.updated_at, item.id),
        )
        if current.boredom >= 0.72:
            discovered = self._discover_seed(now) if len(active) == 1 else None
            if len(active) > 1 or discovered is not None:
                rested = replace(
                    current,
                    status=ThreadStatus.RESTING,
                    stage=ThreadStage.RESTING,
                    revisit_after=now + timedelta(days=2),
                    updated_at=now,
                )
                self._repo.save_thread(rested)
                self._record_event(
                    "workshop_interest_rested",
                    f"暂时放一放「{current.title}」，换个方向看看。",
                    {
                        "thread_id": current.id,
                        "thread_title": current.title,
                        "boredom": current.boredom,
                        "revisit_after": rested.revisit_after.isoformat() if rested.revisit_after else None,
                    },
                )
                active = self._repo.list_threads(status="active", limit=100)
        ranked = sorted(
            active,
            key=lambda item: (self._thread_score(item, behavior, now), -item.id),
            reverse=True,
        )
        return ranked[0]

    # ------------------------------------------------------------------ 活动闭环

    def _select_revisit_artifact(self, thread: InterestThread) -> Artifact | None:
        artifacts = self._repo.list_artifacts(limit=200)
        if not artifacts:
            return None
        same_thread = [item for item in artifacts if item.thread_id == thread.id]
        pool = same_thread or list(artifacts)
        return min(pool, key=lambda item: (item.created_at, item.id))

    def _maybe_complete(self, thread: InterestThread, now: datetime) -> InterestThread:
        if (
            thread.status is ThreadStatus.ACTIVE
            and thread.stage is ThreadStage.MAKING
            and thread.artifacts >= 4
            and thread.familiarity >= 0.55
        ):
            return replace(
                thread,
                status=ThreadStatus.COMPLETED,
                stage=ThreadStage.COMPLETED,
                revisit_after=now + timedelta(days=2),
                updated_at=now,
            )
        return thread

    def _record_event(
        self, kind: str, message: str, metadata: dict[str, Any]
    ) -> Any | None:
        try:
            return self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("写入工坊活动日志失败；不影响本地生活")
            return None

    def _remember_artifact(
        self,
        artifact: Artifact,
        thread: InterestThread,
        draft: ActivityDraft,
        event: Any | None,
        moment: datetime,
    ) -> None:
        if self._memory is None:
            return
        try:
            memory_draft = MemoryDraft(
                kind=MemoryKind.EPISODE,
                content=(
                    f"我在「{thread.title}」里做了{artifact.kind_label}《{artifact.title}》："
                    f"{draft.summary}"
                ),
                memory_key=f"workshop:artifact:{artifact.id}",
                topic=thread.category,
                subject=artifact.title,
                importance=0.58,
                confidence=0.95,
                source="self",
                source_event_ids=(event.id,) if event is not None else (),
                valence=0.45,
            )
            self._memory.remember(memory_draft, now=moment)
        except Exception:
            logger.exception("把工坊作品写进长期记忆失败；作品本身仍已保存")

    def perform(
        self,
        behavior: Behavior | str,
        *,
        success: bool = True,
        now: datetime | None = None,
    ) -> WorkshopOutcome | None:
        """完成一次工坊活动；非工坊行为返回 None，不改变任何状态。"""

        try:
            checked = behavior if isinstance(behavior, Behavior) else Behavior(behavior)
        except ValueError:
            return None
        if checked not in WORKSHOP_BEHAVIORS:
            return None
        self._ensure_started()
        moment = self._now(now)
        thread = self._choose_thread(checked, moment)
        existing_names = frozenset(item.name for item in self._repo.list_room_items())
        revisit_artifact = (
            self._select_revisit_artifact(thread) if checked is Behavior.REMEMBER else None
        )
        draft = generate_activity(
            thread,
            checked,
            self._rng,
            moment,
            success=bool(success),
            existing_room_names=existing_names,
            revisit_artifact=revisit_artifact,
        )
        updated_thread = apply_draft(thread, draft, moment)
        updated_thread = self._maybe_complete(updated_thread, moment)
        updated_thread = self._repo.save_thread(updated_thread)

        activity = WorkshopActivity(
            kind=draft.kind,
            behavior=checked.value,
            title=draft.title,
            summary=draft.summary,
            thread_id=updated_thread.id,
            success=bool(success),
            score=draft.score,
            details={
                **dict(draft.details),
                "thread_title": updated_thread.title,
                "thread_stage": updated_thread.stage.value,
            },
            created_at=moment,
        )
        activity = self._repo.save_activity(activity)

        artifact: Artifact | None = None
        if draft.artifact_kind is not None:
            artifact = Artifact(
                kind=draft.artifact_kind,
                title=draft.artifact_title,
                content=draft.artifact_content,
                thread_id=updated_thread.id,
                activity_id=activity.id,
                details=draft.artifact_details,
                in_room=True,
                room_slot=draft.room_slot,
                created_at=moment,
            )
            artifact = self._repo.save_artifact(artifact)
            activity = self._repo.save_activity(replace(activity, artifact_id=artifact.id))

        room_item: RoomItem | None = None
        if draft.room_item_name:
            room_item = RoomItem(
                kind=draft.room_item_kind,
                name=draft.room_item_name,
                description=draft.room_item_description or draft.summary,
                slot=draft.room_slot or RoomSlot.SHELF,
                artifact_id=artifact.id if artifact is not None else None,
                acquired_at=moment,
            )
            room_item = self._repo.save_room_item(room_item)

        if artifact is not None:
            message = f"在「{updated_thread.title}」里做了{artifact.kind_label}《{artifact.title}》"
        else:
            message = f"{draft.title}：{draft.summary}"
        event = self._record_event(
            "workshop_activity",
            message,
            {
                "workshop_kind": draft.kind.value,
                "behavior": checked.value,
                "thread_id": updated_thread.id,
                "thread_title": updated_thread.title,
                "thread_stage": updated_thread.stage.value,
                "artifact_id": artifact.id if artifact is not None else None,
                "artifact_kind": artifact.kind.value if artifact is not None else None,
                "room_item": room_item.name if room_item is not None else None,
                "success": bool(success),
                "score": draft.score,
            },
        )
        if artifact is not None:
            self._remember_artifact(artifact, updated_thread, draft, event, moment)
        return WorkshopOutcome(
            activity=activity,
            thread=updated_thread,
            artifact=artifact,
            room_item=room_item,
            spoken_line=draft.spoken_line,
        )

    # ------------------------------------------------------------------ 上网与兴趣

    @staticmethod
    def _reading_fields(reading: object) -> tuple[str, str, str, str, str]:
        headline = str(
            getattr(reading, "headline", "") or getattr(reading, "title", "") or ""
        ).strip()
        summary = str(getattr(reading, "summary", "") or "").strip()
        topic = str(getattr(reading, "topic", "") or "").strip()
        query = str(getattr(reading, "query", "") or "").strip()
        source = str(getattr(reading, "source", "") or "").strip()
        return headline, summary, topic, query, source

    def _match_thread(self, text: str) -> InterestThread | None:
        matches: list[InterestThread] = []
        for thread in self._repo.list_threads(limit=100):
            seed = seed_for(thread)
            keywords = (
                tuple(
                    keyword
                    for keyword in seed.keywords
                    if keyword and keyword != thread.category
                )
                if seed.title == thread.title
                else (thread.title,)
            )
            if thread.title in text or any(keyword and keyword in text for keyword in keywords):
                matches.append(thread)
        if not matches:
            return None
        return max(matches, key=lambda item: (item.curiosity, -item.boredom, item.id))

    def observe_web_reading(
        self, reading: object, *, now: datetime | None = None
    ) -> InterestThread | None:
        """把一次已经展示过的上网见闻记进对应兴趣；新主题会长成新线索。"""

        self._ensure_started()
        moment = self._now(now)
        headline, summary, topic, query, source = self._reading_fields(reading)
        if not headline and not summary:
            return None
        # 主题/类别词太宽泛（例如“天文”），只用标题、摘要和查询词做匹配。
        text = " ".join(part for part in (headline, summary, query) if part)
        note = f"在网上看到：{headline}。{summary[:180]}" if headline else summary[:200]
        note = " ".join(note.split())
        if not note:
            return None
        thread = self._match_thread(text)
        if thread is None:
            active = self._repo.list_threads(status="active", limit=100)
            if len(active) >= 12:
                thread = max(active, key=lambda item: (item.curiosity, -item.boredom, item.id))
            else:
                title = (headline or topic or "网上见闻")[:24]
                question = f"「{(headline or topic or '这条见闻')[:36]}」背后还有什么？"
                created = new_thread_from_web(
                    title=title,
                    category="网上见闻",
                    question=question,
                    note=summary[:300] or headline,
                    now=moment,
                )
                created = self._repo.save_thread(created)
                self._record_event(
                    "workshop_web_note",
                    f"网上看到的新线索：{created.title}",
                    {
                        "thread_id": created.id,
                        "thread_title": created.title,
                        "headline": headline[:120],
                        "source": source,
                        "new_thread": True,
                    },
                )
                return created
        notes = thread.notes
        if note not in notes:
            notes = (notes + (note,))[-60:]
        updated = replace(
            thread,
            notes=notes,
            stage=ThreadStage.QUESTIONING if thread.stage is ThreadStage.CURIOUS else thread.stage,
            curiosity=min(1.0, round(thread.curiosity + 0.05, 6)),
            familiarity=min(1.0, round(thread.familiarity + 0.05, 6)),
            explorations=thread.explorations + 1,
            updated_at=moment,
            last_explored_at=moment,
            last_web_at=moment,
        )
        updated = self._repo.save_thread(updated)
        self._record_event(
            "workshop_web_note",
            f"把网上看到的记进了「{updated.title}」",
            {
                "thread_id": updated.id,
                "thread_title": updated.title,
                "headline": headline[:120],
                "source": source,
                "new_thread": False,
            },
        )
        return updated

    def next_search_query(self, *, now: datetime | None = None) -> SearchQuery | None:
        """从当前兴趣里挑一个还没查过的问题，交给固定模板搜索。"""

        self._ensure_started()
        moment = self._now(now)
        active = self._repo.list_threads(status="active", limit=100)
        candidates = [
            thread
            for thread in active
            if thread.question
            and thread.boredom < 0.8
            and (
                thread.last_web_at is None
                or (moment - thread.last_web_at).total_seconds() >= 6 * 3600
            )
        ]
        candidates.sort(
            key=lambda item: (
                item.curiosity - item.boredom * 0.8 + item.familiarity * 0.1,
                -item.id,
            ),
            reverse=True,
        )
        for thread in candidates:
            try:
                return make_curiosity_query(thread.question, thread.title)
            except SearchConfigError:
                continue
        return None

    def mark_search_explored(
        self, query: object, *, now: datetime | None = None
    ) -> bool:
        """确认某个工坊问题已经交给搜索，并把线索推进到下一个问题。"""

        if getattr(query, "template", None) != CURIOSITY_TEMPLATE:
            return False
        self._ensure_started()
        moment = self._now(now)
        text = str(getattr(query, "text", "") or "")
        topic = str(getattr(query, "topic", "") or "")
        active = self._repo.list_threads(status="active", limit=100)
        thread = next(
            (item for item in active if item.question == text and item.title == topic),
            None,
        )
        if thread is None:
            thread = next((item for item in active if item.question == text), None)
        if thread is None:
            return False
        seed = seed_for(thread)
        questions = seed.questions or (seed.question,)
        current = thread.question
        try:
            index = questions.index(current)
        except ValueError:
            index = -1
        new_question = thread.next_question or questions[(index + 1) % len(questions)]
        try:
            new_index = questions.index(new_question)
        except ValueError:
            new_index = index
        new_next = questions[(new_index + 1) % len(questions)]
        updated = replace(
            thread,
            question=new_question,
            next_question=new_next,
            stage=ThreadStage.EXPLORING if thread.stage is ThreadStage.CURIOUS else thread.stage,
            explorations=thread.explorations + 1,
            curiosity=min(1.0, round(thread.curiosity + 0.03, 6)),
            familiarity=min(1.0, round(thread.familiarity + 0.03, 6)),
            updated_at=moment,
            last_explored_at=moment,
            last_web_at=moment,
        )
        self._repo.save_thread(updated)
        return True

    # ------------------------------------------------------------------ 只读快照

    def snapshot(self, *, now: datetime | None = None) -> WorkshopSnapshot:
        self._ensure_started()
        threads = self._repo.list_threads(limit=30)
        activities = self._repo.list_activities(limit=30)
        artifacts = self._repo.list_artifacts(limit=60)
        room_items = self._repo.list_room_items()
        active_thread = next(
            (thread for thread in threads if thread.status is ThreadStatus.ACTIVE),
            None,
        )
        return WorkshopSnapshot(
            threads=threads,
            activities=activities,
            artifacts=artifacts,
            room_items=room_items,
            active_thread=active_thread,
            total_activities=self._repo.count_activities(),
            total_artifacts=self._repo.count_artifacts(),
        )

    def prompt_block(self, *, limit: int = 1600) -> str:
        """供聊天上下文使用的工坊自述块：只读本机真实记录，不调用模型或网络。"""

        snapshot = self.snapshot()
        if not snapshot.has_data:
            return ""
        lines = [
            "【它自己的生活工坊（本机真实记录，不是角色扮演）】",
            "下面是它自己最近在工坊里的兴趣、作品和房间陈设。用户问起时可以自然回答；"
            "只依据这些记录，不要编造没做过的事、没写过的内容或房间里没有的东西。",
        ]
        active = snapshot.active_thread
        if active is not None:
            lines.append(
                f"当前最惦记的兴趣：{active.title}（{active.stage_label}，"
                f"正在琢磨：{active.question or '还没有具体问题'}）"
            )
        others = [
            thread.title
            for thread in snapshot.threads
            if thread.status is ThreadStatus.ACTIVE
            and (active is None or thread.id != active.id)
        ][:3]
        if others:
            lines.append("其他还在惦记的兴趣：" + "、".join(others))

        grouped: dict[str, list[str]] = {}
        seen_names: set[str] = set()
        for item in snapshot.room_items:
            key = normalize_for_compare(item.name)
            if not key or key in seen_names:
                continue
            seen_names.add(key)
            description = " ".join(item.description.split())
            entry = item.name + (f"（{description[:36]}）" if description else "")
            grouped.setdefault(str(item.slot), []).append(entry)
        if grouped:
            lines.append("小房间里的真实陈设（它自己的东西）：")
            for slot in ("window", "desk", "shelf", "wall", "floor"):
                entries = grouped.get(slot)
                if entries:
                    label = ROOM_SLOT_LABELS.get(slot, slot)
                    lines.append(f"- {label}：" + "；".join(entries))

        works: list[Artifact] = []
        seen_titles: set[str] = set()
        for artifact in snapshot.artifacts:
            key = normalize_for_compare(artifact.title)
            if key in seen_titles:
                continue
            seen_titles.add(key)
            works.append(artifact)
            if len(works) >= 4:
                break
        if works:
            lines.append("最近做过的作品（它自己的创作，可以聊内容）：")
            for artifact in works:
                content = " / ".join(
                    part.strip() for part in artifact.content.splitlines() if part.strip()
                )
                lines.append(
                    f"- {artifact.kind_label}《{artifact.title}》：{content[:140]}"
                )
        text = "\n".join(lines)
        if len(text) > limit:
            return text[: max(1, limit - 1)] + "…"
        return text
