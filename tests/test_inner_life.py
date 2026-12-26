"""内心生活：事实驱动的自我独白、限流，以及它与自我连续性/运行时的接线。"""

from __future__ import annotations

import random
import time
from datetime import timedelta
from pathlib import Path

from PySide6.QtWidgets import QApplication

from _helpers import START, FakeClock, boot_engine, make_world

from project_pet.application.inner_life import (
    THOUGHT_RULES,
    InnerLifeService,
    Thought,
    ThoughtTone,
)
from project_pet.application.runtime import PetRuntime
from project_pet.application.self_model import SelfModelService
from project_pet.application.user_portrait import UserPortrait
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.lines import INNER_LINES, SOCIAL_BID_ACTIONS
from project_pet.presentation.pet_window import PetWindow
from project_pet.infrastructure.paths import default_pet_dir


def _service(
    boot,
    clock: FakeClock,
    *,
    initial_delay_seconds: float = 0.0,
    min_gap_seconds: float = 60.0,
    max_gap_seconds: float = 60.0,
    hourly_limit: int = 3,
    daily_limit: int = 8,
    portrait_provider=None,
    on_question=None,
) -> InnerLifeService:
    return InnerLifeService(
        boot.state,
        boot.engine,
        user_activity_provider=lambda: None,
        rng=random.Random(7),
        clock=clock,
        initial_delay_seconds=initial_delay_seconds,
        min_gap_seconds=min_gap_seconds,
        max_gap_seconds=max_gap_seconds,
        hourly_limit=hourly_limit,
        daily_limit=daily_limit,
        portrait_provider=portrait_provider,
        on_question=on_question,
    )


def _scene(service: InnerLifeService, boot, clock: FakeClock, world=None):
    events = tuple(boot.state.recent_history(400))
    history = service._build_history(events, clock.now)
    return service._scene(clock.now, world, history)


def _rule(key: str):
    return next(rule for rule in THOUGHT_RULES if rule.key == key)


