"""把状态、自主引擎、显示、托盘和桌面移动连接起来的应用运行时。

``PetRuntime`` 只保留真正需要"同一时刻协调多方"的职责：窗口/托盘信号接线、
异步心跳、世界快照与状态发布、依赖窗口的桌面气泡与在场感知、开关与退出清理。
其余职责委托给四个协作对象：

* ``PetMotionController``：桌面移动、到达结算、显示器变化后的窗口回位；
* ``CognitionScheduler``：聊天、主动交流、预算本地模式；
* ``RuntimeMaintenance``：记忆维护/编辑命令、日志归档、进程健康日志；
* ``WindowLifecycle``：观察窗/聊天窗/更新日志窗口、用量导出、桌面快捷方式。
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from project_pet.application.activity_settings import (
    ActivitySettings,
    save_activity_settings as write_activity_settings,
)
from project_pet.application.action_ideas import ActionIdeaService
from project_pet.application.agency import AgencyService
from project_pet.application.cognition_scheduler import CognitionScheduler
from project_pet.application.goal_ideas import GoalIdeaService
from project_pet.application.heartbeat import AsyncHeartbeat
from project_pet.application.inner_life import InnerLifeService
from project_pet.application.companion import CompanionReply, CompanionService, RPS_ACTIONS
from project_pet.application.interaction import PetInteractionController
from project_pet.application.inspector import InspectorService, InspectorSnapshot
from project_pet.application.maintenance import RuntimeMaintenance
from project_pet.application.micro_actions import MicroActionController
from project_pet.application.motion import PetMotionController
from project_pet.application.narrative import NarrativeService
from project_pet.application.persona import PersonaService
from project_pet.application.reflection import ReflectionService
from project_pet.application.self_life import SelfLifeController
from project_pet.application.settings import (
    CognitionSettingsView,
    build_settings_snapshot,
)
from project_pet.application.self_model import SelfModelService
from project_pet.application.solitude import SolitudeThinker
from project_pet.application.user_portrait import UserPortraitService
from project_pet.application.social_bids import SocialBidController
from project_pet.application.selfdev import SelfDevService
from project_pet.application.user_activity import UserActivityService
from project_pet.application.web_autonomy import WebAutonomyScheduler
from project_pet.application.web_impressions import WebImpressionService
from project_pet.application.web_mood import WebMoodGate
from project_pet.application.web_reading import WebReadingService
from project_pet.application.web_search import WebSearchService
from project_pet.application.window_lifecycle import WindowLifecycle
from project_pet.application.workshop import WorkshopOutcome, WorkshopService
from project_pet.autonomy.goals import UserGoalDraft
from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.models import Behavior
from project_pet.autonomy.service import AutonomyService
from project_pet.cognition.config import cognition_config_path
from project_pet.cognition.service import CognitionService
from project_pet.domain.agency import AgencyCapability
from project_pet.domain.models import Activity, SelfDay, describe_state
from project_pet.domain.selfdev import ProposalStatus, SelfDevProposal
from project_pet.environment.activity import read_user_activity
from project_pet.environment.world import WorldView
from project_pet.memory.service import MemoryService
from project_pet.selfhood.service import SelfhoodService
from project_pet.presentation.lines import (
    ABANDON_LINES,
    BEHAVIOR_LINES,
    CHANGED_MIND_LINES,
    DEFAULT_ACTIONS,
    DELIBERATION_LINES,
    GOAL_DONE_LINES,
    MISSTEP_LINES,
    PRESENCE_LINES,
    RESUME_INTENT_LINES,
)
from project_pet.presentation.changelog_window import ChangelogWindow
from project_pet.presentation.chat_window import ChatWindow
from project_pet.presentation.observer_window import InspectorWindow
from project_pet.presentation.pet_window import PetWindow
from project_pet.presentation.tray import PetTray
from project_pet.release_notes import CURRENT_STAGE
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)


def _require_positive_int(name: str, value: object) -> None:
    """运行时参数校验的唯一写法：非零、非负、非布尔。"""

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} 必须大于 0")


def _require_positive_number(name: str, value: object) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or float(value) <= 0
    ):
        raise ValueError(f"{name} 必须是大于 0 的有限数字")


class PetRuntime:
    """Qt/asyncio 的桥接层。

    ``autonomy`` 为 None 时保留阶段 1 的手动状态演化模式，供旧回归测试使用。
    正常启动始终注入本地自主引擎；手动预览会自动暂停自主活动，用户可以再恢复。

    具体职责委托给四个协作对象（移动、认知调度、本地维护、窗口生命周期），
    运行时本身只保留窗口与托盘接线、心跳、世界快照与状态发布、依赖窗口的
    桌面气泡与在场感知，以及开关、退出清理与主循环。旧脚本仍可直接访问的
    少数私有成员（``_motion_timer``、``_display_check_timer``、``_memory_notice``
    等）以只读属性或委托方法形式保留，行为不变。
    """

    def __init__(
        self,
        app: QApplication,
        window: PetWindow,
        state: PetStateService,
        tray: PetTray | None = None,
        *,
        autonomy: AutonomyService | None = None,
        memory: MemoryService | None = None,
        cognition: CognitionService | None = None,
        agency: AgencyService | None = None,
        wish_store: object | None = None,
        user_activity: UserActivityService | None = None,
        self_model: SelfModelService | None = None,
        selfhood: SelfhoodService | None = None,
        user_portrait: UserPortraitService | None = None,
        inner_life: InnerLifeService | None = None,
        web_reading: WebReadingService | None = None,
        web_search: WebSearchService | None = None,
        web_impressions: WebImpressionService | None = None,
        workshop: WorkshopService | None = None,
        selfdev: SelfDevService | None = None,
        persona: PersonaService | None = None,
        companion: CompanionService | None = None,
        world_probe: Callable[[], WorldView] | None = None,
        pointer_probe: Callable[[], object] | None = None,
        audio_probe: Callable[[], object] | None = None,
        audio_close: Callable[[], None] | None = None,
        heartbeat_interval: float = 1.0,
        heartbeat_log_every: int = 30,
        health_log_every: int = 300,
        save_every_ticks: int = 5,
        activity_every_ticks: int = 5,
        motion_interval_ms: int = 40,
        motion_speed_px_per_second: float = 90.0,
        open_inspector_on_start: bool = False,
        open_changelog_on_start: bool = False,
        open_chat_on_start: bool = False,
        memory_every_ticks: int = 5,
        log_keep_days: int = 90,
        archive_every_ticks: int = 3600,
    ) -> None:
        for name, value in (
            ("heartbeat_log_every", heartbeat_log_every),
            ("health_log_every", health_log_every),
            ("save_every_ticks", save_every_ticks),
            ("activity_every_ticks", activity_every_ticks),
            ("memory_every_ticks", memory_every_ticks),
            ("archive_every_ticks", archive_every_ticks),
        ):
            _require_positive_int(name, value)
        for name, value in (
            ("motion_interval_ms", motion_interval_ms),
            ("motion_speed_px_per_second", motion_speed_px_per_second),
        ):
            _require_positive_number(name, value)
        if (
            isinstance(log_keep_days, bool)
            or not isinstance(log_keep_days, int)
            or log_keep_days < 0
        ):
            raise ValueError("log_keep_days 必须是大于等于 0 的整数")
        self.app = app
        self.window = window
        # 心跳是秒级的，注视要更连续：让窗口自己按大气层节拍读光标。
        # 测试替身没有这个接口，因此按可选能力处理。
        set_cursor_source = getattr(window, "set_cursor_source", None)
        if callable(set_cursor_source):
            set_cursor_source(QCursor.pos)
        # 鼠标轨迹按窗口的高频节拍采，心跳那 1 秒的分辨率看不出"来回找东西"。
        set_pointer_probe = getattr(window, "set_pointer_probe", None)
        if callable(set_pointer_probe) and pointer_probe is not None:
            set_pointer_probe(pointer_probe)
        self.state = state
        self.tray = tray
        self.autonomy = autonomy
        self.memory = memory
        self.cognition = cognition
        self.agency = agency
        self._wish_store = wish_store
        self.user_activity = user_activity
        # 后台观察：从既有活动会话里派生画像；不新增表，也不抓屏。
        self.portrait = user_portrait or UserPortraitService(state, user_activity)
        self.portrait.refresh()
        self.self_model = self_model or SelfModelService(
            state,
            autonomy,
            user_portrait_provider=self.portrait.summary_line,
            user_answer_provider=self.portrait.answer_line,
        )
        self.selfhood = selfhood
        if self.selfhood is not None:
            binder = getattr(self.self_model, "bind_selfhood", None)
            if callable(binder):
                binder(self.selfhood)
        # 人设起点与成长倾向：用户写卡，经历长性情；互动扩展只走本地状态。
        self.persona = persona if persona is not None else PersonaService(state, autonomy)
        if autonomy is not None:
            autonomy.set_trait_bias_provider(self.persona.behavior_bias)
        self.companion = companion if companion is not None else CompanionService(state, memory=memory)
        self._focus_did_pause = False
        # 内心生活：由本机事实驱动的自我独白；0 token，节奏由它自己控制。
        self.inner_life = inner_life or InnerLifeService(
            state,
            autonomy,
            user_activity_provider=(
                None if user_activity is None else user_activity.current_context
            ),
            recent_user_message_provider=self.self_model.recent_user_line,
            portrait_provider=lambda: self.portrait.cached,
            on_question=self.portrait.note_question,
        )
        self.inspector = InspectorService(
            state,
            autonomy,
            memory=memory,
            self_model=self.self_model,
            agency=agency,
            web_reading=web_reading,
            web_search=web_search,
            web_impressions=web_impressions,
            workshop=workshop,
            persona=self.persona,
            companion=self.companion,
            selfhood=self.selfhood,
            messages_provider=self._recent_chat_messages,
        )
        # 每日自述：跨天时把昨天压成一句话，供聊天上下文与观察窗引用。
        self.narrative = NarrativeService(state)
        # 日终反思：只有配置了可选的 reflect 角色时才会真的发请求。
        self.reflection = ReflectionService(
            cognition, self.narrative, memory, state, wish_store=wish_store
        )
        # 模型目标灵感：独立于自主 tick 后台生成；失败或预算不足时本地模板照常兜底。
        self.goal_ideas: GoalIdeaService | None = None
        if (
            autonomy is not None
            and cognition is not None
            and getattr(cognition, "reflect_enabled", False)
            and callable(getattr(wish_store, "save_goal_wish", None))
            and callable(getattr(wish_store, "list_goal_wishes", None))
            and callable(getattr(cognition, "reflect", None))
        ):
            self.goal_ideas = GoalIdeaService(
                cognition,
                state,
                wish_store=wish_store,
                goal_history=lambda limit: autonomy.goal_history(limit),
                persona_provider=self.persona.prompt_block,
                conversation_provider=(
                    self.persona.conversation_growth
                    if callable(getattr(self.persona, "conversation_growth", None))
                    else None
                ),
                life_context_provider=(
                    self.selfhood.life_context
                    if self.selfhood is not None
                    else None
                ),
                active_project_provider=(
                    self.selfhood.active_project
                    if self.selfhood is not None
                    else None
                ),
            )
        self.solitude: SolitudeThinker | None = None
        if (
            self.selfhood is not None
            and cognition is not None
            and getattr(cognition, "reflect_enabled", False)
            and callable(getattr(cognition, "reflect", None))
        ):
            self.solitude = SolitudeThinker(cognition, self.selfhood)
        # 当下行动念头：让模型把候选说得更具体；失败时本地候选照常工作。
        self.action_ideas: ActionIdeaService | None = None
        if (
            autonomy is not None
            and cognition is not None
            and getattr(cognition, "reflect_enabled", False)
            and callable(getattr(cognition, "reflect", None))
        ):
            self.action_ideas = ActionIdeaService(
                cognition,
                state,
                persona_provider=self.persona.prompt_block,
                conversation_provider=(
                    self.persona.conversation_growth
                    if callable(getattr(self.persona, "conversation_growth", None))
                    else None
                ),
                life_context_provider=(
                    self.selfhood.life_context
                    if self.selfhood is not None
                    else None
                ),
                active_goal_provider=lambda: autonomy.goal,
            )
            autonomy.set_action_idea_provider(
                self.action_ideas.current_ideas,
                self.action_ideas.mark_used,
            )
        self_life_options: dict[str, object] = {
            "state": state,
            "selfhood": self.selfhood,
            "reflection": self.reflection,
            "goal_ideas": self.goal_ideas,
            "action_ideas": self.action_ideas,
            "solitude": self.solitude,
            "refresh_inspector": self._refresh_inspector,
        }
        if self.selfhood is not None:
            self_life_options["clock"] = self.selfhood.clock
        self.self_life = SelfLifeController(**self_life_options)
        self.web_reading = web_reading
        self.web_search = web_search
        self.web_impressions = web_impressions
        self.workshop = workshop
        self.selfdev = selfdev
        self._selfdev_tasks: set[asyncio.Task[object]] = set()
        self._selfdev_applying: set[int] = set()
        self._selfdev_notice = ""
        self.web_mood = WebMoodGate(
            lambda: self.state.current,
            affect_provider=(
                (lambda: self.selfhood.affect)
                if self.selfhood is not None
                else None
            ),
        )
        self.web_autonomy = WebAutonomyScheduler(
            reading=web_reading,
            search=web_search,
            is_active=lambda: (
                not self._finished and self.state.is_started and not self.state.paused
            ),
            speak=self._maybe_speak,
            refresh=self._refresh_inspector,
            on_spoken=self._on_web_spoken,
            mood_gate=self.web_mood.allows,
        )
        if autonomy is not None:
            autonomy.set_web_search_available_provider(
                lambda: self.web_autonomy.search_available
            )
        self._world_probe = world_probe
        self._audio_probe = audio_probe
        self._audio_close = audio_close
        self._heartbeat_log_every = heartbeat_log_every
        self._save_every_ticks = save_every_ticks
        self._activity_every_ticks = activity_every_ticks
        self._autonomy_enabled = autonomy is not None
        self._open_inspector_on_start = bool(open_inspector_on_start)
        self._open_changelog_on_start = bool(open_changelog_on_start)
        self._open_chat_on_start = bool(open_chat_on_start)
        self._quit_event = asyncio.Event()
        self._finished = False
        self._goal_notice = ""
        # 桌面气泡：同一句话不要刷屏，至少间隔一段时间；行为开始/结束时偶尔说话。
        self._speak_rng = random.Random()
        self._last_speak_at = 0.0
        self._speak_min_interval = 45.0
        self._spoken_behavior_started_at: datetime | None = None
        self._web_search_started_at: datetime | None = None
        # 阶段 14：每次"考虑"只说一次；被记起的念头也只提一次。
        self._spoken_deliberation_at: datetime | None = None
        self._spoken_intent_ids: set[int] = set()
        self._user_away: bool | None = None
        self._cursor_on_pet = False
        # 你换窗口时，它会抬头朝新窗口看一眼（几秒后回到跟随光标）。
        self._last_window_key: tuple[str, str | None] | None = None
        self._last_glance_at = 0.0
        self._heartbeat = AsyncHeartbeat(
            heartbeat_interval, on_tick=self._on_heartbeat_tick
        )

        # 四个协作对象之间互不引用，只通过回调与状态服务连接运行时。
        self.motion = PetMotionController(
            app,
            window,
            autonomy,
            interval_ms=motion_interval_ms,
            speed_px_per_second=motion_speed_px_per_second,
            on_arrived=self._on_arrived,
            state=state,
            is_autonomy_enabled=lambda: self._autonomy_enabled,
            resync=self._sync_motion,
        )
        # 微动作只改显示动画，不参与决策；间隔与"是否合适"都由它自己判断。
        self.micro = MicroActionController(window)
        self.maintenance = RuntimeMaintenance(
            state,
            memory,
            memory_every_ticks=memory_every_ticks,
            health_log_every=health_log_every,
            archive_every_ticks=archive_every_ticks,
            log_keep_days=log_keep_days,
            refresh_inspector=self._refresh_inspector,
            user_activity=user_activity,
        )
        # 即时互动：摸头、悬停、被拎起来、点气泡按钮都只走这一条本地通道。
        self.interaction = PetInteractionController(
            window,
            state,
            speak=self._maybe_speak,
            comment_enabled=lambda: (
                self.user_activity is None or self.user_activity.settings.comment
            ),
        )
        # 本地社交邀请：不调用模型，靠社交需要、在场与冷却驱动，按钮可直接进入聊天。
        self.social_bids = SocialBidController(state, rng=self._speak_rng)
        self.cognition_scheduler = CognitionScheduler(
            cognition,
            state,
            on_chat_changed=lambda: self.window_lifecycle.refresh_chat(),
            on_chat_state_changed=lambda: self.window_lifecycle.refresh_chat_and_inspector(),
            on_mode_changed=self._on_cognition_mode_changed,
            on_proactive_delivered=lambda: self.window_lifecycle.note_delivered(
                refresh_views=True
            ),
            on_chat_turn_delivered=lambda: self.window_lifecycle.note_delivered(),
            on_user_message=self._on_user_message,
            is_finished=lambda: self._finished,
        )
        self.window_lifecycle = WindowLifecycle(
            window,
            tray,
            state,
            cognition,
            maintenance=self.maintenance,
            scheduler=self.cognition_scheduler,
            inspector_snapshot=self._inspector_snapshot,
            goal_create=self.create_custom_goal,
            on_chat_unread=self._update_chat_indicator,
            activity_save=self.save_activity_settings,
            agency_undo=self.undo_agency_action,
            persona_save=self.save_persona_card,
            note_leave=self.leave_note,
            behavior_feedback=self.submit_behavior_feedback,
            companion_action=self._on_companion_action,
            selfdev_apply=self._request_selfdev_apply,
            selfdev_reject=self.reject_selfdev_proposal,
            selfdev_revert=self.revert_selfdev_proposal,
        )
        if self.agency is not None:
            self.agency.register(
                AgencyCapability.SHOW_BUBBLE,
                self._agency_show_bubble,
                self._agency_hide_bubble,
            )
            self.agency.register(
                AgencyCapability.OPEN_CHAT,
                self._agency_open_chat,
                self._agency_close_chat,
            )

        self.window.quit_requested.connect(self.request_quit)
        self.window.visibility_changed.connect(self._on_visibility_changed)
        self.window.activity_requested.connect(self.set_activity)
        self.window.pause_requested.connect(self.toggle_pause)
        self.window.autonomy_toggle_requested.connect(self.toggle_autonomy)
        self.window.chat_requested.connect(self.open_chat)
        self.window.companion_action_requested.connect(self._on_companion_action)
        self.window.inspector_requested.connect(self.open_inspector)
        self.window.changelog_requested.connect(self.open_changelog)
        self.window.settings_requested.connect(self.open_model_settings)
        self.window.shortcut_requested.connect(self.create_desktop_shortcut)
        self.window.position_committed.connect(self._on_position_committed)
        self.window.petted.connect(self._on_petted)
        self.window.hover_changed.connect(self._on_hover_changed)
        self.window.drag_started.connect(self.interaction.on_drag_started)
        self.window.drag_finished.connect(self.interaction.on_drag_finished)
        self.window.drag_finished.connect(self._sync_motion)
        self.window.bubble_action_requested.connect(self._on_bubble_action)
        if self.tray is not None:
            self.tray.visibility_toggle_requested.connect(self.toggle_visibility)
            self.tray.activity_requested.connect(self.set_activity)
            self.tray.pause_toggle_requested.connect(self.toggle_pause)
            self.tray.autonomy_toggle_requested.connect(self.toggle_autonomy)
            self.tray.chat_requested.connect(self.open_chat)
            self.tray.companion_action_requested.connect(self._on_companion_action)
            self.tray.inspector_requested.connect(self.open_inspector)
            self.tray.changelog_requested.connect(self.open_changelog)
            self.tray.settings_requested.connect(self.open_model_settings)
            self.tray.shortcut_requested.connect(self.create_desktop_shortcut)
            self.tray.quit_requested.connect(self.request_quit)

    # ------------------------------------------------------------------ 状态与只读属性

    @property
    def heartbeat_tick_count(self) -> int:
        return self._heartbeat.tick_count

    @property
    def heartbeat_running(self) -> bool:
        return self._heartbeat.is_running

    @property
    def is_finished(self) -> bool:
        return self._finished

    @property
    def autonomy_enabled(self) -> bool:
        return self._autonomy_enabled

    @property
    def inspector_window(self) -> InspectorWindow | None:
        return self.window_lifecycle.inspector_window

    @property
    def changelog_window(self) -> ChangelogWindow | None:
        return self.window_lifecycle.changelog_window

    @property
    def chat_window(self) -> ChatWindow | None:
        return self.window_lifecycle.chat_window

    @property
    def chat_busy(self) -> bool:
        return self.cognition_scheduler.chat_busy

    @property
    def chat_unread(self) -> int:
        return self.window_lifecycle.unread

    def _status_summary(self) -> str:
        state = self.state.current
        summary = describe_state(state, paused=self.state.paused)
        if self.autonomy is not None:
            if not self._autonomy_enabled:
                summary += " · 自主活动已暂停"
            elif self.state.paused:
                summary += " · 自主活动已暂停"
            elif self.autonomy.active is not None:
                summary += (
                    f" · 正在{self.autonomy.active.label}"
                    f"（{self.autonomy.active.phase_label}）"
                )
            elif self.autonomy.pending_decision is not None:
                pending = self.autonomy.pending_decision
                behavior = BEHAVIORS.get(pending.candidate.behavior)
                summary += f" · 正在考虑要不要{behavior.label if behavior else pending.behavior}"
        if self.cognition_scheduler.local_mode:
            summary += " · 认知本地模式"
        return summary

    def _inspector_snapshot(self) -> InspectorSnapshot:
        snapshot = self.inspector.snapshot(
            autonomy_enabled=self._autonomy_enabled,
            event_limit=250,
            goal_limit=30,
            memory_query=self.maintenance.memory_query,
            memory_limit=50,
            incremental=True,
        )
        return replace(
            snapshot,
            cognition_settings=self._settings_snapshot(),
            goal_notice=self._goal_notice,
            memory_notice=self.maintenance.memory_notice,
            user_activity=(
                None if self.user_activity is None else self.user_activity.snapshot()
            ),
            selfdev_proposals=(
                ()
                if self.selfdev is None
                else self.selfdev.list_proposals(limit=20)
            ),
            selfdev_status=(
                "自改工坊未接入。"
                if self.selfdev is None
                else self.selfdev.status_text
            ),
            selfdev_notice=self._selfdev_notice,
        )

    def _settings_snapshot(self) -> CognitionSettingsView:
        return build_settings_snapshot(
            self.cognition,
            config_path=cognition_config_path(),
            notice=self.window_lifecycle.settings_notice,
        )

    def _refresh_inspector(self) -> None:
        """用户操作后的强制刷新：丢掉缓存块，界面立刻反映变更。"""

        self.inspector.invalidate()
        self.window_lifecycle.refresh_inspector()

    def _recent_chat_messages(self, limit: int) -> tuple[object, ...]:
        """观察窗行动日志直接读取真实对话；知识库不可用时退回内存历史。"""

        repository = getattr(self._wish_store, "cognition", None)
        loader = getattr(repository, "list_messages", None)
        if callable(loader):
            return tuple(loader(limit=limit))
        if self.cognition is not None:
            history = getattr(self.cognition, "history", None)
            if callable(history):
                return tuple(history(limit=limit))
        return ()

    def _refresh_inspector_live(self) -> None:
        """心跳里的常规刷新：复用日志游标与短时间窗内的记忆块。"""

        self.window_lifecycle.refresh_inspector()

    # ------------------------------------------------------------------ 窗口与记忆命令转发

    def open_inspector(self, tab: str | None = None) -> InspectorWindow:
        """打开或重新显示观察窗；窗口首次打开时才加载界面。"""

        return self.window_lifecycle.open_inspector(tab)

    def open_model_settings(self) -> InspectorWindow:
        """从宠物/托盘直接打开观察窗的设置页（模型/对话风格/预算）。"""

        return self.window_lifecycle.open_inspector(tab="settings")

    def open_changelog(self) -> ChangelogWindow:
        """打开或重新显示随版本更新的更新日志窗口。"""

        return self.window_lifecycle.open_changelog()

    def open_chat(self) -> ChatWindow | None:
        """打开或重新显示聊天窗；失败写日志并说一句，不让异常消失在 Qt 槽里。"""

        try:
            return self.window_lifecycle.open_chat()
        except Exception:
            logger.exception("打开聊天窗口失败")
            self._maybe_speak("对话窗口没打开…看看日志里写了什么。", force=True)
            return None

    def choose_usage_export(self) -> bool:
        """选择导出位置；文件内容与提示由窗口生命周期对象负责。"""

        return self.window_lifecycle.choose_usage_export()

    def export_usage_report(self, path: Path | str) -> bool:
        """导出今日用量 CSV；数据聚合与文件写入都在 ``window_lifecycle``。"""

        return self.window_lifecycle.export_usage_report(path)

    def create_desktop_shortcut(self) -> bool:
        """创建/覆盖桌面快捷方式，使用 pythonw 无控制台启动桌宠。"""

        return self.window_lifecycle.create_desktop_shortcut()

    def search_memory(self, query: str) -> None:
        """观察窗只读搜索：不改记忆，只更新当前查询并推送新快照。"""

        self.maintenance.search_memory(query)

    def delete_memory(self, memory_id: int) -> bool:
        """用户确认后删除一条长期记忆；原始活动日志保留。"""

        return self.maintenance.delete_memory(memory_id)

    def schedule_memory_deletion(self, memory_id: int, delete_after: datetime) -> bool:
        """为指定长期记忆排定或改期未来删除；到期由心跳本地执行。"""

        return self.maintenance.schedule_memory_deletion(memory_id, delete_after)

    def cancel_scheduled_memory_deletion(self, memory_id: int) -> bool:
        return self.maintenance.cancel_scheduled_memory_deletion(memory_id)

    def save_memory_retention_policy(self, policy: object) -> bool:
        """保存按类型的全局保留天数；保存本身不删除记忆。"""

        return self.maintenance.save_memory_retention_policy(policy)

    def run_memory_retention_cleanup(self) -> tuple[int, ...]:
        """显式立即执行已保存的保留策略；原始活动日志保留。"""

        return self.maintenance.run_memory_retention_cleanup()

    # ------------------------------------------------------------------ 模型、目标与聊天呈现

    def create_custom_goal(self, draft: UserGoalDraft) -> bool:
        """用固定模板创建用户自定义目标；不会接受任意步骤或模型生成计划。"""

        if not isinstance(draft, UserGoalDraft):
            self._goal_notice = "自定义目标草稿无效，未创建。"
            self._refresh_inspector()
            return False
        if self.autonomy is None:
            self._goal_notice = "当前运行模式没有自主引擎，不能创建目标。"
            self._refresh_inspector()
            return False
        try:
            goal = self.autonomy.create_user_goal(draft)
        except (TypeError, ValueError, RuntimeError) as exc:
            self._goal_notice = f"创建目标未生效：{str(exc)[:180]}"
            self._refresh_inspector()
            return False
        self._goal_notice = (
            f"已创建自定义目标：{goal.title}；步骤来自固定模板，完成后照常记入经历。"
        )
        logger.info("用户创建自定义目标 #%d", goal.id)
        self._refresh_inspector()
        return True

    def save_activity_settings(self, settings: object) -> bool:
        """保存用户活动感知设置；关闭标题读取后立即生效，无需重启。"""

        notice = self.window_lifecycle.settings_notice
        if self.user_activity is None:
            self.window_lifecycle.settings_notice = "当前运行没有接入用户活动感知。"
            self._refresh_inspector()
            return False
        if not isinstance(settings, ActivitySettings):
            self.window_lifecycle.settings_notice = "活动感知设置无效，未保存。"
            self._refresh_inspector()
            return False
        try:
            path = write_activity_settings(settings)
        except OSError as exc:
            self.window_lifecycle.settings_notice = f"保存活动感知设置失败：{str(exc)[:120]}"
            self._refresh_inspector()
            return False
        self.user_activity.update_settings(settings)
        suffix = "；窗口标题不再被读取。" if not settings.read_titles else "。"
        self.window_lifecycle.settings_notice = f"已保存活动感知设置{suffix}"
        logger.info("用户活动感知设置已更新：%s（旧提示：%s）", path, notice)
        self._refresh_inspector()
        return True

    def _update_chat_indicator(self, unread: int) -> None:
        """聊天未读数变化：同步宠物窗与托盘的未读提示。"""

        try:
            self.window.set_chat_unread(unread)
            if self.tray is not None:
                self.tray.set_chat_unread(unread)
        except Exception:
            logger.exception("更新聊天未读提示失败")

    def _on_cognition_mode_changed(self) -> None:
        """认知层进入/离开本地模式：状态文案与两个只读视图一起刷新。"""

        summary = self._status_summary()
        self.window.set_status_text(summary)
        if self.tray is not None:
            self.tray.set_status_text(summary)
        self.window_lifecycle.refresh_chat_and_inspector()

    # ------------------------------------------------------------------ 心跳、世界与状态发布

    def _publish_state(
        self, *, update_animation: bool = False, update_window_pause: bool = False
    ) -> None:
        state = self.state.current
        summary = self._status_summary()
        self.window.set_status_text(summary)
        if self.tray is not None:
            self.tray.set_status_text(summary)
            self.tray.set_activity(state.activity.value)
            self.tray.set_paused(self.state.paused)
            if self.autonomy is not None:
                self.tray.set_autonomy_enabled(self._autonomy_enabled)
        if self.autonomy is not None:
            self.window.set_autonomy_enabled(self._autonomy_enabled)
        set_mood = getattr(self.window, "set_mood", None)
        if callable(set_mood):
            set_mood(state.mood.value)
        if update_animation:
            self.window.set_activity_state(state.activity.value)
        if update_window_pause:
            self.window.set_paused(self.state.paused)
        self._refresh_inspector_live()

    def _world_snapshot(self) -> WorldView | None:
        if self._world_probe is None:
            return None
        try:
            return self._world_probe()
        except Exception:
            logger.exception("读取桌面环境失败；本拍按无环境信息处理")
            return None

    def _on_heartbeat_tick(self, count: int) -> None:
        if self._finished or not self.state.is_started:
            return
        before = self.state.current
        world = self._world_snapshot()
        if self.autonomy is not None and self._autonomy_enabled:
            updated = self.autonomy.tick(world=world, paused=self.state.paused)
        else:
            updated = self.state.tick()
        focus_reply = self.companion.tick_focus()
        if focus_reply is not None:
            self._finish_focus(focus_reply)
        self._track_presence(world)
        self._observe_user_activity(world, count)
        if self.portrait is not None:
            self.portrait.refresh()
        self._notice_window_change(world)
        self._follow_audio()
        if count % self._save_every_ticks == 0:
            self.state.flush()
            if self.autonomy is not None:
                self.autonomy.flush()
        self.maintenance.tick(count)
        closed_day = self.narrative.maybe_close_day()
        if closed_day is not None:
            # 跨天后的第一句：把昨天的自述说出来，让"记得"变成可感知的事。
            self._maybe_speak(closed_day.summary, force=True, seconds=6.0)
        self.cognition_scheduler.sync_mode()
        self.cognition_scheduler.maybe_schedule(count)
        self.self_life.tick(
            closed_day=closed_day,
            autonomy_enabled=self._autonomy_enabled,
            paused=self.state.paused,
            finished=self._finished,
        )
        self.web_autonomy.tick()
        self._maybe_run_chosen_web_search()
        if count % 5 == 0 and not self.state.paused and not self.window.is_dragging:
            self._maybe_read_note()
        animation_changed = updated.activity is not before.activity
        if updated is not before or animation_changed:
            self._publish_state(update_animation=animation_changed)
        self._sync_motion()
        self._watch_activity_lines()
        self._watch_thinking()
        if count % 5 == 0:
            self._maybe_murmur(world)
        self._look_at_cursor(world)
        self._tick_micro_actions(world)
        if count % 30 == 0:
            self._maybe_social_bid(world)
        if count == 1 or count % self._heartbeat_log_every == 0:
            visibility = "显示" if self.window.isVisible() else "隐藏"
            logger.info(
                "异步心跳 #%d（窗口%s，%s）",
                count,
                visibility,
                self._status_summary(),
            )
        self.maintenance.log_health(count)
        if updated is before and not animation_changed:
            # 暂停等没有状态变化的心跳仍然刷新观察窗的实时标记。
            self._refresh_inspector_live()

    def _track_presence(self, world: WorldView | None) -> None:
        """用户离开/回来时让宠物有反应；只使用空闲时长这个粗粒度信号。"""

        if world is None or not world.has_presence:
            return
        threshold = (
            self.autonomy.config.away_after_seconds
            if self.autonomy is not None
            else 300.0
        )
        away = world.user_away(threshold)
        previous = self._user_away
        self._user_away = away
        if previous is not away and previous is True:
            self._maybe_speak(
                self._pick_line(PRESENCE_LINES), force=True, actions=DEFAULT_ACTIONS
            )
            try:
                self.state.record_event(
                    "user_returned",
                    "用户回到了电脑前",
                    {"idle_seconds": round(float(world.idle_seconds or 0.0), 1)},
                )
            except Exception:
                logger.exception("记录用户返回事件失败；不影响自主循环")

    def _observe_user_activity(self, world: WorldView | None, count: int) -> None:
        """周期性采样"用户在做什么"，并在活动结束时让宠物评论一句。

        采样本身是只读的 Win32 调用；是否读窗口标题完全由 ``ActivitySettings``
        决定，关闭后只按进程名归类。这里不写库、不写日志，落库交给维护对象。
        """

        service = self.user_activity
        if service is None or not service.enabled or self.state.paused:
            return
        if count % self._activity_every_ticks != 0:
            return
        try:
            settings = service.settings
            session = service.observe(
                read_user_activity(read_titles=settings.read_titles),
                idle_seconds=None if world is None else world.idle_seconds,
            )
        except Exception:
            logger.exception("采样用户活动失败；本轮按无活动信息处理")
            return
        if session is not None:
            if self.portrait is not None:
                # 刚结算了一段真实活动：立刻重算画像，别等五分钟节流。
                self.portrait.refresh(force=True)
            self.interaction.comment_on_activity(
                session.activity.kind,
                session.duration_seconds,
                topic=session.activity.topic,
            )

    def _notice_window_change(self, world: WorldView | None) -> None:
        """前台窗口换了（或同一应用换了文档）时，抬头朝那个窗口看一眼几秒。"""

        service = self.user_activity
        if service is None or not service.enabled or self.state.paused:
            return
        current = service.tracker.current
        if current is None or current.kind in ("away", "unknown", "pet"):
            return
        key = (current.key, current.topic)
        if key == self._last_window_key:
            return
        self._last_window_key = key
        # 正在赶路时，朝向必须跟着脚步；这时抬头看新窗口会和移动方向打架。
        if self.autonomy is not None and self.autonomy.motion_target is not None:
            return
        rect = None if world is None else world.foreground_rect
        if rect is None or self.window.is_dragging:
            return
        now = time.monotonic()
        if now - self._last_glance_at < 1.5:
            return
        self._last_glance_at = now
        x, y, width, height = rect
        self.window.hold_gaze(x + width // 2, y + height // 2, seconds=3.5)

    def _follow_audio(self) -> None:
        """把系统音频结论变成身体律动；只在媒体场景下真的跳。"""

        probe = self._audio_probe
        setter = getattr(self.window, "set_music_pulse", None)
        if probe is None or not callable(setter):
            return
        try:
            pulse = probe()
        except Exception:
            logger.exception("读取系统音频失败；本拍按安静处理")
            return
        if pulse is None:
            return
        level = float(getattr(pulse, "level", 0.0) or 0.0)
        bass = float(getattr(pulse, "bass", 0.0) or 0.0)
        beat = bool(getattr(pulse, "beat", False))
        available = bool(getattr(pulse, "available", False))
        music_like = bool(getattr(pulse, "music_like", False))

        kind: str | None = None
        if self.user_activity is not None:
            current = self.user_activity.tracker.current
            kind = None if current is None else current.kind
        media_scene = kind in ("video", "music") or (
            kind in (None, "browsing") and music_like
        )
        active = available and music_like and media_scene and not self.state.paused
        try:
            setter(level=level, bass=bass, beat=beat, active=active)
        except Exception:
            logger.exception("应用音频律动失败；本拍保持静止")

    # ------------------------------------------------------------------ 桌面气泡

    def _pick_line(self, lines: tuple[str, ...]) -> str:
        return self._speak_rng.choice(lines)

    def _on_web_spoken(self, reading: object) -> None:
        """只有气泡真的展示了，才允许随后的用户回应触发长期记忆晋升。"""

        service = self.web_impressions
        impression_id = getattr(reading, "impression_id", 0)
        if service is not None and isinstance(impression_id, int) and impression_id > 0:
            service.mark_spoken(impression_id)
        if self.workshop is not None:
            try:
                self.workshop.observe_web_reading(reading)
            except Exception:
                logger.exception("把上网见闻记进生活工坊失败；不影响上网与本地生活")

    def _maybe_speak(
        self,
        text: str,
        *,
        force: bool = False,
        seconds: float = 4.6,
        actions: tuple[tuple[str, str], ...] | None = None,
    ) -> bool:
        """在宠物旁说一句话；窗口隐藏、暂停或刚说过话时保持安静。"""

        if not text or not self.window.isVisible():
            return False
        if (
            not force
            and getattr(self, "companion", None) is not None
            and self.companion.focus_active
        ):
            return False
        # 用户点过"等会儿"之后，它自己发起的搭话一律让路；直接回应仍然照常。
        interaction = getattr(self, "interaction", None)
        if not force and interaction is not None and interaction.quiet:
            return False
        now = time.monotonic()
        if not force and now - self._last_speak_at < self._speak_min_interval:
            return False
        self._last_speak_at = now
        self.window.say(text, seconds=seconds, actions=actions)
        return True

    def _maybe_social_bid(self, world: WorldView | None) -> bool:
        """社交需要高、你在场且安静时，偶尔主动发一条带按钮的邀请。"""

        if getattr(self, "companion", None) is not None and self.companion.focus_active:
            return False
        bid = self.social_bids.offer(
            world=world,
            paused=self.state.paused,
            visible=self.window.isVisible(),
            quiet=self.interaction.quiet,
        )
        if bid is None:
            return False
        # 邀请不强行插队：刚说过话或正在拖动时，这次机会直接让给下一轮。
        if self.window.is_dragging:
            return False
        if self.agency is None:
            if not self._maybe_speak(
                bid.text, force=False, seconds=8.0, actions=bid.actions
            ):
                return False
        else:
            try:
                result = self.agency.perform(
                    AgencyCapability.SHOW_BUBBLE,
                    bid.text,
                    {
                        "text": bid.text,
                        "seconds": 8.0,
                        "actions": [[key, label] for key, label in bid.actions],
                    },
                )
            except Exception:
                logger.exception("受控社交邀请失败；本次保持安静")
                return False
            if not result.ok:
                return False
        self.social_bids.mark(bid)
        return True

    # ------------------------------------------------------------------ 受控动作

    def _agency_show_bubble(self, payload: Mapping[str, object]) -> bool:
        text = str(payload.get("text", ""))
        raw_actions = payload.get("actions")
        actions: tuple[tuple[str, str], ...] | None = None
        if isinstance(raw_actions, (list, tuple)):
            cleaned: list[tuple[str, str]] = []
            for item in raw_actions:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    cleaned.append((str(item[0]), str(item[1])))
            actions = tuple(cleaned) or None
        try:
            seconds = float(payload.get("seconds", 6.0))
        except (TypeError, ValueError):
            seconds = 6.0
        return self._maybe_speak(
            text, force=False, seconds=max(1.0, min(30.0, seconds)), actions=actions
        )

    def _agency_hide_bubble(self, _payload: Mapping[str, object]) -> bool:
        self.window.bubble.hide()
        return True

    def _agency_open_chat(self, _payload: Mapping[str, object]) -> bool:
        return self.open_chat() is not None

    def _agency_close_chat(self, _payload: Mapping[str, object]) -> bool:
        return self.window_lifecycle.close_chat()

    def undo_agency_action(self, action_id: int) -> bool:
        """撤销一条受控动作；结果通过快照里的 notice 显示。"""

        if self.agency is None:
            return False
        changed = self.agency.undo(action_id)
        self._refresh_inspector()
        return changed

    def _watch_activity_lines(self) -> None:
        """把“开始做事 / 没做成 / 完成目标”这些时刻翻译成桌面上一句话。"""

        if self.autonomy is None or not self._autonomy_enabled or self.state.paused:
            return
        outcome = self.autonomy.last_outcome
        if outcome is not None:
            workshop_outcome = self._maybe_run_workshop(outcome)
            if outcome.get("misstep"):
                self._maybe_speak(self._pick_line(MISSTEP_LINES), force=True)
            elif outcome.get("goal_abandoned"):
                self._maybe_speak(self._pick_line(ABANDON_LINES), force=True)
            elif outcome.get("goal_completed"):
                self._maybe_speak(self._pick_line(GOAL_DONE_LINES), force=True)
            elif workshop_outcome is not None and workshop_outcome.spoken_line:
                actions = (
                    (("works", "看作品"),)
                    if workshop_outcome.artifact is not None
                    else None
                )
                self._maybe_speak(workshop_outcome.spoken_line, actions=actions)
        active = self.autonomy.active
        if active is None:
            self._spoken_behavior_started_at = None
            return
        if active.started_at == self._spoken_behavior_started_at:
            return
        self._spoken_behavior_started_at = active.started_at
        lines = BEHAVIOR_LINES.get(active.behavior.value)
        if lines and self._speak_rng.random() < 0.75:
            self._maybe_speak(self._pick_line(lines))

    def _maybe_run_workshop(self, outcome: Mapping[str, object]) -> WorkshopOutcome | None:
        """自主行为结束时，把 PLAY/CREATE/STUDY/TIDY/REMEMBER 变成具体生活成果。"""

        if self.workshop is None:
            return None
        raw_behavior = outcome.get("behavior")
        if not isinstance(raw_behavior, str):
            return None
        try:
            behavior = Behavior(raw_behavior)
        except ValueError:
            return None
        try:
            return self.workshop.perform(
                behavior,
                success=not bool(outcome.get("misstep")),
            )
        except Exception:
            logger.exception("工坊活动执行失败；自主循环继续运行")
            return None

    def _maybe_run_chosen_web_search(self) -> None:
        """当自主行为是“上网查资料”时，真正触发一次内置搜索。"""

        active = self.autonomy.active if self.autonomy is not None else None
        if active is None or active.behavior is not Behavior.WEB_SEARCH:
            self._web_search_started_at = None
            return
        if active.started_at == self._web_search_started_at:
            return
        self._web_search_started_at = active.started_at
        try:
            started = self.web_autonomy.request_search()
        except Exception:
            logger.exception("按行动念头发起搜索失败；不影响本地行为")
            return
        if started:
            self._refresh_inspector()

    def _watch_thinking(self) -> None:
        """把"正在考虑"和"想起没做完的事"也变成桌面上一句话。

        同一个决策只说一次：用 ``started_at`` 作为身份，避免每秒重复开口。
        """

        if self.autonomy is None or not self._autonomy_enabled or self.state.paused:
            return
        pending = self.autonomy.pending_decision
        if pending is None:
            self._spoken_deliberation_at = None
        elif pending.started_at != self._spoken_deliberation_at:
            self._spoken_deliberation_at = pending.started_at
            if pending.changed_mind and self._speak_rng.random() < 0.7:
                self._maybe_speak(
                    self._pick_line(CHANGED_MIND_LINES), force=True, seconds=3.2
                )
            elif self._speak_rng.random() < 0.4:
                self._maybe_speak(
                    self._pick_line(DELIBERATION_LINES), force=True, seconds=3.2
                )
        # 真的去做一件"惦记着"的事时提一句，让它和之前的打断对得上。
        for intent in self.autonomy.intents:
            if intent.id in self._spoken_intent_ids:
                continue
            if intent.attempts <= 0 or intent.kind.value != "finish_behavior":
                continue
            self._spoken_intent_ids.add(intent.id)
            self._maybe_speak(self._pick_line(RESUME_INTENT_LINES), force=True, seconds=3.2)
            break

    def _maybe_murmur(self, world: WorldView | None) -> bool:
        """把心里的念头偶尔说出口；是否值得说、多久说一次由内心生活决定。"""

        thought = self.inner_life.propose(
            world=world,
            paused=self.state.paused,
            visible=self.window.isVisible(),
            dragging=self.window.is_dragging,
            quiet=self.interaction.quiet,
        )
        if thought is None:
            return False
        if not self._maybe_speak(
            thought.text,
            force=False,
            seconds=thought.seconds,
            actions=thought.actions or None,
        ):
            return False
        self.inner_life.mark(thought)
        self._refresh_inspector_live()
        return True

    # ------------------------------------------------------------------ 移动同步与开关

    def _look_at_cursor(self, world: WorldView | None) -> None:
        """鼠标在屏幕上时一直看着它；正在拖动或赶路时不打断。

        幅度由窗口自己夹取（最多倾斜几度），所以这里不再按距离提前退出：
        以前那个 420×260 的窗口会让光标稍微走远一点就"看不见"了。
        """

        if world is None or not world.has_cursor or self.window.is_dragging:
            return
        if self.window.gaze_held:
            # 正看着你刚切过去的窗口，别被每秒一次的心跳立刻拉回光标。
            return
        if self.autonomy is not None and self.autonomy.motion_target is not None:
            return
        self.window.look_at(int(world.cursor_x), int(world.cursor_y))

    def _tick_micro_actions(self, world: WorldView | None) -> None:
        """拖动或赶路时不插微动作，其余时候按自己的节拍做一点点小动作。"""

        busy = self.window.is_dragging or (
            self.autonomy is not None and self.autonomy.motion_target is not None
        )
        self.micro.maybe_act(
            paused=self.state.paused,
            busy=busy,
            idle_seconds=None if world is None else world.idle_seconds,
        )

    def _on_hover_changed(self, inside: bool) -> None:
        self._cursor_on_pet = bool(inside)
        self.interaction.on_hover(inside)

    def _on_petted(self) -> None:
        """点一下（没有拖动）算摸头；具体结算与连摸语气交给互动控制器。"""

        self.interaction.on_petted()
        try:
            self.state.record_event("user_petted", "用户摸了摸我", {"count": self.interaction.petted_count})
        except Exception:
            logger.exception("记录摸头事件失败；不影响即时反应")
        self._refresh_inspector()

    # ------------------------------------------------------------------ 人设、纸条与陪伴互动

    def save_persona_card(self, text: object) -> bool:
        """保存用户写的人设卡；只改起点文字，不重置已经长出的倾向。"""

        try:
            self.persona.save_card(text)
        except (TypeError, ValueError, OSError) as exc:
            self.window_lifecycle.settings_notice = f"保存人设卡失败：{str(exc)[:140]}"
            self._refresh_inspector()
            return False
        self.window_lifecycle.settings_notice = "人设卡已保存；下一次聊天会按新的起点说话，成长倾向不被重置。"
        logger.info("用户更新了人设卡")
        self._refresh_inspector()
        return True

    def leave_note(self, text: object) -> bool:
        try:
            message = self.companion.leave_note(text)
        except (TypeError, ValueError, OSError) as exc:
            self.window_lifecycle.settings_notice = f"纸条没放好：{str(exc)[:140]}"
            self._refresh_inspector()
            return False
        self.window_lifecycle.settings_notice = message
        logger.info("用户留下了一张小纸条")
        self._refresh_inspector()
        return True

    def submit_behavior_feedback(self, behavior: object, kind: object) -> bool:
        if not isinstance(behavior, str) or not isinstance(kind, str):
            return False
        try:
            reply = self.companion.behavior_feedback(behavior, kind)
        except ValueError as exc:
            self.window_lifecycle.settings_notice = f"行为反馈无效：{str(exc)[:120]}"
            self._refresh_inspector()
            return False
        if reply is None:
            return False
        self.window_lifecycle.settings_notice = "你的回应已记下，会慢慢影响它的性情。"
        self._present_companion_reply(reply)
        return True

    def _present_companion_reply(
        self,
        reply: CompanionReply,
        *,
        actions: tuple[tuple[str, str], ...] | None = None,
    ) -> None:
        try:
            self.window.flash_state(reply.animation, seconds=1.2)
        except Exception:
            logger.exception("播放互动动画失败；继续显示气泡")
        self._maybe_speak(reply.text, force=True, seconds=reply.seconds, actions=actions)
        self.persona.invalidate()
        self._refresh_inspector()

    def _set_focus_controls(self, active: bool) -> None:
        for target in (self.window, self.tray):
            setter = getattr(target, "set_focus_active", None)
            if callable(setter):
                setter(bool(active))

    def _finish_focus(self, reply: CompanionReply) -> None:
        if self._focus_did_pause and self.state.paused:
            self.toggle_pause()
        self._focus_did_pause = False
        self._set_focus_controls(self.companion.focus_active)
        self._present_companion_reply(reply)

    def _maybe_read_note(self) -> None:
        if not self.window.isVisible() or self.window.is_dragging:
            return
        try:
            reply = self.companion.read_note_if_due()
        except Exception:
            logger.exception("发现小纸条失败；下次心跳再试")
            return
        if reply is not None:
            logger.info("宠物读到了用户留下的小纸条")
            self._present_companion_reply(reply)

    def _on_companion_action(self, key: str) -> None:
        """右键/托盘/观察窗的互动入口；全部是用户主动触发的本地行为。"""

        if self._finished or not self.state.is_started or not isinstance(key, str):
            return
        if key in {"focus15", "focus25"}:
            minutes = 15 if key == "focus15" else 25
            try:
                reply = self.companion.start_focus(minutes)
            except ValueError as exc:
                logger.warning("陪伴专注未开始：%s", exc)
                return
            if not self.state.paused:
                self._focus_did_pause = True
                self.toggle_pause()
            else:
                self._focus_did_pause = False
            self._set_focus_controls(True)
            self._present_companion_reply(reply)
            logger.info("开始陪伴专注 %d 分钟（已暂停自主活动）", minutes)
            return
        if key == "focus_stop":
            reply = self.companion.stop_focus(completed=False)
            if reply is not None:
                self._finish_focus(reply)
                logger.info("用户提前结束了陪伴专注")
            return
        if key == "rps":
            self._present_companion_reply(self.companion.start_rps(), actions=RPS_ACTIONS)
            return
        if key in {"praise", "treat", "call_name"}:
            try:
                reply = self.companion.quick_action(key)
            except ValueError as exc:
                logger.warning("快捷互动无效：%s", exc)
                return
            self._present_companion_reply(reply)
            return
        logger.debug("忽略未知的互动动作：%s", key)

    # ------------------------------------------------------------------ 自改工坊（聊天提案，用户确认后才应用）

    def _on_user_message(self, text: str) -> None:
        """记录用户消息；明确的改项目请求另行生成待确认提案，不阻塞聊天回复。"""

        try:
            self.portrait.note_user_message(text)
        except Exception:
            logger.exception("记录用户画像消息失败；不影响聊天")
        service = self.selfdev
        if service is None or not service.accepts_chat(text):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(service.maybe_propose(text), name="pet-selfdev-proposal")
        self._selfdev_tasks.add(task)
        task.add_done_callback(self._on_selfdev_proposal_done)
        self._selfdev_notice = "正在把你的改动想法整理成提案草稿…"
        self._refresh_inspector()

    def _on_selfdev_proposal_done(self, task: asyncio.Task[object]) -> None:
        self._selfdev_tasks.discard(task)
        if task.cancelled():
            return
        proposal: SelfDevProposal | None = None
        try:
            result = task.result()
            proposal = result if isinstance(result, SelfDevProposal) else None
        except Exception:
            logger.exception("自改提案后台任务异常结束")
        if proposal is not None:
            self._selfdev_notice = f"新提案 #{proposal.id}《{proposal.title}》等你确认。"
            self._maybe_speak(
                "我把你刚才说的改动整理成了一份提案，到观察窗「自改工坊」看看差异再决定。",
                force=False,
                seconds=8.0,
                actions=(("selfdev", "看提案"),),
            )
        else:
            self._selfdev_notice = "这次没有形成可用的提案；项目文件没有被改动。"
        self._refresh_inspector()

    def _request_selfdev_apply(self, proposal_id: int) -> bool:
        """观察窗点“应用”后的入口；测试在后台线程跑，期间不阻塞桌面。"""

        service = self.selfdev
        if service is None or not service.available:
            return False
        if proposal_id in self._selfdev_applying:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            result = service.apply(proposal_id)
            return result is not None
        self._selfdev_applying.add(proposal_id)
        self._selfdev_notice = (
            f"正在隔离副本测试提案 #{proposal_id}… 测试通过前不会改真实文件。"
        )
        self._refresh_inspector()
        task = loop.create_task(
            asyncio.to_thread(service.apply, proposal_id),
            name=f"pet-selfdev-apply-{proposal_id}",
        )
        self._selfdev_tasks.add(task)

        def on_done(finished: asyncio.Task[object], pid: int = proposal_id) -> None:
            self._selfdev_tasks.discard(finished)
            self._selfdev_applying.discard(pid)
            if finished.cancelled():
                return
            result: SelfDevProposal | None = None
            try:
                value = finished.result()
                result = value if isinstance(value, SelfDevProposal) else None
            except Exception:
                logger.exception("应用自改提案的后台任务异常结束")
            if result is not None and result.status is ProposalStatus.APPLIED:
                self._selfdev_notice = (
                    f"提案 #{pid}《{result.title}》已应用，隔离测试全部通过；可随时撤销。"
                )
                self._maybe_speak(
                    "刚才的改动通过了全部测试并写回来了。不放心的话可以到自改工坊撤销。",
                    force=False,
                    seconds=7.0,
                )
            elif result is not None:
                self._selfdev_notice = (
                    f"提案 #{pid} 未应用：{result.error or '隔离测试未通过'}；真实文件保持原样。"
                )
            else:
                self._selfdev_notice = f"提案 #{pid} 未能应用；真实文件保持原样。"
            self._refresh_inspector()

        task.add_done_callback(on_done)
        return True

    def reject_selfdev_proposal(self, proposal_id: int) -> bool:
        service = self.selfdev
        if service is None:
            return False
        try:
            result = service.reject(proposal_id)
        except Exception:
            logger.exception("放弃自改提案失败")
            return False
        ok = result is not None and result.status is ProposalStatus.REJECTED
        if ok:
            self._selfdev_notice = f"已放弃提案 #{proposal_id}，项目文件保持原样。"
        self._refresh_inspector()
        return ok

    def revert_selfdev_proposal(self, proposal_id: int) -> bool:
        service = self.selfdev
        if service is None:
            return False
        try:
            result = service.revert(proposal_id)
        except Exception:
            logger.exception("撤销自改提案失败")
            return False
        ok = result is not None and result.status is ProposalStatus.REVERTED
        if ok:
            self._selfdev_notice = f"已撤销提案 #{proposal_id}，原文件已恢复。"
        elif result is not None and result.error:
            self._selfdev_notice = f"没能撤销提案 #{proposal_id}：{result.error}"
        self._refresh_inspector()
        return ok

    def _on_bubble_action(self, key: str) -> None:
        """气泡快捷按钮：本地即时回应；“聊两句”才打开聊天窗。"""

        rps_reply: CompanionReply | None = None
        if key == "works":
            # 用户主动点“看作品”才打开观察窗，并直接落到生活工坊页签。
            self.open_inspector(tab="workshop")
            handled = True
        elif key == "selfdev":
            # 用户主动点“看提案”才打开观察窗，并直接落到自改工坊页签。
            self.open_inspector(tab="selfdev")
            handled = True
        elif isinstance(key, str) and key.startswith("rps_"):
            rps_reply = self.companion.play_rps(key)
            if rps_reply is None:
                return
            handled = True
        else:
            handled = self.interaction.on_bubble_action(key)
            if key == "talk":
                # 只有用户真的点了这个按钮才会开聊天窗，不是模型/宠物自行抢焦点。
                self.open_chat()
                handled = True
        if not handled:
            logger.debug("忽略未知的气泡按钮：%s", key)
            return
        try:
            self.state.record_event(
                "bubble_action", f"用户回应了气泡按钮：{key}", {"key": key}
            )
        except Exception:
            logger.exception("记录气泡回应事件失败；不影响互动")
        if rps_reply is not None:
            self._present_companion_reply(rps_reply)
        else:
            self.cognition_scheduler.note_bubble_action(key)
            self._refresh_inspector()

    def _on_arrived(self) -> None:
        """移动控制器到达目标后的回调：结算自主步骤并刷新动画。"""

        if self.autonomy is None:
            return
        if self.autonomy.mark_arrived():
            self._publish_state(update_animation=True)

    def _sync_motion(self) -> None:
        """把"现在能不能动"同步给移动控制器（暂停/隐藏/自主开关/未开始）。"""

        self.motion.sync(
            enabled=self._autonomy_enabled,
            paused=self.state.paused,
            started=self.state.is_started,
            finished=self._finished,
            autonomy=self.autonomy,
            window=self.window,
        )

    def _on_visibility_changed(self, visible: bool) -> None:
        if self.tray is not None:
            self.tray.set_pet_visible(visible)
        self._sync_motion()
        logger.info("宠物窗口已%s", "显示" if visible else "隐藏")

    def _on_position_committed(self, x: int, y: int) -> None:
        try:
            self.state.save_window_position(x, y, record=True)
        except Exception:
            logger.exception("保存宠物位置失败；仍继续运行")
        if self.autonomy is not None and self._autonomy_enabled:
            if self.autonomy.interrupt_active("用户拖动宠物"):
                self._sync_motion()

    def _set_autonomy_enabled(
        self, enabled: bool, *, interrupt_reason: str | None = None
    ) -> None:
        if self.autonomy is None or enabled == self._autonomy_enabled:
            return
        self._autonomy_enabled = enabled
        if not enabled:
            self.autonomy.interrupt_active(interrupt_reason or "用户暂停自主活动")
        self._sync_motion()

    def set_activity(self, name: str) -> None:
        """手动选择活动：自动进入手动预览，避免下一拍就被自主行为覆盖。"""

        try:
            activity = Activity(name)
        except ValueError:
            logger.warning("忽略未知的活动请求：%s", name)
            return
        was_paused = self.state.paused
        if self.autonomy is not None:
            self._set_autonomy_enabled(False, interrupt_reason="手动预览活动")
        self.state.set_activity(activity, reason="手动预览")
        self._publish_state(
            update_animation=True, update_window_pause=was_paused
        )
        self._sync_motion()
        logger.info(
            "手动预览活动 %s：%s",
            activity.value,
            describe_state(self.state.current, paused=self.state.paused),
        )

    def toggle_autonomy(self) -> None:
        if self.autonomy is None:
            return
        if self._autonomy_enabled:
            self._set_autonomy_enabled(False, interrupt_reason="用户暂停自主活动")
            self._publish_state()
            logger.info("已暂停自主活动，保留当前动画和状态演化")
        else:
            self._autonomy_enabled = True
            self.autonomy.resume_after_pause()
            self._publish_state()
            self._sync_motion()
            logger.info("已恢复自主活动")

    def toggle_pause(self) -> None:
        paused = self.state.toggle_pause()
        if self.autonomy is not None:
            if paused and self._autonomy_enabled:
                self.autonomy.tick(world=self._world_snapshot(), paused=True)
                self.autonomy.flush()
        self._publish_state(update_window_pause=True)
        self._sync_motion()
        logger.info("%s", "已暂停动画与状态时间" if paused else "已继续动画与状态时间")

    def toggle_visibility(self) -> None:
        if self.window.isVisible():
            self.window.hide()
        else:
            self.window.show()
            self.window.raise_()
        self._sync_motion()

    # ------------------------------------------------------------------ 退出与主循环

    def request_quit(self) -> None:
        if not self._quit_event.is_set():
            logger.info("收到退出请求")
            self._quit_event.set()

    def _persist_on_shutdown(self) -> None:
        if not self.state.is_started:
            return
        if self.autonomy is None:
            if not self.state.paused:
                self.state.tick()
        elif self._autonomy_enabled and not self.state.paused:
            self.state.tick()
        self.maintenance.consolidate_memory()
        self.state.flush()
        if self.autonomy is not None:
            self.autonomy.prepare_shutdown()
        self.state.save_window_position(self.window.x(), self.window.y(), record=False)
        self.state.record_event(
            "app_stopped",
            "正常退出，状态和窗口位置已保存",
            {"revision": self.state.current.revision},
        )

    async def run(self) -> None:
        """显示窗口并等待退出；无论正常退出还是出错都尝试保存与清理。"""

        heartbeat_task: asyncio.Task[None] | None = None
        quit_wait: asyncio.Task[bool] | None = None
        try:
            if not self.state.is_started:
                self.state.start()
            if self.autonomy is not None and not self.autonomy.started:
                self.autonomy.start()
            self.motion.ensure_window_visible()
            self.maintenance.consolidate_memory()
            self._publish_state(update_animation=True, update_window_pause=True)
            logger.info(
                "Project Pet %s 启动：%s", CURRENT_STAGE, self._status_summary()
            )
            self.window.show()
            if self._open_chat_on_start:
                self.open_chat()
            if self._open_inspector_on_start:
                self.open_inspector()
            if self._open_changelog_on_start:
                self.open_changelog()
            heartbeat_task = asyncio.create_task(
                self._heartbeat.run(), name="pet-heartbeat"
            )
            quit_wait = asyncio.create_task(
                self._quit_event.wait(), name="pet-quit-wait"
            )
            done, _ = await asyncio.wait(
                {heartbeat_task, quit_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat_task in done and quit_wait not in done:
                if heartbeat_task.cancelled():
                    raise RuntimeError("异步心跳在未请求退出时被取消")
                error = heartbeat_task.exception()
                if error is not None:
                    raise RuntimeError("异步心跳异常停止") from error
                raise RuntimeError("异步心跳在未请求退出时提前结束")
        finally:
            self.motion.stop()
            if quit_wait is not None and not quit_wait.done():
                quit_wait.cancel()
                await asyncio.gather(quit_wait, return_exceptions=True)
            await self._heartbeat.stop()
            await self.cognition_scheduler.shutdown()
            await self.self_life.shutdown()
            await self.web_autonomy.shutdown()
            pending_selfdev = list(self._selfdev_tasks)
            for task in pending_selfdev:
                if not task.done():
                    task.cancel()
            if pending_selfdev:
                await asyncio.gather(*pending_selfdev, return_exceptions=True)
            if self._audio_close is not None:
                try:
                    self._audio_close()
                except Exception:
                    logger.warning("关闭系统音频感知失败")
            if self.cognition is not None:
                try:
                    await self.cognition.close()
                except Exception:
                    logger.warning("关闭认知客户端失败")
            try:
                self._persist_on_shutdown()
            except Exception:
                logger.exception("退出时保存状态失败")
            try:
                if self.tray is not None:
                    self.tray.hide()
                self.window_lifecycle.close_all()
                self.window.close()
            finally:
                try:
                    self.state.close()
                except Exception:
                    logger.exception("关闭状态存储失败")
                self._finished = True
                logger.info("Project Pet 已干净退出")
                self.app.quit()
