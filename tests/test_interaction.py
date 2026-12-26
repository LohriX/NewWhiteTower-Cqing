"""实时互动控制器：连摸、拖动、气泡快捷按钮与活动评论的纯逻辑测试。"""

from __future__ import annotations

import pytest

from project_pet.application.interaction import (
    SNOOZE_SECONDS,
    STREAK_MANY,
    STREAK_MORE,
    STREAK_WINDOW_SECONDS,
    PetInteractionController,
    activity_comment_text,
)
from project_pet.presentation.lines import (
    ACTIVITY_LINES,
    GRABBED_LINES,
    PETTED_LINES,
    PETTED_MANY_LINES,
    PETTED_MORE_LINES,
)


class FixedRng:
    """可控随机源：``random`` 返回固定值，``choice`` 取第一条。"""

    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def random(self) -> float:
        return self.value

    def choice(self, sequence):
        return sequence[0]


class FakeWindow:
    def __init__(self) -> None:
        self.flashes: list[tuple[str, float]] = []

    def flash_state(self, name: str, *, seconds: float = 1.2) -> None:
        self.flashes.append((name, seconds))


class FakeState:
    def __init__(self) -> None:
        self.calls: list[dict[str, float]] = []

    def apply_experience(self, **deltas) -> None:
        self.calls.append(deltas)


class ManualClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _build(*, rng_value: float = 0.0):
    window = FakeWindow()
    state = FakeState()
    clock = ManualClock()
    spoken: list[tuple[str, dict]] = []

    def speak(text: str, **kwargs) -> None:
        spoken.append((text, kwargs))

    controller = PetInteractionController(
        window,
        state,  # type: ignore[arg-type]
        speak=speak,
        rng=FixedRng(rng_value),  # type: ignore[arg-type]
        clock=clock,
    )
    return controller, window, state, clock, spoken


# ---------------------------------------------------------------- 摸头


def test_first_pet_reduces_social_need_and_answers() -> None:
    controller, _window, state, _clock, spoken = _build()
    controller.on_petted()
    assert controller.petted_count == 1
    assert state.calls[0]["social_delta"] == pytest.approx(-2.5)
    assert state.calls[0]["focus_delta"] == pytest.approx(0.5)
    assert spoken and spoken[0][0] in PETTED_LINES
    assert spoken[0][1]["force"] is True


def test_streak_escalates_expression_and_lines() -> None:
    controller, window, _state, _clock, spoken = _build()
    for _ in range(STREAK_MORE):
        controller.on_petted()
    assert controller.petted_count == STREAK_MORE
    assert window.flashes[-1][0] == "happy"
    assert spoken[-1][0] in PETTED_MORE_LINES
    for _ in range(STREAK_MANY - STREAK_MORE):
        controller.on_petted()
    assert spoken[-1][0] in PETTED_MANY_LINES


def test_streak_resets_after_window() -> None:
    controller, _window, _state, clock, _spoken = _build()
    controller.on_petted()
    clock.advance(STREAK_WINDOW_SECONDS + 1)
    assert controller.petted_count == 0
    controller.on_petted()
    assert controller.petted_count == 1


# ---------------------------------------------------------------- 拖动


def test_drag_start_flashes_confusion_without_speaking() -> None:
    controller, window, _state, _clock, spoken = _build()
    controller.on_drag_started()
    assert window.flashes[-1][0] == "confused"
    assert spoken == []


def test_drag_finish_costs_focus_and_may_protest() -> None:
    controller, _window, state, _clock, spoken = _build()
    controller.on_drag_finished()
    assert state.calls[-1]["focus_delta"] == pytest.approx(-1.0)
    assert spoken and spoken[0][0] in GRABBED_LINES


# ---------------------------------------------------------------- 气泡按钮


@pytest.mark.parametrize("key", ["pet", "ack", "later"])
def test_bubble_actions_are_handled_locally(key: str) -> None:
    controller, _window, _state, _clock, spoken = _build()
    assert controller.on_bubble_action(key) is True
    assert spoken


def test_later_snoozes_the_pet() -> None:
    controller, _window, _state, clock, _spoken = _build()
    controller.on_bubble_action("later")
    assert controller.quiet is True
    assert controller.snooze_remaining() == pytest.approx(SNOOZE_SECONDS)
    clock.advance(SNOOZE_SECONDS + 1)
    assert controller.quiet is False


# ---------------------------------------------------------------- 评论你在做的事


def test_activity_comment_requires_enabled_and_long_enough() -> None:
    controller, _window, _state, _clock, spoken = _build()
    controller.comment_on_activity("coding", duration_seconds=60)
    assert spoken == []
    controller.comment_on_activity("coding", duration_seconds=600)
    assert spoken and spoken[0][0] in ACTIVITY_LINES["coding"]
    assert spoken[0][1]["actions"]


def test_media_comment_mentions_the_title() -> None:
    controller, _window, _state, _clock, spoken = _build(rng_value=0.0)
    controller.comment_on_activity(
        "video", duration_seconds=600, topic="猫和老鼠 第 1 集"
    )
    assert spoken and "猫和老鼠" in spoken[0][0]


def test_activity_comment_is_skipped_while_snoozed() -> None:
    controller, _window, _state, _clock, spoken = _build()
    controller.on_bubble_action("later")
    spoken.clear()
    controller.comment_on_activity("coding", duration_seconds=600)
    assert spoken == []


# ---------------------------------------------------------------- 悬停


def test_hover_speaks_only_sometimes_and_respects_cooldown() -> None:
    quiet_controller, _w, _s, _c, quiet_spoken = _build(rng_value=0.9)
    quiet_controller.on_hover(True)
    assert quiet_spoken == []

    chatty, _w2, _s2, clock, spoken = _build(rng_value=0.0)
    chatty.on_hover(False)
    assert spoken == []
    chatty.on_hover(True)
    assert len(spoken) == 1
    chatty.on_hover(True)
    assert len(spoken) == 1
    clock.advance(60.0)
    chatty.on_hover(True)
    assert len(spoken) == 2
