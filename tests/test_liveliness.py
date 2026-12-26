"""微动作时序：注视、眨眼、步伐、情绪符号。

这一层不依赖 Qt，所以全部用普通单元测试断言；只有最后两条走真实窗口，
确认窗口确实把姿态画出来、并且暂停时真的停住。
"""

from __future__ import annotations

import math
import random

import pytest

from project_pet.domain.models import Mood
from project_pet.presentation.liveliness import (
    BodyMotion,
    BlinkController,
    GazeTracker,
    MOOD_TEMPOS,
    StepRhythm,
    tempo_for_mood,
    thinking_dot_alphas,
)
from project_pet.presentation.pet_window import PetWindow


# --------------------------------------------------------------------- 注视


def test_gaze_reaches_target_and_saturates() -> None:
    gaze = GazeTracker(max_shift_px=3.0, max_tilt_degrees=5.0)
    gaze.aim(1.0, 0.0)
    for _ in range(40):
        dx, dy, tilt = gaze.advance(0.05)
    assert dx == pytest.approx(3.0, abs=1e-3)
    assert tilt == pytest.approx(5.0, abs=1e-3)
    # 垂直方向只是轻微起伏，不应该和水平一样大。
    assert abs(dy) < 1e-3


def test_gaze_is_smooth_not_instant() -> None:
    gaze = GazeTracker()
    gaze.aim(1.0, 0.0)
    dx_first, _, _ = gaze.advance(0.05)
    assert 0.0 < dx_first < 2.0  # 一步只走一小段，不是瞬移
    dx_second, _, _ = gaze.advance(0.05)
    assert dx_second > dx_first


def test_gaze_look_away_returns_to_rest() -> None:
    gaze = GazeTracker()
    gaze.aim(1.0, 1.0)
    for _ in range(30):
        gaze.advance(0.05)
    gaze.look_away()
    for _ in range(60):
        dx, dy, tilt = gaze.advance(0.05)
    assert abs(dx) < 1e-2 and abs(dy) < 1e-2 and abs(tilt) < 1e-2
    assert gaze.at_rest


# --------------------------------------------------------------------- 眨眼


def test_blink_closes_then_reopens() -> None:
    blink = BlinkController(rng=random.Random(7), min_seconds=1.0, max_seconds=1.0)
    scales: list[float] = []
    for _ in range(30):
        scales.append(blink.advance(0.05))
    assert min(scales) < 0.99  # 中间确实闭过
    assert scales[0] == 1.0
    assert scales[-1] == 1.0  # 睁回来了
    assert all(0.9 <= value <= 1.0 for value in scales)


# --------------------------------------------------------------------- 步伐


def test_walk_bob_bounces_and_reports_steps() -> None:
    rhythm = StepRhythm(steps_per_second=2.0, bob_px=2.0)
    offsets = []
    steps = 0
    for _ in range(100):
        dy, stepped = rhythm.advance(0.02, walking=True)
        offsets.append(dy)
        steps += int(stepped)
    assert min(offsets) <= -1.9  # 到底
    assert max(offsets) <= 0.0  # 只向上颠，不陷进地面
    assert 2 <= steps <= 5  # 2 秒 2 步/秒 = 4 次落脚


def test_stop_settles_back_to_zero() -> None:
    rhythm = StepRhythm()
    for _ in range(20):
        rhythm.advance(0.02, walking=True)
    for _ in range(60):
        dy, stepped = rhythm.advance(0.02, walking=False)
        assert stepped is False
    assert dy == 0.0
    assert not rhythm.walking


# ------------------------------------------------------------------ 组合姿态


def test_body_motion_sleep_is_completely_still() -> None:
    motion = BodyMotion(rng=random.Random(1))
    motion.aim_at(1.0, 1.0)
    for _ in range(10):
        frame = motion.advance(0.1, state_name="sleep")
    assert frame.pose.dx == 0.0
    assert frame.pose.dy == 0.0
    assert frame.pose.tilt == 0.0
    assert frame.pose.squash == 1.0
    assert frame.resting


