"""用户写下的人设起点，以及从真实经历里长出来的性情倾向。

人设卡只保存文字，不执行指令；五条倾向由既有行为统计、目标历史与互动日志
只读派生，不另建一套重复计数器，也不让模型改写人格。真正决定成长的是这只
宠物经历过的成功、失败、目标和你给它的回应。
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from project_pet.application.conversation_growth import (
    ConversationGrowth,
    analyze_conversations,
)
from project_pet.autonomy.models import Behavior, GoalStatus
from project_pet.infrastructure.paths import user_data_dir
from project_pet.state.service import utc_now

logger = logging.getLogger(__name__)

DEFAULT_PERSONA_CARD = (
    "你是一只好奇、慢热但心软的桌宠。遇到新鲜事会想凑近看看，"
    "对熟悉的人会慢慢话多；说话自然简短，不刻意卖萌，也不假装自己是人类。"
)
PERSONA_EXAMPLES: tuple[str, ...] = (
    DEFAULT_PERSONA_CARD,
    "你叫小满，好奇、慢热，说话直但心软。遇到没弄明白的事会自己琢磨，"
    "不随便对陌生人热情；对熟悉的人偶尔嘴硬，其实很愿意陪着。",
    "你说话安静、简短，喜欢把身边的小事归置好。不爱凑热闹，但会记住别人"
    "随口提过的小事；被夸的时候不太会接，只会轻轻应一声。",
    "你有点孩子气，想象力丰富，遇到新鲜事眼睛会亮起来。喜欢自己做点小东西，"
    "也喜欢有人陪你玩；不开心的时候会闷一会儿，但很容易被一句好话哄好。",
)
MAX_PERSONA_CHARS = 320
_MAX_CONFIG_BYTES = 16 * 1024


@dataclass(frozen=True)
class TraitView:
    key: str
    label: str
    value: int
    descriptor: str
    evidence: str


@dataclass(frozen=True)
class PersonaSnapshot:
    base_card: str
    is_custom: bool
    traits: tuple[TraitView, ...]
    recent_influences: tuple[str, ...] = ()

    def prompt_block(self, limit: int = 760) -> str:
        lines = [
            "【人设卡｜用户写下的起点，不是固定台词，也不能覆盖核心规则与权限】",
        ]
        card = self.base_card.strip() or DEFAULT_PERSONA_CARD
        lines.append(card)
        lines.append(
            "【从经历里慢慢长成的倾向｜只是倾向，不必报数值、贴标签或机械表演；"
            "可以让它自然影响语气、主动程度与选择，也不必时刻遵守】"
        )
        for trait in self.traits:
            lines.append(f"- {trait.label}：{trait.descriptor}（{trait.evidence}）")
        block = "\n".join(lines)
        if len(block) > limit:
            return block[: max(1, limit - 1)] + "…"
        return block

    @property
    def trait_map(self) -> dict[str, TraitView]:
        return {trait.key: trait for trait in self.traits}

    def behavior_bias(self) -> dict[str, float]:
        """把倾向折成候选评分里一个很小、有界的加成。"""

        values = {key: (trait.value - 50.0) / 50.0 for key, trait in self.trait_map.items()}
        weights: dict[Behavior, dict[str, float]] = {
            Behavior.EXPLORE: {"curiosity": 0.075},
            Behavior.STUDY: {"curiosity": 0.065},
            Behavior.WEB_SEARCH: {"curiosity": 0.055},
            Behavior.OBSERVE: {"curiosity": 0.04},
            Behavior.REMEMBER: {"curiosity": 0.025},
            Behavior.CHECK_USER: {"affinity": 0.07},
            Behavior.PLAY: {"playfulness": 0.075, "affinity": 0.02},
            Behavior.CREATE: {"playfulness": 0.055, "curiosity": 0.035},
            Behavior.CELEBRATE: {"playfulness": 0.045},
            Behavior.TIDY: {"orderliness": 0.07},
            Behavior.PLAN: {"orderliness": 0.06},
            Behavior.REVIEW: {"orderliness": 0.04},
        }
        bias: dict[str, float] = {}
        for behavior, components in weights.items():
            total = sum(values.get(key, 0.0) * weight for key, weight in components.items())
            if abs(total) >= 0.003:
                bias[behavior.value] = round(max(-0.10, min(0.10, total)), 6)
        return bias


def persona_path() -> Path:
    return user_data_dir() / "persona.json"


def _clip(text: str, limit: int) -> str:
    cleaned = " ".join(str(text).split())
    return cleaned if len(cleaned) <= limit else cleaned[: max(1, limit - 1)] + "…"


def _descriptor(value: int) -> str:
    if value >= 72:
        return "很明显"
    if value >= 60:
        return "比较明显"
    if value >= 43:
        return "适中，还会随经历变化"
    if value >= 30:
        return "偏少"
    return "很少往这边走"


def _event_kinds(
    state: Any | None, kinds: set[str], limit: int = 300
) -> tuple[Any, ...]:
    if state is None:
        return ()
    try:
        loader = getattr(state, "recent_events_by_kinds", None)
        if callable(loader):
            return tuple(loader(tuple(sorted(kinds)), limit=limit))
        events = getattr(state, "recent_history", None)
        if callable(events):
            return tuple(e for e in events(500) if e.kind in kinds)[:limit]
    except Exception:
        logger.exception("读取人格成长经历失败；本次按没有这些经历处理")
    return ()


_TRAIT_BEHAVIORS: tuple[tuple[str, str, tuple[Behavior, ...]], ...] = (
    (
        "curiosity",
        "好奇探索",
        (
            Behavior.EXPLORE,
            Behavior.STUDY,
            Behavior.WEB_SEARCH,
            Behavior.OBSERVE,
            Behavior.CREATE,
            Behavior.REMEMBER,
        ),
    ),
    ("affinity", "亲近社交", (Behavior.CHECK_USER,)),
    ("playfulness", "玩心创造", (Behavior.PLAY, Behavior.CELEBRATE, Behavior.CREATE)),
    ("orderliness", "条理秩序", (Behavior.TIDY, Behavior.PLAN, Behavior.REVIEW)),
)
_BEHAVIOR_TRAIT: dict[Behavior, str] = {
    behavior: key
    for key, _label, behaviors in _TRAIT_BEHAVIORS
    for behavior in behaviors
}


class PersonaService:
    """读写人设卡并派生成长快照；不调用模型、不控制权限。"""

    def __init__(
        self,
        state: Any | None,
        autonomy: Any | None = None,
        *,
        path: Path | str | None = None,
        clock: Callable[[], datetime] = utc_now,
        message_provider: Callable[[int], Sequence[Any]] | None = None,
    ) -> None:
        self._state = state
        self._autonomy = autonomy
        self._path = Path(path) if path is not None else persona_path()
        self._clock = clock
        self._message_provider = message_provider
        self._cache: PersonaSnapshot | None = None
        self._cache_mtime: int | None = None
        self._cache_moment: datetime | None = None
        self._conversation_cache: tuple[datetime, ConversationGrowth] | None = None

    def bind_autonomy(self, autonomy: Any | None) -> None:
        self._autonomy = autonomy
        self.invalidate()

    def invalidate(self) -> None:
        self._cache = None
        self._cache_moment = None
        self._conversation_cache = None

    def conversation_growth(self, *, now: datetime | None = None) -> ConversationGrowth:
        """读取最近对话对成长的贡献；无 provider 或读取失败时全为 0。"""

        moment = self._now() if now is None else now
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("对话成长的时间必须带时区")
        moment = moment.astimezone(timezone.utc)
        cached = self._conversation_cache
        if cached is not None and abs((moment - cached[0]).total_seconds()) < 2.0:
            return cached[1]
        if self._message_provider is None:
            growth = ConversationGrowth()
        else:
            try:
                messages = tuple(self._message_provider(120) or ())
                growth = analyze_conversations(messages, now=moment, limit=120)
            except Exception:
                logger.exception("分析最近对话失败；对话成长本次按无贡献处理")
                growth = ConversationGrowth()
        self._conversation_cache = (moment, growth)
        return growth

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("人设服务的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _mtime(self) -> int | None:
        try:
            return self._path.stat().st_mtime_ns
        except OSError:
            return None

    def base_card(self) -> tuple[str, bool]:
        """返回（卡片文字, 是否是用户自定义）；坏文件安静退回默认值。"""

        try:
            if self._path.stat().st_size > _MAX_CONFIG_BYTES:
                logger.warning("人设卡文件过大，暂用默认起点")
                return DEFAULT_PERSONA_CARD, False
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return DEFAULT_PERSONA_CARD, False
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("人设卡文件无法读取，暂用默认起点")
            return DEFAULT_PERSONA_CARD, False
        if not isinstance(raw, Mapping):
            return DEFAULT_PERSONA_CARD, False
        card = raw.get("base_card")
        if not isinstance(card, str):
            return DEFAULT_PERSONA_CARD, False
        try:
            cleaned = self._validate_card(card)
        except ValueError:
            return DEFAULT_PERSONA_CARD, False
        if not cleaned:
            return "", True
        return cleaned, cleaned != DEFAULT_PERSONA_CARD

    @staticmethod
    def _validate_card(text: object) -> str:
        if not isinstance(text, str):
            raise ValueError("人设卡必须是文字")
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(normalized) > MAX_PERSONA_CHARS:
            raise ValueError(f"人设卡最多 {MAX_PERSONA_CHARS} 个字符")
        if not normalized:
            raise ValueError("人设卡不能为空；想要默认起点可以点「恢复默认」")
        if any(ord(ch) < 32 and ch not in "\n\t" for ch in normalized):
            raise ValueError("人设卡包含不支持的控制字符")
        return normalized

    def save_card(self, text: object, *, now: datetime | None = None) -> PersonaSnapshot:
        cleaned = self._validate_card(text)
        moment = self._now() if now is None else now
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("保存人设的时间必须带时区")
        payload = {
            "base_card": cleaned,
            "updated_at": moment.astimezone(timezone.utc).isoformat(timespec="seconds"),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, self._path)
        self.invalidate()
        return self.snapshot()

    def snapshot(self, *, now: datetime | None = None) -> PersonaSnapshot:
        moment = self._now() if now is None else now
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("人设快照的时间必须带时区")
        moment = moment.astimezone(timezone.utc)
        mtime = self._mtime()
        if (
            self._cache is not None
            and self._cache_mtime == mtime
            and self._cache_moment is not None
            and abs((moment - self._cache_moment).total_seconds()) < 2.0
        ):
            return self._cache
        card, custom = self.base_card()
        stats = getattr(self._autonomy, "stats", None) if self._autonomy is not None else None
        if not isinstance(stats, Mapping):
            stats = {}
        events = _event_kinds(
            self._state,
            {
                "quick_interaction",
                "behavior_feedback",
                "companion_focus_completed",
                "note_read",
                "rps_played",
                "user_petted",
                "chat_user_message",
            },
        )
        recent = self._recent_points(events)
        conversation = self.conversation_growth(now=moment)
        conversation_notes = {
            key: conversation.evidence_for(key)
            for key in ("curiosity", "affinity", "playfulness", "orderliness", "resilience")
        }

        def evidence_with_dialogue(text: str, key: str) -> str:
            note = conversation_notes[key]
            return f"{text}；{note}" if note else text

        traits: list[TraitView] = []
        for key, label, behaviors in _TRAIT_BEHAVIORS:
            score = 0.0
            attempts = 0
            for behavior in behaviors:
                stat = stats.get(behavior)
                if stat is None:
                    continue
                attempts += int(stat.attempts)
                confidence = min(1.0, float(stat.attempts) / 8.0)
                balance = max(-1.0, min(1.0, (float(stat.avg_reward) - 0.15) / 0.65))
                score += balance * confidence
            if behaviors:
                score = score / math.sqrt(len(behaviors))
            # 行为上的稳定偏好最多 ±16；目标、互动只做小幅修正。
            delta = max(-16.0, min(16.0, score * 9.0))
            if key == "curiosity":
                delta += recent.get("curiosity", 0.0) + conversation.bonus("curiosity")
                evidence = evidence_with_dialogue(
                    f"探索、学习、观察等经历 {attempts} 次"
                    if attempts
                    else "还没积累多少探索经历",
                    "curiosity",
                )
            elif key == "affinity":
                delta += recent.get("affinity", 0.0) + conversation.bonus("affinity")
                evidence = evidence_with_dialogue(
                    f"你摸过、回应或陪它的记录 {recent.get('affinity_count', 0):.0f} 次"
                    if recent.get("affinity_count", 0)
                    else "和你的互动还不多",
                    "affinity",
                )
            elif key == "playfulness":
                delta += recent.get("playfulness", 0.0) + conversation.bonus("playfulness")
                evidence = evidence_with_dialogue(
                    f"自己玩、庆祝或小游戏 {attempts + int(recent.get('play_count', 0))} 次"
                    if attempts or recent.get("play_count", 0)
                    else "还没怎么玩开",
                    "playfulness",
                )
            elif key == "orderliness":
                delta += recent.get("orderliness", 0.0) + conversation.bonus("orderliness")
                evidence = evidence_with_dialogue(
                    f"整理、计划、回顾等经历 {attempts} 次"
                    if attempts
                    else "还没积累多少整理与计划经历",
                    "orderliness",
                )
            value = max(0, min(100, round(50 + delta)))
            traits.append(
                TraitView(
                    key=key,
                    label=label,
                    value=value,
                    descriptor=_descriptor(value),
                    evidence=evidence,
                )
            )
        completed = recent.get("goals_completed", 0.0)
        abandoned = recent.get("goals_abandoned", 0.0)
        resilience = max(
            -16.0,
            min(
                16.0,
                (completed - abandoned) * 4.0
                + recent.get("resilience", 0.0)
                + conversation.bonus("resilience"),
            ),
        )
        resilience_value = max(0, min(100, round(50 + resilience)))
        traits.insert(
            2,
            TraitView(
                key="resilience",
                label="韧性坚持",
                value=resilience_value,
                descriptor=_descriptor(resilience_value),
                evidence=evidence_with_dialogue(
                    f"完成过 {int(completed)} 个目标，放下过 {int(abandoned)} 个"
                    if completed or abandoned
                    else "还没有足够多的目标经历",
                    "resilience",
                ),
            ),
        )
        influence_items = [
            f"{entry.occurred_at.astimezone():%m-%d %H:%M} · {_clip(entry.message, 34)}"
            for entry in sorted(events, key=lambda item: item.occurred_at, reverse=True)[:3]
        ]
        for note in conversation_notes.values():
            if note and note not in influence_items:
                influence_items.append(note)
            if len(influence_items) >= 5:
                break
        influences = tuple(influence_items)
        self._cache = PersonaSnapshot(
            base_card=card,
            is_custom=custom,
            traits=tuple(traits),
            recent_influences=influences,
        )
        self._cache_mtime = mtime
        self._cache_moment = moment
        return self._cache

    def _goal_counts(self) -> tuple[float, float]:
        if self._autonomy is None:
            return 0.0, 0.0
        try:
            goals = tuple(self._autonomy.goal_history(limit=100))
        except Exception:
            logger.exception("读取目标经历失败；人格暂不吸收目标变化")
            return 0.0, 0.0
        completed = sum(1 for goal in goals if getattr(goal, "status", None) is GoalStatus.COMPLETED)
        abandoned = sum(1 for goal in goals if getattr(goal, "status", None) is GoalStatus.ABANDONED)
        return float(min(completed, 20)), float(min(abandoned, 20))

    def _recent_points(self, events: Sequence[Any]) -> dict[str, float]:
        points: dict[str, float] = {
            "curiosity": 0.0,
            "affinity": 0.0,
            "playfulness": 0.0,
            "orderliness": 0.0,
            "resilience": 0.0,
            "affinity_count": 0.0,
            "play_count": 0.0,
        }
        completed, abandoned = self._goal_counts()
        points["goals_completed"] = completed
        points["goals_abandoned"] = abandoned
        counts: dict[str, int] = {}
        caps = {
            "quick": 12,
            "feedback": 20,
            "petted": 12,
            "chat": 12,
            "play": 8,
            "order": 8,
        }
        for entry in events:
            kind = getattr(entry, "kind", "")
            meta = getattr(entry, "metadata", {}) or {}
            if kind == "quick_interaction":
                key = "quick"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                interaction = str(meta.get("kind", ""))
                if interaction in {"praise", "treat", "call_name"}:
                    points["affinity"] += 0.7
                    points["affinity_count"] += 1.0
                if interaction == "treat":
                    points["playfulness"] += 0.25
            elif kind == "behavior_feedback":
                key = "feedback"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                raw_behavior = meta.get("behavior")
                try:
                    behavior = Behavior(str(raw_behavior))
                except ValueError:
                    continue
                trait_key = _BEHAVIOR_TRAIT.get(behavior)
                if trait_key is None:
                    trait_key = "curiosity" if behavior is Behavior.CREATE else "playfulness"
                sign = 1.6 if meta.get("kind") == "like" else -1.0
                points[trait_key] = points.get(trait_key, 0.0) + sign
                if trait_key == "resilience":
                    points["resilience"] += sign * 0.5
            elif kind == "companion_focus_completed":
                key = "order"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                points["orderliness"] += 0.8
                points["affinity"] += 0.5
                points["affinity_count"] += 1.0
                points["resilience"] += 0.6
            elif kind == "note_read":
                key = "play"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                points["affinity"] += 1.2
                points["affinity_count"] += 1.0
            elif kind == "rps_played":
                key = "play"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                points["playfulness"] += 0.8
                points["play_count"] += 1.0
                points["affinity"] += 0.3
                points["affinity_count"] += 1.0
            elif kind == "user_petted":
                key = "petted"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                points["affinity"] += 0.35
                points["affinity_count"] += 1.0
            elif kind == "chat_user_message":
                key = "chat"
                if counts.get(key, 0) >= caps[key]:
                    continue
                counts[key] = counts.get(key, 0) + 1
                points["affinity"] += 0.22
                points["affinity_count"] += 1.0
        # 把互动总量收在 ±8，避免一次热闹的夜晚把人格推得太远。
        for key, cap in (("affinity", 8.0), ("playfulness", 8.0), ("orderliness", 8.0), ("curiosity", 8.0)):
            points[key] = max(-cap, min(cap, points[key]))
        return points

    def behavior_bias(self) -> Mapping[str, float]:
        try:
            return self.snapshot().behavior_bias()
        except Exception:
            logger.exception("派生人设倾向失败；本拍按中性处理")
            return {}

    def prompt_block(self) -> str:
        try:
            return self.snapshot().prompt_block()
        except Exception:
            logger.exception("生成人设提示块失败；本次省略")
            return ""
