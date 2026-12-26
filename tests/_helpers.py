"""测试共享脚手架：假时钟、世界视图、状态库与自主引擎的启动和推进。

刻意不放进 conftest.py：这里提供的是可直接导入的构造工具，不是 pytest fixture，
避免与被自动注入的 fixture 语义混淆。
"""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from project_pet.autonomy.config import AutonomyConfig, FAST_CONFIG
from project_pet.autonomy.models import GoalWish
from project_pet.autonomy.service import AutonomyService
from project_pet.domain.models import Activity, InternalState, UserSignal
from project_pet.environment.world import ScreenRect, WorldView
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService

LOCAL_TZ = timezone(timedelta(hours=8))
START = datetime(2026, 12, 15, 12, 0, 0, tzinfo=LOCAL_TZ)


class FakeClock:
    """可手动推进的时钟；本身无参可调用，直接当服务的 clock 注入。"""

    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def make_world(
    clock: FakeClock,
    *,
    idle: float | None = None,
    kind: str | None = None,
    hour: int | None = None,
    cursor: bool = True,
    screen: tuple[int, int, int, int] = (0, 0, 1200, 800),
    pet: tuple[int, int] = (150, 120),
    size: tuple[int, int] = (160, 160),
    vision=None,
    pointer=None,
    foreground_rect: tuple[int, int, int, int] | None = None,
) -> WorldView:
    """构造一份桌面世界快照；hour 缺省时取时钟当前小时，cursor 控制指针是否可见。"""

    return WorldView(
        screen=ScreenRect(*screen),
        pet_x=pet[0],
        pet_y=pet[1],
        pet_width=size[0],
        pet_height=size[1],
        cursor_x=420 if cursor else None,
        cursor_y=310 if cursor else None,
        local_hour=clock.now.hour if hour is None else hour,
        idle_seconds=idle,
        foreground_kind=kind,
        vision=vision,
        pointer=pointer,
        foreground_rect=foreground_rect,
    )


class EngineBoot(NamedTuple):
    store: SQLiteStateStore
    state: PetStateService
    engine: AutonomyService | None


def boot_engine(
    tmp_path: Path,
    clock: FakeClock,
    *,
    rng_seed: int = 42,
    config: AutonomyConfig = FAST_CONFIG,
    initial: InternalState | None = None,
    with_autonomy: bool = True,
    user_signal: Callable[[], UserSignal | None] | None = None,
    wish_provider: Callable[[], GoalWish | None] | None = None,
) -> EngineBoot:
    """在 tmp_path/pet.db 上启动状态服务与自主引擎；with_autonomy=False 只启动状态。

    ``user_signal`` 用于注入"用户正在做什么"的读数，测试可以给一个固定值或可变容器。
    """

    store = SQLiteStateStore(tmp_path / "pet.db")
    if initial is not None:
        store.save_state(initial)
    state = PetStateService(store, clock=clock)
    state.start()
    engine: AutonomyService | None = None
    if with_autonomy:
        engine = AutonomyService(
            state,
            store,
            clock=clock,
            rng=random.Random(rng_seed),
            config=config,
            user_signal=user_signal,
            wish_provider=wish_provider,
        )
        engine.start()
    return EngineBoot(store, state, engine)


def tick_for(
    engine: AutonomyService,
    clock: FakeClock,
    seconds: int,
    *,
    world_factory: Callable[[FakeClock], WorldView] = make_world,
    paused: bool = False,
) -> list[Activity]:
    """按秒推进时钟并 tick，返回每拍的状态活动（调用方常忽略返回值）。"""

    activities: list[Activity] = []
    for _ in range(seconds):
        clock.advance(1)
        world = world_factory(clock)
        activities.append(engine.tick(world=world, paused=paused).activity)
    return activities