def test_tired_and_lonely_rules_follow_real_state(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    service = _service(boot, clock)
    world = make_world(clock)

    boot.state.apply_experience(energy_delta=-55.0, social_delta=30.0, curiosity_delta=-40.0)
    scene = _scene(service, boot, clock, world)
    assert scene.state.energy < 32.0
    tired = _rule("tired").build(scene, random.Random(0))
    assert tired in INNER_LINES["tired"]
    lonely = _rule("lonely").build(scene, random.Random(0))
    assert lonely in INNER_LINES["lonely"]
    boot.store.close()


def test_repetition_rule_mentions_the_behavior_and_count(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    service = _service(boot, clock)
    for _ in range(4):
        boot.state.record_event(
            "behavior_completed",
            "完成行为：观察四周",
            {"behavior": "observe", "label": "观察四周", "reason": "看看周围"},
        )
    scene = _scene(service, boot, clock)
    assert scene.behaviors_today[0][2] == 4
    text = _rule("repetition").build(scene, random.Random(0))
    assert text is not None
    assert "观察四周" in text and "4" in text
    boot.store.close()


def test_absence_and_unanswered_bid_need_real_evidence(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    service = _service(boot, clock)
    present = make_world(clock, idle=5.0)
    away = make_world(clock, idle=30 * 60.0)

    assert _rule("absence").build(_scene(service, boot, clock, present), random.Random(0)) is None
    absent = _rule("absence").build(_scene(service, boot, clock, away), random.Random(0))
    assert absent is not None

    # 主动邀请之后没有任何回应，才算"你还没回"。
    boot.state.record_event(
        "social_bid", "主动向用户发出了邀请：你现在忙吗？", {"text": "你现在忙吗？"}
    )
    clock.advance(20 * 60)
    scene = _scene(service, boot, clock, present)
    assert scene.unanswered_bid_minutes is not None
    assert _rule("unanswered_bid").build(scene, random.Random(0)) in INNER_LINES["unanswered_bid"]

    boot.state.record_event("bubble_action", "用户回应了气泡按钮：ack", {"key": "ack"})
    scene = _scene(service, boot, clock, present)
    assert scene.unanswered_bid_minutes is None
    boot.store.close()


def test_chat_echo_quotes_the_users_recent_line(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    service = InnerLifeService(
        boot.state,
        None,
        clock=clock,
        rng=random.Random(3),
        initial_delay_seconds=0.0,
        recent_user_message_provider=lambda: "我在改一个很难的 bug。",
    )
    scene = _scene(service, boot, clock)
    text = _rule("chat_echo").build(scene, random.Random(0))
    assert text is not None and "改一个很难的 bug" in text

    short = InnerLifeService(
        boot.state,
        None,
        clock=clock,
        initial_delay_seconds=0.0,
        recent_user_message_provider=lambda: "嗯",
    )
    assert _rule("chat_echo").build(_scene(short, boot, clock), random.Random(0)) is None
    boot.store.close()


def test_rate_limit_persists_across_restart(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.apply_experience(energy_delta=-55.0)
    world = make_world(clock)
    service = _service(boot, clock, hourly_limit=2, daily_limit=2)

    first = service.propose(world=world)
    assert first is not None
    service.mark(first)
    assert service.thoughts_today == 1
    assert service.propose(world=world) is None

    clock.advance(61)
    second = service.propose(world=world)
    assert second is not None
    service.mark(second)
    clock.advance(61)
    assert service.propose(world=world) is None

    restarted = _service(boot, clock, hourly_limit=2, daily_limit=2)
    assert restarted.propose(world=world) is None
    assert any(
        entry.kind == "inner_thought" for entry in boot.state.recent_history(20)
    )
    boot.store.close()


def test_paused_hidden_dragging_and_quiet_suppress(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.apply_experience(energy_delta=-55.0)
    service = _service(boot, clock)
    world = make_world(clock)

    assert service.propose(world=world, paused=True) is None
    assert service.propose(world=world, visible=False) is None
    assert service.propose(world=world, dragging=True) is None
    assert service.propose(world=world, quiet=True) is None
    assert service.propose(world=world) is not None
    boot.store.close()


def test_self_model_carries_the_last_inner_thought(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.record_event(
        "inner_thought",
        "心里想：手头没什么事，就这么待着。",
        {"text": "手头没什么事，就这么待着。", "tone": "self_check", "rule": "idle"},
    )
    model = SelfModelService(boot.state, None, clock=lambda: clock.now)
    snapshot = model.snapshot(now=START)
    assert snapshot.thought == "手头没什么事，就这么待着。"
    assert "我刚在心里想：手头没什么事" in snapshot.prompt_block()
    assert any(line.startswith("心里：") for line in snapshot.detail_lines())

    stale = model.snapshot(now=START + timedelta(hours=4))
    assert stale.thought is None
    boot.store.close()


def test_runtime_speaks_a_thought_and_remembers_it(
    tmp_path: Path, qapp: QApplication
) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    boot.state.apply_experience(energy_delta=-55.0)
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    inner = _service(boot, clock, min_gap_seconds=60.0, max_gap_seconds=60.0)
    runtime = PetRuntime(qapp, window, boot.state, None, inner_life=inner)
    try:
        runtime._last_speak_at = 0.0
        assert runtime._maybe_murmur(make_world(clock)) is True
        spoken = window.bubble.text
        assert spoken
        recorded = [
            entry for entry in boot.state.recent_history(20) if entry.kind == "inner_thought"
        ]
        assert recorded and recorded[0].metadata["text"] == spoken

        # 说了"等会儿"之后，心里的话也不再往外冒。
        runtime.interaction._quiet_until = time.monotonic() + 300.0
        assert runtime._maybe_murmur(make_world(clock)) is False
    finally:
        window.close()
        boot.store.close()


def test_thought_validates_its_inputs() -> None:
    thought = Thought(text="嗯。", tone=ThoughtTone.MURMUR, rule="idle")
    assert thought.seconds > 0
    assert thought.actions == ()
    with_actions = Thought(
        text="有点想找人说句话。",
        tone=ThoughtTone.MURMUR,
        rule="lonely",
        actions=SOCIAL_BID_ACTIONS,
    )
    assert with_actions.actions[0] == ("talk", "聊两句")
    try:
        Thought(text="", tone=ThoughtTone.MURMUR, rule="idle")
    except ValueError:
        pass
    else:  # pragma: no cover - 只为把断言写清楚
        raise AssertionError("空念头应当被拒绝")


def test_runtime_passes_reply_buttons_through(tmp_path: Path, qapp: QApplication) -> None:
    """有些念头带"聊两句/有点忙"按钮，用户不用开聊天窗就能接话。"""

    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()

    class _Stub:
        def __init__(self) -> None:
            self.marked = False
            self._thought = Thought(
                text="有点想找人说句话。",
                tone=ThoughtTone.MURMUR,
                rule="lonely",
                actions=SOCIAL_BID_ACTIONS,
            )

        def propose(self, **_kwargs):
            return self._thought

        def mark(self, thought: Thought, **_kwargs) -> None:
            assert thought is self._thought
            self.marked = True

    stub = _Stub()
    runtime = PetRuntime(qapp, window, boot.state, None, inner_life=stub)  # type: ignore[arg-type]
    try:
        runtime._last_speak_at = 0.0
        assert runtime._maybe_murmur(make_world(clock)) is True
        assert window.bubble.actions == SOCIAL_BID_ACTIONS
        assert stub.marked is True
    finally:
        window.close()


def test_portrait_rules_ask_from_observation(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    portrait = UserPortrait(
        captured_at=clock.now,
        top_app="VS Code",
        top_app_minutes=180.0,
        late_night_days=3,
        frequent_topic="pet.py",
        frequent_topic_count=3,
        last_answer="做桌宠",
        last_answer_at=clock.now - timedelta(hours=1),
    )
    service = _service(boot, clock, portrait_provider=lambda: portrait)
    try:
        scene = _scene(service, boot, clock, make_world(clock))
        assert "VS Code" in (_rule("ask_top_app").build(scene, random.Random(0)) or "")
        assert "很晚" in (_rule("ask_late_night").build(scene, random.Random(0)) or "")
        assert "pet.py" in (_rule("ask_topic").build(scene, random.Random(0)) or "")
        assert "做桌宠" in (_rule("recall_answer").build(scene, random.Random(0)) or "")
        # 问过两次的切口不再提；画像不完整时其余规则静默。
        exhausted = UserPortrait(
            captured_at=clock.now,
            top_app="VS Code",
            top_app_minutes=180.0,
            late_night_days=3,
            frequent_topic="pet.py",
            frequent_topic_count=3,
            asked_counts=(("top_app", 2), ("late_night", 2), ("topic:pet.py", 2)),
        )
        quiet = _service(boot, clock, portrait_provider=lambda: exhausted)
        quiet_scene = _scene(quiet, boot, clock, make_world(clock))
        assert _rule("ask_top_app").build(quiet_scene, random.Random(0)) is None
        assert _rule("ask_late_night").build(quiet_scene, random.Random(0)) is None
        assert _rule("ask_topic").build(quiet_scene, random.Random(0)) is None
    finally:
        boot.store.close()


def test_mark_reports_question_to_background_observer(tmp_path: Path) -> None:
    clock = FakeClock()
    boot = boot_engine(tmp_path, clock, with_autonomy=False)
    seen: list[tuple[str, str]] = []
    service = _service(
        boot,
        clock,
        on_question=lambda text, key: seen.append((text, key)),
    )
    thought = Thought(
        text="你最近总在 VS Code 里忙？",
        tone=ThoughtTone.NOTICE,
        rule="ask_top_app",
        question_key="top_app",
    )
    try:
        service.mark(thought, now=clock.now)
        assert seen == [(thought.text, "top_app")]
        kinds = [entry.kind for entry in boot.state.recent_history(20)]
        assert "inner_thought" in kinds
    finally:
        boot.store.close()
        boot.store.close()
