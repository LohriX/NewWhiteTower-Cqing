"""不依赖 Qt 的互动扩展：快捷照顾、行为反馈、小纸条、陪伴专注与猜拳。

所有动作都只走本地状态与活动日志，不调用 LLM、不接触权限或网络。用户回应
会沉淀为长期互动经历，让不同相处方式在人格倾向里留下不同影响。
"""

from __future__ import annotations

import json
import logging
import os
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from project_pet.application.narrative import local_day_bounds
from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.domain.models import Activity
from project_pet.infrastructure.paths import user_data_dir
from project_pet.memory.models import MemoryDraft, MemoryKind
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

NOTE_MAX_CHARS = 120
TREATS_PER_DAY = 3
FOCUS_MINUTES = (15, 25)
RPS_ACTIONS: tuple[tuple[str, str], ...] = (
    ("rps_rock", "石头"),
    ("rps_scissors", "剪刀"),
    ("rps_paper", "布"),
)

_QUICK_PRAISE = (
    "嘿嘿…被你这么一夸，尾巴都要翘起来了。",
    "嗯？真的吗。那我再多做一点。",
    "你这么说，我会当真的。",
)
_QUICK_PUFF = ("哼，我当然知道。", "少来这套…不过还挺受用。", "那当然，也不看看我是谁。")
_QUICK_TREAT = ("啊呜——好吃。谢谢。", "咦，是给我的？那我收下啦。", "嗯嗯，这一口刚刚好。")
_QUICK_CALL = ("嗯？我在呢。", "叫我干嘛呀？", "在这儿呢，怎么啦。")
_NOTE_READ = (
    "我看到你留的纸条了：「{text}」。我记下啦。",
    "刚才看到你的纸条了：「{text}」。原来你一直记着我呀。",
)
_FEEDBACK_LIKE = (
    "原来你喜欢我这样，我记住啦。",
    "被你看见了呀…那我以后可以多试试。",
    "嗯，你开心的话，我也开心。",
)
_FEEDBACK_DIFFER = (
    "好，下次换个花样。",
    "不喜欢这样呀…那我想想别的。",
    "知道了，下次不这样了。",
)
_RPS_NAMES = {"rock": "石头", "scissors": "剪刀", "paper": "布"}
_RPS_BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
_FOCUS_START = ("好，我陪你安静 {minutes} 分钟。", "收到，这 {minutes} 分钟我不吵你。")
_FOCUS_DONE = ("到时间啦，刚才很专心。", "时间到了哦，辛苦了。", "我安静陪完了，歇一会儿吧。")
_FOCUS_STOPPED = ("好，那就不专注了，我还在旁边。", "没关系，想停就停。")


@dataclass(frozen=True)
class CompanionReply:
    text: str
    animation: str = "happy"
    seconds: float = 4.8


@dataclass(frozen=True)
class CompanionSnapshot:
    pending_note: str | None = None
    pending_note_at: datetime | None = None
    focus_active: bool = False
    focus_minutes: int | None = None
    focus_ends_at: datetime | None = None
    focus_remaining_seconds: int = 0
    rps_active: bool = False
    treats_today: int = 0


