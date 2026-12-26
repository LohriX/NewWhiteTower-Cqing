"""动画清单校验与独立的帧推进逻辑。

这里不依赖 Qt 窗口，因此动画时序可以用普通单元测试验证。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_STATE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class AnimationError(ValueError):
    """动画清单或素材不符合约定。"""


@dataclass(frozen=True)
class AnimationState:
    name: str
    frames: tuple[Path, ...]
    fps: float
    loop: bool = True

    @property
    def frame_duration(self) -> float:
        return 1.0 / self.fps


@dataclass(frozen=True)
class PetAnimationSet:
    name: str
    display_name: str
    width: int
    height: int
    anchor_x: int
    anchor_y: int
    states: dict[str, AnimationState]

    def state(self, name: str) -> AnimationState:
        try:
            return self.states[name]
        except KeyError as exc:
            raise AnimationError(f"不存在的动画状态：{name}") from exc


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_non_empty_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AnimationError(f"{label} 必须是非空字符串")
    return value.strip()


def _require_integer(value: Any, label: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise AnimationError(f"{label} 必须是大于等于 {minimum} 的整数")
    return value


def load_animation_set(asset_dir: Path | str) -> PetAnimationSet:
    """读取并严格校验 ``<asset_dir>/manifest.json`` 及其引用的 PNG。"""

    root = Path(asset_dir).resolve()
    manifest_path = root / "manifest.json"
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AnimationError(f"无法读取动画清单：{manifest_path}（{exc}）") from exc
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AnimationError(
            f"动画清单不是有效的 JSON：{manifest_path} 第 {exc.lineno} 行第 {exc.colno} 列"
        ) from exc
    if not isinstance(data, dict):
        raise AnimationError("动画清单的最外层必须是对象")
    if data.get("version", 1) != 1:
        raise AnimationError("不支持的动画清单版本，目前只支持 version = 1")

    name = _require_non_empty_text(data.get("name"), "动画包 name")
    display_name = _require_non_empty_text(
        data.get("display_name", name), "动画包 display_name"
    )

    canvas = data.get("canvas")
    if not isinstance(canvas, dict):
        raise AnimationError("动画清单缺少 canvas 对象")
    width = _require_integer(canvas.get("width"), "canvas.width", minimum=1)
    height = _require_integer(canvas.get("height"), "canvas.height", minimum=1)

    anchor = data.get("anchor")
    if not isinstance(anchor, dict):
        raise AnimationError("动画清单缺少 anchor 对象")
    anchor_x = _require_integer(anchor.get("x"), "anchor.x", minimum=0)
    anchor_y = _require_integer(anchor.get("y"), "anchor.y", minimum=0)
    if anchor_x > width or anchor_y > height:
        raise AnimationError("anchor 必须位于画布范围内")

    raw_states = data.get("states")
    if not isinstance(raw_states, dict) or not raw_states:
        raise AnimationError("动画清单至少需要一个 states 条目")

    states: dict[str, AnimationState] = {}
    for state_name, raw_state in raw_states.items():
        if not isinstance(state_name, str) or not _STATE_NAME_PATTERN.fullmatch(
            state_name
        ):
            raise AnimationError(
                f"动画状态名不合法：{state_name!r}，请使用小写字母、数字和下划线"
            )
        if not isinstance(raw_state, dict):
            raise AnimationError(f"状态 {state_name} 的配置必须是对象")

        fps = raw_state.get("fps")
        if not _is_number(fps) or not math.isfinite(float(fps)) or float(fps) <= 0:
            raise AnimationError(f"状态 {state_name} 的 fps 必须是大于 0 的数字")
        loop = raw_state.get("loop", True)
        if not isinstance(loop, bool):
            raise AnimationError(f"状态 {state_name} 的 loop 必须是 true 或 false")

        raw_frames = raw_state.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise AnimationError(f"状态 {state_name} 至少需要一帧 PNG")
        frames: list[Path] = []
        for index, raw_frame in enumerate(raw_frames):
            label = f"状态 {state_name} 的第 {index + 1} 帧"
            if not isinstance(raw_frame, str) or not raw_frame.strip():
                raise AnimationError(f"{label} 必须是相对路径字符串")
            relative = Path(raw_frame)
            if relative.is_absolute() or ".." in relative.parts:
                raise AnimationError(f"{label} 必须是素材目录内的相对路径")
            if relative.suffix.lower() != ".png":
                raise AnimationError(f"{label} 必须是 PNG 文件")
            frame_path = (root / relative).resolve()
            try:
                frame_path.relative_to(root)
            except ValueError as exc:
                raise AnimationError(f"{label} 指向了素材目录之外") from exc
            if not frame_path.is_file():
                raise AnimationError(f"{label} 文件不存在：{frame_path}")
            frames.append(frame_path)

        states[state_name] = AnimationState(
            name=state_name,
            frames=tuple(frames),
            fps=float(fps),
            loop=loop,
        )

    return PetAnimationSet(
        name=name,
        display_name=display_name,
        width=width,
        height=height,
        anchor_x=anchor_x,
        anchor_y=anchor_y,
        states=states,
    )


class FrameAnimator:
    """维护当前状态、帧序号和该帧已经播放的时间。"""

    def __init__(
        self,
        animation_set: PetAnimationSet,
        initial_state: str | None = None,
    ) -> None:
        if not animation_set.states:
            raise AnimationError("动画包没有可用状态")
        first_state = initial_state or next(iter(animation_set.states))
        animation_set.state(first_state)
        self._animation_set = animation_set
        self._state_name = first_state
        self._frame_index = 0
        self._elapsed = 0.0

    @property
    def animation_set(self) -> PetAnimationSet:
        return self._animation_set

    @property
    def state_name(self) -> str:
        return self._state_name

    @property
    def frame_index(self) -> int:
        return self._frame_index

    @property
    def current_state(self) -> AnimationState:
        return self._animation_set.states[self._state_name]

    @property
    def current_frame_path(self) -> Path:
        return self.current_state.frames[self._frame_index]

    def set_state(self, name: str, *, restart: bool = True) -> bool:
        """切换状态并从头播放；状态不存在时抛出 AnimationError。"""

        self._animation_set.state(name)
        if name == self._state_name and not restart:
            return False
        self._state_name = name
        self._frame_index = 0
        self._elapsed = 0.0
        return True

    def advance(self, seconds: float) -> bool:
        """推进时间，返回当前帧是否发生了变化。"""

        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("动画推进时间必须是大于等于 0 的有限秒数")
        state = self.current_state
        frame_count = len(state.frames)
        if frame_count == 1:
            self._elapsed = 0.0
            return False

        duration = state.frame_duration
        total = self._elapsed + seconds
        previous_index = self._frame_index
        if state.loop:
            steps = int(total // duration)
            if steps:
                self._frame_index = (self._frame_index + steps) % frame_count
                total -= steps * duration
            self._elapsed = total
        else:
            while total >= duration:
                total -= duration
                if self._frame_index < frame_count - 1:
                    self._frame_index += 1
                else:
                    total = 0.0
                    break
            self._elapsed = total
        return self._frame_index != previous_index

    def next_frame_delay_ms(self) -> float | None:
        """距离下一帧的毫秒数；只有一帧或非循环末帧时返回 None。"""

        state = self.current_state
        if len(state.frames) == 1:
            return None
        if not state.loop and self._frame_index >= len(state.frames) - 1:
            return None
        remaining = max(0.0, state.frame_duration - self._elapsed)
        return max(1.0, remaining * 1000.0)

