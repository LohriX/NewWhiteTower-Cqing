"""运行时接线：自主行为完成、上网见闻与观察窗快照都会经过生活工坊。"""

from __future__ import annotations

import random
from pathlib import Path
from types import SimpleNamespace

from _helpers import FakeClock, boot_engine

from PySide6.QtWidgets import QApplication

from project_pet.application.runtime import PetRuntime
from project_pet.application.workshop import WorkshopService
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.observer_window import TAB_WORKSHOP
from project_pet.presentation.pet_window import PetWindow


class _FakeAutonomy:
    def __init__(self, outcome: dict[str, object]) -> None:
        self.last_outcome = outcome
        self.active = None


def test_runtime_runs_workshop_on_behavior_completion_and_web_reading(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    memory = MemoryService(state, store.memory, clock=clock)
    workshop = WorkshopService(
        store.workshop,
        state,
        memory=memory,
        clock=clock,
        rng=random.Random(12),
    )
    workshop.start()
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir),
        asset_dir,
        initial_state=state.current.activity.value,
    )
    runtime = PetRuntime(
        qapp,
        window,
        state,
        None,
        memory=memory,
        workshop=workshop,
        heartbeat_log_every=100,
        health_log_every=100,
    )
    try:
        assert runtime.workshop is workshop
        assert runtime.inspector._workshop is workshop

        # 走真实的 _watch_activity_lines 钩子，而不是只测服务本身。
        runtime.autonomy = _FakeAutonomy(
            {
                "behavior": "create",
                "misstep": False,
                "goal_completed": False,
                "goal_abandoned": False,
            }
        )
        runtime._autonomy_enabled = True
        runtime._watch_activity_lines()
        first = workshop.snapshot()
        assert first.total_activities == 1
        assert first.total_artifacts == 1
        assert first.artifacts[0].in_room is True
        assert any(entry.kind == "workshop_activity" for entry in state.recent_history(30))

        # 用户点气泡上的“看作品”时，直接打开观察窗的生活工坊页签。
        runtime._on_bubble_action("works")
        inspector = runtime.window_lifecycle._inspector_window
        assert inspector is not None
        assert inspector.tabs.currentIndex() == TAB_WORKSHOP
        inspector.close()

        # 没做成的行为也要留下记录，但不能凭空生成作品。
        runtime.autonomy = _FakeAutonomy(
            {
                "behavior": "play",
                "misstep": True,
                "goal_completed": False,
                "goal_abandoned": False,
            }
        )
        runtime._watch_activity_lines()
        second = workshop.snapshot()
        assert second.total_activities == 2
        assert second.total_artifacts == 1
        assert second.activities[0].success is False

        # 非工坊行为不产生工坊活动。
        runtime.autonomy = _FakeAutonomy(
            {
                "behavior": "observe",
                "misstep": False,
                "goal_completed": False,
                "goal_abandoned": False,
            }
        )
        runtime._watch_activity_lines()
        assert workshop.snapshot().total_activities == 2

        # 只有气泡真的展示了，才把上网见闻记进兴趣线索。
        runtime._on_web_spoken(
            SimpleNamespace(
                impression_id=0,
                headline="深海热泉里发现新的管虫群落",
                summary="研究人员在热泉附近看到成片的管虫。",
                topic="自然",
                query="",
                source="测试源",
            )
        )
        matched = next(
            thread
            for thread in workshop.snapshot().threads
            if thread.title == "深海热泉"
        )
        assert any("在网上看到" in note for note in matched.notes)

        snapshot = runtime._inspector_snapshot()
        assert snapshot.workshop is not None
        assert snapshot.workshop.total_activities == 2
        assert snapshot.workshop.total_artifacts == 1
        assert snapshot.workshop.room_items
    finally:
        runtime.motion.stop()
        window.close()
        state.close()
