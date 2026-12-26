"""宠物自己可创建的有限目标模板；目标必须能落到实际支持的行为上。"""

from __future__ import annotations

import random
from dataclasses import dataclass

from project_pet.autonomy.config import AutonomyConfig, is_night_hour
from project_pet.autonomy.models import Behavior
from project_pet.domain.models import InternalState


@dataclass(frozen=True)
class GoalTemplate:
    key: str
    title: str
    description: str
    steps: tuple[tuple[Behavior, str], ...]


@dataclass(frozen=True)
class UserGoalDraft:
    """用户在观察窗提交的自定义目标草稿；步骤仍由所选固定模板决定。"""

    title: str
    description: str
    template: str
    priority: float = 0.5


GOAL_TEMPLATES: dict[str, GoalTemplate] = {
    "explore": GoalTemplate(
        key="explore",
        title="探索一个新角落",
        description="挑一个最近没怎么去过的位置走一走，再把发现留在心里。",
        steps=(
            (Behavior.OBSERVE, "四处张望，看看附近有什么"),
            (Behavior.EXPLORE, "走向一个最近没去过的角落"),
            (Behavior.REVIEW, "回味刚才的发现"),
        ),
    ),
    "reflect": GoalTemplate(
        key="reflect",
        title="给小想法找个方向",
        description="回头看看最近做过的事，再认真梳理下一步想做什么。",
        steps=(
            (Behavior.REVIEW, "回顾最近的活动"),
            (Behavior.PLAN, "认真梳理下一步的小计划"),
        ),
    ),
    "recharge": GoalTemplate(
        key="recharge",
        title="恢复精神的小休息",
        description="精力有些不足时先好好睡一觉，再发会儿呆、感受恢复的状态。",
        steps=(
            (Behavior.SLEEP, "安心睡一会儿，让精力恢复"),
            (Behavior.REST, "醒来后放空休息片刻"),
            (Behavior.REVIEW, "感受一下恢复后的状态"),
        ),
    ),
    "tidy": GoalTemplate(
        key="tidy",
        title="把身边收拾一下",
        description="把散乱的小东西归位，给待着的地方留一点清爽。",
        steps=(
            (Behavior.TIDY, "把身边的小东西归位"),
            (Behavior.REVIEW, "看看收拾完是不是顺眼多了"),
        ),
    ),
    "create": GoalTemplate(
        key="create",
        title="做点小东西",
        description="不为什么，就是想动手做一件很小的东西，做完自己看看。",
        steps=(
            (Behavior.OBSERVE, "先找一点可用的灵感"),
            (Behavior.CREATE, "动手做一件小东西"),
            (Behavior.REVIEW, "退后一步看看成品"),
        ),
    ),
    "study": GoalTemplate(
        key="study",
        title="弄明白一件好奇的事",
        description="挑一件最近总在意的小事，认真看一会儿，再把它记下来。",
        steps=(
            (Behavior.OBSERVE, "先看看这件事长什么样"),
            (Behavior.STUDY, "认真研究一会儿"),
            (Behavior.REVIEW, "把弄明白的部分记在心里"),
        ),
    ),
    "play": GoalTemplate(
        key="play",
        title="自己玩一小会儿",
        description="不推进任何正事，追追光点、转两圈，玩够了再回来。",
        steps=(
            (Behavior.PLAY, "自己找点乐子"),
            (Behavior.REST, "玩累了歇一下"),
        ),
    ),
    "remember": GoalTemplate(
        key="remember",
        title="翻翻以前的事",
        description="把最近记住的几件事重新想一遍，看看有没有新的联系。",
        steps=(
            (Behavior.REMEMBER, "把最近的旧事翻出来"),
            (Behavior.REVIEW, "想想它们之间有没有关系"),
            (Behavior.PLAN, "把想到的记进下一步"),
        ),
    ),
}

# 旧三模板保留固定标题，避免旧记忆、测试与用户习惯突然换名；新模板给一点口语变体。
GOAL_TITLE_VARIANTS: dict[str, tuple[str, ...]] = {
    "tidy": ("把桌角收一收", "整理一下小收藏", "让身边清爽一点"),
    "create": ("做点小东西", "动手捏个玩意儿", "画一张小画"),
    "study": ("研究一下刚才的动静", "弄明白一个小问题", "认真看一会儿"),
    "play": ("自己玩一小会儿", "追一会儿光点", "转两圈再说"),
    "remember": ("翻翻以前的事", "想想上周去过哪", "把旧记忆翻出来"),
}


def goal_title(template: GoalTemplate, rng: random.Random) -> str:
    """新模板给一句口语标题；旧模板保持原题名，兼顾连续性与旧测试。"""

    variants = GOAL_TITLE_VARIANTS.get(template.key)
    return rng.choice(variants) if variants else template.title


def choose_goal_template(
    state: InternalState,
    *,
    last_template: str | None,
    recent_templates: tuple[str, ...] = (),
    local_hour: int,
    rng: random.Random,
    config: AutonomyConfig,
) -> tuple[GoalTemplate, dict[str, float]]:
    """综合兴趣、好奇心、精力与最近目标历史，选择接下来要追求的目标。

    模板的基础分刻意保持在相近区间：过去探索/反思的权重远高于其余五项，
    即使减掉“上一个模板”的惩罚，它们仍会交替胜出。现在改为相近基础分 +
    对最近数个模板逐级减分，让本地兜底也能轮换出收拾、创造、研究、玩耍等目标。
    """

    energy = float(state.energy)
    curiosity = float(state.curiosity)
    focus = float(state.focus)
    social = float(state.social)
    interests = state.interest_map
    night = is_night_hour(local_hour, config)
    scores: dict[str, float] = {
        # 新鲜状态下仍愿意先探索；一旦近期做过，扣分会把它让给其他模板。
        "explore": 0.28 + curiosity / 100.0 * 0.24 + interests.get("探索新事物", 0.0) * 0.14,
        "reflect": 0.22 + (1.0 - curiosity / 100.0) * 0.10 + focus / 100.0 * 0.06,
        "tidy": 0.22 + focus / 100.0 * 0.12 + interests.get("整理收藏", 0.0) * 0.10,
        "create": 0.24 + curiosity / 100.0 * 0.14 + interests.get("探索新事物", 0.0) * 0.10,
        "study": 0.24 + curiosity / 100.0 * 0.14 + interests.get("观察四周", 0.0) * 0.08,
        "play": 0.24 + energy / 100.0 * 0.12 + social / 100.0 * 0.08,
        "remember": 0.22 + (1.0 - energy / 100.0) * 0.12,
    }
    if energy < 45.0 or (night and energy < config.night_sleep_below_energy) or energy < 32.0:
        recharge = (1.0 - energy / 100.0) * 0.75 + 0.12
        if night:
            recharge += 0.28
        if energy < 45.0:
            recharge += 0.25
        if energy < 32.0:
            recharge += 1.0
        scores["recharge"] = recharge
    if energy < 32.0:
        # 精力很低时，不再让其他目标分散恢复精力的机会。
        scores = {"recharge": scores["recharge"] + 1.0}
    for key in tuple(scores):
        scores[key] += rng.uniform(-0.045, 0.045)
    used: list[str] = []
    for name in (last_template, *recent_templates):
        if name in GOAL_TEMPLATES and name not in used:
            used.append(name)
    for rank, name in enumerate(used[:5]):
        if name in scores:
            scores[name] -= 0.26 - 0.045 * rank
    key = max(scores, key=lambda item: (scores[item], item))
    return GOAL_TEMPLATES[key], {name: round(value, 4) for name, value in scores.items()}
