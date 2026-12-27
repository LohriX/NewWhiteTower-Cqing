"""观察窗、聊天窗、更新日志窗口的生命周期，以及用量导出与桌面快捷方式。

本对象只处理"用户可见的窗口这层"：创建、显示、关闭、快照推送、导出 CSV
与快捷方式；不持有 ``PetRuntime``，协作对象与回调都由构造时注入。
"""

from __future__ import annotations

import csv
import logging
import os
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from project_pet.application.cognition_scheduler import CognitionScheduler
from project_pet.application.inspector import InspectorSnapshot
from project_pet.application.maintenance import RuntimeMaintenance
from project_pet.application.settings import build_settings_snapshot
from project_pet.cognition.config import cognition_config_path
from project_pet.cognition.service import CognitionService
from project_pet.infrastructure.shortcut import create_desktop_shortcut as make_desktop_shortcut
from project_pet.presentation.changelog_window import ChangelogWindow
from project_pet.presentation.chat_window import ChatWindow
from project_pet.presentation.observer_window import InspectorWindow
from project_pet.presentation.pet_window import PetWindow
from project_pet.presentation.tray import PetTray
from project_pet.state.service import PetStateService

# 沿用运行时的日志通道：日志文件格式（tools/soak_watch.py 的正则）保持不变。
logger = logging.getLogger("project_pet.application.runtime")

_USAGE_CSV_COLUMNS = (
    "id", "occurred_at", "role", "provider", "model", "input_tokens",
    "output_tokens", "total_tokens", "cost_usd", "success", "failure_kind", "latency_ms",
)


