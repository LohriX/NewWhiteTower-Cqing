"""统一评估：把身体状态与近期事件压成有惯性的情绪底色。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

from project_pet.domain.models import InternalState

from .models import AXIS_LABELS, CoreAffect


@dataclass(frozen=True)
class AffectTarget:
    valence: float
    arousal: float
    security: float


_EVENT_VALENCE: dict[str, float] = {
    "goal_completed": 0.10,
    "project_completed": 0.16,
    "project_advanced": 0.05,
    "goal_abandoned": -0.07,
    "behavior_misstep": -0.04,
    "behavior_interrupted": -0.02,
    "user_petted": 0.04,
    "quick_interaction": 0.03,
    "chat_user_message": 0.02,
    "proactive_message": 0.02,
    "web_read": 0.015,
    "web_search": 0.015,
    "solitude_thought": 0.015,
    "relationship_memory_saved": 0.025,
}

_EVENT_SECURITY: dict[str, float] = {
    "user_petted": 0.04,
    "quick_interaction": 0.025,
    "chat_user_message": 0.015,
    "goal_completed": 0.02,
    "project_completed": 0.03,
    "project_advanced": 0.012,
    "relationship_memory_saved": 0.025,
    "goal_abandoned": -0.03,
    "behavior_interrupted": -0.02,
    "behavior_misstep": -0.012,
}

_EVENT_AXIS: dict[str, tuple[str, float]] = {
    "goal_completed": ("resilience", 0.025),
    "goal_abandoned": ("resilience", -0.03),
    "behavior_misstep": ("resilience", -0.015),
    "chat_user_message": ("affinity", 0.012),
    "proactive_message": ("affinity", 0.008),
    "user_petted": ("affinity", 0.015),
    "quick_interaction": ("playfulness", 0.012),
    "web_read": ("curiosity", 0.012),
    "web_search": ("curiosity", 0.01),
    "curiosity_explored": ("curiosity", 0.015),
    "solitude_thought": ("orderliness", 0.01),
    "relationship_memory_saved": ("affinity", 0.02),
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def affect_label(valence: float, arousal: float, security: float) -> str:
    """把三个连续维度汇成一个可读的中文情绪词。"""

    if valence >= 0.35:
        return "雀跃" if arousal >= 0.62 else "明亮"
    if valence >= 0.12:
        return "兴致勃勃" if arousal >= 0.58 else "安稳"
    if valence <= -0.35:
        return "烦躁" if arousal >= 0.56 else "低落"
    if valence <= -0.12:
        return "不安" if security < 0.45 else "沉静"
    return "专注" if arousal >= 0.58 else "平静"


def compute_target(
    state: InternalState,
    *,
    valence_bias: float = 0.0,
    security_bias: float = 0.0,
) -> AffectTarget:
    """从当前状态与事件余波计算情绪要去往的位置，不直接覆盖已有惯性。"""

    if not isinstance(state, InternalState):
        raise TypeError("state 必须是 InternalState")
    energy = _clamp(float(state.energy) / 100.0, 0.0, 1.0)
    social = _clamp(float(state.social) / 100.0, 0.0, 1.0)
    curiosity = _clamp(float(state.curiosity) / 100.0, 0.0, 1.0)
    focus = _clamp(float(state.focus) / 100.0, 0.0, 1.0)
    pressure = _clamp(float(state.mood_pressure), -1.0, 1.0)
    positivity = _clamp((pressure + 1.0) / 2.0, 0.0, 1.0)
    base_valence = (
        0.30 * energy
        + 0.26 * social
        + 0.16 * curiosity
        + 0.14 * positivity
        - 0.20
    )
    base_security = (
        0.18
        + 0.34 * social
        + 0.24 * energy
        + 0.22 * positivity
        - 0.10 * abs(pressure)
    )
    base_arousal = (
        0.02
        + 0.44 * energy
        + 0.24 * curiosity
        + 0.12 * (1.0 - focus)
        + 0.10 * abs(pressure)
    )
    return AffectTarget(
        valence=_clamp(base_valence + float(valence_bias), -1.0, 1.0),
        arousal=_clamp(base_arousal + 0.35 * abs(float(valence_bias)), 0.0, 1.0),
        security=_clamp(base_security + float(security_bias), 0.0, 1.0),
    )


def blend_affect(
    current: CoreAffect,
    target: AffectTarget,
    elapsed_seconds: float,
) -> CoreAffect:
    """按不同时间常数向目标靠近：情绪有惯性，不会一秒一跳。"""

    if not isinstance(current, CoreAffect):
        raise TypeError("current 必须是 CoreAffect")
    if not isinstance(target, AffectTarget):
        raise TypeError("target 必须是 AffectTarget")
    if isinstance(elapsed_seconds, bool) or not isinstance(elapsed_seconds, (int, float)):
        raise TypeError("elapsed_seconds 必须是数字")
    if not math.isfinite(float(elapsed_seconds)):
        raise ValueError("elapsed_seconds 必须是有限数字")
    seconds = _clamp(float(elapsed_seconds), 0.0, 1800.0)

    def move(old: float, new: float, tau: float) -> float:
        factor = 1.0 - math.exp(-seconds / tau)
        return old + (new - old) * factor

    valence = _clamp(move(current.valence, target.valence, 1200.0), -1.0, 1.0)
    arousal = _clamp(move(current.arousal, target.arousal, 600.0), 0.0, 1.0)
    security = _clamp(move(current.security, target.security, 1800.0), 0.0, 1.0)
    return CoreAffect(
        valence=round(valence, 4),
        arousal=round(arousal, 4),
        security=round(security, 4),
        label=affect_label(valence, arousal, security),
        updated_at=datetime.now(timezone.utc),
    )


def event_impulses(
    kind: str, metadata: Mapping[str, object] | None = None
) -> tuple[float, float, str | None]:
    """返回一次事件的情绪余波与要轻微修正的成长轴。"""

    if not isinstance(kind, str):
        return 0.0, 0.0, None
    valence = _EVENT_VALENCE.get(kind, 0.0)
    security = _EVENT_SECURITY.get(kind, 0.0)
    axis_name: str | None = None
    axis_delta = 0.0
    item = _EVENT_AXIS.get(kind)
    if item is not None:
        axis_name, axis_delta = item
    if kind == "quick_interaction" and isinstance(metadata, Mapping):
        action = str(metadata.get("action") or "")
        if action in {"rock", "rps", "guess"}:
            axis_name, axis_delta = "playfulness", 0.018
        elif action == "snack":
            axis_name, axis_delta = "affinity", 0.018
    return valence, security, (
        f"{axis_name}:{axis_delta}" if axis_name is not None else None
    )


def axis_event_delta(kind: str, metadata: Mapping[str, object] | None = None) -> tuple[str, float] | None:
    """把事件映射成一条成长轴上的轻微置信修正。"""

    impulse = event_impulses(kind, metadata)[2]
    if impulse is None:
        return None
    name, raw = impulse.split(":", 1)
    if name not in AXIS_LABELS:
        return None
    try:
        return name, float(raw)
    except ValueError:
        return None
