from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import (
    AnimationError,
    AnimationState,
    FrameAnimator,
    PetAnimationSet,
    load_animation_set,
)


def test_default_animation_package_has_valid_transparent_png_frames() -> None:
    asset_dir = default_pet_dir()
    animation_set = load_animation_set(asset_dir)

    assert animation_set.name == "default-custom"
    assert animation_set.display_name == "自定义宠物素材"
    assert (animation_set.width, animation_set.height) == (160, 160)
    expected_states = {"idle", "walk", "sleep", "think", "work", "happy", "confused"}
    assert set(animation_set.states) == expected_states
    expected_fps = {
        "idle": 5,
        "walk": 8,
        "sleep": 3,
        "think": 4,
        "work": 6,
        "happy": 8,
        "confused": 5,
    }
    for name, fps in expected_fps.items():
        assert len(animation_set.states[name].frames) == 4
        assert animation_set.states[name].fps == fps
        assert animation_set.states[name].loop is True

    for state in animation_set.states.values():
        for frame in state.frames:
            assert frame.is_relative_to(asset_dir.resolve())
            with Image.open(frame) as image:
                assert image.format == "PNG"
                assert image.mode == "RGBA"
                assert image.size == (animation_set.width, animation_set.height)
                # 透明背景是桌面宠物叠加在壁纸上的前提。
                assert image.getchannel("A").getextrema() == (0, 255)
                assert image.getpixel((0, 0))[3] == 0
    assert not list(asset_dir.rglob("未命名作品*.png"))


def test_frame_animator_advances_and_wraps_at_fps() -> None:
    animation_set = load_animation_set(default_pet_dir())
    animator = FrameAnimator(animation_set, initial_state="idle")
    idle = animation_set.states["idle"]

    assert animator.state_name == "idle"
    assert animator.frame_index == 0
    assert animator.advance(0.05) is False
    assert animator.frame_index == 0
    assert animator.advance(idle.frame_duration) is True
    assert animator.frame_index == 1
    assert animator.current_frame_path == idle.frames[1]

    # 从第 1 帧再推进 9 帧的时间：共前进 9 次，落在 (1 + 9) % 4 = 2。
    animator.advance(9.25 * idle.frame_duration)
    assert animator.frame_index == 2
    delay = animator.next_frame_delay_ms()
    assert delay is not None and 0 < delay <= idle.frame_duration * 1000


def test_animator_switch_state_restarts_and_rejects_unknown_state() -> None:
    animation_set = load_animation_set(default_pet_dir())
    animator = FrameAnimator(animation_set)
    animator.advance(0.5)
    assert animator.frame_index != 0

    assert animator.set_state("walk") is True
    assert animator.state_name == "walk"
    assert animator.frame_index == 0

    animator.advance(0.15)
    assert animator.frame_index > 0
    assert animator.set_state("walk", restart=False) is False
    assert animator.frame_index > 0

    with pytest.raises(AnimationError):
        animator.set_state("flying")
    with pytest.raises(AnimationError):
        animation_set.state("flying")
    with pytest.raises(ValueError):
        animator.advance(-0.1)
    with pytest.raises(ValueError):
        animator.advance(float("nan"))


def test_non_looping_animation_stops_on_last_frame(tmp_path: Path) -> None:
    frame_one = tmp_path / "one.png"
    frame_two = tmp_path / "two.png"
    frame_one.write_bytes(b"placeholder")
    frame_two.write_bytes(b"placeholder")
    once = AnimationState("once", (frame_one, frame_two), fps=10.0, loop=False)
    animation_set = PetAnimationSet(
        name="test",
        display_name="test",
        width=16,
        height=16,
        anchor_x=8,
        anchor_y=16,
        states={"once": once},
    )
    animator = FrameAnimator(animation_set)
    assert animator.advance(0.1) is True
    assert animator.frame_index == 1
    assert animator.next_frame_delay_ms() is None
    assert animator.advance(5.0) is False
    assert animator.frame_index == 1


def _write_manifest(root: Path, payload: object) -> None:
    (root / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def _minimal_manifest() -> dict[str, object]:
    return {
        "version": 1,
        "name": "tiny",
        "canvas": {"width": 16, "height": 16},
        "anchor": {"x": 8, "y": 16},
        "states": {"idle": {"frames": ["frame.png"], "fps": 5, "loop": True}},
    }


def test_manifest_validation_messages_are_clear(tmp_path: Path) -> None:
    with pytest.raises(AnimationError, match="manifest.json"):
        load_animation_set(tmp_path)

    (tmp_path / "frame.png").write_bytes(b"placeholder")
    payload = _minimal_manifest()
    payload["states"] = {"idle": {"frames": ["frame.png"], "fps": 0, "loop": True}}  # type: ignore[index]
    _write_manifest(tmp_path, payload)
    with pytest.raises(AnimationError, match="fps"):
        load_animation_set(tmp_path)

    payload = _minimal_manifest()
    payload["states"] = {"idle": {"frames": ["../escape.png"], "fps": 5}}  # type: ignore[index]
    _write_manifest(tmp_path, payload)
    with pytest.raises(AnimationError, match="相对路径"):
        load_animation_set(tmp_path)

    payload = _minimal_manifest()
    payload["states"] = {"idle": {"frames": ["missing.png"], "fps": 5}}  # type: ignore[index]
    _write_manifest(tmp_path, payload)
    with pytest.raises(AnimationError, match="不存在"):
        load_animation_set(tmp_path)

    payload = _minimal_manifest()
    payload["states"] = {"idle": {"frames": ["frame.jpg"], "fps": 5}}  # type: ignore[index]
    _write_manifest(tmp_path, payload)
    with pytest.raises(AnimationError, match="PNG"):
        load_animation_set(tmp_path)
