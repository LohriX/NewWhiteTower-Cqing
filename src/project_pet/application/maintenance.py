"""运行时的本地维护：记忆整理/到期删除、观察窗记忆编辑命令、活动日志归档、
进程健康日志。全部只在本地完成，不调用模型。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from project_pet.infrastructure.process_metrics import sample_process_metrics
from project_pet.application.user_activity import UserActivityService
from project_pet.memory.models import MemoryKind
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService

# 沿用运行时的日志通道：日志文件格式（tools/soak_watch.py 的正则）保持不变。
logger = logging.getLogger("project_pet.application.runtime")


class RuntimeMaintenance:
    """由心跳驱动的本地维护工作，以及观察窗发起的记忆编辑命令。

    调度节流（每拍查到期删除、每 ``memory_every_ticks`` 拍整理记忆、每
    ``archive_every_ticks`` 拍归档日志、每 ``health_log_every`` 拍记录资源）
    都收在这里；运行时只按心跳顺序调用 :meth:`tick` 与 :meth:`log_health`。
    观察窗的检索/删除/定时删除/保留策略命令也由这里执行，提示文案与查询词
    保存在本对象上，观察窗刷新通过回调交回运行时，维护对象不持有窗口。
    """

    def __init__(
        self,
        state: PetStateService,
        memory: MemoryService | None = None,
        *,
        memory_every_ticks: int = 5,
        health_log_every: int = 300,
        archive_every_ticks: int = 3600,
        log_keep_days: int = 90,
        refresh_inspector: Callable[[], None] | None = None,
        user_activity: UserActivityService | None = None,
        activity_flush_every_ticks: int = 600,
        activity_prune_every_ticks: int = 3600,
    ) -> None:
        self.state = state
        self.memory = memory
        self._memory_every_ticks = memory_every_ticks
        self._health_log_every = health_log_every
        self._archive_every_ticks = archive_every_ticks
        self._log_keep_days = log_keep_days
        self._refresh_inspector = refresh_inspector or (lambda: None)
        self.user_activity = user_activity
        self._activity_flush_every_ticks = max(1, int(activity_flush_every_ticks))
        self._activity_prune_every_ticks = max(1, int(activity_prune_every_ticks))
        # 观察窗的记忆查询词与提示文案；运行时通过只读属性转发给观察窗快照。
        self.memory_query = ""
        self.memory_notice = ""

    def tick(self, count: int) -> None:
        """每拍执行本地维护；到期删除每拍都查，其余按配置节流。"""

        if self.memory is not None:
            self.process_due_memory_deletions()
        if self.memory is not None and count % self._memory_every_ticks == 0:
            self.consolidate_memory()
        if count % self._archive_every_ticks == 0:
            self.archive_old_logs()
        if self.user_activity is not None:
            if count % self._activity_flush_every_ticks == 0:
                self.flush_user_activity()
            if count % self._activity_prune_every_ticks == 0:
                self.user_activity.prune()

    def flush_user_activity(self) -> None:
        """把用户活动汇总写进长期记忆；失败只记日志，不影响宠物生活。"""

        if self.user_activity is None:
            return
        try:
            self.user_activity.flush_memories()
        except Exception:
            logger.exception("汇总用户活动到长期记忆失败；下次心跳重试")

    def log_health(self, count: int) -> None:
        """按 ``health_log_every`` 节流记录只读进程资源。"""

        if count == 1 or count % self._health_log_every == 0:
            self._log_runtime_health(count)

    def consolidate_memory(self) -> None:
        """把近期经历提炼成长期记忆；失败不影响桌宠的生活循环。"""

        if self.memory is None:
            return
        try:
            self.memory.consolidate()
        except Exception:
            # 记忆是后台整理，不应让一次提炼失败打断桌宠的生活循环。
            logger.exception("提炼长期记忆失败；桌宠继续运行，下次整理会重试")

    def process_due_memory_deletions(self) -> None:
        """执行到期的定时删除与按类型的保留期清理。"""

        if self.memory is None:
            return
        due_ids: tuple[int, ...] = ()
        expired_ids: tuple[int, ...] = ()
        try:
            due_ids = self.memory.process_due_deletions()
        except Exception:
            # 定时删除是本地维护，不应因一次存储异常打断桌宠心跳。
            logger.exception("执行到期长期记忆的定时删除失败；下次心跳重试")
        try:
            expired_ids = self.memory.apply_retention_policy()
        except Exception:
            logger.exception("执行长期记忆保留策略失败；下次心跳重试")
        if not due_ids and not expired_ids:
            return
        parts: list[str] = []
        if due_ids:
            names = "、".join(f"#{memory_id}" for memory_id in due_ids)
            parts.append(f"定时删除已执行：{names}")
        if expired_ids:
            names = "、".join(f"#{memory_id}" for memory_id in expired_ids)
            parts.append(f"保留策略已清理：{names}")
        self._set_memory_notice("；".join(parts) + "；原始活动日志保留。")
        logger.info(
            "长期记忆本地维护：定时到期=%s，保留期到期=%s",
            list(due_ids),
            list(expired_ids),
        )
        self._refresh_inspector()

    def archive_old_logs(self) -> None:
        """把超过保留期的原始日志折叠成按日计数，避免活动日志无限增长。"""

        try:
            cutoff = datetime.now(timezone.utc) - timedelta(days=self._log_keep_days)
            removed = self.state.archive_events_before(cutoff)
        except Exception:
            logger.exception("活动日志归档失败；下次心跳重试")
            return
        if removed:
            logger.info(
                "活动日志已归档 %d 条超过 %d 天的记录", removed, self._log_keep_days
            )
            self._refresh_inspector()

    def _set_memory_notice(self, text: str) -> None:
        self.memory_notice = text

    def _log_runtime_health(self, count: int) -> None:
        """周期记录只读进程资源；采样不可用或失败时保持心跳静默降级。"""

        try:
            metrics = sample_process_metrics()
        except Exception:
            metrics = None
        if metrics is not None:
            logger.info("运行资源 #%d（%s）", count, metrics.summary())

    # ---------------------------------------------------------------- 观察窗记忆编辑命令

    def search_memory(self, query: str) -> None:
        """观察窗只读搜索：不改记忆，只更新当前查询并推送新快照。"""

        if not isinstance(query, str):
            return
        self.memory_query = query.strip()[:200]
        logger.info("观察窗检索长期记忆：%s", self.memory_query or "显示全部")
        self._refresh_inspector()

    def delete_memory(self, memory_id: int) -> bool:
        """用户确认后删除一条长期记忆；原始活动日志保留，随后立即刷新界面。"""

        if self.memory is None:
            return False
        try:
            deleted = self.memory.delete_memory(memory_id)
        except Exception:
            logger.exception("删除长期记忆 #%s 失败；记忆保持不变", memory_id)
            self._set_memory_notice(f"删除长期记忆 #{memory_id} 失败；记忆保持不变。")
            self._refresh_inspector()
            return False
        if deleted:
            self._set_memory_notice(f"已删除长期记忆 #{memory_id}；原始活动日志保留。")
            logger.info("已从观察窗删除长期记忆 #%s", memory_id)
            self._refresh_inspector()
        return deleted

    def schedule_memory_deletion(self, memory_id: int, delete_after: datetime) -> bool:
        """为指定长期记忆排定或改期未来删除；到期由心跳本地执行，不调用模型。"""

        if self.memory is None:
            self._set_memory_notice("记忆服务未启用，无法排定定时删除。")
            self._refresh_inspector()
            return False
        try:
            schedule = self.memory.schedule_deletion(memory_id, delete_after)
        except (TypeError, ValueError, KeyError) as exc:
            reason = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
            self._set_memory_notice(f"无法排定定时删除：{str(reason)[:180]}")
            self._refresh_inspector()
            return False
        except Exception:
            logger.exception("排定长期记忆 #%s 的定时删除失败", memory_id)
            self._set_memory_notice(
                f"无法排定定时删除（记忆 #{memory_id}）；计划未保存，记忆保持不变。"
            )
            self._refresh_inspector()
            return False
        local = schedule.delete_after.astimezone()
        self._set_memory_notice(
            f"已排定定时删除：记忆 #{memory_id} 将于 {local:%Y-%m-%d %H:%M}（本地时间）删除；"
            "到期前可取消或改期，原始活动日志保留。"
        )
        logger.info(
            "观察窗排定定时删除长期记忆 #%s：%s",
            memory_id,
            schedule.delete_after.isoformat(),
        )
        self._refresh_inspector()
        return True

    def cancel_scheduled_memory_deletion(self, memory_id: int) -> bool:
        if self.memory is None:
            self._set_memory_notice("记忆服务未启用，无法取消定时删除。")
            self._refresh_inspector()
            return False
        try:
            removed = self.memory.cancel_scheduled_deletion(memory_id)
        except Exception:
            logger.exception("取消长期记忆 #%s 的定时删除失败", memory_id)
            self._set_memory_notice(f"取消定时删除失败（记忆 #{memory_id}）；计划保持不变。")
            self._refresh_inspector()
            return False
        self._set_memory_notice(
            f"已取消记忆 #{memory_id} 的定时删除，记忆保持不变。"
            if removed
            else f"未取消：记忆 #{memory_id} 没有待执行的定时删除（可能已删除、已到期或已取消）。"
        )
        self._refresh_inspector()
        return removed

    def save_memory_retention_policy(self, policy: object) -> bool:
        """保存按类型的全局保留天数；保存本身不删除记忆，过期项由心跳或立即清理执行。"""

        if self.memory is None:
            self._set_memory_notice("记忆服务未启用，无法保存保留策略。")
            self._refresh_inspector()
            return False
        try:
            saved = self.memory.set_retention_policy(policy)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            self._set_memory_notice(f"无法保存保留策略：{str(exc)[:180]}")
            self._refresh_inspector()
            return False
        except Exception:
            logger.exception("保存长期记忆保留策略失败")
            self._set_memory_notice("无法保存保留策略；原设置保持不变。")
            self._refresh_inspector()
            return False
        if saved.enabled:
            configured = "、".join(
                f"{kind.value} {saved.days_for(kind)} 天"
                for kind in MemoryKind
                if saved.days_for(kind) > 0
            )
            self._set_memory_notice(
                f"已保存记忆保留策略（启用）：{configured}；0 天的类型不会按保留期删除。"
                "到期由本地心跳或点击立即清理执行，原始活动日志保留。"
            )
        else:
            self._set_memory_notice(
                "已保存记忆保留策略：已关闭自动过期，已有记忆不会因保留期被删除。"
            )
        logger.info("观察窗更新记忆保留策略：enabled=%s", saved.enabled)
        self._refresh_inspector()
        return True

    def run_memory_retention_cleanup(self) -> tuple[int, ...]:
        """显式立即执行已保存的保留策略；原始活动日志保留。"""

        if self.memory is None:
            self._set_memory_notice("记忆服务未启用，无法执行保留策略。")
            self._refresh_inspector()
            return ()
        try:
            deleted_ids = self.memory.apply_retention_policy()
        except Exception:
            logger.exception("立即执行长期记忆保留策略失败")
            self._set_memory_notice("执行保留策略失败；未删除任何额外记忆，请稍后重试。")
            self._refresh_inspector()
            return ()
        if deleted_ids:
            names = "、".join(f"#{memory_id}" for memory_id in deleted_ids)
            self._set_memory_notice(f"保留策略已清理：{names}；原始活动日志保留。")
            logger.info("观察窗立即执行保留策略，清理：%s", names)
        else:
            self._set_memory_notice("当前没有超过保留期的记忆需要清理。")
        self._refresh_inspector()
        return deleted_ids
