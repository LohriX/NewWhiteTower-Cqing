from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QProgressBar, QScrollArea, QWidget

from _helpers import FakeClock, boot_engine, make_world, tick_for

from project_pet.application.inspector import ContextStatView, InspectorService
from project_pet.application.settings import CognitionSettingsView
from project_pet.application.agency import AgencyService
from project_pet.autonomy.models import Behavior
from project_pet.cognition.models import ChatMessage, MessageKind, MessageRole
from project_pet.domain.agency import AgencyCapability, AgencyConfig, AgencyLevel
from project_pet.domain.models import ActivityLogEntry
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.observer_window import (
    TAB_DECISION,
    TAB_GROWTH,
    TAB_KEYS,
    TAB_LIFE,
    TAB_LOG,
    TAB_MANUAL,
    TAB_MEMORY,
    TAB_RECORDS,
    TAB_SELFDEV,
    TAB_SETTINGS,
    TAB_WEB,
    TAB_WORKSHOP,
    InspectorWindow,
    event_category,
)
from project_pet.presentation.pet_window import PetWindow
from project_pet.presentation.tray import PetTray


def _live_snapshot(tmp_path: Path, *, advance_seconds: int = 3):
    clock = FakeClock()
    store, state, engine = boot_engine(tmp_path, clock)
    inspector = InspectorService(state, engine, clock=clock)
    engine.tick(world=make_world(clock))
    tick_for(engine, clock, advance_seconds)
    return store, state, engine, clock, inspector.snapshot()


