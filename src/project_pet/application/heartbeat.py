"""不依赖界面的异步心跳，用来验证 asyncio 与 Qt 共用事件循环。"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable


class AsyncHeartbeat:
    """按固定间隔触发运行时回调，直到被显式停止。

    它只提供稳定的异步节拍；是否行动以及选择什么行为由 AutonomyService 决定。
    """

    def __init__(
        self,
        interval: float,
        on_tick: Callable[[int], None] | None = None,
    ) -> None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("心跳间隔必须是大于 0 的有限秒数")
        self._interval = float(interval)
        self._on_tick = on_tick
        self._stop_requested = False
        self._tick_count = 0
        self._task: asyncio.Task[None] | None = None

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def run(self) -> None:
        if self._task is not None:
            raise RuntimeError("同一个心跳任务不能重复启动")
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("心跳必须在 asyncio 任务中运行")
        self._task = task
        try:
            while not self._stop_requested:
                self._tick_count += 1
                if self._on_tick is not None:
                    self._on_tick(self._tick_count)
                await asyncio.sleep(self._interval)
        finally:
            self._stop_requested = True
            if self._task is task:
                self._task = None

    async def stop(self) -> None:
        """请求停止并等待任务真正结束；重复调用是安全的。"""

        self._stop_requested = True
        task = self._task
        if task is None or task is asyncio.current_task() or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