def test_body_motion_landing_squashes_once_after_walking() -> None:
    motion = BodyMotion(rng=random.Random(2))
    motion.note_state("walk")
    for _ in range(10):
        motion.advance(0.05, state_name="walk")
    motion.note_state("idle")
    frame = motion.advance(0.01, state_name="idle")
    assert frame.pose.squash < 1.0
    for _ in range(40):
        frame = motion.advance(0.05, state_name="idle")
    assert frame.pose.squash == pytest.approx(1.0, abs=1e-3)


def test_thinking_dots_light_up_one_by_one() -> None:
    assert thinking_dot_alphas(0.0) == (0.0, 0.0, 0.0)
    early = thinking_dot_alphas(0.2)
    assert early[0] > 0.0 and early[1] == 0.0
    mid = thinking_dot_alphas(0.7)
    assert mid[0] > 0.0 and mid[1] > 0.0
    late = thinking_dot_alphas(0.95)
    assert all(value > 0.0 for value in late)
    assert thinking_dot_alphas(1.05) == (0.0, 0.0, 0.0)


class _FixedRng:
    def uniform(self, low: float, high: float) -> float:
        return low


def test_mood_tempos_are_bounded_and_unknown_falls_back_to_calm() -> None:
    assert set(MOOD_TEMPOS) == {mood.value for mood in Mood}
    assert tempo_for_mood(None) == MOOD_TEMPOS["calm"]
    assert tempo_for_mood("no-such-mood") == MOOD_TEMPOS["calm"]
    assert MOOD_TEMPOS["tired"].blink_interval_scale > 1.0
    assert MOOD_TEMPOS["cheerful"].step_cadence_scale > 1.0


def test_tired_breath_is_slower_and_smaller_than_calm() -> None:
    calm = BodyMotion(rng=random.Random(1))
    tired = BodyMotion(rng=random.Random(1))
    tired.set_mood("tired")
    calm_frame = calm.advance(0.1, state_name="idle")
    tired_frame = tired.advance(0.1, state_name="idle")
    assert abs(tired_frame.breath_px) < abs(calm_frame.breath_px)


def test_mood_stretches_blink_interval() -> None:
    blink = BlinkController(
        rng=_FixedRng(), min_seconds=1.0, max_seconds=1.0, duration=0.13
    )
    blink.set_interval_scale(2.0)
    blink.advance(1.05)
    assert not blink.blinking
    blink.advance(1.0)
    assert blink.blinking


def test_mood_scales_step_bob_without_changing_phase() -> None:
    normal = StepRhythm(steps_per_second=1.0, bob_px=2.0)
    doubled = StepRhythm(steps_per_second=1.0, bob_px=2.0)
    doubled.set_scale(cadence_scale=1.0, bob_scale=2.0)
    for _ in range(10):
        normal_dy = normal.advance(0.05, walking=True)[0]
        doubled_dy = doubled.advance(0.05, walking=True)[0]
    assert doubled_dy == pytest.approx(normal_dy * 2.0)


# ------------------------------------------------------------------ 真实窗口


