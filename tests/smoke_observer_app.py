"""真实 Qt + qasync + SQLite 冒烟：菜单打开观察窗、实时刷新、筛选、暂停并截图。

本文件既可 ``__main__`` 直跑（打印 ``OBSERVER_SMOKE_OK`` 哨兵 + JSON），也可由
``tests/process_acceptance.py`` 在同一进程里以 ``run(data_dir=..., screenshot_dir=...,
auto_open=...)`` 调用。合并模式下只打印哨兵，JSON 由入口统一输出一次。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDateTime

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from project_pet.autonomy.config import AutonomyConfig
from project_pet.memory.models import MemoryKind
from project_pet.memory.service import MemoryService
from project_pet.presentation.observer_window import (
    TAB_DECISION,
    TAB_GROWTH,
    TAB_LIFE,
    TAB_LOG,
    TAB_MANUAL,
    TAB_MEMORY,
    TAB_SETTINGS,
    TAB_WEB,
    event_category,
)
from project_pet.release_notes import CURRENT_VERSION, RELEASES
from tests.smoke_support import (
    boot_smoke,
    fast_config as shared_fast_config,
    offscreen_env,
    run_loop,
    smoke_data_dir,
)

SENTINEL = "OBSERVER_SMOKE_OK"
FAILED = "OBSERVER_SMOKE_FAILED"


def fast_config() -> AutonomyConfig:
    return shared_fast_config(
        observe_seconds=1.2,
        explore_seconds=2.2,
        review_seconds=0.9,
        rest_seconds=0.8,
        plan_seconds=1.4,
        celebrate_seconds=0.8,
        reconsider_seconds=0.8,
        sleep_min_seconds=1.2,
        sleep_max_seconds=1.8,
        jitter=0.0,
        duration_jitter=0.0,
        misstep_chance=0.0,
        hesitation_chance=0.0,
    )


def run(
    *,
    data_dir: str | os.PathLike[str] | None = None,
    screenshot_dir: str | os.PathLike[str] | None = None,
    auto_open: bool | None = None,
) -> dict[str, Any]:
    """执行一次观察窗冒烟并返回原来的 checks 字典。

    ``data_dir``/``screenshot_dir``/``auto_open`` 缺省时取原来的环境变量与临时
    目录语义。失败一律抛异常：独立运行由 ``main()`` 转成失败哨兵，合并运行由
    入口记为场景失败。
    """

    data_path = Path(data_dir) if data_dir is not None else smoke_data_dir()
    screenshot_path = Path(screenshot_dir) if screenshot_dir is not None else None
    if auto_open is None:
        auto_open = os.environ.get("OBSERVER_SMOKE_AUTO_OPEN") == "1"
    screenshot_dir = screenshot_path
    if screenshot_dir is not None:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    os.environ.update(offscreen_env(data_path, screenshot_dir))
    seeded: dict[str, object] = {}

    def seed_memory(memory: MemoryService) -> None:
        seeded["preference"] = memory.remember_preference(
            "咖啡", "like", "用户喜欢喝热拿铁咖啡。", topic="饮品"
        )

    kit = boot_smoke(
        config=fast_config(),
        data_dir=data_path,
        open_inspector=auto_open,
        screenshots=screenshot_dir,
        seed_memory=seed_memory,
    )
    window = kit.window
    window.move(200, 150)
    state = kit.state
    autonomy = kit.autonomy
    runtime = kit.runtime
    memory = kit.memory
    assert memory is not None and autonomy is not None
    seeded_preference = seeded["preference"]

    failures: list[BaseException] = []
    checks: dict[str, object] = {}

    async def wait_until(predicate, label: str, timeout: float = 4.0) -> None:
        clock = asyncio.get_running_loop().time
        deadline = clock() + timeout
        while not predicate():
            if clock() >= deadline:
                raise AssertionError(f"等待超时：{label}")
            await asyncio.sleep(0.005)

    async def screenshot(name: str, widget=None) -> None:
        if screenshot_dir is None:
            return
        await asyncio.sleep(0.04)
        target = widget if widget is not None else runtime.inspector_window
        pixmap = target.grab() if target is not None else None
        assert pixmap is not None and not pixmap.isNull()
        path = screenshot_dir / name
        assert pixmap.save(str(path), "PNG")
        assert path.stat().st_size > 2_000
        checks.setdefault("screenshots", []).append(path.name)

    async def driver() -> None:
        try:
            await wait_until(lambda: window.isVisible(), "宠物窗口显示")
            await wait_until(
                lambda: autonomy.active is not None and autonomy.goal is not None,
                "自主引擎选择首个行为",
            )
            if auto_open:
                await wait_until(
                    lambda: runtime.inspector_window is not None
                    and runtime.inspector_window.isVisible(),
                    "启动参数自动打开观察窗",
                )
            else:
                assert runtime.inspector_window is None
                window._inspector_action.trigger()
                await wait_until(
                    lambda: runtime.inspector_window is not None
                    and runtime.inspector_window.isVisible(),
                    "菜单信号打开观察窗",
                )
            view = runtime.inspector_window
            assert view is not None
            assert not hasattr(view, "_stream_rail")
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.decision is not None
                and view.snapshot.decision.score is not None
                and view.snapshot.active_behavior is not None,
                "观察窗显示带评分的自主决定",
            )
            snapshot = view.snapshot
            assert snapshot is not None
            active = snapshot.active_behavior
            decision = snapshot.decision
            assert active is not None and decision is not None and decision.score is not None
            assert snapshot.autonomy_enabled and not snapshot.paused
            assert snapshot.current_goal is not None and snapshot.current_goal.id == autonomy.goal.id
            assert view._activity_label.text() == "思考"
            assert view._goal_title.text() == autonomy.goal.title
            assert view._active_label.text() == active.label
            assert view._decision_title.text() == decision.label
            assert view._decision_score.text() == f"综合 {decision.score:+.3f}"
            # 0 值因素不再占行，行数由"非零因素"推导，避免把标签表长度写成常量。
            visible_parts = [part for part in decision.components if part.value != 0.0]
            assert visible_parts
            assert view._score_rows_layout.count() == len(visible_parts)
            assert len(decision.alternatives) >= 1 and view._alternatives_layout.count() >= 2
            assert "自主生活中" in view._status_badge.text()
            assert view.visible_event_ids == tuple(entry.id for entry in snapshot.events)
            checks["decision"] = {
                "behavior": decision.behavior,
                "label": decision.label,
                "score": decision.score,
                "components": {part.key: part.value for part in decision.components},
                "alternatives": [
                    {"behavior": alt.behavior, "score": alt.score} for alt in decision.alternatives
                ],
                "status": view._status_badge.text(),
            }
            checks["auto_opened"] = auto_open
            await screenshot("observer-decision.png")

            # 心跳推进后，侧栏倒计时、数值、日志和“最近决定”都必须随快照更新。
            remaining_before = active.remaining_seconds
            captured_before = snapshot.captured_at
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.captured_at > captured_before
                and view.snapshot.active_behavior is not None
                and view.snapshot.active_behavior.remaining_seconds < remaining_before - 0.05,
                "观察窗随心跳实时刷新倒计时",
            )
            assert view.snapshot is not snapshot
            checks["live_update"] = {
                "remaining_before": remaining_before,
                "remaining_after": view.snapshot.active_behavior.remaining_seconds,
                "captured_before": captured_before.isoformat(),
                "captured_after": view.snapshot.captured_at.isoformat(),
            }

            # 等观察完成并进入探索，日志里有完成回报，成长页也有统计。
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.active_behavior is not None
                and view.snapshot.stats
                and view.snapshot.decision is not None
                and view.snapshot.decision.behavior == "explore",
                "观察完成后进入探索并刷新决策现场",
            )
            assert view._decision_title.text() == "探索新角落"
            assert view._decision_score.text().startswith("综合 +")
            assert len(view._active_hint.text()) > 0 and "目标位置" in view._active_hint.text()
            await screenshot("observer-decision-explore.png")

            view.select_tab("settings")
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.cognition_settings is not None,
                "模型与对话页渲染只读设置快照",
            )
            assert view.tabs.currentIndex() == TAB_SETTINGS
            await screenshot("observer-settings.png")
            checks["settings"] = {
                "mode": view._settings_mode_pill.text(),
                "provider_model": view._settings_provider_model.text(),
                "export_enabled": view._export_usage_button.isEnabled(),
                "config_label": view._settings_config_label.text(),
            }

            view.select_tab("manual")
            assert view.tabs.currentIndex() == TAB_MANUAL
            assert view._settings_project_workspace.current_key == "settings"
            assert len(view.manual_steps) == 6
            assert any("每日硬上限" in label.text() for step in view.manual_steps for label in step.findChildren(type(view._settings_config_label)))
            await screenshot("observer-manual.png")
            checks["manual"] = {"steps": len(view.manual_steps)}

            view.set_log_filter("goal")
            now_snapshot = view.snapshot
            assert now_snapshot is not None
            expected_goal_ids = [
                entry.id for entry in now_snapshot.events if event_category(entry.kind) == "goal"
            ]
            assert expected_goal_ids and view.visible_event_ids == tuple(expected_goal_ids)
            view.set_log_filter("all")
            all_ids = tuple(entry.id for entry in now_snapshot.events)
            assert view.visible_event_ids == all_ids
            assert {"behavior_started", "behavior_completed", "goal_created", "goal_progress"} <= {
                entry.kind for entry in now_snapshot.events
            }
            view.select_tab("log")
            assert view.tabs.currentIndex() == TAB_LOG
            await screenshot("observer-log.png")
            checks["log"] = {
                "visible_events": len(all_ids),
                "goal_events": len(expected_goal_ids),
                "kinds": sorted({entry.kind for entry in now_snapshot.events}),
            }

            view.select_tab("web")
            assert view.tabs.currentIndex() == TAB_WEB == TAB_LIFE == 1
            assert view._life_workspace.current_key == "web"
            assert view.snapshot is not None and view.snapshot.web_status is not None
            assert view._web_page.status_label is not None
            assert "固定搜索" in view._web_page.status_label.text()
            await screenshot("observer-web-search.png")
            checks["web_search"] = {
                "tab": view.tabs.tabText(TAB_WEB),
                "status": view._web_page.status_label.text(),
                "search_records": len(view.snapshot.web_search_history),
                "reading_records": len(view.snapshot.web_reading_history),
            }

            view.select_tab("growth")
            assert view.tabs.currentIndex() == TAB_GROWTH
            assert view.snapshot is not None and len(view.snapshot.stats) >= 1
            assert view.snapshot.stats[0].attempts >= 1
            await screenshot("observer-growth.png")
            checks["stats"] = [
                {
                    "behavior": item.behavior,
                    "attempts": item.attempts,
                    "avg_reward": item.avg_reward,
                    "bias": item.learned_bias,
                }
                for item in view.snapshot.stats
            ]

            # 长期记忆：首个目标完成后由运行中的 MemoryService 自动提炼成经历记忆。
            view.select_tab("memory")
            assert view.tabs.currentIndex() == TAB_MEMORY
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_overview is not None
                and any(m.kind is MemoryKind.EPISODE for m in view.snapshot.memories)
                and any(m.kind is MemoryKind.PREFERENCE for m in view.snapshot.memories),
                "目标完成并自动提炼为长期记忆，同时保留已记录的偏好",
                timeout=10.0,
            )
            memory_snapshot = view.snapshot
            assert memory_snapshot is not None and memory_snapshot.memory_overview is not None
            overview = memory_snapshot.memory_overview
            assert overview.active_count >= 2 and overview.last_run_at is not None
            assert len(view._memory_buttons) == len(memory_snapshot.memories)
            assert "生效" in view._memory_count_label.text()
            assert any(m.kind is MemoryKind.PREFERENCE for m in memory_snapshot.memories)
            episode = next(m for m in memory_snapshot.memories if m.kind is MemoryKind.EPISODE)
            assert episode.source_event_ids and "完成了目标" in episode.content
            await screenshot("observer-memory.png")
            checks["memory"] = {
                "active": overview.active_count,
                "superseded": overview.superseded_count,
                "kinds": [
                    {"kind": m.kind.value, "subject": m.subject} for m in memory_snapshot.memories
                ],
                "episode": episode.content,
                "episode_sources": list(episode.source_event_ids),
            }

            # 在搜索框里查“咖啡”，返回已生效偏好和真实相关度，而不是全部记忆。
            view.memory_input.setText("咖啡")
            view._memory_search_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_query == "咖啡"
                and len(view.snapshot.memories) == 1
                and view.snapshot.memories[0].id == seeded_preference.id
                and len(view.snapshot.memory_scores) == 1,
                "观察窗搜索由运行时刷新为匹配的生效记忆",
            )
            coffee_snapshot = view.snapshot
            assert coffee_snapshot is not None
            assert coffee_snapshot.memory_scores[0][1] > 0
            assert "搜索「咖啡」 · 命中 1 条生效记忆" in view._memory_hint.text()
            assert set(view._memory_buttons) == {seeded_preference.id}
            coffee_card = view._memory_layout.itemAt(0).widget()
            coffee_labels = [label.text() for label in coffee_card.findChildren(type(view._memory_count_label))]
            assert any("综合相关度" in text for text in coffee_labels)
            assert any("被重申" not in text and "生效中" in text for text in coffee_labels)
            await screenshot("observer-memory-search.png")
            checks["memory_search"] = {
                "query": coffee_snapshot.memory_query,
                "hits": len(coffee_snapshot.memories),
                "score": coffee_snapshot.memory_scores[0][1],
            }

            # 阶段 7.5：长期记忆定时删除。先排定一个较远的时间检查展示/取消，再排定立即到期验证心跳自动删除。
            scheduled_fact = memory.remember_fact(
                "散步音乐", "用户喜欢在散步时听轻音乐。", topic="习惯"
            )
            view._memory_clear_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_query == ""
                and scheduled_fact.id in view._memory_schedule_buttons,
                "清除搜索后新记忆出现定时删除入口",
            )
            events_before_schedule = state.events_after(0, limit=2000)
            far_due = datetime.now(timezone.utc) + timedelta(hours=1)
            view._memory_delete_at.setDateTime(
                QDateTime.fromMSecsSinceEpoch(int(far_due.timestamp() * 1000))
            )
            schedule_button = view._memory_schedule_buttons[scheduled_fact.id]
            schedule_button.click()
            assert view._pending_schedule_id == scheduled_fact.id
            assert memory.get_scheduled_deletion(scheduled_fact.id) is None
            assert schedule_button.text() == "再点一次确认排定"
            schedule_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and memory.get_scheduled_deletion(scheduled_fact.id) is not None
                and scheduled_fact.id in view._memory_cancel_buttons
                and view._memory_action_notice.text().startswith("已排定定时删除"),
                "定时删除两次确认后保存计划并显示到期状态",
            )
            assert memory.get_memory(scheduled_fact.id) is not None
            scheduled_labels = [
                label.text()
                for index in range(view._memory_layout.count())
                for label in view._memory_layout.itemAt(index).widget().findChildren(type(view._memory_hint))
            ]
            local_due = far_due.astimezone()
            assert any(
                f"定时删除：已排定于 {local_due:%Y-%m-%d %H:%M}" in text
                for text in scheduled_labels
            )
            due_milliseconds = int(
                memory.get_scheduled_deletion(scheduled_fact.id).delete_after.timestamp() * 1000
            )
            assert abs(due_milliseconds - int(far_due.timestamp() * 1000)) <= 1000
            await screenshot("observer-memory-scheduled.png")
            checks["memory_scheduled"] = {
                "scheduled_id": scheduled_fact.id,
                "requires_two_clicks": True,
                "notice": view._memory_action_notice.text(),
                "cancel_available": scheduled_fact.id in view._memory_cancel_buttons,
            }

            view._memory_cancel_buttons[scheduled_fact.id].click()
            await wait_until(
                lambda: memory.get_scheduled_deletion(scheduled_fact.id) is None
                and view.snapshot is not None
                and view.snapshot.memory_notice.startswith("已取消记忆")
                and scheduled_fact.id not in view._memory_cancel_buttons,
                "取消定时删除后计划清除且记忆保留",
            )
            assert memory.get_memory(scheduled_fact.id) is not None
            soon_due = datetime.now(timezone.utc) + timedelta(seconds=1.2)
            view._memory_delete_at.setDateTime(
                QDateTime.fromMSecsSinceEpoch(int(soon_due.timestamp() * 1000))
            )
            view._memory_schedule_buttons[scheduled_fact.id].click()
            view._memory_schedule_buttons[scheduled_fact.id].click()
            await wait_until(
                lambda: memory.get_memory(scheduled_fact.id) is None
                and view.snapshot is not None
                and scheduled_fact.id not in {m.id for m in view.snapshot.memories}
                and view.snapshot.memory_notice.startswith("定时删除已执行"),
                "心跳在到期后自动删除记忆并刷新界面",
                timeout=6.0,
            )
            events_after_schedule = state.events_after(0, limit=2000)
            assert [e.id for e in events_after_schedule[: len(events_before_schedule)]] == [
                e.id for e in events_before_schedule
            ]
            scheduled_event = next(
                e
                for e in events_after_schedule
                if e.kind == "memory_deleted"
                and e.metadata.get("memory_id") == scheduled_fact.id
                and e.metadata.get("reason") == "scheduled"
            )
            assert scheduled_fact.content not in scheduled_event.message
            assert memory.list_scheduled_deletions() == ()
            checks["memory_scheduled_delete"] = {
                "deleted_id": scheduled_fact.id,
                "auto_deleted_on_heartbeat": True,
                "raw_events_retained": len(events_before_schedule),
                "reason": scheduled_event.metadata.get("reason"),
            }

            # 第一次点击只进入确认状态；连续第二次点击才删除记忆与索引，原始日志保留。
            view.memory_input.setText("咖啡")
            view._memory_search_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_query == "咖啡"
                and [m.id for m in view.snapshot.memories] == [seeded_preference.id]
                and seeded_preference.id in view._memory_buttons,
                "定时删除流程后重新检索咖啡偏好",
            )
            events_before_delete = state.events_after(0, limit=1000)
            active_before_delete = memory.overview().active_count
            delete_button = view._memory_buttons[seeded_preference.id]
            delete_button.click()
            assert memory.get_memory(seeded_preference.id) is not None
            assert view._pending_delete_id == seeded_preference.id
            assert delete_button.text() == "再点一次确认删除"
            delete_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_query == "咖啡"
                and view.snapshot.memories == ()
                and memory.get_memory(seeded_preference.id) is None,
                "再次确认后删除记忆并刷新为空搜索结果",
            )
            assert view.snapshot.memory_overview is not None
            assert view.snapshot.memory_overview.active_count == active_before_delete - 1
            assert view._memory_buttons == {}
            view._memory_clear_button.click()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.memory_query == ""
                and len(view.snapshot.memories) == view.snapshot.memory_overview.active_count
                and seeded_preference.id not in {m.id for m in view.snapshot.memories},
                "清除搜索后显示剩余长期记忆",
            )
            assert view.memory_input.text() == ""
            events_after_delete = state.events_after(0, limit=1000)
            assert [e.id for e in events_after_delete[: len(events_before_delete)]] == [
                e.id for e in events_before_delete
            ]
            assert any(
                e.kind == "memory_deleted" and e.metadata.get("memory_id") == seeded_preference.id
                for e in events_after_delete
            )
            assert any(m.kind is MemoryKind.EPISODE for m in view.snapshot.memories)
            checks["memory_delete"] = {
                "deleted_id": seeded_preference.id,
                "remaining_active": view.snapshot.memory_overview.active_count,
                "raw_events_retained": len(events_before_delete),
            }
            view.select_tab("decision")
            assert view.tabs.currentIndex() == TAB_DECISION

            # 更新日志：从宠物右键菜单打开，当前版本与历史版本均来自同一数据源。
            window._changelog_action.trigger()
            await wait_until(
                lambda: runtime.changelog_window is not None and runtime.changelog_window.isVisible(),
                "菜单打开更新日志窗口",
            )
            changelog = runtime.changelog_window
            assert changelog is not None
            assert changelog.displayed_versions == tuple(note.version for note in RELEASES)
            assert changelog.displayed_versions[0] == CURRENT_VERSION
            assert len(changelog.release_cards) == len(RELEASES)
            assert changelog._current_badge.text() == f"当前版本 v{CURRENT_VERSION}"
            await screenshot("changelog.png", changelog)
            changelog.close()
            await asyncio.sleep(0.02)
            assert not changelog.isVisible()
            window._changelog_action.trigger()
            await wait_until(lambda: changelog.isVisible(), "更新日志关闭后可再次打开")
            assert runtime.changelog_window is changelog
            changelog.close()
            checks["changelog"] = {
                "versions": list(changelog.displayed_versions),
                "current": CURRENT_VERSION,
                "cards": len(changelog.release_cards),
            }

            # 手动预览应实时反映在窗口；恢复后重新自主选择。
            window._activity_actions["happy"].trigger()
            await wait_until(
                lambda: view.snapshot is not None
                and not view.snapshot.autonomy_enabled
                and view.snapshot.active_behavior is None
                and "手动预览" in view._status_badge.text(),
                "手动预览接管观察窗状态",
            )
            assert view.snapshot.state.activity.value == "happy"
            assert view._active_label.text() == "等待你恢复自主活动"
            checks["manual_override"] = view._status_badge.text()
            window._autonomy_action.trigger()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.autonomy_enabled
                and view.snapshot.active_behavior is not None
                and "自主生活中" in view._status_badge.text(),
                "恢复自主后观察窗跟随新行为",
            )
            checks["resumed"] = view.snapshot.decision.label if view.snapshot.decision else None

            # 全局暂停：倒计时不变，观察窗仍由心跳刷新状态。
            window._pause_action.trigger()
            await wait_until(
                lambda: view.snapshot is not None
                and view.snapshot.paused
                and view._status_badge.text() == "已暂停 · 时间冻结",
                "观察窗显示全暂停",
            )
            frozen = view.snapshot.active_behavior
            assert frozen is not None
            frozen_remaining = frozen.remaining_seconds
            ticks_at_pause = runtime.heartbeat_tick_count
            captured_at_pause = view.snapshot.captured_at
            await wait_until(
                lambda: runtime.heartbeat_tick_count >= ticks_at_pause + 4
                and view.snapshot is not None
                and view.snapshot.captured_at > captured_at_pause,
                "暂停时观察窗仍刷新快照时间",
            )
            assert view.snapshot.active_behavior is not None
            assert view.snapshot.active_behavior.remaining_seconds == frozen_remaining
            await screenshot("observer-paused.png")
            window._pause_action.trigger()
            await wait_until(
                lambda: view.snapshot is not None
                and not view.snapshot.paused
                and view.snapshot.active_behavior is not None
                and view.snapshot.active_behavior.remaining_seconds < frozen_remaining - 0.01,
                "恢复后观察窗倒计时继续",
            )
            checks["pause"] = {
                "remaining_frozen": frozen_remaining,
                "remaining_resumed": view.snapshot.active_behavior.remaining_seconds,
            }

            # 关闭只是隐藏；再次通过宠物菜单打开时仍是同一个可复用窗口。
            view.close()
            assert not view.isVisible()
            window._inspector_action.trigger()
            await wait_until(lambda: view.isVisible(), "再次从菜单打开观察窗")
            assert runtime.inspector_window is view
            checks["reopen"] = True
        except BaseException as exc:
            failures.append(exc)
            traceback.print_exc()
        finally:
            runtime.request_quit()

    run_loop(
        kit,
        seconds=40.0,
        driver=driver,
        failures=failures,
        cleanup_timeout=2.0,
        driver_name="observer-smoke-driver",
    )
    if failures:
        raise RuntimeError(f"观察窗冒烟失败：{failures[0]}") from failures[0]
    return checks


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s | %(name)s | %(message)s",
        stream=sys.stderr,
    )
    screenshot_dir_raw = os.environ.get("OBSERVER_SMOKE_SCREENSHOT_DIR")
    screenshot_dir = Path(screenshot_dir_raw) if screenshot_dir_raw else None
    try:
        checks = run(
            data_dir=smoke_data_dir(),
            screenshot_dir=screenshot_dir,
            auto_open=os.environ.get("OBSERVER_SMOKE_AUTO_OPEN") == "1",
        )
    except BaseException:
        print(f"{FAILED}: 见上方 traceback", file=sys.stderr)
        traceback.print_exc()
        return 1
    print(SENTINEL + " " + json.dumps(checks, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
