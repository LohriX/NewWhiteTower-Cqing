"""自我连续性服务：把情绪、项目、信念、章节与关系记忆收在同一处。"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from project_pet.application.narrative import local_day_bounds
from project_pet.cognition.models import MessageKind, MessageRole
from project_pet.domain.models import ActivityLogEntry
from project_pet.environment.search import (
    SearchConfigError,
    SearchQuery,
    make_curiosity_query,
    validate_topic,
)
from project_pet.memory.models import MemoryDraft, MemoryKind, MemoryStatus
from project_pet.selfhood.appraisal import (
    affect_label,
    axis_event_delta,
    blend_affect,
    compute_target,
    event_impulses,
)
from project_pet.selfhood.models import (
    TRAIT_AXES,
    CoreAffect,
    CoreProject,
    CuriosityQuestion,
    LifeChapter,
    LifeContext,
    SelfBelief,
    SelfOperational,
)
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

_RELATIONSHIP_DETAIL = "对话里记住的"
_RELATIONSHIP_TOPIC = "关系记忆"
_CHAPTER_KINDS = frozenset(
    {
        "goal_completed",
        "goal_abandoned",
        "goal_created",
        "chat_user_message",
        "proactive_message",
        "web_read",
        "web_search",
        "project_started",
        "project_advanced",
        "project_completed",
        "solitude_thought",
        "self_belief_updated",
        "curiosity_explored",
        "relationship_memory_saved",
    }
)

_SEED_PROJECTS: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "探索新事物": (
        "做一个自己的小发现本",
        "把最近好奇的事记下来，慢慢攒成自己的小册子",
        "不急着有结论，只想让好奇心有个落脚处",
        (
            "挑一个最近总想知道的问题",
            "读一点、试一点，留下自己的发现",
            "回头翻翻，看看哪条发现最让我意外",
        ),
    ),
    "整理收藏": (
        "给喜欢的东西建一个小展柜",
        "把最近记住的见闻和理由归拢起来，看看自己真正喜欢什么",
        "喜欢什么，也是一点点认识自己的过程",
        (
            "整理最近记住的几件事",
            "给它们分分类，留下喜欢的理由",
            "挑一件最喜欢的，再看看它",
        ),
    ),
    "观察四周": (
        "记录身边被忽略的小事",
        "散步或发呆时，留意那些平时滑过去的小细节",
        "想更认真地看看自己待着的这个地方",
        (
            "找一个平时没细看的小角落",
            "安静待一会儿，记下看到的三件小事",
            "回头比一比，哪件最让我意外",
        ),
    ),
}


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _clip(text: str, limit: int) -> str:
    cleaned = _clean(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _question_key(text: str) -> str:
    return re.sub(r"[\s?？。.!！~～]+", "", _clean(text)).casefold()


@dataclass(frozen=True)
class RelationshipNote:
    """从用户明确陈述中本地提取的一条关系记忆。"""

    kind: MemoryKind
    content: str
    memory_key: str
    subject: str
    stance: str | None = None
    valence: float = 0.0


def _trim_statement(value: str) -> str:
    text = _clean(value).strip("。.!！~～ ")
    return text.strip("\"'“”‘’「」『』")


def extract_relationship_memory(text: str) -> RelationshipNote | None:
    """只接受明确的陈述句，不把疑问、玩笑或转述误记成用户事实。"""

    if not isinstance(text, str):
        return None
    cleaned = _clean(text)
    if not 2 <= len(cleaned) <= 160:
        return None
    if cleaned.endswith(("?", "？")) or re.search(
        r"(吗|呢|什么|怎么|哪|谁)[。.!！\s]*$", cleaned
    ):
        return None
    stripped = cleaned.rstrip("。.!！~～ ")

    remember = re.fullmatch(
        r"(?:请|你要|你)?记住[：:，,\s]*(.+)|我想让你记住[：:，,\s]*(.+)",
        stripped,
    )
    if remember is not None:
        fact = _trim_statement(next(group for group in remember.groups() if group is not None))
        if not 2 <= len(fact) <= 100:
            return None
        digest = hashlib.sha1(fact.casefold().encode("utf-8")).hexdigest()[:12]
        return RelationshipNote(
            kind=MemoryKind.FACT,
            content=f"用户希望我记得：{fact}",
            memory_key=f"relationship:note:{digest}",
            subject="用户说过的话",
        )

    name_match = re.fullmatch(r"我叫(.+)|我的名字是(.+)", stripped)
    if name_match is not None:
        name = _trim_statement(
            next(group for group in name_match.groups() if group is not None)
        )
        if 1 <= len(name) <= 20:
            return RelationshipNote(
                kind=MemoryKind.FACT,
                content=f"用户叫{name}",
                memory_key="relationship:identity:name",
                subject="用户的名字",
            )
        return None

    dislike_match = re.fullmatch(
        r"我(?:不太喜欢|并不喜欢|不喜欢|讨厌|受不了)(.+)", stripped
    )
    if dislike_match is not None:
        subject = _trim_statement(dislike_match.group(1))
        if not 2 <= len(subject) <= 40:
            return None
        return RelationshipNote(
            kind=MemoryKind.PREFERENCE,
            content=f"用户不喜欢{subject}",
            memory_key=f"relationship:preference:{_question_key(subject)}",
            subject=subject,
            stance="不喜欢",
            valence=-0.35,
        )

    like_match = re.fullmatch(r"我(?:最|很|特别|挺)?喜欢(.+)", stripped)
    if like_match is not None:
        subject = _trim_statement(like_match.group(1))
        if not 2 <= len(subject) <= 40:
            return None
        key_subject = "和它待在一起" if subject == "你" else subject
        content_subject = "和它待在一起" if subject == "你" else subject
        return RelationshipNote(
            kind=MemoryKind.PREFERENCE,
            content=f"用户喜欢{content_subject}",
            memory_key=f"relationship:preference:{_question_key(key_subject)}",
            subject=key_subject,
            stance="喜欢",
            valence=0.35,
        )

    fear_match = re.fullmatch(r"我(?:有点|很|最)?(?:害怕|怕)(.+)", stripped)
    if fear_match is not None:
        subject = _trim_statement(fear_match.group(1))
        if not 2 <= len(subject) <= 40:
            return None
        return RelationshipNote(
            kind=MemoryKind.FACT,
            content=f"用户害怕{subject}",
            memory_key=f"relationship:fear:{_question_key(subject)}",
            subject=subject,
            stance="害怕",
            valence=-0.35,
        )
    return None


class SelfhoodService:
    """协调情绪底色与慢生活状态；只读本机事实，不直接执行模型动作。"""

    def __init__(
        self,
        repository: Any,
        state: PetStateService,
        *,
        memory: Any | None = None,
        dialogue_provider: Callable[[int], Sequence[Any]] | None = None,
        persona_provider: Callable[[], str] | None = None,
        clock: Callable[[], datetime] = utc_now,
        seed_projects: bool = True,
    ) -> None:
        if repository is None:
            raise TypeError("repository 不能为空")
        if not isinstance(state, PetStateService):
            raise TypeError("state 必须是 PetStateService")
        self._repo = repository
        self._state = state
        self._memory = memory
        self._dialogue_provider = dialogue_provider
        self._persona_provider = persona_provider
        self._clock = clock
        self._seed_projects = bool(seed_projects)
        self._started = False
        self._operational: SelfOperational | None = None
        self._affect = CoreAffect(updated_at=self._now())
        self._last_tick_at: datetime | None = None
        self._last_saved_at: datetime | None = None
        self._valence_bias = 0.0
        self._security_bias = 0.0
        self._dirty = False

    # ------------------------------------------------------------------ 启动与时间

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("自我层的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    @property
    def affect(self) -> CoreAffect:
        return self._affect

    @property
    def clock(self) -> Callable[[], datetime]:
        """供运行时控制器复用同一时钟，测试与生产的时间线保持一致。"""

        return self._clock

    @property
    def operational_state(self) -> SelfOperational | None:
        return self._operational

    def set_persona_provider(self, provider: Callable[[], str] | None) -> None:
        self._persona_provider = provider

    def _ensure_started(self) -> None:
        if not self._started:
            self.start()

    def start(self, now: datetime | None = None) -> CoreAffect:
        if self._started:
            return self._affect
        moment = self._now(now)
        operational = self._repo.load_operational_state(moment)
        if operational.last_observed_event_id == 0:
            try:
                latest = tuple(self._state.recent_history(1))
            except Exception:
                logger.exception("读取最近活动失败；自我层从当前日志起点开始消化")
                latest = ()
            if latest:
                operational = replace(operational, last_observed_event_id=latest[0].id)
                self._dirty = True
        self._operational = operational
        self._affect = CoreAffect(
            valence=operational.valence,
            arousal=operational.arousal,
            security=operational.security,
            label=affect_label(
                operational.valence, operational.arousal, operational.security
            ),
            updated_at=operational.updated_at,
        )
        self._last_tick_at = moment
        self._last_saved_at = moment
        self._started = True
        if self._seed_projects:
            self.ensure_seed_project(moment)
        if self._dirty:
            self._save_state(moment)
        return self._affect

    def _save_state(self, moment: datetime) -> bool:
        if self._operational is None:
            return False
        operational = replace(
            self._operational,
            valence=self._affect.valence,
            arousal=self._affect.arousal,
            security=self._affect.security,
            updated_at=moment,
        )
        try:
            self._repo.save_operational_state(operational)
        except Exception:
            logger.exception("保存自我状态失败；下一轮继续尝试")
            return False
        self._operational = operational
        self._last_saved_at = moment
        self._dirty = False
        return True

    # ------------------------------------------------------------------ 心跳

    def tick(self, now: datetime | None = None) -> LifeContext:
        self._ensure_started()
        moment = self._now(now)
        if self._operational is None or self._last_tick_at is None:
            return self.life_context(moment)
        elapsed = max(0.0, (moment - self._last_tick_at).total_seconds())
        seconds = min(elapsed, 3600.0)
        self._last_tick_at = moment

        fresh: tuple[ActivityLogEntry, ...] = ()
        try:
            fresh = tuple(
                self._state.events_after(
                    self._operational.last_observed_event_id, limit=500
                )
            )
        except Exception:
            logger.exception("读取自我层事件失败；本轮只更新情绪惯性")
        valence_impulse = 0.0
        security_impulse = 0.0
        if fresh:
            # 先推进游标，再写入派生事件（项目推进等），避免下一轮重复消化。
            self._operational = replace(
                self._operational, last_observed_event_id=fresh[-1].id
            )
            self._dirty = True
            for entry in fresh:
                event_v, event_s, _axis = event_impulses(entry.kind, entry.metadata)
                valence_impulse += event_v
                security_impulse += event_s
                try:
                    axis_delta = axis_event_delta(entry.kind, entry.metadata)
                    if axis_delta is not None:
                        self._repo.nudge_beliefs(
                            axis_delta[0], axis_delta[1], moment
                        )
                    if entry.kind == "goal_completed":
                        self._advance_project_for_goal(entry, moment)
                except Exception:
                    logger.exception("消化自我层事件失败 kind=%s", entry.kind)

        decay = math.exp(-seconds / 1800.0) if seconds > 0.0 else 1.0
        self._valence_bias = _clamp(
            self._valence_bias * decay + valence_impulse, -0.5, 0.5
        )
        self._security_bias = _clamp(
            self._security_bias * decay + security_impulse, -0.5, 0.5
        )
        try:
            target = compute_target(
                self._state.current,
                valence_bias=self._valence_bias,
                security_bias=self._security_bias,
            )
            blended = blend_affect(self._affect, target, min(seconds, 1800.0))
            valence = blended.valence
            arousal = blended.arousal
            security = blended.security
            if valence_impulse or security_impulse:
                valence = _clamp(
                    valence + 0.2 * valence_impulse, -1.0, 1.0
                )
                security = _clamp(
                    security + 0.2 * security_impulse, 0.0, 1.0
                )
                arousal = _clamp(
                    arousal + 0.05 * abs(valence_impulse), 0.0, 1.0
                )
            self._affect = CoreAffect(
                valence=round(valence, 4),
                arousal=round(arousal, 4),
                security=round(security, 4),
                label=affect_label(valence, arousal, security),
                updated_at=moment,
            )
        except Exception:
            logger.exception("更新核心情绪失败；保留上一份情绪底色")

        try:
            self.sync_relationship_memories(moment)
        except Exception:
            logger.exception("同步关系记忆失败；不影响本地自主循环")
        try:
            self.maybe_write_chapter(moment)
        except Exception:
            logger.exception("写入生活章节失败；下一轮会再试")

        if (
            self._dirty
            or self._last_saved_at is None
            or (moment - self._last_saved_at).total_seconds() >= 15.0
        ):
            self._save_state(moment)
        return self.life_context(moment)

    def _advance_project_for_goal(
        self, entry: ActivityLogEntry, moment: datetime
    ) -> None:
        raw = entry.metadata.get("project_id")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            return
        project, completed = self._repo.advance_project(raw, moment)
        if project is None:
            return
        if project.status != "active" and not completed:
            return
        goal_id = entry.metadata.get("goal_id")
        updated = int(project.progress)
        if updated == 0 and not completed:
            return
        total = len(project.milestones)
        if completed:
            kind = "project_completed"
            message = f"把长期项目「{project.title}」做完了"
        else:
            kind = "project_advanced"
            message = (
                f"推进长期项目「{project.title}」：{updated}/{total} 个里程碑"
            )
        try:
            self._state.record_event(
                kind,
                message,
                {
                    "project_id": project.id,
                    "title": project.title,
                    "progress": updated,
                    "total": total,
                    "goal_id": goal_id if isinstance(goal_id, int) else 0,
                },
            )
        except Exception:
            logger.exception("记录项目推进事件失败")

    # ------------------------------------------------------------------ 统一生命上下文

    def life_context(self, now: datetime | None = None) -> LifeContext:
        self._ensure_started()
        moment = self._now(now)
        operational = self._operational
        project = self.active_project()
        questions = tuple(self._repo.list_curiosity("open", limit=3))
        beliefs = tuple(self._repo.list_beliefs(active_only=True, limit=3))
        chapters = tuple(self._repo.latest_chapters(limit=1))
        persona: str | None = None
        if self._persona_provider is not None:
            try:
                value = self._persona_provider()
                if isinstance(value, str) and value.strip():
                    persona = _clip(value, 160)
            except Exception:
                logger.exception("读取性格起点失败；生命上下文不包含性格卡")
        return LifeContext(
            captured_at=moment,
            state=self._state.current,
            affect=self._affect,
            active_project=project,
            open_questions=questions,
            beliefs=beliefs,
            latest_chapter=chapters[0] if chapters else None,
            last_thought=operational.last_thought if operational is not None else None,
            open_question=operational.open_question if operational is not None else None,
            relationship_memories=self.relationship_memories(limit=3),
            persona_card=persona,
        )

    def prompt_block(self, now: datetime | None = None) -> str:
        return self.life_context(now).prompt_block()

    def active_project(self) -> CoreProject | None:
        try:
            return self._repo.active_project()
        except Exception:
            logger.exception("读取活跃核心项目失败")
            return None

    # ------------------------------------------------------------------ 核心项目

    def ensure_seed_project(self, now: datetime | None = None) -> CoreProject | None:
        """没有任何项目历史时，按最高兴趣给一个温和的本地起点。"""

        moment = self._now(now)
        try:
            if self.active_project() is not None or self._repo.project_count() > 0:
                return None
        except Exception:
            logger.exception("检查核心项目失败；本次不创建种子项目")
            return None
        interests = ()
        try:
            interests = tuple(self._state.current.interests)
        except Exception:
            interests = ()
        top = ""
        if interests:
            top = max(
                interests, key=lambda item: float(item[1]) if len(item) == 2 else 0.0
            )[0]
        title, description, why, milestones = _SEED_PROJECTS.get(
            top, _SEED_PROJECTS["探索新事物"]
        )
        project = self.create_project(
            title,
            description,
            why,
            milestones,
            origin="seed",
            now=moment,
        )
        if project is not None:
            logger.info("创建种子核心项目 #%d：%s", project.id, project.title)
        return project

    def create_project(
        self,
        title: str,
        description: str,
        why: str,
        milestones: Sequence[str] | str,
        *,
        origin: str = "model",
        now: datetime | None = None,
    ) -> CoreProject | None:
        moment = self._now(now)
        if origin not in {"seed", "model", "user"}:
            return None
        clean_title = _clean(title)
        clean_description = _clean(description)
        clean_why = _clean(why)
        if not 2 <= len(clean_title) <= 28:
            return None
        if not 6 <= len(clean_description) <= 120:
            return None
        if len(clean_why) > 80:
            return None
        if isinstance(milestones, (str, bytes)) or not isinstance(milestones, Sequence):
            return None
        items = tuple(_clean(item) for item in milestones)
        if not 2 <= len(items) <= 5:
            return None
        if any(not 2 <= len(item) <= 40 for item in items) or len(set(items)) != len(items):
            return None
        try:
            project = self._repo.create_project(
                title=clean_title,
                description=clean_description,
                why=clean_why,
                milestones=items,
                priority=0.8,
                origin=origin,
                now=moment,
            )
        except (TypeError, ValueError, sqlite3.Error):
            logger.exception("创建核心项目失败；忽略这次提议")
            return None
        if project is None:
            return None
        try:
            self._state.record_event(
                "project_started",
                f"开始一个长期项目：{project.title}",
                {
                    "project_id": project.id,
                    "title": project.title,
                    "origin": origin,
                    "milestones": list(project.milestones),
                },
            )
        except Exception:
            logger.exception("记录项目开始事件失败；项目仍已保存")
        return project

    # ------------------------------------------------------------------ 自我信念

    def add_or_reinforce_belief(
        self,
        statement: str,
        axis: str,
        confidence: object,
        *,
        now: datetime | None = None,
    ) -> SelfBelief | None:
        moment = self._now(now)
        cleaned = _clean(statement)
        if not isinstance(axis, str) or axis not in TRAIT_AXES:
            return None
        if not 6 <= len(cleaned) <= 80 or not cleaned.startswith("我"):
            return None
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(float(confidence))
        ):
            return None
        bounded = _clamp(float(confidence), 0.3, 0.9)
        try:
            belief = self._repo.upsert_belief(
                statement=cleaned,
                axis=axis,
                confidence=bounded,
                evidence_delta=1,
                now=moment,
            )
        except (TypeError, ValueError, sqlite3.Error):
            logger.exception("保存自我看法失败；忽略这条提议")
            return None
        if belief is None:
            return None
        if belief.evidence_count == 1:
            try:
                self._state.record_event(
                    "self_belief_updated",
                    f"心里对自己多了一点了解：{_clip(belief.statement, 64)}",
                    {
                        "belief_id": belief.id,
                        "statement": belief.statement,
                        "axis": belief.axis,
                        "confidence": belief.confidence,
                    },
                )
            except Exception:
                logger.exception("记录自我看法事件失败；信念仍已保存")
        return belief

    # ------------------------------------------------------------------ 自主好奇

    def add_curiosity(
        self,
        question: str,
        topic: str,
        *,
        source: str = "solitude",
        now: datetime | None = None,
    ) -> CuriosityQuestion | None:
        moment = self._now(now)
        cleaned = _clean(question)
        if not 6 <= len(cleaned) <= 56:
            return None
        lowered = cleaned.casefold()
        if any(token in lowered for token in ("http://", "https://", "www.", "<", ">")):
            return None
        if not isinstance(topic, str):
            return None
        try:
            checked_topic = validate_topic(topic.strip())
        except SearchConfigError:
            return None
        clean_source = _clip(source, 40) if isinstance(source, str) else ""
        if not clean_source:
            clean_source = "solitude"
        try:
            existing = tuple(self._repo.list_curiosity(None, limit=100))
            if any(_question_key(item.question) == _question_key(cleaned) for item in existing):
                return None
            if self._repo.count_open_curiosity() >= 6:
                return None
            saved = self._repo.add_curiosity(
                question=cleaned,
                topic=checked_topic,
                source=clean_source,
                now=moment,
            )
        except (TypeError, ValueError, sqlite3.Error):
            logger.exception("保存好奇问题失败；忽略这条提议")
            return None
        if saved is None:
            return None
        try:
            self._state.record_event(
                "curiosity_question",
                f"心里冒出个问题：{_clip(saved.question, 60)}",
                {
                    "question_id": saved.id,
                    "question": saved.question,
                    "topic": saved.topic,
                    "source": saved.source,
                },
            )
        except Exception:
            logger.exception("记录好奇问题事件失败；问题仍已保存")
        return saved

    def next_curiosity_query(self, now: datetime | None = None) -> SearchQuery | None:
        moment = self._now(now)
        try:
            question = self._repo.next_open_curiosity()
        except Exception:
            logger.exception("读取待探索好奇问题失败")
            return None
        if question is None:
            return None
        try:
            return make_curiosity_query(question.question, question.topic)
        except SearchConfigError:
            logger.info("好奇问题无法生成安全查询，标记为搁置：%s", question.question)
            try:
                self._repo.mark_curiosity(question.id, "retired", moment)
            except Exception:
                logger.exception("搁置无效好奇问题失败")
            return None

    def mark_curiosity_explored(
        self, query_or_question: object, now: datetime | None = None
    ) -> bool:
        moment = self._now(now)
        if isinstance(query_or_question, SearchQuery):
            question_text = query_or_question.text
            topic = query_or_question.topic
        elif hasattr(query_or_question, "text") and hasattr(query_or_question, "topic"):
            question_text = str(getattr(query_or_question, "text") or "")
            topic = str(getattr(query_or_question, "topic") or "")
        else:
            question_text = _clean(query_or_question)
            topic = ""
        try:
            found = self._repo.find_open_curiosity(question_text, topic)
            if found is None:
                for item in self._repo.list_curiosity("open", limit=50):
                    if _question_key(item.question) == _question_key(question_text):
                        found = item
                        break
            if found is None:
                return False
            if not self._repo.mark_curiosity(found.id, "exploring", moment):
                return False
        except (TypeError, ValueError, sqlite3.Error):
            logger.exception("标记好奇问题已探索失败")
            return False
        try:
            self._state.record_event(
                "curiosity_explored",
                f"顺着自己的问题去查了查：{_clip(found.question, 60)}",
                {
                    "question_id": found.id,
                    "question": found.question,
                    "topic": found.topic,
                },
            )
        except Exception:
            logger.exception("记录好奇探索事件失败；问题状态仍已更新")
        return True

    # ------------------------------------------------------------------ 独处

    def claim_solitude(
        self,
        *,
        max_per_day: int = 3,
        cooldown_minutes: int = 180,
        now: datetime | None = None,
    ) -> bool:
        if isinstance(max_per_day, bool) or not isinstance(max_per_day, int) or not 1 <= max_per_day <= 8:
            raise ValueError("max_per_day 必须是 1 到 8 的整数")
        if (
            isinstance(cooldown_minutes, bool)
            or not isinstance(cooldown_minutes, int)
            or not 30 <= cooldown_minutes <= 1440
        ):
            raise ValueError("cooldown_minutes 必须是 30 到 1440 的整数")
        self._ensure_started()
        moment = self._now(now)
        if self._operational is None:
            return False
        today = moment.astimezone().date().isoformat()
        count = (
            self._operational.solitude_count
            if self._operational.solitude_day == today
            else 0
        )
        if count >= max_per_day:
            return False
        last = self._operational.last_solitude_at
        if last is not None and moment - last < timedelta(minutes=cooldown_minutes):
            return False
        self._operational = replace(
            self._operational,
            last_solitude_at=moment,
            solitude_day=today,
            solitude_count=count + 1,
        )
        self._dirty = True
        self._save_state(moment)
        return True

    def apply_solitude(self, result: object, now: datetime | None = None) -> dict[str, Any]:
        """把严格校验后的独处结果落库；只写念头、问题、信念与项目，不执行动作。"""

        self._ensure_started()
        moment = self._now(now)
        if self._operational is None:
            return {}
        summary: dict[str, Any] = {}
        thought = _clean(getattr(result, "thought", None))
        if 4 <= len(thought) <= 120:
            self._operational = replace(self._operational, last_thought=thought)
            self._dirty = True
            summary["thought"] = thought
        open_question = _clean(getattr(result, "open_question", None))
        if 4 <= len(open_question) <= 120:
            self._operational = replace(
                self._operational, open_question=open_question
            )
            self._dirty = True
            summary["open_question"] = open_question
        mood_note = _clean(getattr(result, "mood_note", None))
        if len(mood_note) > 24:
            mood_note = ""
        if thought:
            try:
                self._state.record_event(
                    "solitude_thought",
                    f"独处时想：{_clip(thought, 88)}",
                    {
                        "thought": thought,
                        "open_question": open_question or None,
                        "mood_note": mood_note or None,
                        "source": "solitude",
                    },
                )
            except Exception:
                logger.exception("记录独处随想失败；念头仍已保存")

        raw_belief = getattr(result, "belief", None)
        if isinstance(raw_belief, Mapping):
            belief = self.add_or_reinforce_belief(
                str(raw_belief.get("statement") or ""),
                str(raw_belief.get("axis") or ""),
                raw_belief.get("confidence"),
                now=moment,
            )
            if belief is not None:
                summary["belief_id"] = belief.id

        raw_project = getattr(result, "project", None)
        if isinstance(raw_project, Mapping) and self.active_project() is None:
            raw_milestones = raw_project.get("milestones")
            milestones = (
                tuple(raw_milestones)
                if isinstance(raw_milestones, (list, tuple))
                else ()
            )
            project = self.create_project(
                str(raw_project.get("title") or ""),
                str(raw_project.get("description") or ""),
                str(raw_project.get("why") or ""),
                milestones,
                origin="model",
                now=moment,
            )
            if project is not None:
                summary["project_id"] = project.id

        raw_curiosity = getattr(result, "curiosity", None)
        if isinstance(raw_curiosity, Mapping):
            question = self.add_curiosity(
                str(raw_curiosity.get("question") or ""),
                str(raw_curiosity.get("topic") or ""),
                source="solitude",
                now=moment,
            )
            if question is not None:
                summary["question_id"] = question.id

        if self.active_project() is None:
            seed = self.ensure_seed_project(moment)
            if seed is not None:
                summary["seed_project_id"] = seed.id
        self._save_state(moment)
        return summary

    # ------------------------------------------------------------------ 关系记忆

    def relationship_memories(self, limit: int = 3) -> tuple[str, ...]:
        if self._memory is None:
            return ()
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            limit = 3
        try:
            memories = tuple(
                self._memory.list_memories(status=MemoryStatus.ACTIVE, limit=200)
            )
        except Exception:
            logger.exception("读取关系记忆失败；生命上下文不包含关系记忆")
            return ()
        found = [
            str(item.content)
            for item in memories
            if getattr(item, "source_detail", None) == _RELATIONSHIP_DETAIL
        ]
        return tuple(found[:limit])

    def sync_relationship_memories(self, now: datetime | None = None) -> int:
        """只从用户明确陈述里提取少量事实，写入可查看、可删除的长期记忆。"""

        if self._memory is None or self._dialogue_provider is None:
            return 0
        self._ensure_started()
        moment = self._now(now)
        if self._operational is None:
            return 0
        try:
            raw_messages = tuple(self._dialogue_provider(60) or ())
        except Exception:
            logger.exception("读取最近对话失败；本次不提取关系记忆")
            return 0
        messages = sorted(
            raw_messages, key=lambda item: int(getattr(item, "id", 0) or 0)
        )
        cursor = self._operational.last_relationship_message_id
        saved = 0
        changed = False
        for message in messages:
            message_id = int(getattr(message, "id", 0) or 0)
            if message_id <= cursor:
                continue
            role = getattr(message, "role", None)
            kind = getattr(message, "kind", None)
            is_user_chat = (
                role is MessageRole.USER or str(role).lower().endswith("user")
            ) and (kind is MessageKind.CHAT or str(kind).lower().endswith("chat"))
            if is_user_chat:
                note = extract_relationship_memory(str(getattr(message, "content", "")))
                if note is not None and saved < 8:
                    try:
                        memory = self._memory.remember(
                            MemoryDraft(
                                kind=note.kind,
                                content=note.content,
                                memory_key=note.memory_key,
                                topic=_RELATIONSHIP_TOPIC,
                                subject=note.subject,
                                stance=note.stance,
                                importance=0.78,
                                confidence=0.9,
                                source="user",
                                source_detail=_RELATIONSHIP_DETAIL,
                                source_event_ids=(),
                                valence=note.valence,
                            ),
                            now=moment,
                        )
                    except Exception:
                        logger.exception("保存关系记忆失败；跳过这条用户陈述")
                    else:
                        saved += 1
                        try:
                            self._state.record_event(
                                "relationship_memory_saved",
                                f"记住了一件关于你的事：{_clip(note.content, 60)}",
                                {
                                    "memory_id": memory.id,
                                    "message_id": message_id,
                                    "kind": note.kind.value,
                                },
                            )
                        except Exception:
                            logger.exception("记录关系记忆事件失败；记忆仍已保存")
            cursor = message_id
            changed = True
            if saved >= 8:
                break
        if changed:
            self._operational = replace(
                self._operational, last_relationship_message_id=cursor
            )
            self._dirty = True
        return saved

    # ------------------------------------------------------------------ 自传章节

    def maybe_write_chapter(self, now: datetime | None = None) -> LifeChapter | None:
        """跨天后为昨天写一段有事件引用的章节；没有事件时只推进检查游标。"""

        self._ensure_started()
        moment = self._now(now)
        if self._operational is None:
            return None
        yesterday = moment.astimezone().date() - timedelta(days=1)
        yesterday_iso = yesterday.isoformat()
        if self._operational.last_chapter_day == yesterday_iso:
            return None
        try:
            existing = self._repo.get_chapter(yesterday)
        except Exception:
            logger.exception("检查已有生活章节失败；下一轮再试")
            return None
        if existing is not None:
            self._operational = replace(
                self._operational, last_chapter_day=yesterday_iso
            )
            self._dirty = True
            return existing
        try:
            start, end = local_day_bounds(yesterday)
            events = tuple(self._state.events_between(start, end, limit=2000))
        except Exception:
            logger.exception("读取昨天事件失败；暂不写生活章节")
            return None
        significant = [entry for entry in events if entry.kind in _CHAPTER_KINDS]
        if not significant:
            self._operational = replace(
                self._operational, last_chapter_day=yesterday_iso
            )
            self._dirty = True
            return None

        counts = Counter(entry.kind for entry in significant)
        chats = counts["chat_user_message"] + counts["proactive_message"]
        web_count = (
            counts["web_read"] + counts["web_search"] + counts["curiosity_explored"]
        )
        project_steps = (
            counts["project_started"]
            + counts["project_advanced"]
            + counts["project_completed"]
        )
        goals_done = counts["goal_completed"]
        goals_new = counts["goal_created"]
        reflection_count = (
            counts["solitude_thought"]
            + counts["self_belief_updated"]
            + counts["relationship_memory_saved"]
        )
        themes = (
            ("web", web_count, "好奇心带我看了些新东西"),
            ("chat", chats, "和你说话的一天"),
            ("projects", project_steps, "把长期项目往前推了一步"),
            ("goals", goals_done + goals_new, "慢慢做成了一些小事"),
            ("reflection", reflection_count, "安静想了想自己的一天"),
        )
        best = max(themes, key=lambda item: item[1])
        title = best[2] if best[1] > 0 else "平常却留下痕迹的一天"

        parts: list[str] = []
        if chats:
            parts.append(f"和你聊了 {chats} 次")
        if web_count:
            parts.append(f"顺着好奇看了 {web_count} 次新东西")
        completed_projects = [
            entry for entry in significant if entry.kind == "project_completed"
        ]
        if completed_projects:
            project_title = _clip(
                str(completed_projects[-1].metadata.get("title") or "长期项目"), 24
            )
            parts.append(f"把长期项目「{project_title}」做完了")
        elif project_steps:
            parts.append(f"把长期项目往前推了 {project_steps} 步")
        if goals_done:
            parts.append(f"完成了 {goals_done} 个小目标")
        elif goals_new:
            parts.append(f"给自己定了 {goals_new} 个小目标")
        if counts["solitude_thought"] or counts["self_belief_updated"]:
            parts.append("留出安静独处和认识自己的时间")
        if counts["relationship_memory_saved"]:
            parts.append(f"记住了 {counts['relationship_memory_saved']} 件关于你的事")
        if not parts:
            parts.append(f"留下了 {len(significant)} 件值得记住的小事")

        priority = (
            "project_completed",
            "goal_completed",
            "web_read",
            "web_search",
            "chat_user_message",
            "proactive_message",
            "project_advanced",
            "goal_created",
            "project_started",
            "solitude_thought",
            "self_belief_updated",
            "relationship_memory_saved",
            "curiosity_explored",
        )
        citations: list[int] = []
        for kind in priority:
            for entry in significant:
                if entry.kind == kind and entry.id not in citations:
                    citations.append(entry.id)
                    break
            if len(citations) >= 6:
                break
        if not citations:
            citations = [entry.id for entry in significant[:6]]
        highlight = ""
        for kind in priority:
            match = next((entry for entry in significant if entry.kind == kind), None)
            if match is not None:
                highlight = _clip(match.message, 68)
                break
        summary = (
            f"{yesterday.month}月{yesterday.day}日：" + "；".join(parts[:4]) + "。"
        )
        if highlight:
            summary += f"记得最清楚的是：{highlight}。"
        try:
            chapter = self._repo.save_chapter(
                day=yesterday,
                title=title,
                summary=summary,
                citations=tuple(citations),
                now=moment,
            )
        except (TypeError, ValueError, sqlite3.Error):
            logger.exception("保存生活章节失败；下一轮会再试")
            return None
        try:
            self._state.record_event(
                "life_chapter_written",
                f"把昨天写进生活章节：{chapter.title}",
                {
                    "day": yesterday_iso,
                    "chapter_id": chapter.id,
                    "title": chapter.title,
                    "citations": list(chapter.citations),
                },
            )
        except Exception:
            logger.exception("记录生活章节事件失败；章节仍已保存")
        self._operational = replace(
            self._operational, last_chapter_day=yesterday_iso
        )
        self._dirty = True
        return chapter
