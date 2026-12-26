"""可追溯的“自我连续性”快照。

这一层不新增人格设定，也不让模型凭空编造经历。它只把已经落库的事实
（当前行为、最近收据、未完成念头、每日自述、对话与互动记录）压成一小块
可供对话引用、也可在观察窗查看的自我描述。没有来源的字段就保持沉默。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from project_pet.autonomy.models import PHASE_LABELS
from project_pet.autonomy.service import AutonomyService
from project_pet.application.narrative import local_day_bounds
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole
from project_pet.domain.models import (
    MOOD_LABELS,
    ActivityLogEntry,
)
from project_pet.state.service import PetStateService
from project_pet.text import clip_text

logger = logging.getLogger(__name__)

_RECEIPT_KINDS = frozenset(
    {"behavior_completed", "behavior_misstep", "goal_completed", "goal_abandoned"}
)
_RELATION_KINDS = frozenset(
    {"chat_user_message", "bubble_action", "user_petted", "user_returned"}
)
_MAX_BLOCK_CHARS = 900


@dataclass(frozen=True)
class ActionReceipt:
    """一件已经发生的事，以及它发生的原因和结果。"""

    kind: str
    label: str
    reason: str
    outcome: str
    occurred_at: datetime


@dataclass(frozen=True)
class SelfSnapshot:
    """一次自我快照；所有字段都来自本地事实。"""

    captured_at: datetime
    doing: str
    reason: str
    mood: str
    needs: tuple[tuple[str, float], ...]
    receipts: tuple[ActionReceipt, ...] = ()
    unfinished: tuple[str, ...] = ()
    yesterday: str | None = None
    relationship: str = ""
    open_question: str | None = None
    user_context: str | None = None
    # 它刚才在心里想的那句话（来自 inner_thought 事件）；只在自己脑子里，
    # 不要求说出口，也不要求用户回应。
    thought: str | None = None
    # 后台观察攒出来的"我注意到你"与"你上次怎么回答我"；只作背景。
    user_portrait: str | None = None
    user_answer: str | None = None
    # 统一生命上下文里的核心情绪、长期项目、信念与章节；没有接入时为空。
    life_block: str = ""

    def prompt_block(self) -> str:
        """给模型的短背景；只写事实，并明确“不要逐条复述”。"""

        lines = [
            "【自我连续性（本机事实，只作背景，不要逐条复述）】",
            f"- 我现在：{self.doing}" + (f"，因为{self.reason}" if self.reason else ""),
        ]
        if self.receipts:
            lines.append(
                "- 我刚才："
                + "；".join(
                    f"{clip_text(item.label, 28)}（{item.outcome}"
                    + (f"，起因是{clip_text(item.reason, 34)}" if item.reason else "")
                    + "）"
                    for item in self.receipts[:3]
                )
            )
        lines.append(
            "- 我的状态："
            + "、".join(f"{label} {value:.0f}" for label, value in self.needs)
            + f"；心情 {self.mood}"
        )
        if self.unfinished:
            lines.append("- 我还惦记着：" + "；".join(clip_text(item, 34) for item in self.unfinished[:3]))
        if self.yesterday:
            lines.append("- 昨天的我：" + clip_text(self.yesterday, 90))
        if self.relationship:
            lines.append("- 和你的关系：" + clip_text(self.relationship, 90))
        if self.user_context:
            lines.append("- 你现在在做：" + clip_text(self.user_context, 80))
        if self.user_portrait:
            lines.append("- 我最近注意到你：" + clip_text(self.user_portrait, 120))
        if self.user_answer:
            lines.append("- " + clip_text(self.user_answer, 100))
        if self.thought:
            lines.append(
                "- 我刚在心里想："
                + clip_text(self.thought, 80)
                + "（这是我自己的念头，不必对用户复述）"
            )
        if self.life_block:
            lines.append(clip_text(self.life_block, 360))
        if self.open_question:
            lines.append(
                "- 上次我主动说："
                + clip_text(self.open_question, 90)
                + "；你还没回。不要重复同一句，可以换个更轻的说法，或者先听你说。"
            )
        block = "\n".join(lines)
        if len(block) <= _MAX_BLOCK_CHARS:
            return block
        return block[: _MAX_BLOCK_CHARS - 1] + "…"

    def detail_lines(self) -> tuple[str, ...]:
        """观察窗用；把因果拆成一行行，避免一段长文。"""

        lines = [f"现在：{self.doing}" + (f"（{self.reason}）" if self.reason else "")]
        for item in self.receipts:
            suffix = f"；起因：{item.reason}" if item.reason else ""
            lines.append(f"刚才：{item.label} → {item.outcome}{suffix}")
        if self.unfinished:
            lines.append("惦记：" + "；".join(self.unfinished))
        if self.yesterday:
            lines.append("昨天：" + self.yesterday)
        if self.relationship:
            lines.append("关系：" + self.relationship)
        if self.user_portrait:
            lines.append("注意到：" + self.user_portrait)
        if self.user_answer:
            lines.append("回答：" + self.user_answer)
        if self.open_question:
            lines.append("未回的话：" + self.open_question)
        if self.thought:
            lines.append("心里：" + self.thought)
        return tuple(lines)

    def headline(self) -> str:
        if self.receipts:
            return f"我正在{self.doing}；刚才{self.receipts[0].outcome}。"
        return f"我正在{self.doing}。"


class SelfModelService:
    """从现有服务派生自我快照；不写数据库，也不调用模型。"""

    def __init__(
        self,
        state: PetStateService,
        autonomy: AutonomyService | None,
        *,
        dialogue_provider: Callable[[int], Sequence[ChatMessage]] | None = None,
        user_activity_provider: Callable[[], str | None] | None = None,
        user_portrait_provider: Callable[[], str | None] | None = None,
        user_answer_provider: Callable[[], str | None] | None = None,
        selfhood: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        recent_event_limit: int = 200,
    ) -> None:
        if recent_event_limit < 20:
            raise ValueError("recent_event_limit 至少为 20")
        self._state = state
        self._autonomy = autonomy
        self._dialogue_provider = dialogue_provider
        self._user_activity_provider = user_activity_provider
        self._user_portrait_provider = user_portrait_provider
        self._user_answer_provider = user_answer_provider
        self._selfhood = selfhood
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._recent_event_limit = recent_event_limit
        self._last_snapshot: SelfSnapshot | None = None

    def bind_selfhood(self, selfhood: Any | None) -> None:
        """运行时/引导层在自我层服务构造后接入；不改变已有快照字段。"""

        self._selfhood = selfhood

    @property
    def last_snapshot(self) -> SelfSnapshot | None:
        return self._last_snapshot

    def snapshot(self, *, now: datetime | None = None) -> SelfSnapshot:
        moment = (self._clock() if now is None else now)
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("自我模型时钟必须返回带时区的时间")
        moment = moment.astimezone(timezone.utc)
        state = self._state.current
        events = self._safe_history()
        active = None if self._autonomy is None else self._autonomy.active
        pending = None if self._autonomy is None else self._autonomy.pending_decision
        if active is not None:
            phase = PHASE_LABELS.get(active.phase.value, active.phase.value)
            doing = f"{active.label}（{phase}）"
            reason = clip_text(active.reason, 80)
        elif pending is not None:
            doing = "在考虑下一步"
            reason = "候选已经比较完，还没决定"
        else:
            doing = "暂时没在做什么"
            reason = ""
        receipts = self._receipts(events, limit=3)
        intents = () if self._autonomy is None else self._autonomy.intents
        life_block = ""
        if self._selfhood is not None:
            try:
                life_block = str(self._selfhood.prompt_block(now=moment) or "")
            except Exception:
                logger.exception("读取统一生命上下文失败；自我快照不包含内在生活")
        snapshot = SelfSnapshot(
            captured_at=moment,
            doing=doing,
            reason=reason,
            mood=MOOD_LABELS.get(state.mood.value, state.mood.value),
            needs=(
                ("精力", state.energy),
                ("好奇心", state.curiosity),
                ("社交", state.social),
                ("专注", state.focus),
            ),
            receipts=receipts,
            unfinished=tuple(clip_text(item.label, 60) for item in intents[:3]),
            yesterday=self._yesterday(),
            relationship=self._relationship(events, moment),
            open_question=self._open_question(),
            user_context=self._user_context(),
            thought=self._thought(events, moment),
            user_portrait=self._provided(self._user_portrait_provider, 120),
            user_answer=self._provided(self._user_answer_provider, 100),
            life_block=life_block,
        )
        self._last_snapshot = snapshot
        return snapshot

    def prompt_block(self) -> str:
        return self.snapshot().prompt_block()

    def recent_user_line(self, *, max_age_minutes: float = 60.0) -> str | None:
        """用户最近一小时说过的一句话；没有可用对话时返回 ``None``。

        只给「内心生活」引用，不写入提示词数组；调用方负责裁剪与是否值得说。
        """

        if max_age_minutes <= 0:
            raise ValueError("max_age_minutes 必须大于 0")
        messages = self._recent_messages()
        if not messages:
            return None
        moment = self._clock()
        for message in reversed(messages):
            if message.role is not MessageRole.USER:
                continue
            age = moment - message.created_at
            if age > timedelta(minutes=float(max_age_minutes)):
                return None
            return clip_text(message.content, 80)
        return None

    # ------------------------------------------------------------------ 事实提取

    def _safe_history(self) -> tuple[ActivityLogEntry, ...]:
        try:
            return tuple(self._state.recent_history(self._recent_event_limit))
        except Exception:
            logger.exception("读取自我模型所需的活动日志失败；按空历史处理")
            return ()

    def _receipts(
        self, events: tuple[ActivityLogEntry, ...], *, limit: int
    ) -> tuple[ActionReceipt, ...]:
        result: list[ActionReceipt] = []
        for entry in events:
            if entry.kind not in _RECEIPT_KINDS:
                continue
            metadata = entry.metadata
            label = metadata.get("label") or metadata.get("title") or entry.message
            reason = metadata.get("reason") or ""
            if entry.kind == "behavior_misstep":
                outcome = "没做成"
            elif entry.kind == "behavior_completed":
                outcome = "做成了"
            elif entry.kind == "goal_completed":
                outcome = "完成了目标"
            else:
                outcome = "把目标放了一放"
            result.append(
                ActionReceipt(
                    kind=entry.kind,
                    label=clip_text(str(label), 60),
                    reason=clip_text(str(reason), 80),
                    outcome=outcome,
                    occurred_at=entry.occurred_at,
                )
            )
            if len(result) >= limit:
                break
        return tuple(result)

    def _yesterday(self) -> str | None:
        try:
            days = self._state.recent_self_days(1)
        except Exception:
            logger.exception("读取每日自述失败；自我模型不回退到编造")
            return None
        if not days:
            return None
        return clip_text(days[0].summary, 160)

    def _relationship(
        self, events: tuple[ActivityLogEntry, ...], moment: datetime
    ) -> str:
        start, _end = local_day_bounds(moment.astimezone().date())
        today = [entry for entry in events if entry.occurred_at >= start and entry.kind in _RELATION_KINDS]
        if not today:
            return "今天还没怎么互动，我在自己过日子"
        chats = sum(entry.kind == "chat_user_message" for entry in today)
        pettings = sum(entry.kind == "user_petted" for entry in today)
        returns = sum(entry.kind == "user_returned" for entry in today)
        bubbles = sum(entry.kind == "bubble_action" for entry in today)
        parts: list[str] = []
        if chats:
            parts.append(f"你找我聊了 {chats} 次")
        if pettings:
            parts.append(f"摸了我 {pettings} 下")
        if bubbles:
            parts.append(f"回应了气泡 {bubbles} 次")
        if returns:
            parts.append(f"离开又回来 {returns} 次")
        latest = max(today, key=lambda entry: entry.occurred_at)
        minutes = max(0, int((moment - latest.occurred_at).total_seconds() // 60))
        if minutes < 1:
            parts.append("刚才还有互动")
        elif minutes < 60:
            parts.append(f"最近一次是 {minutes} 分钟前")
        else:
            parts.append(f"最近一次是 {minutes // 60} 小时前")
        return "今天" + "，".join(parts)

    def _recent_messages(self) -> tuple[ChatMessage, ...]:
        if self._dialogue_provider is None:
            return ()
        try:
            messages = tuple(self._dialogue_provider(12))
        except Exception:
            logger.exception("读取对话历史失败；自我模型不据此编造")
            return ()
        return tuple(
            message
            for message in messages
            if message.kind is not MessageKind.ERROR
        )[-12:]

    def _open_question(self) -> str | None:
        messages = self._recent_messages()
        if not messages:
            return None
        latest = messages[-1]
        if latest.kind is not MessageKind.PROACTIVE or latest.role is not MessageRole.ASSISTANT:
            return None
        # 点“好呀/等会儿”或直接发消息也算回应；不再把它当成未回的问题。
        if any(
            entry.kind in {"bubble_action", "chat_user_message"}
            and entry.occurred_at >= latest.created_at
            for entry in self._safe_history()
        ):
            return None
        return clip_text(latest.content, 100)

    def _user_context(self) -> str | None:
        if self._user_activity_provider is None:
            return None
        try:
            value = self._user_activity_provider()
        except Exception:
            return None
        if not isinstance(value, str):
            return None
        cleaned = " ".join(value.split())
        return clip_text(cleaned, 100) if cleaned else None

    def _thought(
        self, events: tuple[ActivityLogEntry, ...], moment: datetime
    ) -> str | None:
        """最近三小时内的一句内心话；更早的念头不再代表"刚才"。"""

        for entry in events:
            if entry.kind not in {"inner_thought", "solitude_thought"}:
                continue
            if moment - entry.occurred_at > timedelta(hours=3):
                return None
            text = entry.metadata.get("text") or entry.metadata.get("thought")
            if isinstance(text, str) and text.strip():
                return clip_text(text, 120)
        return None

    @staticmethod
    def _provided(
        provider: Callable[[], str | None] | None, maximum: int
    ) -> str | None:
        """可选背景行：提供方缺失或报错时静默省略，不影响自我快照。"""

        if provider is None:
            return None
        try:
            value = provider()
        except Exception:
            logger.exception("读取自我模型的可选背景失败；本行省略")
            return None
        if not isinstance(value, str):
            return None
        cleaned = " ".join(value.split())
        return clip_text(cleaned, maximum) if cleaned else None
