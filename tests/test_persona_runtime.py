from __future__ import annotations

import random
from pathlib import Path

from PySide6.QtWidgets import QApplication

from _helpers import FakeClock, boot_engine
from project_pet.application.companion import CompanionService
from project_pet.application.persona import PersonaService
from project_pet.application.runtime import PetRuntime
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow


def test_pet_menu_exposes_companion_actions_and_focus_toggle(pet_window: PetWindow) -> None:
    received: list[str] = []
    pet_window.companion_action_requested.connect(received.append)
    submenu = next(
        action.menu()
        for action in pet_window.context_menu.actions()
        if action.text() == "和它互动"
    )
    labels = [action.text() for action in submenu.actions() if action.text()]
    assert labels == [
        "夸夸它",
        "递一口小零食",
        "叫叫它的名字",
        "玩一局猜拳",
        "陪我专注 15 分钟",
        "陪我专注 25 分钟",
        "结束陪伴专注",
    ]
    next(action for action in submenu.actions() if action.text() == "夸夸它").trigger()
    assert received == ["praise"]
    stop = next(action for action in submenu.actions() if action.text() == "结束陪伴专注")
    assert not stop.isEnabled()
    pet_window.set_focus_active(True)
    assert stop.isEnabled()
    stop.trigger()
    assert received[-1] == "focus_stop"


def test_runtime_wires_quick_actions_focus_notes_rps_and_feedback(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    memory = MemoryService(state, store.memory, clock=clock)
    persona = PersonaService(state, None, path=tmp_path / "persona.json", clock=clock)
    companion = CompanionService(
        state,
        memory=memory,
        path=tmp_path / "companion.json",
        clock=clock,
        rng=random.Random(2),
    )
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=state.current.activity.value
    )
    window.show()
    runtime = PetRuntime(
        qapp,
        window,
        state,
        None,
        memory=memory,
        persona=persona,
        companion=companion,
        heartbeat_log_every=100,
        health_log_every=100,
    )
    try:
        runtime._on_companion_action("praise")
        runtime._on_companion_action("treat")
        runtime._on_companion_action("call_name")
        kinds = [
            entry.metadata.get("kind")
            for entry in state.recent_history(20)
            if entry.kind == "quick_interaction"
        ]
        assert set(kinds) == {"praise", "treat", "call_name"}

        runtime._on_companion_action("focus15")
        assert state.paused and companion.focus_active
        runtime._on_heartbeat_tick(1)
        assert state.paused and companion.focus_active
        clock.advance(900)
        runtime._on_heartbeat_tick(2)
        assert not state.paused and not companion.focus_active
        assert any(e.kind == "companion_focus_completed" for e in state.recent_history(30))

        assert runtime.leave_note("记得喝点水，别太累。")
        assert companion.pending_note == "记得喝点水，别太累。"
        clock.advance(6)
        runtime._on_heartbeat_tick(5)
        assert companion.pending_note is None
        assert any(e.kind == "note_read" for e in state.recent_history(30))
        assert store.memory.count_memories() == 1

        runtime._on_companion_action("rps")
        assert companion.snapshot(now=clock.now).rps_active
        runtime._on_bubble_action("rps_rock")
        assert not companion.snapshot(now=clock.now).rps_active
        assert any(e.kind == "rps_played" for e in state.recent_history(30))

        assert runtime.save_persona_card("你叫阿团，好奇又慢热。")
        assert persona.base_card() == ("你叫阿团，好奇又慢热。", True)
        assert runtime.submit_behavior_feedback("explore", "like")
        assert persona.snapshot(now=clock.now).trait_map["curiosity"].value > 50
        assert any(e.kind == "behavior_feedback" for e in state.recent_history(30))
        assert window.isVisible()
    finally:
        runtime.window_lifecycle.close_all()
        window.close()
        state.close()
