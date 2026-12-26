"""四个 Qt/qasync 冒烟脚本共用的引导、配置与事件循环驱动。

只服务于 ``tests/smoke_*_app.py`` 与合并入口 ``tests/process_acceptance.py``：
统一 offscreen 环境变量、SQLite 存储、状态服务、宠物窗口（含动画素材）、
长期记忆和 ``PetRuntime`` 的组装，并保留每个脚本原有的检查点、stdout 哨兵
和退出码语义。

这里**不**显示窗口、不启动心跳，也不做任何断言：窗口位置由调用方决定，
``run_loop`` 只负责把 ``runtime.run()`` 和调用方的 driver 协程跑起来。
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping

from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from project_pet.application.runtime import PetRuntime
from project_pet.autonomy.config import FAST_CONFIG, AutonomyConfig
from project_pet.autonomy.service import AutonomyService
from project_pet.environment.world import ScreenRect, WorldView
from project_pet.infrastructure.paths import default_pet_dir, user_data_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService

logger = logging.getLogger("project_pet.smoke_support")

CognitionFactory = Callable[..., object]
MemorySeed = Callable[[MemoryService], None]
MemoryEchoFactory = Callable[[], object]


@dataclass
class SmokeKit:
    """一次冒烟引导产出的对象集合；字段均为已创建但未启动的实例。"""

    app: QApplication
    store: SQLiteStateStore
    state: PetStateService
    window: PetWindow
    autonomy: AutonomyService | None
    runtime: PetRuntime
    data_dir: Path
    screenshots: Path | None = None
    memory: MemoryService | None = None
    cognition: object | None = None
    loop: QEventLoop | None = None


@dataclass
class LoopOutcome:
    """``run_loop`` 返回的任务句柄，供需要检查任务状态的脚本使用。"""

    runtime_task: asyncio.Task[None] | None = None
    driver_task: asyncio.Task[None] | None = None
    timed_out: bool = False


def fast_config(**overrides: Any) -> AutonomyConfig:
    """以 ``FAST_CONFIG`` 为基线，合并各脚本自己的秒级参数。

    每个冒烟脚本必须原样传入自己原来的时长，不要在这里统一成别的值。
    """

    return replace(FAST_CONFIG, **overrides)


def offscreen_env(
    data_dir: str | os.PathLike[str],
    screenshot_dir: str | os.PathLike[str] | None = None,
    *,
    screenshot_var: str = "OBSERVER_SMOKE_SCREENSHOT_DIR",
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """返回冒烟脚本需要的环境变量；由调用方更新进 ``os.environ``。

    变量名与各脚本现在使用的一致：``PROJECT_PET_DATA_DIR`` 决定
    ``user_data_dir()``，``*_SMOKE_SCREENSHOT_DIR`` 决定截图目录。
    """

    env = {
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PROJECT_PET_DATA_DIR": str(data_dir),
    }
    if screenshot_dir is not None:
        env[screenshot_var] = str(screenshot_dir)
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env


def smoke_data_dir(*, prefix: str = "pet-smoke-") -> Path:
    """冒烟脚本的数据目录：父测试用 ``PROJECT_PET_DATA_DIR`` 指定，直接运行时给临时目录。

    这样在没有任何环境变量时也不会写进真实的 ``LOCALAPPDATA/ProjectPet``。
    """

    raw = os.environ.get("PROJECT_PET_DATA_DIR")
    if raw:
        return Path(raw)
    return Path(tempfile.mkdtemp(prefix=prefix))


def make_world_probe_factory(
    *, cursor_x: int = 640, cursor_y: int = 280, local_hour: int = 12
) -> Callable[[PetWindow], Callable[[], WorldView]]:
    """桌面环境探针工厂：以窗口实时位置和脚本自己的光标/小时构造 WorldView。"""

    def build(window: PetWindow) -> Callable[[], WorldView]:
        def world_probe() -> WorldView:
            return WorldView(
                screen=ScreenRect(0, 0, 1000, 700),
                pet_x=window.x(),
                pet_y=window.y(),
                pet_width=window.width(),
                pet_height=window.height(),
                cursor_x=cursor_x,
                cursor_y=cursor_y,
                local_hour=local_hour,
            )

        return world_probe

    return build


def boot_smoke(
    *,
    config: AutonomyConfig | None = None,
    data_dir: str | os.PathLike[str] | None = None,
    memory_echo: MemoryEchoFactory | None = None,
    open_chat: bool = False,
    open_inspector: bool = False,
    open_changelog: bool = False,
    with_memory: bool = True,
    screenshots: str | os.PathLike[str] | None = None,
    runtime_kwargs: Mapping[str, Any] | None = None,
    world_probe: Callable[[], WorldView] | None = None,
    world_probe_factory: Callable[[PetWindow], Callable[[], WorldView]] | None = None,
    cognition_factory: CognitionFactory | None = None,
    seed_memory: MemorySeed | None = None,
    rng_seed: int = 20261215,
) -> SmokeKit:
    """组装 store/state/window/memory/autonomy/cognition/runtime，但不启动。

    ``config`` 为 ``None`` 时不创建自主引擎（旧的手动演化模式，qasync 冒烟）；
    ``cognition_factory`` 以关键字参数 ``autonomy``/``memory``/``store``/``state``
    调用，用于需要认知服务的对话冒烟；``seed_memory`` 在记忆服务建好后、
    自主引擎和运行时建好前执行，保持观察窗冒烟“先写入咖啡偏好”的顺序。
    """

    data_path = Path(data_dir) if data_dir is not None else user_data_dir()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ["PROJECT_PET_DATA_DIR"] = str(data_path)

    # 合并进程（tests/process_acceptance.py）会在同一个解释器里依次引导多个场景，
    # 而 Qt 每进程只允许一个 QApplication，所以已有实例时直接复用。
    app = QApplication.instance()
    if app is None:
        app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    store = SQLiteStateStore(data_path / "pet.db")
    state = PetStateService(store)
    initial = state.start()
    window.set_activity_state(initial.activity.value)
    memory = MemoryService(state, store.memory) if with_memory else None
    if memory is not None and seed_memory is not None:
        seed_memory(memory)

    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    autonomy: AutonomyService | None = None
    if config is not None:
        autonomy = AutonomyService(
            state,
            store,
            rng=random.Random(rng_seed),
            config=config,
            memory_echo=memory_echo,
        )

    cognition: object | None = None
    if cognition_factory is not None:
        if autonomy is None:
            raise ValueError("认知服务需要自主引擎，请同时传入 config")
        cognition = cognition_factory(
            autonomy=autonomy, memory=memory, store=store, state=state
        )

    options: dict[str, Any] = {
        "heartbeat_interval": 0.02,
        "heartbeat_log_every": 100_000,
        "save_every_ticks": 3,
    }
    if autonomy is not None:
        options.setdefault("motion_interval_ms", 10)
        options.setdefault("motion_speed_px_per_second", 900.0)
        if world_probe is None:
            if world_probe_factory is not None:
                world_probe = world_probe_factory(window)
            else:
                world_probe = make_world_probe_factory()(window)
    if runtime_kwargs:
        options.update(runtime_kwargs)

    runtime = PetRuntime(
        app,
        window,
        state,
        tray=None,
        autonomy=autonomy,
        memory=memory,
        cognition=cognition,
        world_probe=world_probe,
        open_inspector_on_start=open_inspector,
        open_changelog_on_start=open_changelog,
        open_chat_on_start=open_chat,
        **options,
    )

    return SmokeKit(
        app=app,
        store=store,
        state=state,
        window=window,
        autonomy=autonomy,
        runtime=runtime,
        data_dir=data_path,
        screenshots=Path(screenshots) if screenshots is not None else None,
        memory=memory,
        cognition=cognition,
        loop=loop,
    )


def run_loop(
    kit: SmokeKit,
    *,
    seconds: float = 30.0,
    driver: Callable[[], Any] | None = None,
    on_tick: Callable[[float], None] | None = None,
    failures: list[BaseException] | None = None,
    cleanup_timeout: float = 2.0,
    driver_name: str = "smoke-driver",
    tick_interval: float = 0.25,
) -> LoopOutcome:
    """用与四个脚本相同的方式驱动 QEventLoop。

    ``driver`` 是调用方原来的 driver 协程；它自己调用
    ``runtime.request_quit()`` 结束事件循环。``seconds`` 是进程内兜底超时：
    到点仍未退出就追加一条失败记录并请求退出（``seconds <= 0`` 表示不设兜底）。
    ``on_tick`` 可选，每 ``tick_interval`` 秒收到一次已运行秒数，仅用于诊断。
    """

    sink = failures if failures is not None else []
    loop = kit.loop
    if loop is None:
        loop = QEventLoop(kit.app)
        asyncio.set_event_loop(loop)
        kit.loop = loop

    started = loop.time()
    timed_out = False
    runtime_task: asyncio.Task[None] | None = None
    driver_task: asyncio.Task[None] | None = None
    timeout_handle: asyncio.TimerHandle | None = None
    tick_handle: asyncio.TimerHandle | None = None

    def _on_timeout() -> None:
        nonlocal timed_out
        if (
            runtime_task is not None
            and runtime_task.done()
            and (driver_task is None or driver_task.done())
        ):
            return
        timed_out = True
        sink.append(AssertionError(f"冒烟脚本超过 {seconds:g} 秒仍未结束"))
        kit.runtime.request_quit()

    def _tick() -> None:
        nonlocal tick_handle
        try:
            on_tick(loop.time() - started)
        except Exception:
            logger.exception("冒烟进度回调失败")
        if tick_handle is not None:
            tick_handle = loop.call_later(tick_interval, _tick)

    with loop:
        runtime_task = loop.create_task(kit.runtime.run(), name="pet-runtime")
        if driver is not None:
            driver_task = loop.create_task(driver(), name=driver_name)
        if seconds > 0:
            timeout_handle = loop.call_later(seconds, _on_timeout)
        if on_tick is not None:
            tick_handle = loop.call_later(tick_interval, _tick)
        loop.run_forever()
        if timeout_handle is not None:
            timeout_handle.cancel()
        if tick_handle is not None:
            tick_handle.cancel()
            tick_handle = None
        pending = [
            task
            for task in (runtime_task, driver_task)
            if task is not None and not task.done()
        ]
        if pending:
            try:
                loop.run_until_complete(
                    asyncio.wait_for(
                        asyncio.gather(*pending, return_exceptions=True),
                        timeout=cleanup_timeout,
                    )
                )
            except asyncio.TimeoutError:
                sink.append(AssertionError("退出清理超时"))

    return LoopOutcome(
        runtime_task=runtime_task, driver_task=driver_task, timed_out=timed_out
    )