def test_window_renders_live_state_goal_decision_and_sidebar(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.show_inspector(snapshot)
    qapp.processEvents()
    assert window.isVisible()
    assert window.snapshot is snapshot
    assert window.tabs.count() == 4
    assert [window.tabs.tabText(i) for i in range(4)] == [
        "决策与成长",
        "生活与探索",
        "记忆与足迹",
        "设置与项目",
    ]
    assert window._life_workspace.page_keys == ("workshop", "web")
    assert window._records_workspace.page_keys == ("memory", "log")
    assert window._settings_project_workspace.page_keys == ("settings", "selfdev")
    assert window._life_workspace.current_key == "workshop"
    assert window._records_workspace.current_key == "memory"
    assert window._settings_project_workspace.current_key == "settings"
    assert window.snapshot.memory_overview is None and window.snapshot.memories == ()
    assert window.windowTitle() == "Project Pet · 思维与行动"
    assert "自主生活中 · 正在观察四周" == window._status_badge.text()

    state = snapshot.state
    assert window._activity_label.text() == "思考"
    assert "当前动画 · think" in window._activity_caption.text()
    assert "好奇" in window._mood_pill.text()
    assert window._energy_value.text() == f"{state.energy:.0f} / 100"
    assert window._energy_bar.value() == int(round(state.energy * 10))
    assert window._curiosity_value.text() == f"{state.curiosity:.0f} / 100"
    assert window._curiosity_bar.value() == int(round(state.curiosity * 10))
    assert window._social_value.text() == f"{state.social:.0f} / 100"
    assert window._social_bar.value() == int(round(state.social * 10))
    assert window._focus_value.text() == f"{state.focus:.0f} / 100"
    assert window._focus_bar.value() == int(round(state.focus * 10))
    assert window.findChild(QProgressBar, "stateSocialBar") is window._social_bar
    assert window.findChild(QProgressBar, "stateFocusBar") is window._focus_bar
    assert len(window._interest_rows) == len(state.interests) == 3
    assert window._interest_rows[0][0].text() == f"{state.interests[0][1] * 100:.1f}%"

    assert snapshot.current_goal is not None
    assert window._goal_title.text() == "探索一个新角落"
    assert "它自己创建 · 进行中" in window._goal_meta.text()
    assert window._goal_bar.value() == 0
    plan_labels = [
        window._goal_plan_layout.itemAt(i).widget().text()
        for i in range(window._goal_plan_layout.count())
    ]
    assert len(plan_labels) == 3 and "四处张望" in plan_labels[0]
    assert "下一步" in plan_labels[0] and "○" in plan_labels[1]

    active = snapshot.active_behavior
    assert active is not None and active.behavior is Behavior.OBSERVE
    assert window._active_label.text() == "观察四周"
    assert active.reason in window._active_reason.text()
    assert window._active_countdown.isVisibleTo(window)
    assert "已进行 3.0 / 8.0 秒" in window._active_countdown.text()
    assert "还剩 5.0 秒" in window._active_countdown.text()
    assert window._active_bar.value() == int(round(active.elapsed_seconds / active.duration_seconds * 1000))

    decision = snapshot.decision
    assert decision is not None and decision.score is not None
    assert window._decision_title.text() == "观察四周"
    assert window._decision_score.text() == f"综合 {decision.score:+.3f}"
    assert "推进目标" in window._decision_reason.text()
    assert "目标「探索一个新角落」" in window._decision_meta.text()
    assert "8.0 秒" in window._decision_meta.text()
    # 只渲染真正参与了这次判断的因素；0 值不再占行。
    visible = [part for part in decision.components if part.value != 0.0]
    assert visible
    assert window._score_rows_layout.count() == len(visible)
    # 按标签取行，而不是按下标：只有非零因素会出现，下标会随状态变化。
    rows: dict[str, str] = {}
    for index in range(window._score_rows_layout.count()):
        row = window._score_rows_layout.itemAt(index).layout()
        rows[row.itemAt(0).widget().text()] = row.itemAt(3).widget().text()
    assert set(rows) == {part.label for part in visible}
    assert rows["当前目标的推进加分"] == "+0.680"
    assert window._alternatives_layout.count() == 1 + len(decision.alternatives) == 6
    first_alt = window._alternatives_layout.itemAt(0).widget().findChildren(QLabel)
    assert any(label.text() == "首选" for label in first_alt)
    assert any(label.text() == "观察四周" for label in first_alt)

    assert window.visible_event_ids == tuple(entry.id for entry in snapshot.events)
    assert len(window._events_in_view) == len(snapshot.events)
    assert f"显示 {len(snapshot.events)} 条" in window._log_count.text()
    assert not window.grab().isNull()
    window.close()
    qapp.processEvents()
    assert not window.isVisible()
    window.show_inspector(snapshot)
    qapp.processEvents()
    assert window.isVisible()
    window.close()
    engine.prepare_shutdown()
    store.close()


def test_decision_page_merges_growth_sections_in_order(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()

    # 仍是一个 QScrollArea：自我连续性 → 内在生活 → 决定 → 评分拆解 → 候选 → 自定义目标 → 成长四区块。
    content = window._decision_page.widget()
    layout = content.layout()
    blocks: list[list[str]] = []
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget = item.widget()
        if widget is None:
            continue
        blocks.append([label.text() for label in widget.findChildren(QLabel)])
    assert len(blocks) == 7
    assert blocks[0][0] == "它现在怎么想"
    assert blocks[1][0] == "内在生活与自传"
    assert blocks[2][0] == "最近一次自主决定"
    assert blocks[3][0] == "评分拆解"
    assert blocks[4][0] == "它还比较了哪些选项"
    assert blocks[5][0] == "来自固定模板" and blocks[5][1] == "自定义目标"
    # 成长区块的第一节是"自我叙事"，其后才是目标足迹等原有小节。
    assert blocks[6][0] == "自我叙事"
    assert blocks[6].index("目标足迹") > blocks[6].index("自我叙事")

    # 迁到决策页的成长控件仍能按 objectName 找到，且父级就是决策页。
    for object_name in ("selfDaysCard", "contextStatsList", "echoBehaviorLabel", "echoZoneLabel"):
        widget = window.findChild(QWidget, object_name)
        assert widget is not None, object_name
        assert window._decision_page.isAncestorOf(widget), object_name
    assert window._goals_layout is not None and window._stats_grid is not None

    window.close()
    engine.prepare_shutdown()
    store.close()


def test_select_tab_keeps_growth_alias_and_rejects_unknown(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(snapshot)

    # "growth" 是历史别名：并入决策页后仍可用，落到同一个页签。
    window.select_tab("growth")
    assert window.tabs.currentIndex() == 0
    assert window.tabs.currentIndex() == TAB_DECISION == TAB_GROWTH
    window.select_tab("decision")
    assert window.tabs.currentIndex() == TAB_DECISION
    window.select_tab("log")
    assert window.tabs.currentIndex() == TAB_LOG == TAB_RECORDS == 2
    assert window._records_workspace.current_key == "log"
    window.select_tab("web")
    assert window.tabs.currentIndex() == TAB_WEB == TAB_LIFE == 1
    assert window._life_workspace.current_key == "web"
    window.select_tab("web_search")
    assert window.tabs.currentIndex() == TAB_WEB == TAB_LIFE == 1
    assert window._life_workspace.current_key == "web"
    window.select_tab("workshop")
    assert window.tabs.currentIndex() == TAB_WORKSHOP == TAB_LIFE == 1
    assert window._life_workspace.current_key == "workshop"
    window.select_tab("memory")
    assert window.tabs.currentIndex() == TAB_MEMORY == TAB_RECORDS == 2
    assert window._records_workspace.current_key == "memory"
    # "manual" 是历史别名：并入「设置与帮助」后仍可用，落在「设置与项目」页。
    assert TAB_MANUAL == TAB_SETTINGS == 3
    assert TAB_KEYS["manual"] == 3 and TAB_KEYS["settings"] == 3
    assert TAB_KEYS["growth"] == TAB_DECISION == TAB_GROWTH == 0
    window.select_tab("manual")
    assert window.tabs.currentIndex() == TAB_MANUAL == 3
    assert window._settings_project_workspace.current_key == "settings"
    window.select_tab("settings")
    assert window.tabs.currentIndex() == TAB_SETTINGS == 3
    assert window._settings_project_workspace.current_key == "settings"
    window.select_tab("selfdev")
    assert window.tabs.currentIndex() == TAB_SELFDEV == TAB_SETTINGS == 3
    assert window._settings_project_workspace.current_key == "selfdev"
    # 旧版顶层序号 4/5/6 仍能跳转到对应的新工作区子页。
    window.select_tab(4)
    assert window.tabs.currentIndex() == TAB_LIFE and window._life_workspace.current_key == "web"
    window.select_tab(5)
    assert window.tabs.currentIndex() == TAB_LIFE and window._life_workspace.current_key == "workshop"
    window.select_tab(6)
    assert window.tabs.currentIndex() == TAB_SETTINGS
    assert window._settings_project_workspace.current_key == "selfdev"
    try:
        window.select_tab("nope")
        raise AssertionError("未知页签应抛 ValueError")
    except ValueError:
        pass
    try:
        window.select_tab(1.5)  # type: ignore[arg-type]
        raise AssertionError("非字符串/整数应抛 TypeError")
    except TypeError:
        pass
    try:
        window.select_tab(True)
        raise AssertionError("布尔值应抛 ValueError")
    except ValueError:
        pass

    window.close()
    engine.prepare_shutdown()
    store.close()


def test_workspace_segments_switch_pages_and_keep_original_widgets(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()
    life = window._life_workspace
    records = window._records_workspace
    project = window._settings_project_workspace

    life.buttons["web"].click()
    qapp.processEvents()
    assert window.tabs.currentIndex() == TAB_LIFE == 1
    assert life.current_key == "web"
    assert life.buttons["web"].isChecked() and not life.buttons["workshop"].isChecked()
    assert life.pages["workshop"] is window._workshop_page
    assert life.pages["web"] is window._web_page

    records.buttons["log"].click()
    qapp.processEvents()
    assert window.tabs.currentIndex() == TAB_RECORDS == 2
    assert records.current_key == "log"
    assert window._log_page._log_visited is True
    assert records.pages["memory"] is window._memory_page

    project.buttons["selfdev"].click()
    qapp.processEvents()
    assert window.tabs.currentIndex() == TAB_SETTINGS == 3
    assert project.current_key == "selfdev"
    assert project.pages["selfdev"] is window._selfdev_page
    assert project.pages["settings"] is window._settings_help_page

    # 回到顶层工作区时保留上次停留的子页，不会重建页面。
    window.select_tab("life")
    assert window.tabs.currentIndex() == TAB_LIFE and life.current_key == "web"
    assert window._web_page is life.pages["web"]

    window.close()
    engine.prepare_shutdown()
    store.close()


def test_settings_help_page_merges_settings_above_manual_in_one_scroll_area(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()

    # 合并页仍是单个 QScrollArea：设置区块 → 分隔线 → 六步手册。
    page = window._settings_help_page
    assert window._settings_project_workspace.pages["settings"] is page
    assert window._settings_project_workspace.current_key == "settings"
    assert isinstance(page, QScrollArea)
    content = page.widget()
    layout = content.layout()
    settings_block = page.settings
    manual_block = page.manual
    assert window._settings_page is settings_block
    assert window._manual_page is manual_block
    divider = window.findChild(QFrame, "settingsHelpDivider")
    assert divider is not None and page.isAncestorOf(divider)
    settings_index = layout.indexOf(settings_block)
    manual_index = layout.indexOf(manual_block)
    assert 0 <= settings_index < layout.indexOf(divider) < manual_index
    assert divider.height() <= 1

    # 原「模型与对话」的控件仍可按 objectName/属性找到，并挂在设置区块下。
    for object_name in ("settingsHelpDivider",):
        assert window.findChild(QWidget, object_name) is not None
    for attribute in (
        "_settings_mode_pill",
        "_settings_detail",
        "_settings_config_label",
        "_settings_provider_model",
        "_settings_budget",
        "_settings_usage",
        "_settings_roles_usage",
        "_export_usage_button",
        "_shortcut_button",
    ):
        widget = getattr(window, attribute)
        assert settings_block.isAncestorOf(widget), attribute

    # 手册的六步说明保持原结构，window.manual_steps 仍返回 6 项。
    assert len(page.manual_steps) == 6
    assert window.manual_steps is page.manual_steps
    assert len(manual_block.manual_steps) == 6
    first_step_labels = [label.text() for label in manual_block.manual_steps[0].findChildren(QLabel)]
    assert first_step_labels[0] == "01"
    assert first_step_labels[1] == "启动与桌面入口"
    assert manual_block.isAncestorOf(manual_block.manual_steps[0])
    # 两份内容都在同一个滚动容器里，不需要各自的滚动条。
    assert content.findChild(QScrollArea) is None

    # 刷新仍只走设置区块：快照更新后只读文案同步变化。
    assert window._settings_mode_pill.text() != ""
    window.set_snapshot(snapshot)
    qapp.processEvents()
    assert window._settings_config_label.text().startswith("配置文件：")
    assert window._settings_usage.text() != ""
    window._settings_page.refresh(
        CognitionSettingsView(
            usage_text="今日用量：调用 26/80 次",
            roles_usage_text="角色用量（各自配额）：\n对话：8/30 次 · 8578/60000 tokens · 可用\n反思：18/24 次 · 28166/30000 tokens · 已用完",
        )
    )
    qapp.processEvents()
    assert "总计" not in window._settings_usage.text()
    assert window._settings_roles_usage.text() == (
        "角色用量（各自配额）：\n"
        "对话：8/30 次 · 8578/60000 tokens · 可用\n"
        "反思：18/24 次 · 28166/30000 tokens · 已用完"
    )
    assert window._settings_roles_usage.isVisibleTo(window._settings_page)

    window.close()
    engine.prepare_shutdown()
    store.close()


def test_agency_card_shows_actions_and_emits_undo(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    service = AgencyService(
        store.agency,
        AgencyConfig(
            level=AgencyLevel.ACT,
            capabilities={"show_bubble": True},
        ),
        config_path=tmp_path / "agency.json",
    )
    service.register(
        AgencyCapability.SHOW_BUBBLE,
        lambda _payload: True,
        lambda _payload: True,
    )
    result = service.perform(AgencyCapability.SHOW_BUBBLE, "测试气泡")
    assert result.action is not None
    window = InspectorWindow()
    window.set_snapshot(replace(snapshot, agency=service.snapshot()))
    qapp.processEvents()

    card = window._agency_level.parentWidget()
    assert card is not None and card.isAncestorOf(window._agency_level)
    assert "可做可撤销" in window._agency_level.text()
    assert "最近动作" in window._agency_recent.text()
    assert "测试气泡" in window._agency_recent.text()
    assert window._agency_undo_button.isEnabled() is True
    seen: list[int] = []
    window.agency_undo_requested.connect(seen.append)
    window._agency_undo_button.click()
    assert seen == [result.action.id]

    engine.prepare_shutdown()
    store.close()


def test_decision_page_renders_context_stats_and_memory_echo(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    contexts = (
        ContextStatView(
            bucket="day:present",
            bucket_label="白天 · 你在",
            behavior_label="探索",
            attempts=9,
            avg_reward=0.12,
            learned_bias=0.01,
        ),
        ContextStatView(
            bucket="night:away",
            bucket_label="夜里 · 你离开",
            behavior_label="观察",
            attempts=3,
            avg_reward=-0.04,
            learned_bias=-0.01,
        ),
        ContextStatView(
            bucket="day:away",
            bucket_label="白天 · 你离开",
            behavior_label="发呆",
            attempts=7,
            avg_reward=0.05,
            learned_bias=0.0,
        ),
    )
    window = InspectorWindow()
    window.set_snapshot(
        replace(
            snapshot,
            context_stats=contexts,
            echo_behavior_bias=(("explore", 0.02), ("observe", 0.01)),
            echo_zone_bias=(("右下", 0.03),),
        )
    )
    qapp.processEvents()

    container = window.findChild(QWidget, "contextStatsList")
    assert container is not None
    rows = [
        window.findChild(QLabel, f"contextStatRow{index}") for index in range(3)
    ]
    assert all(row is not None for row in rows)
    # 优先展示 attempts 多的情境：9 次、7 次、3 次。
    assert [row.text() for row in rows] == [
        "白天 · 你在 · 探索 · 尝试 9 次 · 平均回报 +0.12 · 修正 +0.01",
        "白天 · 你离开 · 发呆 · 尝试 7 次 · 平均回报 +0.05 · 修正 +0.00",
        "夜里 · 你离开 · 观察 · 尝试 3 次 · 平均回报 -0.04 · 修正 -0.01",
    ]
    assert (
        window.findChild(QLabel, "echoBehaviorLabel").text()
        == "探索新角落 +0.02 · 观察四周 +0.01"
    )
    zone_line = window.findChild(QLabel, "echoZoneLabel")
    assert zone_line.text() == "右下 +0.03"
    assert not zone_line.isHidden()

    many = tuple(
        ContextStatView(
            bucket="day:present",
            bucket_label="白天 · 你在",
            behavior_label=f"行为{index}",
            attempts=100 - index,
            avg_reward=0.0,
            learned_bias=0.0,
        )
        for index in range(12)
    )
    window.set_snapshot(
        replace(
            window.snapshot,
            context_stats=many,
            echo_behavior_bias=(),
            echo_zone_bias=(),
        )
    )
    qapp.processEvents()
    visible_rows = container.findChildren(QLabel)
    assert len(visible_rows) == 8
    assert visible_rows[0].text().startswith("白天 · 你在 · 行为0 · 尝试 100 次")
    assert window.findChild(QLabel, "echoBehaviorLabel").text() == "暂无记忆回响"
    assert window.findChild(QLabel, "echoZoneLabel").isHidden()

    window.set_snapshot(
        replace(
            window.snapshot,
            context_stats=(),
            echo_behavior_bias=(),
            echo_zone_bias=(),
        )
    )
    qapp.processEvents()
    empty = window.findChild(QLabel, "contextStatsEmpty")
    assert empty is not None and empty.text() == "还没有情境学习记录"
    assert window.findChild(QLabel, "echoBehaviorLabel").text() == "暂无记忆回响"

    window.close()
    engine.prepare_shutdown()
    store.close()


def test_log_filters_and_live_incremental_updates_keep_rows_and_data_fresh(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, state, engine, clock, snapshot = _live_snapshot(tmp_path, advance_seconds=1)
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    qapp.processEvents()
    all_ids = window.visible_event_ids
    for key in ("all", "autonomy", "goal", "system"):
        window.set_log_filter(key)
        filtered = [
            entry.id
            for entry in snapshot.events
            if key == "all" or event_category(entry.kind) == key
        ]
        assert window.visible_event_ids == tuple(filtered)
        assert f"显示 {len(filtered)} 条" in window._log_count.text()
        if key != "all":
            expected_kinds = {
                entry.kind
                for entry in snapshot.events
                if event_category(entry.kind) == key
            }
            assert expected_kinds
        else:
            assert window.visible_event_ids == all_ids
    window.set_log_filter("all")
    first_widget = window._log_layout.itemAt(0).widget()
    first_id = window.visible_event_ids[0]
    old_updated = window._updated_label.text()
    old_energy_bar = window._energy_bar.value()
    old_curiosity_bar = window._curiosity_bar.value()

    clock.advance(8)
    engine.tick(world=make_world(clock))
    qapp.processEvents()
    newer = InspectorService(state, engine, clock=clock).snapshot()
    assert len(newer.events) > len(snapshot.events)
    window.set_snapshot(newer)
    assert window.visible_event_ids[: len(all_ids)] == all_ids
    assert window.visible_event_ids == tuple(entry.id for entry in newer.events)
    assert window._log_layout.itemAt(0).widget() is first_widget
    assert first_id == window.visible_event_ids[0]
    assert window._updated_label.text() != old_updated
    assert window._energy_bar.value() != old_energy_bar
    assert window._curiosity_bar.value() != old_curiosity_bar
    assert window.snapshot is newer
    assert window._decision_title.text() == newer.decision.label
    engine.prepare_shutdown()
    store.close()


def test_window_shows_pause_manual_override_and_unscored_transition(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, state, engine, _clock, snapshot = _live_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(replace(snapshot, paused=True))
    assert window._status_badge.text() == "已暂停 · 时间冻结"
    manual = replace(snapshot, paused=False, autonomy_enabled=False, active_behavior=None)
    window.set_snapshot(manual)
    assert "手动预览" in window._status_badge.text()
    assert window._active_label.text() == "等待你恢复自主活动"
    assert "手动预览" in window._active_reason.text()
    assert not window._active_bar.isVisibleTo(window)

    assert snapshot.decision is not None
    forced = replace(
        snapshot,
        decision=replace(
            snapshot.decision,
            behavior="celebrate",
            label="为完成目标开心一下",
            reason="完成了目标，开心一下",
            goal_title=None,
            score=None,
            components=(),
            alternatives=(),
        ),
        active_behavior=replace(
            snapshot.active_behavior,
            behavior=Behavior.CELEBRATE,
            label="为完成目标开心一下",
            reason="完成了目标，开心一下",
            goal_id=None,
            step_index=None,
            duration_seconds=5.0,
            remaining_seconds=2.5,
            start_curiosity=snapshot.active_behavior.start_curiosity,
            target_x=None,
            target_y=None,
            target_zone=None,
        ),
    )
    window.set_snapshot(forced)
    assert window._decision_title.text() == "为完成目标开心一下"
    assert window._decision_score.text() == "直接触发"
    assert "不需要在候选中竞争" in window._score_rows_layout.itemAt(0).widget().text()
    assert window._alternatives_layout.count() == 1
    assert "过渡行为" in window._alternatives_layout.itemAt(0).widget().text()
    assert "2.5 秒" in window._active_countdown.text()
    window.set_snapshot(replace(forced, decision=None))
    assert window._decision_title.text() == "等待第一个自主选择"
    assert window._decision_score.text() == "—"
    window.set_snapshot(replace(snapshot, events=(), goals=(), stats=(), current_goal=None))
    assert window.visible_event_ids == ()
    assert window._goal_title.text() == "此刻没有进行中的目标"
    assert "还没有目标记录" in window._goals_layout.itemAt(0).widget().text()
    window.close()
    engine.prepare_shutdown()
    store.close()


def test_pet_and_tray_expose_inspector_request(qapp: QApplication) -> None:
    asset_dir = default_pet_dir()
    pet = PetWindow(load_animation_set(asset_dir), asset_dir)
    pet_requests: list[bool] = []
    pet.inspector_requested.connect(lambda: pet_requests.append(True))
    assert pet._inspector_action.text() == "查看思维与行动…"
    pet._inspector_action.trigger()
    assert pet_requests == [True]
    pet.close()

    tray = PetTray(QIcon(), initial_activity="idle")
    tray_requests: list[bool] = []
    tray.inspector_requested.connect(lambda: tray_requests.append(True))
    assert tray._inspector_action.text() == "查看思维与行动…"
    tray._inspector_action.trigger()
    assert tray_requests == [True]
    tray.hide()
    tray.deleteLater()


def test_action_log_merges_real_chat_messages_and_skips_duplicate_audit(
    qapp: QApplication, tmp_path: Path
) -> None:
    store, _state, engine, clock, snapshot = _live_snapshot(tmp_path)
    clock.advance(1)
    user_message = ChatMessage(
        id=101,
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="<b>你在干嘛？</b>",
        created_at=clock.now,
    )
    clock.advance(1)
    pet_message = ChatMessage(
        id=102,
        role=MessageRole.ASSISTANT,
        kind=MessageKind.CHAT,
        content="我在看窗外。",
        created_at=clock.now,
        provider="p",
        model="m",
    )
    audit_user = ActivityLogEntry(
        id=99901,
        occurred_at=user_message.created_at,
        kind="chat_user_message",
        message="收到一条用户对话消息",
        activity=snapshot.state.activity,
        metadata={"message_id": 101},
    )
    audit_reply = ActivityLogEntry(
        id=99902,
        occurred_at=pet_message.created_at,
        kind="chat_reply",
        message="给出了一条对话回复",
        activity=snapshot.state.activity,
        metadata={"message_id": 102},
    )
    with_chat = replace(
        snapshot,
        events=(*snapshot.events, audit_user, audit_reply),
        messages=(user_message, pet_message),
    )
    window = InspectorWindow()
    window.set_snapshot(with_chat)
    qapp.processEvents()

    keys = window.visible_log_keys
    assert keys[-2:] == (("message", 101), ("message", 102))
    assert ("event", 99901) not in keys and ("event", 99902) not in keys
    assert all(row.message != "收到一条用户对话消息" for row in window._events_in_view)
    rendered = {
        label.text(): label
        for row in (
            window._log_layout.itemAt(i).widget()
            for i in range(window._log_layout.count())
            if window._log_layout.itemAt(i).widget() is not None
        )
        for label in row.findChildren(QLabel)
    }
    assert "<b>你在干嘛？</b>" in rendered
    assert rendered["<b>你在干嘛？</b>"].textFormat() == Qt.TextFormat.PlainText
    assert "我在看窗外。" in rendered
    assert rendered["我在看窗外。"].parentWidget().toolTip() != ""

    window.set_log_filter("chat")
    qapp.processEvents()
    assert window.visible_event_ids == ()
    assert window.visible_log_keys == (("message", 101), ("message", 102))
    assert "显示 2 条" in window._log_count.text()

    first_widget = window._log_layout.itemAt(0).widget()
    clock.advance(1)
    newer_message = ChatMessage(
        id=103,
        role=MessageRole.ASSISTANT,
        kind=MessageKind.PROACTIVE,
        content="刚刚想起一件事。",
        created_at=clock.now,
    )
    window.set_snapshot(replace(with_chat, messages=(user_message, pet_message, newer_message)))
    qapp.processEvents()
    assert window._log_layout.itemAt(0).widget() is first_widget
    assert window.visible_log_keys[-1] == ("message", 103)
    assert len(window._events_in_view) == 3
    window.close()
    engine.prepare_shutdown()
    store.close()


def test_inspector_loads_chat_messages_and_survives_provider_failure(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    user_message = built.store.cognition.append_message(
        role=MessageRole.USER,
        kind=MessageKind.CHAT,
        content="今天看到了什么？",
        created_at=clock.now,
    )
    reply = built.store.cognition.append_message(
        role=MessageRole.ASSISTANT,
        kind=MessageKind.CHAT,
        content="看到一篇讲猫的文章。",
        created_at=clock.now,
    )
    snapshot = InspectorService(
        built.state,
        None,
        messages_provider=built.store.cognition.list_messages,
        clock=clock,
    ).snapshot()
    assert snapshot.messages == (user_message, reply)

    def broken_provider(*, limit: int):
        raise RuntimeError("database read failed")

    degraded = InspectorService(
        built.state,
        None,
        messages_provider=broken_provider,
        clock=clock,
    ).snapshot()
    assert degraded.messages == ()
    assert degraded.events
    built.store.close()
