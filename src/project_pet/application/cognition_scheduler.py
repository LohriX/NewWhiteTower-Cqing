"""认知层调度：聊天轮次、主动交流、预算本地模式与后台任务生命周期。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from project_pet.application.chat import ChatSnapshot, build_chat_snapshot
from project_pet.cognition.config import PROACTIVE_CHECK_EVERY_TICKS
from project_pet.cognition.service import CognitionService
from project_pet.state.service import PetStateService

# 沿用运行时的日志通道：日志文件格式（tools/soak_watch.py 的正则）保持不变。
logger = logging.getLogger("project_pet.application.runtime")


class CognitionScheduler:
    """决定"什么时候找模型说话"，并把结果交回运行时呈现。

    它持有后台任务集合、主动交流节流、聊天提示文案和预算本地模式标记；
    不直接操作窗口或托盘：聊天窗/观察窗刷新、未读角标、状态文案都通过注入的
    回调完成。进入或离开本地模式时只回调一次 ``on_mode_changed``。
    """

    def __init__(
        self,
        cognition: CognitionService | None,
        state: PetStateService,
        *,
        on_chat_changed: Callable[[], None],
        on_chat_state_changed: Callable[[], None],
        on_mode_changed: Callable[[], None],
        on_proactive_delivered: Callable[[], None],
        on_chat_turn_delivered: Callable[[], None],
        is_finished: Callable[[], bool],
        on_user_message: Callable[[str], object] | None = None,
    ) -> None:
        self.cognition = cognition
        self._state = state
        self._on_chat_changed = on_chat_changed
        self._on_chat_state_changed = on_chat_state_changed
        self._on_mode_changed = on_mode_changed
        self._on_proactive_delivered = on_proactive_delivered
        self._on_chat_turn_delivered = on_chat_turn_delivered
        self._is_finished = is_finished
        self._on_user_message = on_user_message
        self._tasks: set[asyncio.Task[object]] = set()
        self._proactive_every_ticks = PROACTIVE_CHECK_EVERY_TICKS
        self._chat_busy = False
        self._chat_notice = ""
        self._local_mode = self._safe_budget_local_active(cognition)

    @property
    def chat_busy(self) -> bool:
        return self._chat_busy

    @property
    def chat_notice(self) -> str:
        return self._chat_notice

    @property
    def local_mode(self) -> bool:
        """预算耗尽后自动进入的本地模式（次日预算恢复会自动退出）。"""

        return self._local_mode

    @property
    def proactive_every_ticks(self) -> int:
        return self._proactive_every_ticks

    def chat_snapshot(self) -> ChatSnapshot:
        """聊天窗的只读快照；由运行时在刷新窗口时调用。"""

        return build_chat_snapshot(
            self.cognition,
            busy=self._chat_busy,
            notice=self._chat_notice,
        )

    def send_chat_message(self, text: str) -> None:
        """聊天窗口的同步入口：立即返回，把网络请求放进可取消的后台任务。"""

        if not isinstance(text, str):
            return
        cleaned = text.strip()
        if not cleaned:
            return
        if len(cleaned) > 1200:
            self._chat_notice = "单条消息不能超过 1200 个字符。"
            self._on_chat_changed()
            return
        # 先记下"用户说了什么"：即使模型未配置或预算用完，后台观察也能对上回答。
        if self._on_user_message is not None:
            try:
                self._on_user_message(cleaned)
            except Exception:
                logger.exception("记录用户消息失败；不影响聊天流程")
        if self.cognition is None:
            self._chat_notice = "未配置认知模型；桌宠仍会在本地自主生活。"
            self._on_chat_changed()
            return
        if self.sync_mode():
            self._chat_notice = (
                "今日模型预算已用完，已自动切换到本地模式；"
                "桌宠会在本地继续生活，次日自动恢复。"
            )
            self._on_chat_changed()
            return
        if self._chat_busy:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("当前没有运行中的事件循环，忽略聊天请求")
            return
        self._chat_busy = True
        self._chat_notice = ""
        self._on_chat_changed()
        service = self.cognition
        self._schedule(self._run_chat_turn(cleaned, service), "pet-chat-turn")

    async def _run_chat_turn(self, text: str, service: CognitionService) -> None:
        delivered = False
        try:
            result = await service.send_chat_message(text)
            delivered = True
            self.sync_mode()
            if result.error_code == "budget_exceeded":
                self._chat_notice = (
                    "今日模型预算已用完，已自动切换到本地模式；"
                    "桌宠会在本地继续生活，次日自动恢复。"
                    if self._local_mode
                    else "今日模型预算已用完，本次调用已在本地降级。"
                )
            elif result.error_code is not None:
                self._chat_notice = ""
            else:
                self._chat_notice = ""
            if result.error_code is None and self._local_mode:
                self._chat_notice = (
                    self._chat_notice
                    + " 今日模型预算已用完，已自动切换到本地模式。"
                ).strip()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("聊天后台任务出现未预期异常；本地自主循环不受影响")
            self._chat_notice = "对话暂时不可用，本地自主活动不受影响。"
        finally:
            self._chat_busy = False
            self.sync_mode()
            if delivered:
                self._on_chat_turn_delivered()
            self._on_chat_state_changed()

    def mute_proactive(self) -> None:
        """聊天窗的"暂停主动交流"入口；静音时长由认知服务负责。"""

        if self.cognition is None:
            return
        try:
            until = self.cognition.mute_proactive()
        except Exception:
            logger.exception("设置主动交流静音失败")
            self._chat_notice = "这次没能设置静音，请稍后再试。"
        else:
            self._chat_notice = (
                f"主动交流已暂停至 {until.astimezone().strftime('%m-%d %H:%M')}；你仍然可以主动找它聊天。"
            )
        self._on_chat_changed()

    def note_bubble_action(self, key: str) -> bool:
        """用户点了气泡按钮：同步到认知层，避免“已经回应却被算作忽略”。"""

        if self.cognition is None:
            return False
        try:
            return bool(self.cognition.note_bubble_action(key))
        except Exception:
            logger.exception("记录气泡回应失败；不影响本地互动")
            return False

    def sync_mode(self) -> bool:
        """预算触发自动本地模式或次日恢复时，只记录一次状态转换。"""

        local = self._safe_budget_local_active(self.cognition)
        if local == self._local_mode:
            return local
        self._local_mode = local
        if local:
            message = (
                "今日模型预算已用完，认知层已自动切换到本地模式；"
                "桌宠会在本地继续生活，次日自动恢复。"
            )
            logger.warning("每日模型预算已用完，认知层自动切换到本地运行")
            self._chat_notice = message
            if self._state.is_started:
                try:
                    self._state.record_event(
                        "cognition_local_fallback",
                        "每日模型预算已用完，认知层自动切换到本地运行",
                        {"mode": "local", "reason": "budget_exhausted"},
                    )
                except Exception:
                    logger.exception("记录认知本地降级事件失败")
        else:
            logger.info("预算护栏恢复可用，认知层自动恢复云端状态")
            if self._chat_notice.startswith("今日模型预算已用完"):
                self._chat_notice = ""
        self._on_mode_changed()
        return local

    def maybe_schedule(self, count: int) -> None:
        """按拍数节流安排主动交流；本地模式、暂停、退出时保持安静。"""

        if (
            self.cognition is None
            or self._is_finished()
            or self._state.paused
            or not self._state.is_started
        ):
            return
        if self.sync_mode():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if (
            count % self._proactive_every_ticks == 0
            and not self._task_running("pet-proactive")
        ):
            self._schedule(self._run_proactive(self.cognition), "pet-proactive")

    async def _run_proactive(self, service: CognitionService) -> None:
        try:
            message = await service.maybe_proactive()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("主动交流后台任务异常；本次保持安静")
            return
        self.sync_mode()
        if message is None:
            return
        self._on_proactive_delivered()

    async def shutdown(self) -> None:
        """退出时取消并等待所有后台认知任务。

        顺序与拆分前 ``run()`` 的清理一致：先快照当前任务，取消还没完成的，
        再统一 ``gather`` 等它们结束。
        """

        pending = list(self._tasks)
        for task in pending:
            if not task.done():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _schedule(self, coroutine, name: str) -> None:
        task = asyncio.create_task(coroutine, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._on_task_done)

    def _on_task_done(self, task: asyncio.Task[object]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            logger.warning(
                "后台认知任务 %s 异常结束：%s", task.get_name(), type(error).__name__
            )

    def _task_running(self, name: str) -> bool:
        return any(
            not task.done() and task.get_name() == name for task in self._tasks
        )

    @staticmethod
    def _safe_budget_local_active(cognition: CognitionService | None) -> bool:
        if cognition is None:
            return False
        try:
            return bool(cognition.budget_local_active())
        except Exception:
            logger.exception("读取认知预算状态失败；本次按可用处理")
            return False
