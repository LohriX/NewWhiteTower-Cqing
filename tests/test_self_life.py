"""自我生活控制器：统一调度、暂停冻结、自主开关与退出清理。"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from _helpers import FakeClock, boot_engine

from PySide6.QtWidgets import QApplication

from project_pet.application.self_life import SelfLifeController
from project_pet.application.runtime import PetRuntime
from project_pet.domain.models import SelfDay
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.selfhood.service import SelfhoodService


class _FakeSelfhood:
    def __init__(self) -> None:
        self.ticks: list[object] = []

    def tick(self, now: object) -> None:
        self.ticks.append(now)


class _FakeReflection:
    enabled = True

    def __init__(self) -> None:
        self.days: list[date] = []

    async def reflect_day(self, day: date) -> object:
        self.days.append(day)
        await asyncio.sleep(0)
        return SimpleNamespace(changed=True, summary="润色", memories=("一条",))


class _FakeGoalIdeas:
    enabled = True

    def __init__(self) -> None:
        self.claims = 0
        self.proposals = 0

    def claim_due(self) -> bool:
        self.claims += 1
        return True

    async def propose(self) -> tuple[object, ...]:
        self.proposals += 1
        await asyncio.sleep(0)
        return (SimpleNamespace(title="一个小目标"),)


class _FakeSolitude:
    enabled = True

    def __init__(self) -> None:
        self.claims = 0
        self.proposals = 0

    def claim_due(self) -> bool:
        self.claims += 1
        return True

    async def propose(self) -> object:
        self.proposals += 1
        await asyncio.sleep(0)
        return SimpleNamespace(thought="安静地想了一会儿")


class _FakeActionIdeas:
    enabled = True

    def __init__(self) -> None:
        self.claims = 0
        self.proposals = 0

    def claim_due(self) -> bool:
        self.claims += 1
        return True

    async def propose(self) -> tuple[object, ...]:
        self.proposals += 1
        await asyncio.sleep(0)
        return (SimpleNamespace(label="看看屏幕右边的新动静"),)


def _day(clock: FakeClock) -> SelfDay:
    return SelfDay(
        day=clock.now.date(),
        summary="昨天过得安静。",
        mood="calm",
        created_at=clock.now,
    )


def test_self_life_controller_schedules_all_jobs_and_refreshes(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        selfhood = _FakeSelfhood()
        reflection = _FakeReflection()
        goals = _FakeGoalIdeas()
        action_ideas = _FakeActionIdeas()
        solitude = _FakeSolitude()
        refreshed: list[int] = []
        controller = SelfLifeController(
            state=built.state,
            selfhood=selfhood,
            reflection=reflection,
            goal_ideas=goals,
            action_ideas=action_ideas,
            solitude=solitude,
            refresh_inspector=lambda: refreshed.append(1),
            clock=clock,
        )

        async def scenario() -> None:
            controller.tick(
                closed_day=_day(clock),
                autonomy_enabled=True,
                paused=False,
                finished=False,
            )
            for _ in range(6):
                await asyncio.sleep(0)
            assert len(selfhood.ticks) == 1
            assert reflection.days == [clock.now.date()]
            assert goals.claims == 1 and goals.proposals == 1
            assert action_ideas.claims == 1 and action_ideas.proposals == 1
            assert solitude.claims == 1 and solitude.proposals == 1
            assert len(refreshed) == 4
            assert not controller.running_tasks
            await controller.shutdown()

        asyncio.run(scenario())
    finally:
        built.store.close()


def test_self_life_controller_freezes_when_paused_and_respects_autonomy(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        selfhood = _FakeSelfhood()
        reflection = _FakeReflection()
        goals = _FakeGoalIdeas()
        solitude = _FakeSolitude()
        controller = SelfLifeController(
            state=built.state,
            selfhood=selfhood,
            reflection=reflection,
            goal_ideas=goals,
            solitude=solitude,
            refresh_inspector=lambda: None,
            clock=clock,
        )

        async def scenario() -> None:
            controller.tick(
                closed_day=_day(clock),
                autonomy_enabled=True,
                paused=True,
                finished=False,
            )
            controller.tick(
                closed_day=_day(clock),
                autonomy_enabled=True,
                paused=False,
                finished=True,
            )
            assert not selfhood.ticks
            assert not reflection.days and goals.claims == 0 and solitude.claims == 0

            controller.tick(
                closed_day=None,
                autonomy_enabled=False,
                paused=False,
                finished=False,
            )
            for _ in range(4):
                await asyncio.sleep(0)
            assert len(selfhood.ticks) == 1
            assert goals.claims == 0 and goals.proposals == 0
            assert solitude.claims == 1 and solitude.proposals == 1
            await controller.shutdown()

        asyncio.run(scenario())
    finally:
        built.store.close()


def test_self_life_controller_shutdown_cancels_running_tasks(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        class _SlowSolitude(_FakeSolitude):
            async def propose(self) -> object:
                started.set()
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
                return SimpleNamespace(thought="不会到这里")

        controller = SelfLifeController(
            state=built.state,
            solitude=_SlowSolitude(),
            refresh_inspector=lambda: None,
            clock=clock,
        )

        async def scenario() -> None:
            controller.tick(
                closed_day=None,
                autonomy_enabled=False,
                paused=False,
                finished=False,
            )
            await started.wait()
            assert controller.running_tasks
            await controller.shutdown()
            assert cancelled.is_set()
            assert not controller.running_tasks

        asyncio.run(scenario())
    finally:
        built.store.close()


def test_runtime_wires_selfhood_into_inspector_self_model_and_mood(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    selfhood = SelfhoodService(
        store.selfhood,
        state,
        clock=clock,
        seed_projects=True,
    )
    selfhood.start()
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
        wish_store=store,
        selfhood=selfhood,
        heartbeat_log_every=100,
        health_log_every=100,
    )
    try:
        assert runtime.selfhood is selfhood
        assert runtime.self_life.selfhood is selfhood
        snapshot = runtime._inspector_snapshot()
        assert snapshot.life_context is not None
        assert snapshot.life_context.active_project is not None
        assert "长期项目" in runtime.self_model.prompt_block()
        assert runtime.web_mood._affect_provider() == selfhood.affect
        clock.advance(600)
        runtime.self_life.tick(
            closed_day=None,
            autonomy_enabled=False,
            paused=False,
            finished=False,
        )
        assert selfhood.affect.updated_at == clock.now
    finally:
        runtime.motion.stop()
        window.close()
        store.close()
