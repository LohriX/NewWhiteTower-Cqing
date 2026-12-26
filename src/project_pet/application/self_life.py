"""自我生活控制器：统一调度自我层心跳、日终反思、目标灵感与独处思考。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Any

from project_pet.domain.models import SelfDay
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)


class SelfLifeController:
    """把慢时间尺度的后台任务从运行时里抽出来；失败不影响本地自主循环。"""

    def __init__(
        self,
        *,
        state: PetStateService,
        selfhood: Any | None = None,
        reflection: Any | None = None,
        goal_ideas: Any | None = None,
        action_ideas: Any | None = None,
        solitude: Any | None = None,
        refresh_inspector: Callable[[], None],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if not isinstance(state, PetStateService):
            raise TypeError("state 必须是 PetStateService")
        if not callable(refresh_inspector):
            raise TypeError("refresh_inspector 必须可调用")
        self._state = state
        self.selfhood = selfhood
        self.reflection = reflection
        self.goal_ideas = goal_ideas
        self.action_ideas = action_ideas
        self.solitude = solitude
        self._refresh_inspector = refresh_inspector
        self._clock = clock
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._reflected_days: set[date] = set()
        self._shutdown = False

    @property
    def running_tasks(self) -> frozenset[asyncio.Task[Any]]:
        return frozenset(
            task for task in self._tasks.values() if not task.done()
        )

    def _now(self) -> datetime:
        value = self._clock()
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError("自我生活控制器的时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def _has_running(self, name: str) -> bool:
        task = self._tasks.get(name)
        return task is not None and not task.done()

    def tick(
        self,
        *,
        closed_day: SelfDay | None = None,
        autonomy_enabled: bool,
        paused: bool,
        finished: bool,
    ) -> None:
        """心跳入口；暂停时冻结情绪与后台模型任务，退出后不再安排新任务。"""

        if self._shutdown or finished or paused:
            return
        if self.selfhood is not None:
            try:
                self.selfhood.tick(self._now())
            except Exception:
                logger.exception("自我层心跳失败；本地自主循环继续")
        if closed_day is not None:
            self._maybe_reflect(closed_day)
        if autonomy_enabled:
            self._maybe_goal_ideas()
            self._maybe_action_ideas()
        self._maybe_solitude()

    def _schedule(
        self,
        name: str,
        coroutine: Any,
        *,
        refresh_if_truthy: bool,
    ) -> bool:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            close = getattr(coroutine, "close", None)
            if callable(close):
                close()
            return False
        task = loop.create_task(coroutine, name=f"pet-{name}")
        self._tasks[name] = task
        task.add_done_callback(
            lambda done, key=name, refresh=refresh_if_truthy: self._on_done(
                key, done, refresh=refresh
            )
        )
        return True

    def _on_done(
        self, name: str, task: asyncio.Task[Any], *, refresh: bool
    ) -> None:
        if self._tasks.get(name) is task:
            self._tasks.pop(name, None)
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            logger.warning("自我生活任务 %s 异常结束：%s", name, type(error).__name__)
            return
        if refresh and task.result():
            try:
                self._refresh_inspector()
            except Exception:
                logger.exception("刷新观察窗失败；后台结果仍已保存")

    def _maybe_reflect(self, day: SelfDay) -> None:
        service = self.reflection
        if (
            service is None
            or not bool(getattr(service, "enabled", False))
            or day.day in self._reflected_days
            or self._has_running("reflection")
        ):
            return
        self._reflected_days.add(day.day)
        if not self._schedule(
            "reflection", self._run_reflection(day), refresh_if_truthy=False
        ):
            self._reflected_days.discard(day.day)

    async def _run_reflection(self, day: SelfDay) -> None:
        service = self.reflection
        if service is None:
            return
        try:
            outcome = await service.reflect_day(day.day)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("反思任务出现未预期错误；本地自述保持不变")
            return
        if getattr(outcome, "changed", False):
            logger.info(
                "日终反思完成：自述已润色=%s，新增记忆 %d 条",
                getattr(outcome, "summary", None) is not None,
                len(getattr(outcome, "memories", ()) or ()),
            )
        try:
            self._refresh_inspector()
        except Exception:
            logger.exception("刷新观察窗失败；反思结果仍已保存")

    def _maybe_goal_ideas(self) -> None:
        service = self.goal_ideas
        if (
            service is None
            or not bool(getattr(service, "enabled", False))
            or self._has_running("goal_ideas")
        ):
            return
        try:
            if not service.claim_due():
                return
        except Exception:
            logger.exception("安排目标灵感任务失败；沿用本地目标模板")
            return
        if not self._schedule(
            "goal_ideas", service.propose(), refresh_if_truthy=True
        ):
            logger.info("没有运行中的事件循环，目标灵感本次不执行")

    def _maybe_solitude(self) -> None:
        service = self.solitude
        if (
            service is None
            or not bool(getattr(service, "enabled", False))
            or self._has_running("solitude")
        ):
            return
        try:
            if not service.claim_due():
                return
        except Exception:
            logger.exception("安排独处思考失败；本次跳过")
            return
        if not self._schedule(
            "solitude", service.propose(), refresh_if_truthy=True
        ):
            logger.info("没有运行中的事件循环，独处思考本次不执行")

    def _maybe_action_ideas(self) -> None:
        service = self.action_ideas
        if (
            service is None
            or not bool(getattr(service, "enabled", False))
            or self._has_running("action_ideas")
        ):
            return
        try:
            if not service.claim_due():
                return
        except Exception:
            logger.exception("安排行动念头任务失败；沿用本地候选")
            return
        if not self._schedule(
            "action_ideas", service.propose(), refresh_if_truthy=True
        ):
            logger.info("没有运行中的事件循环，行动念头本次不执行")

    async def shutdown(self) -> None:
        self._shutdown = True
        pending = [task for task in self._tasks.values() if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
