"""阶段 14：可见的思考。

覆盖四件事：考虑阶段（含改主意）、理由由分数推导、念头跨行为存活、
基于用户活动的关切行为，以及不打扰主循环的微动作。
"""

from __future__ import annotations

import random
from datetime import timedelta
from pathlib import Path

import pytest

from _helpers import FakeClock, boot_engine, make_world, tick_for

import project_pet.autonomy.service as service_module
from project_pet.application.inspector import InspectorService
from project_pet.application.micro_actions import MicroActionController
from project_pet.autonomy.behaviors import BEHAVIORS, Candidate, score_candidates
from project_pet.autonomy.config import FAST_CONFIG, AutonomyConfig
from project_pet.autonomy.models import Behavior, Intent, IntentKind
from project_pet.autonomy.service import (
    PendingDecision,
    closeness,
    minutes_phrase,
)
from project_pet.domain.models import Activity, UserSignal


def _thinking_config(**overrides: object) -> AutonomyConfig:
    """在 FAST_CONFIG 基础上打开考虑阶段；其余节奏沿用快速配置。"""

    base: dict[str, object] = {
        "deliberation_base_seconds": 2.0,
        "deliberation_extra_seconds": 0.0,
        "second_guess_chance": 0.0,
        "intent_bonus": 0.3,
        "max_intents": 3,
        "jitter": 0.0,
        "duration_jitter": 0.0,
        "misstep_chance": 0.0,
        "hesitation_chance": 0.0,
    }
    base.update(overrides)
    return AutonomyConfig(**{**FAST_CONFIG.__dict__, **base})


# ---------------------------------------------------------------- 纯函数


def test_minutes_phrase_reads_like_a_person_wrote_it() -> None:
    assert minutes_phrase(0) == "1 分钟"
    assert minutes_phrase(45) == "45 分钟"
    assert minutes_phrase(60) == "1 小时"
    assert minutes_phrase(80) == "1 小时 20 分钟"
    assert minutes_phrase(125) == "2 小时 5 分钟"


# ---------------------------------------------------------------- 考虑阶段