class WindowLifecycle:
    """窗口与导出的生命周期；状态仍由运行时独占，这里只做视图与动作。"""

    def __init__(
        self,
        window: PetWindow,
        tray: PetTray | None,
        state: PetStateService,
        cognition: CognitionService | None,
        *,
        maintenance: RuntimeMaintenance,
        scheduler: CognitionScheduler,
        inspector_snapshot: Callable[[], InspectorSnapshot],
        goal_create: Callable[[object], bool],
        on_chat_unread: Callable[[int], None],
        activity_save: Callable[[object], bool] | None = None,
        agency_undo: Callable[[int], bool] | None = None,
        persona_save: Callable[[object], bool] | None = None,
        note_leave: Callable[[object], bool] | None = None,
        behavior_feedback: Callable[[object, object], bool] | None = None,
        companion_action: Callable[[str], None] | None = None,
        selfdev_apply: Callable[[int], bool] | None = None,
        selfdev_reject: Callable[[int], bool] | None = None,
        selfdev_revert: Callable[[int], bool] | None = None,
    ) -> None:
        self.window, self.tray, self.state = window, tray, state
        self.cognition = cognition
        self.maintenance = maintenance
        self.scheduler = scheduler
        self.goal_create = goal_create
        self.activity_save = activity_save
        self.agency_undo = agency_undo
        self.persona_save = persona_save
        self.note_leave = note_leave
        self.behavior_feedback = behavior_feedback
        self.companion_action = companion_action
        self.selfdev_apply = selfdev_apply
        self.selfdev_reject = selfdev_reject
        self.selfdev_revert = selfdev_revert
        self._inspector_snapshot = inspector_snapshot
        self._on_chat_unread = on_chat_unread
        self._inspector_window: InspectorWindow | None = None
        self._changelog_window: ChangelogWindow | None = None
        self._chat_window: ChatWindow | None = None
        self.unread = 0
        # 模型设置页与导出/快捷方式结果的提示文案。
        self.settings_notice = ""

    @property
    def inspector_window(self) -> InspectorWindow | None:
        return self._inspector_window

    @property
    def changelog_window(self) -> ChangelogWindow | None:
        return self._changelog_window

    @property
    def chat_window(self) -> ChatWindow | None:
        return self._chat_window

    def _set_notice(self, text: str) -> None:
        """写一条模型/导出提示并立即刷新观察窗。"""

        self.settings_notice = text
        self.refresh_inspector()

    def open_inspector(self, tab: str | None = None) -> InspectorWindow:
        """打开或重新显示观察窗；窗口首次打开时才加载界面并接线。"""

        if self._inspector_window is None:
            self._inspector_window = InspectorWindow(icon=self.window.tray_icon())
            for name, slot in (
                ("memory_search_requested", self.maintenance.search_memory),
                ("memory_delete_requested", self.maintenance.delete_memory),
                ("memory_schedule_requested", self.maintenance.schedule_memory_deletion),
                ("memory_schedule_cancel_requested", self.maintenance.cancel_scheduled_memory_deletion),
                ("memory_retention_save_requested", self.maintenance.save_memory_retention_policy),
                ("memory_retention_run_requested", self.maintenance.run_memory_retention_cleanup),
                ("goal_create_requested", self.goal_create),
                ("usage_export_requested", self.choose_usage_export),
                ("shortcut_requested", self.create_desktop_shortcut),
                ("chat_requested", self.open_chat),
            ):
                getattr(self._inspector_window, name).connect(slot)
            if self.activity_save is not None:
                self._inspector_window.activity_settings_save_requested.connect(
                    self.activity_save
                )
            if self.agency_undo is not None:
                self._inspector_window.agency_undo_requested.connect(
                    self.agency_undo
                )
            if self.companion_action is not None:
                self._inspector_window.companion_action_requested.connect(
                    self.companion_action
                )
            if self.persona_save is not None:
                self._inspector_window.persona_save_requested.connect(self.persona_save)
            if self.note_leave is not None:
                self._inspector_window.note_leave_requested.connect(self.note_leave)
            if self.behavior_feedback is not None:
                self._inspector_window.behavior_feedback_requested.connect(
                    self.behavior_feedback
                )
            if self.selfdev_apply is not None:
                self._inspector_window.selfdev_apply_requested.connect(self.selfdev_apply)
            if self.selfdev_reject is not None:
                self._inspector_window.selfdev_reject_requested.connect(self.selfdev_reject)
            if self.selfdev_revert is not None:
                self._inspector_window.selfdev_revert_requested.connect(self.selfdev_revert)
        self._inspector_window.show_inspector(self._inspector_snapshot())
        if tab:
            self._inspector_window.select_tab(tab)
        logger.info("打开思维与行动观察窗")
        return self._inspector_window

    def refresh_inspector(self) -> None:
        """只读视图刷新失败不应打断桌宠自己的生活循环。"""

        window = self._inspector_window
        if window is None or not window.isVisible():
            return
        try:
            window.set_snapshot(self._inspector_snapshot())
        except Exception:
            logger.exception("刷新思维与行动观察窗失败；桌宠继续运行")

    def open_changelog(self) -> ChangelogWindow:
        """打开或重新显示随版本更新的更新日志窗口。"""

        if self._changelog_window is None:
            self._changelog_window = ChangelogWindow(icon=self.window.tray_icon())
        self._changelog_window.show_changelog()
        logger.info("打开更新日志窗口")
        return self._changelog_window

    def refresh_chat(self) -> None:
        window = self._chat_window
        if window is None:
            return
        try:
            window.set_snapshot(self.scheduler.chat_snapshot())
        except Exception:
            # 聊天窗只是认知层视图，刷新失败不应打断本地自主循环。
            logger.exception("刷新聊天窗口失败；桌宠继续运行")

    def refresh_chat_and_inspector(self) -> None:
        self.refresh_chat()
        self.refresh_inspector()

    def open_chat(self) -> ChatWindow:
        """打开或重新显示聊天窗；关闭只隐藏，不退出宠物。"""

        if self._chat_window is None:
            self._chat_window = ChatWindow(icon=self.window.tray_icon())
            self._chat_window.message_submitted.connect(self.scheduler.send_chat_message)
            self._chat_window.proactive_mute_requested.connect(
                self.scheduler.mute_proactive
            )
        self.unread = 0
        self._on_chat_unread(self.unread)
        self.refresh_chat()
        self._chat_window.show_chat()
        logger.info("打开聊天窗口")
        return self._chat_window

    def close_chat(self) -> bool:
        """撤销“主动打开聊天窗”时只收起窗口，不退出宠物。"""

        window = self._chat_window
        if window is None or not window.isVisible():
            return False
        window.hide()
        return True

    def note_delivered(self, *, refresh_views: bool = False) -> None:
        """用户可见的对话轮次/主动交流送达：窗口不可见时累计未读。"""

        if self._chat_window is None or not self._chat_window.isVisible():
            self.unread += 1
            self._on_chat_unread(self.unread)
        if refresh_views:
            self.refresh_chat_and_inspector()

    def choose_usage_export(self) -> bool:
        """选择导出位置；文件内容由 :meth:`export_usage_report` 生成。"""

        if self.cognition is None:
            self._set_notice("尚未启用云端模型，没有可导出的用量账本。")
            return False
        default_name = f"ProjectPet-usage-{datetime.now().astimezone():%Y%m%d}.csv"
        selected, _filter = QFileDialog.getSaveFileName(
            self._inspector_window,
            "导出今日预算与用量（CSV，不含 API Key）",
            str(Path.home() / default_name),
            "CSV 文件 (*.csv);;所有文件 (*)",
        )
        if not selected:
            return False
        return self.export_usage_report(selected)

    def export_usage_report(self, path: Path | str) -> bool:
        """把本机自然日的预算摘要与逐次用量写为 UTF-8 CSV；不包含 Key 或对话正文。"""

        if self.cognition is None:
            self._set_notice("尚未启用云端模型，没有可导出的用量账本。")
            return False
        target = Path(path)
        now_local = datetime.now().astimezone()
        day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        mode_text = build_settings_snapshot(
            self.cognition, config_path=cognition_config_path()
        ).status_text
        try:
            records = self.cognition.usage_records(
                day_start.astimezone(timezone.utc),
                (day_start + timedelta(days=1)).astimezone(timezone.utc),
            )
            overview = self.cognition.budget_overview(
                now=now_local.astimezone(timezone.utc)
            )
        except Exception:
            logger.exception("读取用量账本失败")
            self._set_notice("导出失败：无法读取本机用量账本。")
            return False
        # 边写边落盘到同目录临时文件，成功后再原子替换，避免写一半的 CSV。
        temp_name: str | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8-sig",
                newline="",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_name = handle.name
                writer = csv.writer(handle)
                writer.writerow(["# Project Pet 今日预算与用量导出"])
                for name, value in (
                    ("# 导出时间", now_local.isoformat(timespec="seconds")),
                    ("# 统计日期", now_local.date().isoformat()),
                    ("# 模式", mode_text),
                    ("# 调用次数", f"{overview.calls}/{overview.call_budget}"),
                    ("# Token", f"{overview.total_tokens}/{overview.token_budget}"),
                    ("# 估算费用 USD", f"{overview.cost_usd:.6f}/{overview.cost_budget_usd:.2f}"),
                    ("# 自动本地降级", "开启" if overview.auto_local_on_budget else "关闭"),
                    ("# 配置路径", str(cognition_config_path())),
                    ("# 安全说明", "本文件不包含 API Key、对话正文或记忆内容；费用为本地估算，不是账单。"),
                ):
                    writer.writerow([name, value])
                writer.writerow([])
                writer.writerow(_USAGE_CSV_COLUMNS)
                for record in records:
                    writer.writerow([
                        record.id, record.occurred_at.isoformat(timespec="seconds"),
                        record.role, record.provider, record.model,
                        record.input_tokens, record.output_tokens,
                        record.total_tokens, f"{record.cost_usd:.6f}",
                        "1" if record.success else "0", record.failure_kind or "",
                        f"{record.latency_ms:.1f}",
                    ])
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
            temp_name = None
        except OSError:
            logger.warning("写入用量导出文件失败")
            self._set_notice("导出失败：无法写入所选文件。")
            return False
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
        self.settings_notice = (
            f"已导出今日用量：{target.name}（{len(records)} 条记录，不含 API Key）。"
        )
        logger.info("已导出今日用量 %d 条：%s", len(records), target.name)
        self.refresh_inspector()
        return True

    def create_desktop_shortcut(self) -> bool:
        """创建/覆盖桌面快捷方式，使用 pythonw 无控制台启动桌宠。"""

        try:
            path = make_desktop_shortcut()
        except Exception as exc:
            logger.warning("创建桌面快捷方式失败：%s", type(exc).__name__)
            self._set_notice("创建桌面快捷方式失败，请确认系统桌面目录可用。")
            return False
        self.settings_notice = f"桌面快捷方式已就绪：{path.name}（双击即可无黑窗启动桌宠）。"
        logger.info("已创建或更新桌面快捷方式：%s", path.name)
        if self.state.is_started:
            try:
                self.state.record_event(
                    "desktop_shortcut_created", "已创建桌面快捷方式", {"name": path.name}
                )
            except Exception:
                logger.exception("记录快捷方式事件失败")
        self.refresh_inspector()
        return True

    def close_all(self) -> None:
        """退出时关闭所有本对象创建的窗口；宠物窗口由运行时自己关闭。"""

        for window in (self._inspector_window, self._changelog_window, self._chat_window):
            if window is not None:
                window.close()
