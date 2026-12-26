"""本地行为目录：名称、显示标签、对应活动与纯函数打分。"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from project_pet.autonomy.config import AutonomyConfig, is_night_hour
from project_pet.autonomy.models import Behavior, BehaviorContextStat, BehaviorStat
from project_pet.domain.models import Activity, InternalState, UserSignal
from project_pet.environment.world import WorldView


@dataclass(frozen=True)
class BehaviorSpec:
    behavior: Behavior
    label: str
    activity: Activity


BEHAVIORS: dict[Behavior, BehaviorSpec] = {
    Behavior.REST: BehaviorSpec(Behavior.REST, "放空休息", Activity.IDLE),
    Behavior.SLEEP: BehaviorSpec(Behavior.SLEEP, "睡一觉", Activity.SLEEP),
    Behavior.OBSERVE: BehaviorSpec(Behavior.OBSERVE, "观察四周", Activity.THINK),
    Behavior.EXPLORE: BehaviorSpec(Behavior.EXPLORE, "探索新角落", Activity.WALK),
    Behavior.REVIEW: BehaviorSpec(Behavior.REVIEW, "回顾经历", Activity.THINK),
    Behavior.PLAN: BehaviorSpec(Behavior.PLAN, "梳理小计划", Activity.WORK),
    Behavior.CELEBRATE: BehaviorSpec(Behavior.CELEBRATE, "为完成目标开心一下", Activity.HAPPY),
    Behavior.RECONSIDER: BehaviorSpec(Behavior.RECONSIDER, "整理一下思路", Activity.CONFUSED),
    Behavior.CHECK_USER: BehaviorSpec(Behavior.CHECK_USER, "过来留意你的动静", Activity.WALK),
    Behavior.TIDY: BehaviorSpec(Behavior.TIDY, "收拾一下身边", Activity.WORK),
    Behavior.CREATE: BehaviorSpec(Behavior.CREATE, "做点小东西", Activity.WORK),
    Behavior.STUDY: BehaviorSpec(Behavior.STUDY, "研究好奇的事", Activity.THINK),
    Behavior.WEB_SEARCH: BehaviorSpec(Behavior.WEB_SEARCH, "上网查资料", Activity.THINK),
    Behavior.PLAY: BehaviorSpec(Behavior.PLAY, "自己玩一会儿", Activity.HAPPY),
    Behavior.REMEMBER: BehaviorSpec(Behavior.REMEMBER, "翻翻以前的事", Activity.THINK),
}

NORMAL_BEHAVIORS: tuple[Behavior, ...] = (
    Behavior.REST, Behavior.SLEEP, Behavior.OBSERVE,
    Behavior.EXPLORE, Behavior.REVIEW, Behavior.PLAN,
    Behavior.TIDY, Behavior.CREATE, Behavior.STUDY, Behavior.WEB_SEARCH,
    Behavior.PLAY, Behavior.REMEMBER,
    Behavior.CHECK_USER,
)


@dataclass(frozen=True)
class Candidate:
    behavior: Behavior
    score: float
    components: Mapping[str, float]
    label: str | None = None
    reason: str | None = None
    source: str = "local"


def _affinity(interests: Mapping[str, float], name: str) -> float:
    return float(interests.get(name, 0.0))


# 情绪惯性对行为的偏置：心情好时更愿意向外探索和表达，低落时更愿意做
# 低消耗、熟悉的事。数值同时使用正负号，最大值 0.10，不会压过需要/目标。
_MOOD_WEIGHTS: Mapping[Behavior, float] = {
    Behavior.EXPLORE: 0.10,
    Behavior.PLAY: 0.09,
    Behavior.CREATE: 0.08,
    Behavior.STUDY: 0.05,
    Behavior.WEB_SEARCH: 0.05,
    Behavior.CHECK_USER: 0.04,
    Behavior.OBSERVE: 0.02,
    Behavior.PLAN: 0.02,
    Behavior.REST: -0.08,
    Behavior.TIDY: -0.06,
    Behavior.REMEMBER: -0.06,
    Behavior.SLEEP: -0.05,
    Behavior.REVIEW: -0.04,
}


@dataclass(frozen=True)
class _Scene:
    """一次打分中所有候选共享的当前情境。

    规则函数只读这里，不再各自把世界/状态里的同一批字段重算一遍；
    在场、屏幕暗、大窗口这些信号也只在这里解释一次。
    """

    energy: float
    curiosity: float
    focus: float
    interests: Mapping[str, float]
    night: bool
    cursor_available: bool
    can_explore: bool
    user_away: bool
    watched: bool
    dark_room: bool
    big_window: bool
    screen_busy: bool
    social_factor: float
    focus_factor: float
    care_minutes: float
    care_ready: bool
    next_behavior: Behavior | None
    last_behavior: Behavior | None
    recent_event_count: int
    config: AutonomyConfig
    web_search_available: bool = True


# 每个常规行为一条规则：(是否可选, 需要分)。权重就写在这个行为的函数里，
# 调参只改一处；新增行为时补一条规则并在 _RULES 注册即可。
def _rest(scene: _Scene) -> tuple[bool, float]:
    base = 0.16 + 0.08 * (1.0 - scene.energy / 100.0)
    if scene.last_behavior in (Behavior.EXPLORE, Behavior.PLAN):
        base += 0.05
    if scene.user_away:
        base += 0.05
    if scene.dark_room:
        base += 0.04
    if scene.screen_busy and not scene.user_away:
        base -= 0.03
    return True, base


def _sleep(scene: _Scene) -> tuple[bool, float]:
    energy = scene.energy
    eligible = (
        energy < 60.0
        or (scene.night and energy < scene.config.night_sleep_below_energy)
        or (scene.user_away and energy < 85.0)
        or scene.next_behavior is Behavior.SLEEP
    )
    base = max(0.0, (62.0 - energy) / 62.0) * 0.8
    if scene.night:
        base += 0.24
    if energy < 35.0:
        base += 0.10
    if energy >= 92.0:
        base -= 0.50
    if scene.user_away:
        base += 0.12
    if scene.dark_room and scene.user_away:
        base += 0.10
    base += max(0.0, (40.0 - scene.focus) / 40.0) * 0.06
    return eligible, base


def _observe(scene: _Scene) -> tuple[bool, float]:
    base = 0.06 + scene.curiosity / 100.0 * 0.30 + _affinity(scene.interests, "观察四周") * 0.36
    if scene.cursor_available:
        base += 0.06
    if scene.watched:
        base += 0.10
    if scene.user_away:
        base -= 0.10
    base += scene.social_factor * 0.08
    if scene.big_window:
        base += 0.05
    # 屏幕上正有东西在动，它更想多看两眼。
    if scene.screen_busy:
        base += 0.06
    return True, base


def _explore(scene: _Scene) -> tuple[bool, float]:
    energy = scene.energy
    eligible = energy >= 25.0 and scene.can_explore
    base = (
        0.05 + scene.curiosity / 100.0 * 0.38 + energy / 100.0 * 0.08
        + _affinity(scene.interests, "探索新事物") * 0.42
        - max(0.0, (45.0 - energy) / 45.0) * 0.25
    )
    if scene.user_away:
        base -= 0.05
    if scene.big_window:
        base -= 0.03
    if scene.screen_busy:
        base += 0.04
    return eligible, base


def _review(scene: _Scene) -> tuple[bool, float]:
    base = 0.06 + (0.08 if scene.recent_event_count >= 2 else 0.0)
    base += scene.curiosity / 100.0 * 0.06 + (1.0 - scene.energy / 100.0) * 0.06
    base += _affinity(scene.interests, "观察四周") * 0.18
    base += scene.focus_factor * 0.03
    return True, base


def _plan(scene: _Scene) -> tuple[bool, float]:
    eligible = scene.energy >= 30.0 and scene.focus >= 20.0
    base = 0.12 + scene.energy / 100.0 * 0.12 + 0.05 + scene.focus_factor * 0.06
    if scene.big_window and not scene.user_away:
        base += 0.06
    return eligible, base


def _check_user(scene: _Scene) -> tuple[bool, float]:
    eligible = scene.care_ready and not scene.user_away and scene.energy >= 20.0
    # 状态/社交只占小头，真正的驱动力放到 user 组件里，理由才能说清"因为你"。
    base = 0.10 + scene.social_factor * 0.08
    return eligible, base


def _tidy(scene: _Scene) -> tuple[bool, float]:
    """把身边的东西归位：专注度越高越想做，和“整理收藏”这个兴趣直接相关。"""

    eligible = scene.energy >= 25.0 and scene.focus >= 25.0
    base = (
        0.03
        + scene.focus / 100.0 * 0.10
        + _affinity(scene.interests, "整理收藏") * 0.38
    )
    if scene.big_window and not scene.user_away:
        base += 0.04
    if scene.last_behavior in (Behavior.EXPLORE, Behavior.CREATE):
        base += 0.04
    if scene.user_away:
        base -= 0.03
    return eligible, base


def _create(scene: _Scene) -> tuple[bool, float]:
    """做点小东西：好奇心和探索兴趣的另一种出口，不一定要走到屏幕角落。"""

    eligible = scene.energy >= 30.0
    base = (
        0.04
        + scene.curiosity / 100.0 * 0.22
        + _affinity(scene.interests, "探索新事物") * 0.20
    )
    if scene.recent_event_count >= 3:
        base += 0.02
    if scene.last_behavior in (Behavior.REVIEW, Behavior.PLAN):
        base += 0.03
    return eligible, base


def _study(scene: _Scene) -> tuple[bool, float]:
    """研究一件刚注意到的事：比“观察”更专注，也更费脑子。"""

    eligible = scene.energy >= 25.0 and scene.focus >= 20.0
    base = (
        0.03
        + scene.curiosity / 100.0 * 0.24
        + _affinity(scene.interests, "探索新事物") * 0.18
    )
    if scene.screen_busy or scene.big_window:
        base += 0.04
    if scene.focus < 35.0:
        base -= 0.04
    return eligible, base


def _play(scene: _Scene) -> tuple[bool, float]:
    """自己玩一会儿：社交需要偏高、精力尚可时的一种轻量出口。"""

    eligible = scene.energy >= 35.0
    base = (
        0.03
        + scene.social_factor * 0.10
        + _affinity(scene.interests, "整理收藏") * 0.18
    )
    if scene.watched:
        base += 0.05
    if scene.user_away:
        base -= 0.04
    return eligible, base


def _remember(scene: _Scene) -> tuple[bool, float]:
    """翻旧账不对，翻旧记忆可以：经历越多、精力越平常，越容易想起以前。"""

    eligible = scene.energy >= 20.0
    base = (
        0.04
        + min(6, scene.recent_event_count) * 0.012
        + (1.0 - scene.energy / 100.0) * 0.07
        + _affinity(scene.interests, "观察四周") * 0.15
    )
    if scene.night:
        base += 0.04
    return eligible, base


def _web_search(scene: _Scene) -> tuple[bool, float]:
    """上网查资料：只在搜索功能可用、精力尚可时出现，基础分保持克制。"""

    eligible = scene.web_search_available and scene.energy >= 25.0
    base = (
        0.02
        + scene.curiosity / 100.0 * 0.18
        + _affinity(scene.interests, "探索新事物") * 0.14
    )
    if scene.night:
        base -= 0.03
    if scene.focus < 30.0:
        base -= 0.03
    return eligible, base


_RULES: dict[Behavior, Callable[[_Scene], tuple[bool, float]]] = {
    Behavior.REST: _rest,
    Behavior.SLEEP: _sleep,
    Behavior.OBSERVE: _observe,
    Behavior.EXPLORE: _explore,
    Behavior.REVIEW: _review,
    Behavior.PLAN: _plan,
    Behavior.TIDY: _tidy,
    Behavior.CREATE: _create,
    Behavior.STUDY: _study,
    Behavior.WEB_SEARCH: _web_search,
    Behavior.PLAY: _play,
    Behavior.REMEMBER: _remember,
    Behavior.CHECK_USER: _check_user,
}

if set(_RULES) != set(NORMAL_BEHAVIORS):  # pragma: no cover - 导入期一致性检查
    raise RuntimeError("常规行为与打分规则必须一一对应")


def score_candidates(
    state: InternalState,
    *,
    next_behavior: Behavior | None,
    stats: Mapping[Behavior, BehaviorStat],
    world: WorldView | None,
    local_hour: int,
    last_behavior: Behavior | None,
    recent_event_count: int,
    rng: random.Random,
    config: AutonomyConfig,
    context_stats: Mapping[tuple[Behavior, str], BehaviorContextStat] | None = None,
    context_bucket: str | None = None,
    echo: Mapping[str, float] | None = None,
    intent_bias: Mapping[str, float] | None = None,
    user_signal: UserSignal | None = None,
    mood: float = 0.0,
    temperament: Mapping[str, float] | None = None,
    web_search_available: bool = True,
) -> tuple[Candidate, ...]:
    """按需要、目标、兴趣、情境学习、记忆回响、念头与重复代价打分。

    每个行为的"需要分"由它自己的规则函数给出；这里只叠加跨行为的加成
    （目标、学习、回响、念头、重复代价）。随机只用于小幅打破平局；
    ``intent_bias``、``user_signal`` 与情绪惯性都只提供有界加成，不会单独决定行为。
    """

    energy = float(state.energy)
    curiosity = float(state.curiosity)
    social = float(state.social)
    focus = float(state.focus)
    if isinstance(mood, bool) or not isinstance(mood, (int, float)) or not math.isfinite(float(mood)):
        raise ValueError("mood 必须是 -1 到 1 之间的有限数字")
    mood_value = max(-1.0, min(1.0, float(mood)))
    night = is_night_hour(local_hour, config)
    # 在场感知只影响权重，不新增行为：没人在时更愿意睡，看着宠物时更愿意张望。
    user_away = world is not None and world.user_away(config.away_after_seconds)
    watched = world is not None and world.foreground_kind == "pet"
    # 屏幕暗下来 + 你不在，说明真的该休息了；你在用大窗口，说明你在专注，它陪你但别乱跑。
    dark_room = world is not None and world.screen_is_dark
    big_window = world is not None and world.foreground_is_large
    # 屏幕内容在动（视频、游戏、滚动）时它更想凑过去看；没有视觉采样时恒为 False。
    screen_busy = world is not None and world.screen_is_busy
    context_bias: dict[Behavior, float] = {}
    if context_stats and context_bucket:
        for behavior in NORMAL_BEHAVIORS:
            stat = context_stats.get((behavior, context_bucket))
            if stat is not None:
                context_bias[behavior] = stat.bias
    echo_bias = echo or {}
    intent_bias_map = intent_bias or {}
    temperament_map = temperament or {}
    # 关切只在"你确实在持续做某件事"时才是一个候选，避免无信号时凭空冒出来。
    care_minutes = float(user_signal.focused_minutes) if user_signal is not None else 0.0
    care_ready = (
        user_signal is not None
        and user_signal.present
        and care_minutes >= float(config.care_min_minutes)
    )
    # 社交与专注都以 50 为中性；偏离中线才改变权重，保证默认状态下的行为分布不变。
    scene = _Scene(
        energy=energy,
        curiosity=curiosity,
        focus=focus,
        interests=state.interest_map,
        night=night,
        cursor_available=world is not None and world.has_cursor,
        can_explore=world is not None and world.can_explore,
        user_away=user_away,
        watched=watched,
        dark_room=dark_room,
        big_window=big_window,
        screen_busy=screen_busy,
        social_factor=(social - 50.0) / 50.0,
        focus_factor=(focus - 50.0) / 50.0,
        care_minutes=care_minutes,
        care_ready=care_ready,
        next_behavior=next_behavior,
        last_behavior=last_behavior,
        recent_event_count=recent_event_count,
        config=config,
        web_search_available=bool(web_search_available),
    )
    results: list[Candidate] = []
    # 注意力涣散时所有候选都被压一点，自然更容易落到"整理思路"的兜底分支。
    distraction = max(0.0, min(1.0, (20.0 - focus) / 20.0))
    for behavior in NORMAL_BEHAVIORS:
        eligible, base = _RULES[behavior](scene)
        if not eligible:
            continue
        base *= 1.0 - 0.25 * distraction
        user_part = 0.0
        if behavior is Behavior.CHECK_USER:
            over = care_minutes - float(config.care_min_minutes)
            user_part = 0.20 + min(0.22, over / 120.0 * 0.22)
        goal_part = config.goal_bonus if next_behavior is behavior else 0.0
        stat = stats.get(behavior)
        learned = stat.bias if stat is not None else 0.0
        contextual = round(context_bias.get(behavior, 0.0), 6)
        echoed = round(float(echo_bias.get(behavior.value, 0.0)), 6)
        intended = round(float(intent_bias_map.get(behavior.value, 0.0)), 6)
        mood_part = round(_MOOD_WEIGHTS.get(behavior, 0.0) * mood_value, 6)
        temperament_part = round(
            max(-0.10, min(0.10, float(temperament_map.get(behavior.value, 0.0)))),
            6,
        )
        repeat = -config.repeat_penalty if last_behavior is behavior else 0.0
        noise = rng.uniform(-config.jitter, config.jitter)
        total = (
            base + user_part + goal_part + learned + contextual + echoed
            + intended + mood_part + temperament_part + repeat + noise
        )
        results.append(
            Candidate(
                behavior=behavior,
                score=round(total, 4),
                components={
                    "base": round(base, 4),
                    "user": round(user_part, 4),
                    "goal": round(goal_part, 4),
                    "learned": round(learned, 4),
                    "context": contextual,
                    "echo": echoed,
                    "intent": intended,
                    "mood": mood_part,
                    "temperament": temperament_part,
                    "idea": 0.0,
                    "repeat": round(repeat, 4),
                    "jitter": round(noise, 4),
                    "total": round(total, 4),
                },
            )
        )
    results.sort(key=lambda item: (-item.score, NORMAL_BEHAVIORS.index(item.behavior)))
    return tuple(results)