def test_window_gaze_moves_body_and_flips_facing(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("idle")
    pet_window.look_at(pet_window.x() + 900, pet_window.y() + 80)
    for _ in range(12):
        pet_window.advance_liveliness(0.05)
    assert pet_window.facing_left is False
    assert pet_window.pose.tilt > 1.0
    assert pet_window.pose.dx > 0.0

    pet_window.look_at(pet_window.x() - 900, pet_window.y() + 80)
    for _ in range(12):
        pet_window.advance_liveliness(0.05)
    assert pet_window.facing_left is True
    assert pet_window.pose.tilt < -1.0


def test_window_emits_thinking_dots(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("think")
    for _ in range(6):
        pet_window.advance_liveliness(0.05)
    assert pet_window.think_alphas != (0.0, 0.0, 0.0)


def test_window_paused_freezes_micro_motion(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("idle")
    pet_window.look_at(pet_window.x() + 900, pet_window.y() + 80)
    pet_window.set_paused(True)
    for _ in range(10):
        pet_window.advance_liveliness(0.05)
    assert pet_window.pose.is_resting


def test_window_music_pulse_moves_body_and_stops(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("idle")
    pet_window.set_music_pulse(level=0.8, bass=0.7, beat=True, active=True)
    for _ in range(8):
        pet_window.advance_liveliness(0.05)
    assert pet_window.music_active is True
    assert abs(pet_window.pose.dx) + abs(pet_window.pose.dy) > 0.2
    pet_window.set_music_pulse(level=0.0, bass=0.0, beat=False, active=False)
    for _ in range(20):
        pet_window.advance_liveliness(0.05)
    assert pet_window.music_active is False


def test_window_music_does_not_wake_sleeping_pet(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("sleep")
    pet_window.set_music_pulse(level=1.0, bass=1.0, beat=True, active=True)
    for _ in range(10):
        pet_window.advance_liveliness(0.05)
    assert pet_window.pose.is_resting


def test_hold_gaze_overrides_cursor_source_then_returns_to_it(pet_window: PetWindow) -> None:
    """你切了窗口时它抬头看过去；几秒后回到跟随光标。"""

    from PySide6.QtCore import QPoint

    pet_window.set_activity_state("idle")
    pet_window.set_cursor_source(
        lambda: QPoint(pet_window.x() + 300, pet_window.y() + 80)
    )
    pet_window.hold_gaze(pet_window.x() - 300, pet_window.y() + 80, seconds=0.3)
    assert pet_window.gaze_held is True
    for _ in range(5):
        pet_window.advance_liveliness(0.05)
    assert pet_window.facing_left is True
    assert pet_window.pose.tilt < -0.5

    for _ in range(30):
        pet_window.advance_liveliness(0.05)
    assert pet_window.gaze_held is False
    assert pet_window.facing_left is False

    pet_window.set_cursor_source(None)


def test_hold_gaze_is_released_while_paused(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("sleep")
    pet_window.hold_gaze(pet_window.x() - 900, pet_window.y() + 80, seconds=0.3)
    pet_window.set_paused(True)
    for _ in range(10):
        pet_window.advance_liveliness(0.05)
    assert pet_window.gaze_held is True
    pet_window.set_paused(False)
    for _ in range(10):
        pet_window.advance_liveliness(0.05)
    assert pet_window.gaze_held is False


def test_movement_lock_never_flips_facing_from_hold_gaze(pet_window: PetWindow) -> None:
    """赶路时朝向由脚步决定；此时的新窗口注视只能歪头，不能来回翻面。"""

    pet_window.set_activity_state("walk")
    pet_window.set_facing(1)
    pet_window.set_gaze_following(False)
    pet_window.hold_gaze(pet_window.x() - 900, pet_window.y() + 80, seconds=3.5)
    for _ in range(8):
        pet_window.advance_liveliness(0.05)
    assert pet_window.facing_left is False


def test_window_mood_only_changes_body_tempo(pet_window: PetWindow) -> None:
    pet_window.set_activity_state("idle")
    before = pet_window.state_name
    pet_window.set_mood("tired")
    pet_window.advance_liveliness(0.2)
    assert pet_window.state_name == before
    assert pet_window.pose.is_resting


def test_movement_lock_drops_an_existing_hold(pet_window: PetWindow) -> None:
    """如果先抬头看窗口、随后开始赶路，固定注视要立刻让位给脚步朝向。"""

    pet_window.set_activity_state("walk")
    pet_window.set_facing(1)
    pet_window.hold_gaze(pet_window.x() - 900, pet_window.y() + 80, seconds=3.5)
    assert pet_window.gaze_held is True
    pet_window.set_gaze_following(False)
    assert pet_window.gaze_held is False
    for _ in range(8):
        pet_window.advance_liveliness(0.05)
    assert pet_window.facing_left is False