class CompanionService:
    """本地互动状态机；只有待读纸条需要跨重启保留。"""

    def __init__(
        self,
        state: PetStateService,
        *,
        memory: MemoryService | None = None,
        path: Path | str | None = None,
        clock: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
    ) -> None:
        self._state = state
        self._memory = memory
        self._path = Path(path) if path is not None else user_data_dir() / "companion.json"
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._pending_note: str | None = None
        self._pending_note_at: datetime | None = None
        self._focus_ends_at: datetime | None = None
        self._focus_minutes: int | None = None
        self._rps_until: datetime | None = None
        self._load()

    @property
    def pending_note(self) -> str | None:
        return self._pending_note

    @property
    def focus_active(self) -> bool:
        return self._focus_ends_at is not None

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("互动服务的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    # ------------------------------------------------------------------ 小纸条持久化

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("小纸条文件无法读取；忽略未读纸条")
            return
        if not isinstance(raw, dict):
            return
        note = raw.get("pending_note")
        if not isinstance(note, dict):
            return
        text, at = note.get("text"), note.get("left_at")
        try:
            if not isinstance(text, str) or not isinstance(at, str):
                return
            cleaned = " ".join(text.split())
            if not 1 <= len(cleaned) <= NOTE_MAX_CHARS:
                return
            moment = datetime.fromisoformat(at)
            if moment.tzinfo is None or moment.utcoffset() is None:
                return
        except (TypeError, ValueError):
            return
        self._pending_note = cleaned
        self._pending_note_at = moment.astimezone(timezone.utc)

    def _save(self) -> None:
        note: dict[str, str] | None = None
        if self._pending_note is not None and self._pending_note_at is not None:
            note = {
                "text": self._pending_note,
                "left_at": self._pending_note_at.isoformat(timespec="seconds"),
            }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_name(self._path.name + ".tmp")
            temporary.write_text(
                json.dumps({"pending_note": note}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self._path)
        except OSError:
            logger.exception("保存小纸条失败；本次仍保留在内存")

    # ------------------------------------------------------------------ 快捷动作

    def _event(self, kind: str, message: str, metadata: dict[str, object] | None = None):
        try:
            return self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("记录互动事件失败：%s", kind)
            return None

    def _experience(
        self,
        *,
        energy_delta: float = 0.0,
        social_delta: float = 0.0,
        mood_delta: float = 0.0,
    ) -> None:
        try:
            self._state.apply_experience(
                energy_delta=energy_delta,
                social_delta=social_delta,
                mood_delta=mood_delta,
            )
        except Exception:
            logger.exception("结算互动感受失败；不影响回应")

    def treats_today(self, now: datetime | None = None) -> int:
        moment = self._now(now)
        day = moment.astimezone().date()
        try:
            start, end = local_day_bounds(day)
            entries = self._state.events_between(start, end, limit=5000)
        except Exception:
            logger.exception("读取今日零食次数失败；按 0 次处理")
            return 0
        return sum(
            1
            for entry in entries
            if entry.kind == "quick_interaction"
            and entry.metadata.get("kind") == "treat"
            and entry.occurred_at.astimezone().date() == day
        )

    def quick_action(self, kind: str, *, now: datetime | None = None) -> CompanionReply:
        """夸夸它 / 递一口零食 / 叫叫它的名字；用户主动发起的本地即时互动。"""

        if kind not in {"praise", "treat", "call_name"}:
            raise ValueError("未知的快捷动作")
        moment = self._now(now)
        if kind == "treat":
            if self.treats_today(moment) >= TREATS_PER_DAY:
                return CompanionReply("今天已经吃得够多啦，明天再给你留一口。", "happy", 4.6)
            self._experience(energy_delta=2.0, social_delta=1.0, mood_delta=0.14)
            text = self._rng.choice(_QUICK_TREAT)
            self._event(
                "quick_interaction",
                "用户递给我一口小零食",
                {"kind": kind, "animation": "happy"},
            )
            return CompanionReply(text, "happy", 4.8)
        if kind == "praise":
            self._experience(social_delta=2.5, mood_delta=0.10)
            text = self._rng.choice(_QUICK_PRAISE + _QUICK_PUFF)
            self._event("quick_interaction", "用户夸了夸我", {"kind": kind})
            return CompanionReply(text, "happy", 4.8)
        self._experience(social_delta=1.0, mood_delta=0.04)
        text = self._rng.choice(_QUICK_CALL)
        self._event("quick_interaction", "用户叫了叫我的名字", {"kind": kind})
        return CompanionReply(text, "happy", 4.0)

    # ------------------------------------------------------------------ 行为反馈

    def behavior_feedback(
        self, behavior: str, kind: str, *, now: datetime | None = None
    ) -> CompanionReply | None:
        """对最近一次自主行为给出偏好；只记关系反馈，不篡改真实结果。"""

        if kind not in {"like", "differ"}:
            raise ValueError("反馈只能是 like 或 differ")
        if not isinstance(behavior, str) or behavior not in BEHAVIORS:
            return None
        moment = self._now(now)
        try:
            recent = self._state.recent_events_by_kinds(("behavior_feedback",), limit=20)
        except Exception:
            recent = ()
        for entry in recent:
            if moment - entry.occurred_at > timedelta(seconds=45):
                break
            if entry.metadata.get("behavior") == behavior and entry.metadata.get("kind") == kind:
                return CompanionReply(
                    "知道啦，你刚才已经说过了。" if kind == "like" else "好，我记住了，会换换的。",
                    "happy",
                    3.6,
                )
        label = BEHAVIORS[behavior].label
        if kind == "like":
            self._experience(social_delta=1.5, mood_delta=0.08)
            text = self._rng.choice(_FEEDBACK_LIKE)
            message = f"用户喜欢我这样做：{label}"
        else:
            self._experience(social_delta=0.5, mood_delta=0.0)
            text = self._rng.choice(_FEEDBACK_DIFFER)
            message = f"用户希望我下次换换：{label}"
        self._event(
            "behavior_feedback",
            message,
            {"behavior": behavior, "label": label, "kind": kind},
        )
        return CompanionReply(text, "happy", 4.5)

    # ------------------------------------------------------------------ 小纸条

    def leave_note(self, text: object, *, now: datetime | None = None) -> str:
        if not isinstance(text, str):
            raise ValueError("纸条必须是文字")
        cleaned = " ".join(text.split())
        if not 1 <= len(cleaned) <= NOTE_MAX_CHARS:
            raise ValueError(f"纸条需要 1 到 {NOTE_MAX_CHARS} 个字")
        moment = self._now(now)
        self._pending_note = cleaned
        self._pending_note_at = moment
        self._save()
        self._event("note_left", "你给我留了一张小纸条", {"chars": len(cleaned)})
        return "纸条放好了，等它自己发现。"

    def read_note_if_due(
        self, *, now: datetime | None = None, minimum_age_seconds: float = 5.0
    ) -> CompanionReply | None:
        if self._pending_note is None or self._pending_note_at is None:
            return None
        moment = self._now(now)
        if (moment - self._pending_note_at).total_seconds() < minimum_age_seconds:
            return None
        text = self._pending_note
        left_at = self._pending_note_at
        self._pending_note = None
        self._pending_note_at = None
        self._save()
        event = self._event("note_read", "我看见了你留的小纸条", {"chars": len(text)})
        self._experience(social_delta=2.0, mood_delta=0.12)
        if self._memory is not None:
            try:
                local_time = left_at.astimezone().strftime("%Y-%m-%d %H:%M")
                self._memory.remember(
                    MemoryDraft(
                        kind=MemoryKind.FACT,
                        content=(
                            f"你留给我的纸条：「{text}」（写于 {local_time}，本地时间）。"
                            "这是你亲口留下的话，我会记着。"
                        ),
                        memory_key=f"note:{left_at.isoformat(timespec='seconds')}",
                        topic="你留给我的纸条",
                        subject=text[:24],
                        importance=0.72,
                        confidence=0.95,
                        source="user",
                        source_detail="用户留下的小纸条",
                        source_event_ids=(event.id,) if event is not None else (),
                    ),
                    now=moment,
                )
            except Exception:
                logger.exception("把小纸条写入长期记忆失败；纸条仍已被读到")
        return CompanionReply(
            self._rng.choice(_NOTE_READ).format(text=text[:60]),
            "happy",
            7.0,
        )

    # ------------------------------------------------------------------ 陪伴专注

    def start_focus(self, minutes: int, *, now: datetime | None = None) -> CompanionReply:
        if isinstance(minutes, bool) or minutes not in FOCUS_MINUTES:
            raise ValueError("陪伴专注只支持 15 或 25 分钟")
        moment = self._now(now)
        self._focus_minutes = minutes
        self._focus_ends_at = moment + timedelta(minutes=minutes)
        self._event(
            "companion_focus_started",
            f"用户让我陪它专注 {minutes} 分钟",
            {"minutes": minutes},
        )
        return CompanionReply(self._rng.choice(_FOCUS_START).format(minutes=minutes), "happy", 5.0)

    def stop_focus(
        self, *, now: datetime | None = None, completed: bool = False
    ) -> CompanionReply | None:
        if self._focus_ends_at is None:
            return None
        moment = self._now(now)
        minutes = int(self._focus_minutes or 0)
        planned = self._focus_ends_at
        self._focus_ends_at = None
        self._focus_minutes = None
        if completed:
            self._event(
                "companion_focus_completed",
                f"安静陪着用户专注了 {minutes} 分钟",
                {"minutes": minutes, "completed": True},
            )
            self._experience(social_delta=1.0, mood_delta=0.06)
            return CompanionReply(self._rng.choice(_FOCUS_DONE), "happy", 5.5)
        elapsed = max(0, min(minutes * 60, int((moment - (planned - timedelta(minutes=minutes))).total_seconds())))
        self._event(
            "companion_focus_stopped",
            "这次陪伴专注提前结束了",
            {"minutes": minutes, "elapsed_seconds": elapsed, "completed": False},
        )
        return CompanionReply(self._rng.choice(_FOCUS_STOPPED), "happy", 4.5)

    def tick_focus(self, *, now: datetime | None = None) -> CompanionReply | None:
        if self._focus_ends_at is None:
            return None
        moment = self._now(now)
        if moment < self._focus_ends_at:
            return None
        return self.stop_focus(now=moment, completed=True)

    def focus_remaining_seconds(self, *, now: datetime | None = None) -> int:
        if self._focus_ends_at is None:
            return 0
        moment = self._now(now)
        return max(0, int((self._focus_ends_at - moment).total_seconds()))

    # ------------------------------------------------------------------ 猜拳

    def start_rps(self, *, now: datetime | None = None) -> CompanionReply:
        moment = self._now(now)
        self._rps_until = moment + timedelta(minutes=2)
        return CompanionReply("来猜拳！你出什么？", "happy", 8.0)

    def play_rps(self, key: str, *, now: datetime | None = None) -> CompanionReply | None:
        if not isinstance(key, str) or not key.startswith("rps_"):
            return None
        user = key[4:]
        if user not in _RPS_NAMES:
            return None
        moment = self._now(now)
        if self._rps_until is None or moment > self._rps_until:
            return None
        self._rps_until = None
        pet = self._rng.choice(tuple(_RPS_NAMES))
        if pet == user:
            outcome, text = "draw", f"我也出{_RPS_NAMES[pet]}，平局！"
        elif _RPS_BEATS[user] == pet:
            outcome, text = "user", f"我出{_RPS_NAMES[pet]}，你赢啦！"
        else:
            outcome, text = "pet", f"我出{_RPS_NAMES[pet]}，这局我赢啦。"
        self._experience(social_delta=0.8, mood_delta=0.04)
        self._event(
            "rps_played",
            "和用户玩了一局猜拳：" + {"draw": "平局", "user": "用户赢", "pet": "我赢"}[outcome],
            {"user": user, "pet": pet, "outcome": outcome},
        )
        return CompanionReply(text, "happy", 4.5)

    # ------------------------------------------------------------------ 观察窗快照

    def snapshot(self, *, now: datetime | None = None) -> CompanionSnapshot:
        moment = self._now(now)
        remaining = self.focus_remaining_seconds(now=moment)
        return CompanionSnapshot(
            pending_note=self._pending_note,
            pending_note_at=self._pending_note_at,
            focus_active=self.focus_active,
            focus_minutes=self._focus_minutes,
            focus_ends_at=self._focus_ends_at,
            focus_remaining_seconds=remaining,
            rps_active=bool(self._rps_until is not None and moment <= self._rps_until),
            treats_today=self.treats_today(moment),
        )