def test_decision_takes_time_before_it_acts(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None

    engine.tick(world=make_world(clock))
    # 第一拍只想不做：没有行为，但显示进入"思考"。
    assert engine.active is None
    pending = engine.pending_decision
    assert pending is not None
    assert built.state.current.activity is Activity.THINK

    clock.advance(1)
    engine.tick(world=make_world(clock))
    assert engine.active is None, "还没想够时间就不该动手"

    clock.advance(2)
    engine.tick(world=make_world(clock))
    assert engine.active is not None
    assert engine.pending_decision is None


def test_deliberation_is_recorded_in_the_started_event(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    engine.tick(world=make_world(clock))
    tick_for(engine, clock, 4)
    started = [
        entry
        for entry in built.state.recent_history(60)
        if entry.kind == "behavior_started"
    ]
    assert started, "想完之后应该真的开始一个行为"
    metadata = started[-1].metadata
    assert "deliberated_seconds" in metadata
    assert float(metadata["deliberated_seconds"]) >= 1.0


def test_zero_deliberation_acts_in_the_same_tick(tmp_path: Path) -> None:
    """FAST_CONFIG 必须与阶段 13 行为一致：不进入考虑阶段。"""

    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=FAST_CONFIG)
    engine = built.engine
    assert engine is not None
    engine.tick(world=make_world(clock))
    assert engine.pending_decision is None
    assert engine.active is not None


def test_harder_choices_think_longer(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config(
        deliberation_base_seconds=1.0, deliberation_extra_seconds=4.0
    ))
    engine = built.engine
    assert engine is not None
    # 参数是"难分程度"：1.0 表示最难分，应该想得更久；0 表示毫无悬念，只花基础时间。
    assert engine._deliberation_seconds(1.0) > engine._deliberation_seconds(0.0)
    assert engine._deliberation_seconds(0.0) >= 1.0


def test_can_change_its_mind_when_scores_are_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """分差极小时会改选第二名，并且理由里说明"改了主意"。"""

    clock = FakeClock()
    built = boot_engine(
        tmp_path,
        clock,
        config=_thinking_config(second_guess_chance=1.0, deliberation_base_seconds=0.0),
    )
    engine = built.engine
    assert engine is not None

    def _fake_scores(*_args: object, **_kwargs: object) -> tuple[Candidate, ...]:
        return (
            Candidate(Behavior.OBSERVE, 0.60, {"base": 0.60, "total": 0.60}),
            Candidate(Behavior.EXPLORE, 0.58, {"base": 0.58, "total": 0.58}),
        )

    monkeypatch.setattr(service_module, "score_candidates", _fake_scores)
    engine.tick(world=make_world(clock))
    assert engine.active is not None
    assert engine.active.behavior is Behavior.EXPLORE
    assert "换个主意" in engine.active.reason


# ---------------------------------------------------------------- 理由推导


def test_reason_is_built_from_real_scoring_components(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    signal = UserSignal(kind="coding", label="写代码", minutes=80.0, streak_minutes=95.0)
    candidate = Candidate(
        Behavior.CHECK_USER,
        0.9,
        {"base": 0.1, "user": 0.35, "intent": 0.2, "total": 0.9},
    )
    reason = engine._reason_for(
        Behavior.CHECK_USER,
        built.state.current,
        make_world(clock),
        None,
        None,
        candidate,
        signal,
    )
    # 说得出"因为你写代码很久了"，也落得到具体动作上。
    assert "写代码" in reason and "1 小时" in reason
    assert "想过来看看你在忙什么" in reason


def test_reason_mentions_unfinished_business_when_an_intent_drives_it(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    candidate = Candidate(Behavior.EXPLORE, 0.8, {"base": 0.5, "intent": 0.3, "total": 0.8})
    reason = engine._reason_for(
        Behavior.EXPLORE, built.state.current, make_world(clock), None, None, candidate, None
    )
    assert "没做完" in reason
    assert "角落" in reason


def test_reason_falls_back_to_state_when_no_component_dominates(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    reason = engine._reason_for(
        Behavior.REST,
        built.state.current,
        make_world(clock),
        None,
        None,
        Candidate(Behavior.REST, 0.2, {"base": 0.2, "total": 0.2}),
        None,
    )
    assert reason.endswith("先安静歇一会儿")
    assert reason.strip()


def test_mood_pressure_flows_into_decision_reason_and_receipt(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=FAST_CONFIG)
    engine = built.engine
    assert engine is not None
    built.state.apply_experience(mood_delta=0.8)
    upbeat = Candidate(
        Behavior.EXPLORE,
        0.8,
        {"base": 0.4, "mood": 0.08, "total": 0.8},
    )
    happy_reason = engine._reason_for(
        Behavior.EXPLORE,
        built.state.current,
        make_world(clock),
        None,
        None,
        upbeat,
        None,
    )
    assert "心情不错" in happy_reason

    built.state.apply_experience(mood_delta=-1.6)
    low = Candidate(
        Behavior.REST,
        0.3,
        {"base": 0.2, "mood": 0.064, "total": 0.3},
    )
    low_reason = engine._reason_for(
        Behavior.REST,
        built.state.current,
        make_world(clock),
        None,
        None,
        low,
        None,
    )
    assert "提不起劲" in low_reason

    engine.tick(world=make_world(clock))
    started = next(
        entry
        for entry in built.state.recent_history(20)
        if entry.kind == "behavior_started"
    )
    components = started.metadata["components"]
    assert isinstance(components, dict)
    assert components["mood"] != 0.0


# ---------------------------------------------------------------- 念头


def test_interruption_leaves_an_unfinished_intent(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    tick_for(engine, clock, 4)
    active = engine.active
    assert active is not None

    assert engine.interrupt_active("测试打断", now=clock.now) is True
    intents = engine.intents
    assert len(intents) == 1
    assert intents[0].kind is IntentKind.FINISH_BEHAVIOR
    assert intents[0].behavior is active.behavior
    assert intents[0].label.startswith("刚才在")
    # 是真的落库了，不只是内存里有。
    assert [item.id for item in built.store.list_intents()] == [intents[0].id]


def test_intents_survive_a_restart(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    tick_for(engine, clock, 4)
    engine.interrupt_active("测试打断", now=clock.now)
    intent_id = engine.intents[0].id

    restarted = boot_engine(tmp_path, clock, config=_thinking_config())
    assert restarted.engine is not None
    assert [item.id for item in restarted.engine.intents] == [intent_id]


def test_intent_biases_the_matching_behavior(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config(intent_bonus=0.4))
    engine = built.engine
    assert engine is not None
    engine._intents = [
        Intent(
            id=1,
            kind=IntentKind.FINISH_BEHAVIOR,
            label="刚才在探索新角落，还没做完",
            behavior=Behavior.EXPLORE,
            priority=0.5,
            created_at=clock.now,
            expires_at=clock.now + timedelta(minutes=45),
        )
    ]
    assert engine._intent_bias() == {"explore": pytest.approx(0.2)}


def test_expired_intents_are_dropped(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    engine._intents = [
        Intent(
            id=1,
            kind=IntentKind.FINISH_BEHAVIOR,
            label="刚才在放空休息，还没做完",
            behavior=Behavior.REST,
            priority=0.5,
            created_at=clock.now - timedelta(minutes=90),
            expires_at=clock.now - timedelta(minutes=1),
        )
    ]
    built.store.save_intent(engine._intents[0])
    engine.tick(world=make_world(clock))
    assert engine.intents == ()
    assert built.store.list_intents() == ()


def test_completing_the_behavior_satisfies_the_intent(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, config=_thinking_config())
    engine = built.engine
    assert engine is not None
    tick_for(engine, clock, 4)
    engine.interrupt_active("测试打断", now=clock.now)
    assert engine.intents

    # 让"被打断的那件事"再做一次并跑完。
    behavior = engine.intents[0].behavior
    engine._start_active(
        behavior,
        reason="接着把刚才的事做完",
        moment=clock.now,
        state=built.state.current,
        goal=None,
        world=make_world(clock),
    )
    tick_for(engine, clock, 200)
    assert engine.intents == ()
    kinds = {entry.kind for entry in built.state.recent_history(200)}
    assert "intent_satisfied" in kinds


# ---------------------------------------------------------------- 关切


def test_care_intent_appears_when_you_have_worked_a_while(tmp_path: Path) -> None:
    clock = FakeClock()
    signal = UserSignal(kind="coding", label="写代码", minutes=70.0, streak_minutes=140.0)
    built = boot_engine(
        tmp_path, clock, config=_thinking_config(care_min_minutes=45.0), user_signal=lambda: signal
    )
    engine = built.engine
    assert engine is not None
    engine.tick(world=make_world(clock))
    intents = [item for item in engine.intents if item.kind is IntentKind.CHECK_USER]
    assert len(intents) == 1
    assert intents[0].behavior is Behavior.CHECK_USER
    assert "写代码" in intents[0].label


def test_check_user_only_becomes_a_candidate_with_a_signal(tmp_path: Path) -> None:
    clock = FakeClock()
    signal = UserSignal(kind="coding", label="写代码", minutes=90.0, streak_minutes=90.0)
    built = boot_engine(tmp_path, clock, config=FAST_CONFIG, user_signal=lambda: signal)
    with_signal = score_candidates(
        built.state.current,
        next_behavior=None,
        stats={},
        world=make_world(clock),
        local_hour=clock.now.hour,
        last_behavior=None,
        recent_event_count=0,
        rng=random.Random(1),
        config=FAST_CONFIG,
        user_signal=signal,
    )
    without = score_candidates(
        built.state.current,
        next_behavior=None,
        stats={},
        world=make_world(clock),
        local_hour=clock.now.hour,
        last_behavior=None,
        recent_event_count=0,
        rng=random.Random(1),
        config=FAST_CONFIG,
        user_signal=None,
    )
    assert Behavior.CHECK_USER in {item.behavior for item in with_signal}
    assert Behavior.CHECK_USER not in {item.behavior for item in without}
    user_part = next(
        item for item in with_signal if item.behavior is Behavior.CHECK_USER
    ).components["user"]
    assert user_part > 0.15


# ---------------------------------------------------------------- 微动作


class _RecordingWindow:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def flash_state(self, name: str, *, seconds: float = 1.2) -> None:
        self.calls.append((name, seconds))


def _micro() -> tuple[MicroActionController, _RecordingWindow]:
    window = _RecordingWindow()
    controller = MicroActionController(window, rng=random.Random(7))
    return controller, window


def test_micro_actions_keep_their_distance() -> None:
    controller, window = _micro()
    assert controller.maybe_act(now=0.0) is None  # 首次只安排节拍
    next_at = controller.next_at
    assert next_at >= 6.0
    assert controller.maybe_act(now=next_at - 0.1) is None
    action = controller.maybe_act(now=next_at + 0.01)
    assert action is not None
    assert window.calls and window.calls[0][0] == action.state
    assert controller.next_at > next_at


def test_micro_actions_stay_quiet_when_paused_or_busy() -> None:
    controller, window = _micro()
    controller.maybe_act(now=0.0)
    due = controller.next_at + 0.01
    assert controller.maybe_act(now=due, paused=True) is None
    assert controller.maybe_act(now=due, busy=True) is None
    assert window.calls == []
    assert controller.maybe_act(now=due) is not None


def test_micro_actions_prefer_quiet_ones_when_you_are_away() -> None:
    controller, window = _micro()
    controller.maybe_act(now=0.0)
    seen = set()
    now = controller.next_at
    for _ in range(40):
        action = controller.maybe_act(now=now + 0.01, idle_seconds=900.0)
        if action is not None:
            seen.add(action.key)
        now = controller.next_at
    assert seen
    assert seen <= {"look_around", "yawn", "glance"}


# ---------------------------------------------------------------- 观察窗


def test_snapshot_exposes_thinking_and_intents(tmp_path: Path) -> None:
    clock = FakeClock()
    signal = UserSignal(kind="coding", label="写代码", minutes=70.0, streak_minutes=70.0)
    built = boot_engine(
        tmp_path, clock, config=_thinking_config(care_min_minutes=45.0), user_signal=lambda: signal
    )
    engine = built.engine
    assert engine is not None
    engine.tick(world=make_world(clock))

    inspector = InspectorService(built.state, engine, clock=clock)
    snapshot = inspector.snapshot()
    assert snapshot.pending_decision is not None
    assert snapshot.pending_decision.planned_seconds > 0
    assert snapshot.pending_decision.components
    assert snapshot.user_signal is not None and snapshot.user_signal.kind == "coding"
    assert [item.kind for item in snapshot.intents] == ["check_user"]
    assert snapshot.intents[0].kind_label == "想去看看你"
