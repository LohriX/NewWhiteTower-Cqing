"""程序入口：加载素材与持久化状态，组装 Qt/asyncio 运行时。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from qasync import QEventLoop

from project_pet.application.activity_settings import load_activity_settings
from project_pet.application.companion import CompanionService
from project_pet.application.agency import (
    AgencyConfigError,
    AgencyService,
    agency_config_path,
    load_agency_config,
)
from project_pet.application.runtime import PetRuntime
from project_pet.application.persona import PersonaService
from project_pet.application.selfdev import (
    SelfDevConfigError,
    SelfDevService,
    load_selfdev_config,
    resolve_workspace,
)
from project_pet.application.self_model import SelfModelService
from project_pet.selfhood.service import SelfhoodService
from project_pet.application.user_activity import UserActivityService
from project_pet.application.user_portrait import UserPortraitService
from project_pet.application.web_impressions import WebImpressionService
from project_pet.application.web_reading import WebReadingService, web_config_path
from project_pet.application.web_search import WebSearchService, search_config_path
from project_pet.application.workshop import WorkshopService
from project_pet.autonomy.service import AutonomyService
from project_pet.cognition.client import OpenAICompatibleClient
from project_pet.cognition.config import (
    CognitionConfig,
    ConfigurationError,
    cognition_config_path,
    load_cognition_config,
)
from project_pet.cognition.models import ROLE_LABELS
from project_pet.cognition.service import CognitionService
from project_pet.domain.models import describe_state
from project_pet.domain.agency import AgencyConfig
from project_pet.environment.desktop import DesktopSensor
from project_pet.environment.audio import AudioSensor
from project_pet.environment.world import ScreenRect, normalize_window_position
from project_pet.infrastructure.logging_setup import configure_logging
from project_pet.infrastructure.paths import default_pet_dir, user_data_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import AnimationError, load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.environment.uia import read_scene_text
from project_pet.environment.web import (
    WebConfigError,
    load_web_config,
)
from project_pet.environment.search import SearchConfigError, load_search_config
from project_pet.presentation.screenshot import capture_for_request
from project_pet.presentation.tray import PetTray
from project_pet.release_notes import CURRENT_STAGE, CURRENT_VERSION
from project_pet.state.service import PetStateService

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="project-pet",
        description=f"Project Pet {CURRENT_STAGE}：具有本地自主行为、长期记忆、可选 LLM 对话与浅色控制台的桌面宠物",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"Project Pet {CURRENT_VERSION}（{CURRENT_STAGE}）",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="输出更详细的调试日志",
    )
    parser.add_argument(
        "--chat",
        action="store_true",
        help="启动后立即打开聊天窗口",
    )
    parser.add_argument(
        "--inspector",
        action="store_true",
        help="启动后立即打开“思维与行动”观察窗",
    )
    parser.add_argument(
        "--changelog",
        action="store_true",
        help="启动后立即打开更新日志窗口",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    return run(
        debug=args.debug,
        open_inspector=args.inspector,
        open_changelog=args.changelog,
        open_chat=args.chat,
    )


def run(
    *,
    debug: bool = False,
    open_inspector: bool = False,
    open_changelog: bool = False,
    open_chat: bool = False,
) -> int:
    log_path = configure_logging(debug=debug)
    logger.info("日志文件：%s", log_path if log_path is not None else "仅控制台")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Project Pet")
    app.setOrganizationName("Project Pet")
    app.setQuitOnLastWindowClosed(False)

    asset_dir = default_pet_dir()
    try:
        animation_set = load_animation_set(asset_dir)
    except AnimationError as exc:
        logger.error("动画素材加载失败：%s", exc)
        return 2

    db_path = user_data_dir() / "pet.db"
    store: SQLiteStateStore | None = None
    try:
        store = SQLiteStateStore(db_path)
        state = PetStateService(store)
        initial = state.start()
        window = PetWindow(
            animation_set, asset_dir, initial_state=initial.activity.value
        )
    except AnimationError as exc:
        logger.error("动画素材加载失败：%s", exc)
        if store is not None:
            store.close()
        return 2
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError) as exc:
        logger.error("状态数据库初始化失败（%s）：%s", db_path, exc)
        if store is not None:
            store.close()
        return 3

    window.set_status_text(describe_state(initial))
    saved_position = state.window_position
    if saved_position is None or not window.restore_position(saved_position, app.screens()):
        screen = app.primaryScreen()
        saved_rects = tuple(
            ScreenRect(
                candidate.availableGeometry().x(),
                candidate.availableGeometry().y(),
                candidate.availableGeometry().width(),
                candidate.availableGeometry().height(),
            )
            for candidate in app.screens()
        )
        if saved_position is not None and saved_rects:
            safe_x, safe_y = normalize_window_position(
                saved_position[0],
                saved_position[1],
                window.width(),
                window.height(),
                saved_rects,
                margin=16,
                fallback_margin=48,
            )
            window.move(safe_x, safe_y)
            logger.info(
                "保存的窗口位置 (%d, %d) 当前不可完整显示，已调整到 (%d, %d)",
                saved_position[0],
                saved_position[1],
                safe_x,
                safe_y,
            )
        elif screen is not None:
            window.place_on_screen(screen)
    logger.info("状态数据库：%s（版本 revision=%d）", db_path, initial.revision)

    tray: PetTray | None = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = PetTray(
            window.tray_icon(), parent=app, initial_activity=initial.activity.value
        )
        tray.show()
    else:
        logger.warning("系统托盘当前不可用；仍可通过宠物右键菜单退出")

    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    memory = MemoryService(state, store.memory)
    web_impressions = WebImpressionService(state, store.web_impressions, memory)
    # 用户活动感知：默认开启、标题只在内存里分类，落库的只有摘要。
    activity_settings = load_activity_settings()
    user_activity = UserActivityService(
        store.user_activity,
        memory=memory,
        settings=activity_settings,
    )
    # 后台观察：从活动会话派生画像；只读、0 token，不新增采集。
    user_portrait = UserPortraitService(state, user_activity)
    # 自主引擎读取"你在做什么"的只读信号；没有信号时行为分布与以前一致。
    autonomy = AutonomyService(
        state,
        store,
        memory_echo=memory.behavior_echo,
        user_signal=user_activity.signal,
        wish_provider=store.latest_goal_wish,
    )
    # 人设卡是用户给的起点；五条倾向从真实经历只读派生，并小幅影响自主选择。
    persona = PersonaService(
        state,
        autonomy,
        message_provider=lambda limit: store.cognition.list_messages(limit=limit),
    )
    autonomy.set_trait_bias_provider(persona.behavior_bias)
    companion = CompanionService(state, memory=memory)
    # 自我连续性：情绪、长期项目、信念、章节与关系记忆共用一份状态。
    # 有 reflect 角色时先让第一次独处尝试提出自己的项目；没有模型时立刻给本地种子。
    selfhood = SelfhoodService(
        store.selfhood,
        state,
        memory=memory,
        dialogue_provider=lambda limit: store.cognition.list_messages(limit=limit),
        persona_provider=persona.prompt_block,
        seed_projects=False,
    )
    # 自主生活工坊：兴趣轨迹、小游戏/创作/实验、作品收藏与自己的小房间。
    # 完全本地运行；有模型时也只是在既有行为里多一种具体的生活结果。
    workshop = WorkshopService(store.workshop, state, memory=memory)
    workshop.start()
    # 对话里引用的“我刚才做了什么/还惦记什么”全部来自本机事实，不另外保存人格。
    self_model = SelfModelService(
        state,
        autonomy,
        dialogue_provider=lambda limit: store.cognition.list_messages(limit=limit),
        user_activity_provider=user_activity.current_context,
        user_portrait_provider=user_portrait.summary_line,
        user_answer_provider=user_portrait.answer_line,
        selfhood=selfhood,
    )

    # 一次构造、处处复用：屏幕结论与鼠标轨迹都靠它持有状态。
    sensor = DesktopSensor()
    audio = AudioSensor(enabled=activity_settings.follow_audio)
    audio.start()

    def sight_phrase() -> str | None:
        """它此刻看到的东西：屏幕结论 + 鼠标动向，各一句。"""

        parts: list[str] = []
        if sensor.vision is not None:
            parts.append(sensor.vision.describe())
        if sensor.pointer is not None:
            parts.append(sensor.pointer.describe())
        return " · ".join(parts) or None

    def build_cognition(config: CognitionConfig) -> CognitionService | None:
        if not config.enabled:
            return None
        client = OpenAICompatibleClient(config, store.cognition)
        return CognitionService(
            state,
            memory,
            autonomy,
            store.cognition,
            client,
            config=config,
            user_activity_provider=user_activity.current_context,
            sight_provider=sight_phrase,
            audio_provider=lambda: audio.poll().describe(),
            self_narrative_provider=self_model.prompt_block,
            workshop_provider=workshop.prompt_block,
            web_impressions=web_impressions,
            persona_provider=persona.prompt_block,
            screen_capture=capture_for_request,
            scene_text_provider=read_scene_text,
        )

    cognition: CognitionService | None = None
    try:
        cognition_config = load_cognition_config(cognition_config_path())
        if cognition_config.enabled:
            cognition = build_cognition(cognition_config)
            logger.info(
                "认知层已启用（角色：%s）；普通自主 tick 不调用 LLM",
                "、".join(
                    ROLE_LABELS.get(role.value, role.value)
                    for role in cognition_config.roles
                ),
            )
        else:
            logger.info("未启用认知模型，保持纯本地模式")
    except ConfigurationError as exc:
        # 配置错误只影响可选认知能力；本地自主循环、观察窗与记忆继续工作。
        logger.warning("认知配置无效，按纯本地模式启动：%s", exc)
        cognition = None
    if cognition is None or not getattr(cognition, "reflect_enabled", False):
        selfhood.ensure_seed_project()

    # 自改工坊：聊天只生成待确认提案；用户点“应用”后才在隔离副本测试并尝试写回。
    # 工作区必须来自源码 checkout；打包后的只读/临时目录不会自动成为可改项目。
    selfdev: SelfDevService | None = None
    try:
        selfdev_config = load_selfdev_config()
        workspace = resolve_workspace(selfdev_config.workspace)
        selfdev = SelfDevService(
            store.selfdev,
            state,
            cognition,
            workspace=workspace,
            backup_root=user_data_dir() / "selfdev_backups",
            enabled=selfdev_config.enabled,
            max_proposals_per_day=selfdev_config.max_proposals_per_day,
        )
        if selfdev.available:
            logger.info(
                "自改工坊已启用：只生成待确认提案；工作区 %s；每日最多 %d 个提案",
                workspace,
                selfdev_config.max_proposals_per_day,
            )
        else:
            logger.info("自改工坊未启用或没有可编辑源码工作区")
    except SelfDevConfigError as exc:
        logger.warning("自改工坊配置无效，保持关闭：%s", exc)
        selfdev = None

    # 行动权限：配置损坏时回退保守默认值（不执行任何外部动作），并保持审计可用。
    agency_path = agency_config_path()
    try:
        agency_config = load_agency_config(agency_path)
    except AgencyConfigError as exc:
        logger.warning("行动权限配置无效，按保守默认值运行：%s", exc)
        agency_config = AgencyConfig()
    agency = AgencyService(store.agency, agency_config, config_path=agency_path)

    # 只读上网：默认关闭；坏配置或非公网源只关闭联网，不影响本地自主与聊天。
    web_reading: WebReadingService | None = None
    try:
        web_config = load_web_config(web_config_path())
        if web_config.enabled:
            web_reading = WebReadingService(state, web_config, impressions=web_impressions)
            logger.info(
                "只读上网已启用：%d 个订阅源，每 %d 分钟最多一次，每日最多 %d 次；不执行网页指令",
                len(web_config.sources),
                web_config.cooldown_minutes,
                web_config.max_reads_per_day,
            )
        else:
            logger.info("未启用只读上网（web.json 未开启或无订阅源）")
    except WebConfigError as exc:
        logger.warning("只读上网配置无效，保持关闭：%s", exc)

    # 固定模板搜索：默认关闭；主题只来自用户配置，唯一端点是必应中文 RSS。
    web_search: WebSearchService | None = None
    try:
        search_config = load_search_config(search_config_path())
        if search_config.enabled:
            def next_curiosity_query():
                own = workshop.next_search_query()
                if own is not None:
                    return own
                return selfhood.next_curiosity_query()

            def curiosity_used(query) -> None:
                if workshop.mark_search_explored(query):
                    return
                selfhood.mark_curiosity_explored(query)

            web_search = WebSearchService(
                state,
                search_config,
                impressions=web_impressions,
                curiosity_provider=next_curiosity_query,
                curiosity_used=curiosity_used,
            )
            logger.info(
                "固定模板只读搜索已启用：%d 个主题，每 %d 分钟最多一次，每日最多 %d 次；兴趣足够时校验链接后读正文摘录",
                len(search_config.topics),
                search_config.cooldown_minutes,
                search_config.max_searches_per_day,
            )
        else:
            logger.info("未启用自主搜索（search.json 未开启或没有主题）")
    except SearchConfigError as exc:
        logger.warning("自主搜索配置无效，保持关闭：%s", exc)
    runtime = PetRuntime(
        app,
        window,
        state,
        tray,
        autonomy=autonomy,
        memory=memory,
        cognition=cognition,
        agency=agency,
        wish_store=store,
        user_activity=user_activity,
        user_portrait=user_portrait,
        self_model=self_model,
        selfhood=selfhood,
        web_reading=web_reading,
        web_search=web_search,
        web_impressions=web_impressions,
        workshop=workshop,
        selfdev=selfdev,
        persona=persona,
        companion=companion,
        world_probe=lambda: sensor.capture(app, window),
        pointer_probe=lambda: sensor.poll_pointer(),
        audio_probe=audio.poll,
        audio_close=audio.close,
        open_chat_on_start=open_chat,
        open_inspector_on_start=open_inspector,
        open_changelog_on_start=open_changelog,
    )
    runtime_task: asyncio.Task[None] | None = None

    def report_runtime_failure(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            logger.warning("运行任务被取消")
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "运行任务异常退出：%s",
                error,
                exc_info=(type(error), error, error.__traceback__),
            )

    try:
        with loop:
            runtime_task = loop.create_task(runtime.run(), name="pet-runtime")
            runtime_task.add_done_callback(report_runtime_failure)
            try:
                loop.run_forever()
            except KeyboardInterrupt:
                logger.info("收到键盘中断，正在退出")
                runtime.request_quit()
                if not runtime_task.done():
                    try:
                        loop.run_until_complete(
                            asyncio.wait_for(runtime_task, timeout=3.0)
                        )
                    except (asyncio.TimeoutError, asyncio.CancelledError):
                        logger.warning("退出清理未在限定时间内结束")
            finally:
                leftover = [
                    task for task in asyncio.all_tasks(loop) if not task.done()
                ]
                for task in leftover:
                    task.cancel()
                if leftover:
                    loop.run_until_complete(
                        asyncio.gather(*leftover, return_exceptions=True)
                    )
    except Exception:
        logger.exception("程序启动或运行失败")
        return 1

    if runtime_task is None or runtime_task.cancelled():
        return 1
    return 1 if runtime_task.exception() is not None else 0
