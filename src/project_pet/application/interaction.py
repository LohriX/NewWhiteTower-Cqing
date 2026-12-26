"""桌面实时互动：把"鼠标靠近、连摸、被拎起来、点气泡按钮"变成即时反应。

设计原则：

- **即时**：这些反应不经过自主引擎、不改内部活动、不调用模型，只做一次动画
  切换 + 一句本地短句，因此不会打断宠物自己的生活；
- **有分寸**：连摸分三档、拖动只在真的移动后反应、悬停有冷却，"等会儿"会让宠物
  安静一段时间；
- **可测试**：不直接依赖 Qt，只依赖一个能 ``flash_state`` 的目标与一个说话回调。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Protocol

from project_pet.presentation.lines import (
    ACTIVITY_GENERIC_LINES,
    ACTIVITY_LINES,
    BUZZ_ACTIONS,
    GRABBED_LINES,
    NOTICED_CURSOR_LINES,
    PETTED_LINES,
    PETTED_MANY_LINES,
    PETTED_MORE_LINES,
)
from project_pet.state.service import PetStateService

# 连摸计数的时间窗：超过这个间隔就重新从"第一下"算起。
STREAK_WINDOW_SECONDS = 6.0
# 连摸到第几下换更强的一档语气。
STREAK_MORE = 3
STREAK_MANY = 6
# 点"等会儿"之后，宠物安静多久（秒）。
SNOOZE_SECONDS = 300.0


class InteractionTarget(Protocol):
    """互动需要的最小窗口能力；真实实现是 ``PetWindow``。"""

    def flash_state(self, name: str, *, seconds: float = 1.2) -> None: ...


class PetInteractionController:
    """把用户的即时动作翻译成宠物的即时反应。"""

    def __init__(
        self,
        window: InteractionTarget,
        state: PetStateService | None = None,
        *,
        speak: Callable[..., None] | None = None,
        rng: random.Random | None = None,
        clock: Callable[[], float] | None = None,
        comment_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._window = window
        self._state = state
        self._speak = speak or (lambda *args, **kwargs: None)
        self._rng = rng or random.Random()
        self._clock = clock or time.monotonic
        self._comment_enabled = comment_enabled or (lambda: True)
        self._last_petted_at = 0.0
        self._petted_count = 0
        self._last_hover_at = 0.0
        self._last_grab_at = 0.0
        self._quiet_until = 0.0
        self.last_reaction = ""

    # ------------------------------------------------------------------ 只读状态

    @property
    def petted_count(self) -> int:
        """当前连摸窗口内的次数；窗口过期后自动归零。"""

        if self._clock() - self._last_petted_at > STREAK_WINDOW_SECONDS:
            self._petted_count = 0
        return self._petted_count

    @property
    def quiet(self) -> bool:
        """用户刚点了"等会儿"：这段时间里宠物不主动搭话。"""

        return self._clock() < self._quiet_until

    def snooze_remaining(self) -> float:
        return max(0.0, self._quiet_until - self._clock())

    # ------------------------------------------------------------------ 互动入口

    def on_hover(self, inside: bool) -> None:
        """鼠标进入/离开宠物：偶尔抬头说一句，避免"一动就说话"。"""

        if not inside:
            return
        now = self._clock()
        if now < self._quiet_until:
            return
        if now - self._last_petted_at < 20.0:
            return
        if now - self._last_hover_at < 25.0:
            return
        if self._rng.random() >= 0.35:
            return
        self._last_hover_at = now
        self.last_reaction = "hover"
        self._speak(self._rng.choice(NOTICED_CURSOR_LINES), force=False, seconds=3.0)

    def on_petted(self) -> None:
        """被点了一下（没有拖动）：社交需要下降、注意力回升，连摸时语气升级。"""

        now = self._clock()
        if now - self._last_petted_at > STREAK_WINDOW_SECONDS:
            self._petted_count = 0
        self._petted_count += 1
        self._last_petted_at = now
        self._quiet_until = 0.0
        social_delta = -2.5
        focus_delta = 0.5
        energy_delta = 0.0
        if self._petted_count >= STREAK_MANY:
            social_delta = -1.5
            energy_delta = 0.4
        elif self._petted_count >= STREAK_MORE:
            focus_delta = 0.8
        self._apply_experience(
            social_delta=social_delta, focus_delta=focus_delta, energy_delta=energy_delta
        )
        if self._petted_count >= STREAK_MANY:
            lines = PETTED_MANY_LINES
            self._window.flash_state("happy", seconds=1.6)
        elif self._petted_count >= STREAK_MORE:
            lines = PETTED_MORE_LINES
            self._window.flash_state("happy", seconds=1.2)
        else:
            lines = PETTED_LINES
        self.last_reaction = f"petted:{self._petted_count}"
        # 第一下几乎一定会回应；连摸时只偶尔出声，避免像复读机。
        if self._petted_count == 1 or self._rng.random() < 0.45:
            self._speak(self._rng.choice(lines), force=True, seconds=3.0)

    def on_drag_started(self) -> None:
        """刚被拎起来：先愣一下，还没被放下所以不说话。"""

        self._window.flash_state("confused", seconds=0.8)
        self.last_reaction = "grabbed"

    def on_drag_finished(self) -> None:
        """真的被搬到别处：抗议一句，并稍微消耗一点注意力。"""

        now = self._clock()
        self._apply_experience(focus_delta=-1.0)
        self.last_reaction = "dragged"
        if now - self._last_grab_at < 30.0:
            return
        if self._rng.random() < 0.55:
            self._last_grab_at = now
            self._speak(self._rng.choice(GRABBED_LINES), force=False, seconds=3.0)

    def on_bubble_action(self, key: str) -> bool:
        """气泡快捷按钮；返回是否被识别。不打开聊天窗，全部本地即时完成。"""

        if key == "pet":
            self.on_petted()
            return True
        if key == "ack":
            self._apply_experience(social_delta=-1.0, focus_delta=0.2)
            self.last_reaction = "ack"
            self._speak("那我们各忙各的。", force=True, seconds=2.6)
            return True
        if key == "later":
            self._quiet_until = self._clock() + SNOOZE_SECONDS
            self.last_reaction = "snooze"
            self._speak("好，那我先自己待着。", force=True, seconds=2.8)
            return True
        if key == "talk":
            # 打开聊天窗由运行时负责；这里只表示这个气泡按钮被识别了。
            self.last_reaction = "talk"
            return True
        return False

    def comment_on_activity(
        self, kind: str, duration_seconds: float, *, topic: str | None = None
    ) -> None:
        """用户在电脑前忙完一段活动后的一句评论；关闭评论时整段跳过。"""

        if not self._comment_enabled():
            return
        if self._clock() < self._quiet_until:
            return
        if duration_seconds < 120:
            return
        if topic and kind in ("video", "music"):
            action = "看完了？" if kind == "video" else "在放呀。"
            lines = (f"「{topic}」{action}",)
        else:
            lines = ACTIVITY_LINES.get(kind) or ACTIVITY_GENERIC_LINES
        if self._rng.random() >= 0.5:
            return
        self.last_reaction = f"activity:{kind}"
        self._speak(
            self._rng.choice(lines),
            force=False,
            seconds=5.0,
            actions=BUZZ_ACTIONS,
        )

    # ------------------------------------------------------------------ 内部

    def _apply_experience(
        self,
        *,
        social_delta: float = 0.0,
        focus_delta: float = 0.0,
        energy_delta: float = 0.0,
    ) -> None:
        if self._state is None:
            return
        try:
            self._state.apply_experience(
                social_delta=social_delta,
                focus_delta=focus_delta,
                energy_delta=energy_delta,
            )
        except Exception:
            # 一次结算失败不应该让人点不动宠物。
            return


def activity_comment_text(kind: str, rng: random.Random | None = None) -> str:
    """供测试与观察窗复用的"评论你在做的事"取句函数。"""

    chooser = rng or random.Random()
    lines = ACTIVITY_LINES.get(kind) or ACTIVITY_GENERIC_LINES
    return chooser.choice(lines)
