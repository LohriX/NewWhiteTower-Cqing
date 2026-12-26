"""真实的 Qt + qasync + SQLite 自动行为冒烟测试。

使用极短的自主行为时长和固定环境，验证自主循环、桌面移动、手动预览接管、
恢复自主、拖动打断、全局暂停，以及新进程续接未完成的目标和行为。

本文件既可 ``__main__`` 直跑（打印 ``AUTONOMY_SMOKE_OK`` 哨兵 + JSON），也可由
``tests/process_acceptance.py`` 在同一进程里以 ``run(data_dir=..., restore=...)``
调用两次（full / restored）。合并模式下只打印哨兵，JSON 由入口统一输出一次。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from project_pet.autonomy.config import AutonomyConfig
from project_pet.autonomy.models import Behavior
from project_pet.domain.models import Activity
from tests.smoke_support import (
    boot_smoke,
    fast_config as shared_fast_config,
    offscreen_env,
    run_loop,
    smoke_data_dir,
)

SENTINEL = "AUTONOMY_SMOKE_OK"
FAILED = "AUTONOMY_SMOKE_FAILED"


def fast_config() -> AutonomyConfig:
    return shared_fast_config(
        observe_seconds=0.30,
        explore_seconds=0.45,
        review_seconds=0.30,
        rest_seconds=0.30,
        plan_seconds=0.35,
        celebrate_seconds=0.25,
        reconsider_seconds=0.25,
        sleep_min_seconds=0.25,
        sleep_max_seconds=0.45,
        jitter=0.0,
        duration_jitter=0.0,
        misstep_chance=0.0,
        hesitation_chance=0.0,
    )


def run(
    *,
    data_dir: str | os.PathLike[str] | None = None,
    restore: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """执行一个自主行为冒烟阶段并返回原来的 checks 字典。

    ``restore`` 为 ``None`` 时跑 full 阶段（自主移动/接管/暂停/续接快照），
    传入期望快照（goal_id/goal_title/behavior/remaining/position）时跑
    restored 阶段。失败一律抛异常：独立运行由 ``main()`` 转成失败哨兵，
    合并运行由入口记为场景失败。
    """

    data_path = Path(data_dir) if data_dir is not None else smoke_data_dir()
    os.environ.update(offscreen_env(data_path))
    kit = boot_smoke(config=fast_config(), data_dir=data_path)
    app = kit.app
    window = kit.window
    state = kit.state
    autonomy = kit.autonomy
    runtime = kit.runtime

    if restore is not None:
        saved_position = state.window_position
        if saved_position is None or not window.restore_position(saved_position, app.screens()):
            raise RuntimeError("冒烟测试无法恢复已保存的窗口位置")
    else:
        window.move(200, 150)

    failures: list[BaseException] = []
    checks: dict[str, object] = {}
    async def wait_until(predicate, label: str, timeout: float = 4.0) -> None:
        clock = asyncio.get_running_loop().time
        deadline = clock() + timeout
        while not predicate():
            if clock() >= deadline:
                raise AssertionError(f"等待超时：{label}")
            await asyncio.sleep(0.005)

    async def driver_full() -> None:
        await wait_until(lambda: window.isVisible(), "窗口显示")
        await wait_until(
            lambda: autonomy.active is not None and state.current.current_goal is not None,
            "自主引擎启动并选择首个行为",
        )
        assert runtime.autonomy_enabled
        assert autonomy.goal is not None and autonomy.goal.source == "self"
        assert window.state_name == state.current.activity.value
        assert "正在" in window._status_text
        checks["first_goal"] = autonomy.goal.title
        checks["first_behavior"] = autonomy.active.behavior.value if autonomy.active else None

        await wait_until(
            lambda: autonomy.active is not None and autonomy.active.behavior is Behavior.EXPLORE,
            "进入自主探索",
        )
        await wait_until(lambda: (window.x(), window.y()) != (200, 150), "自主移动窗口")
        active = autonomy.active
        assert active is not None and active.target_x is not None and active.target_y is not None
        target = (active.target_x, active.target_y)
        moved = (window.x(), window.y())
        assert state.current.activity is Activity.WALK and window.state_name == "walk"
        assert window._timer.isActive()
        assert math.hypot(target[0] - 200, target[1] - 150) > math.hypot(target[0] - moved[0], target[1] - moved[1])
        assert runtime.motion.timer.isActive()
        checks["autonomous_movement"] = {
            "from": [200, 150],
            "passed": list(moved),
            "target": list(target),
            "zone": active.target_zone,
        }

        await wait_until(
            lambda: autonomy.goal is not None and autonomy.goal.progress >= 2 / 3,
            "探索完成后推进到下一步",
        )
        assert window.state_name == state.current.activity.value

        # 手动预览自动暂停自主活动，并且不会被下一拍覆盖。
        window._activity_actions["happy"].trigger()
        assert not runtime.autonomy_enabled
        assert autonomy.active is None
        assert state.current.activity is Activity.HAPPY
        assert window.state_name == "happy"
        assert window._autonomy_action.text() == "恢复自主活动"
        assert "自主活动已暂停" in window.toolTip()
        assert not runtime.motion.timer.isActive()
        frame_before = window.frame_index
        ticks_at_preview = runtime.heartbeat_tick_count
        await wait_until(lambda: runtime.heartbeat_tick_count >= ticks_at_preview + 5, "手动预览时心跳继续")
        await wait_until(lambda: window.frame_index > frame_before, "手动预览动画继续播放")
        assert state.current.activity is Activity.HAPPY and autonomy.active is None
        checks["manual_preview"] = {
            "autonomy_enabled": runtime.autonomy_enabled,
            "activity_stayed": state.current.activity.value,
            "animation_continued": True,
        }

        # 恢复自主后重新选择行为。
        window._autonomy_action.trigger()
        assert runtime.autonomy_enabled
        assert window._autonomy_action.text() == "暂停自主活动"
        await wait_until(
            lambda: autonomy.active is not None and state.current.activity is not Activity.HAPPY,
            "恢复自主后重新行动",
        )
        checks["resumed_behavior"] = autonomy.active.behavior.value if autonomy.active else None

        # 用户拖动: 保存位置并打断当下行为，下一拍再自主选择。
        dragged = (260, 170)
        window.move(*dragged)
        window.position_committed.emit(*dragged)
        assert autonomy.active is None
        assert state.window_position == dragged
        await wait_until(lambda: autonomy.active is not None, "拖动后重新选择行为")
        checks["drag_interrupt_and_reselect"] = True

        # 全局暂停冻结时间、动画、移动和剩余行为时长；恢复后继续消耗剩余时长。
        await wait_until(
            lambda: autonomy.active is not None and autonomy.active.remaining_seconds >= 0.16,
            "等到剩余时长足够观察暂停",
        )
        window._pause_action.trigger()
        assert state.paused and window.paused
        paused_active = autonomy.active
        assert paused_active is not None
        paused_behavior = paused_active.behavior
        frozen_remaining = paused_active.remaining_seconds
        frozen_energy = state.current.energy
        frozen_frame = window.frame_index
        assert not runtime.motion.timer.isActive()
        ticks_at_pause = runtime.heartbeat_tick_count
        await wait_until(lambda: runtime.heartbeat_tick_count >= ticks_at_pause + 4, "暂停时心跳继续")
        await asyncio.sleep(0.12)
        assert autonomy.active is not None
        assert autonomy.active.behavior is paused_behavior
        assert autonomy.active.remaining_seconds == frozen_remaining
        assert state.current.energy == frozen_energy
        assert window.frame_index == frozen_frame
        assert not window._timer.isActive()
        checks["pause"] = {
            "remaining_unchanged": frozen_remaining,
            "energy_unchanged": frozen_energy,
            "heartbeat_ticks": runtime.heartbeat_tick_count - ticks_at_pause,
        }
        window._pause_action.trigger()
        assert not state.paused and not window.paused
        ticks_after_resume = runtime.heartbeat_tick_count
        await wait_until(lambda: runtime.heartbeat_tick_count >= ticks_after_resume + 3, "恢复后继续心跳")
        assert autonomy.active is not None
        assert autonomy.active.behavior is paused_behavior
        assert autonomy.active.remaining_seconds < frozen_remaining - 0.01
        checks["resume"] = {
            "behavior": paused_behavior.value,
            "remaining_before": frozen_remaining,
            "remaining_after": autonomy.active.remaining_seconds,
        }

        await wait_until(lambda: runtime.heartbeat_tick_count >= ticks_after_resume + 4, "保存下一次心跳")
        active_now = autonomy.active
        goal_now = autonomy.goal
        assert active_now is not None and goal_now is not None
        checks["expected_restore"] = {
            "goal_id": goal_now.id,
            "goal_title": goal_now.title,
            "behavior": active_now.behavior.value,
            "remaining": active_now.remaining_seconds,
            "position": [window.x(), window.y()],
            "activity": active_now.behavior.value,
        }

    async def driver_restored() -> None:
        expected = dict(restore or {})
        await wait_until(lambda: window.isVisible(), "恢复进程显示窗口")
        await wait_until(
            lambda: autonomy.started and autonomy.active is not None and autonomy.goal is not None,
            "恢复进程加载目标和未完成行为",
        )
        assert autonomy.goal is not None and autonomy.active is not None
        assert autonomy.goal.id == expected["goal_id"]
        assert autonomy.goal.title == expected["goal_title"]
        assert autonomy.active.behavior.value == expected["behavior"]
        assert state.current.current_goal == expected["goal_title"]
        assert window.state_name == state.current.activity.value
        assert [window.x(), window.y()] == expected["position"]
        assert 0 <= expected["remaining"] - autonomy.active.remaining_seconds <= 0.25
        checks["restored"] = {
            "goal_id": autonomy.goal.id,
            "goal_title": autonomy.goal.title,
            "progress": autonomy.goal.progress,
            "behavior": autonomy.active.behavior.value,
            "remaining": autonomy.active.remaining_seconds,
            "position": [window.x(), window.y()],
        }

    async def driver() -> None:
        try:
            if restore is not None:
                await driver_restored()
            else:
                await driver_full()
        except BaseException as exc:
            failures.append(exc)
            traceback.print_exc()
        finally:
            runtime.request_quit()

    run_loop(
        kit,
        seconds=25.0,
        driver=driver,
        failures=failures,
        cleanup_timeout=2.0,
        driver_name="autonomy-smoke-driver",
    )
    if failures:
        raise RuntimeError(f"自主行为冒烟失败：{failures[0]}") from failures[0]
    return checks


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s | %(name)s | %(message)s",
        stream=sys.stderr,
    )
    restore_raw = os.environ.get("AUTONOMY_SMOKE_RESTORE")
    restore = json.loads(restore_raw) if restore_raw else None
    try:
        checks = run(data_dir=smoke_data_dir(), restore=restore)
    except BaseException:
        print(f"{FAILED}: 见上方 traceback", file=sys.stderr)
        traceback.print_exc()
        return 1
    print(SENTINEL + " " + json.dumps(checks, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
