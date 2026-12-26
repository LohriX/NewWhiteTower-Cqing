"""把自主上网任务从运行时里拆出来：只调度、限并发、取消，不改状态机。

订阅阅读和固定搜索是两条独立配额线；每类同时最多一个任务。任务失败不会
触及本地自主循环或界面，只写活动日志并在下一次到期时再试。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class _ReadingLike(Protocol):
    @property
    def spoken_line(self) -> str: ...


class _ScheduledService(Protocol):
    @property
    def enabled(self) -> bool: ...

    def due(self) -> bool: ...


class _ReadingService(_ScheduledService, Protocol):
    async def maybe_browse(self) -> _ReadingLike | None: ...


class _SearchService(_ScheduledService, Protocol):
    async def maybe_search(self) -> _ReadingLike | None: ...


@dataclass(frozen=True)
class _Job:
    key: str
    label: str
    service: Any
    method: str
    task_name: str


class WebAutonomyScheduler:
    """心跳调用 ``tick()``；异步作业只负责一次阅读/搜索并回报。"""

    def __init__(
        self,
        *,
        reading: _ReadingService | None = None,
        search: _SearchService | None = None,
        is_active: Callable[[], bool],
        speak: Callable[..., Any],
        refresh: Callable[[], None],
        on_spoken: Callable[[Any], None] | None = None,
        mood_gate: Callable[[str], bool] | None = None,
    ) -> None:
        self._is_active = is_active
        self._speak = speak
        self._refresh = refresh
        self._on_spoken = on_spoken
        self._mood_gate = mood_gate
        self._jobs: tuple[_Job, ...] = tuple(
            job
            for job in (
                _Job("reading", "订阅阅读", reading, "maybe_browse", "pet-web-reading"),
                _Job("search", "固定搜索", search, "maybe_search", "pet-web-search"),
            )
            if job.service is not None
        )
        self._tasks: dict[str, set[asyncio.Task[object]]] = {
            job.key: set() for job in self._jobs
        }

    @property
    def reading_tasks(self) -> frozenset[asyncio.Task[object]]:
        return frozenset(self._tasks.get("reading", set()))

    @property
    def search_tasks(self) -> frozenset[asyncio.Task[object]]:
        return frozenset(self._tasks.get("search", set()))

    @property
    def search_available(self) -> bool:
        """内置搜索是否启用且今天还有额度；不检查普通冷却。"""

        job = next((item for item in self._jobs if item.key == "search"), None)
        if job is None or not bool(getattr(job.service, "enabled", False)):
            return False
        try:
            checker = getattr(job.service, "can_search_now", None)
            if callable(checker):
                return bool(checker())
            return bool(job.service.due())
        except Exception:
            logger.exception("检查自主搜索可用性失败；本次按不可用处理")
            return False

    def request_search(self) -> bool:
        """由宠物主动选择的“上网查资料”触发一次搜索；不绕过每日上限。"""

        if not self._is_active() or not self.search_available:
            return False
        job = next((item for item in self._jobs if item.key == "search"), None)
        if job is None:
            return False
        tasks = self._tasks["search"]
        if any(not task.done() for task in tasks):
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        task = loop.create_task(self._run(job, force=True), name=job.task_name)
        tasks.add(task)
        task.add_done_callback(lambda done: self._on_done("search", done))
        return True

    def tick(self) -> None:
        """在心跳中调用；没有运行中的事件循环或未到期时不安排任务。"""

        if not self._is_active():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        for job in self._jobs:
            tasks = self._tasks[job.key]
            if any(not task.done() for task in tasks):
                continue
            try:
                if not bool(getattr(job.service, "enabled", False)) or not job.service.due():
                    continue
                if self._mood_gate is not None and not self._mood_gate(job.key):
                    continue
                task = loop.create_task(self._run(job), name=job.task_name)
            except Exception:
                logger.exception("安排自主%s任务失败；本地活动保持不变", job.label)
                continue
            tasks.add(task)
            task.add_done_callback(lambda done, key=job.key: self._on_done(key, done))

    def _on_done(self, key: str, task: asyncio.Task[object]) -> None:
        self._tasks[key].discard(task)
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            logger.warning("自主上网任务异常结束：%s", type(error).__name__)

    async def _run(self, job: _Job, *, force: bool = False) -> None:
        try:
            if force and job.key == "search":
                reading = await job.service.maybe_search(force=True)
            else:
                reading = await getattr(job.service, job.method)()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("自主%s任务出现未预期错误；本地活动保持不变", job.label)
            return
        if reading is None or not self._is_active():
            return
        try:
            shown = bool(self._speak(reading.spoken_line, force=False, seconds=6.5))
        except Exception:
            logger.exception("自主%s结果播报失败；不影响本地活动", job.label)
            return
        if shown and self._on_spoken is not None:
            try:
                self._on_spoken(reading)
            except Exception:
                logger.exception("记录%s结果已展示失败；不影响本地活动", job.label)
        self._refresh()

    async def shutdown(self) -> None:
        pending = [task for tasks in self._tasks.values() for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for tasks in self._tasks.values():
            tasks.clear()
