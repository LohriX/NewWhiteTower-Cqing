"""pytest 启动的真实 Qt + qasync + SQLite 子进程冒烟测试。

第一次以 full 模式验证七状态中的手动切换、状态随时间变化、暂停、恢复、
隐藏、位置保存和干净退出；父测试随后用同一数据目录以 restored 模式再启动，
验证新进程恢复快照和位置。

本文件既可 ``__main__`` 直跑（打印 ``SMOKE_OK`` 哨兵 + JSON），也可由
``tests/process_acceptance.py`` 在同一进程里以 ``run(data_dir=..., restore=...)``
调用两次（full / restored）。合并模式下只打印哨兵，JSON 由入口统一输出一次。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import Qt

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.smoke_support import boot_smoke, run_loop, smoke_data_dir

SENTINEL = "SMOKE_OK"
FAILED = "SMOKE_FAILED"


def run(
    *,
    data_dir: str | os.PathLike[str] | None = None,
    restore: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """执行一个 qasync 冒烟阶段并返回原来的 checks 字典。

    ``restore`` 为 ``None`` 时跑 full 阶段；传入期望快照（activity/energy/
    curiosity/position）时跑 restored 阶段。失败一律抛异常：独立运行由
    ``main()`` 转成失败哨兵，合并运行由入口记为场景失败。
    """

    kit = boot_smoke(
        data_dir=Path(data_dir) if data_dir is not None else smoke_data_dir(),
        with_memory=False,
    )
    app = kit.app
    window = kit.window
    state = kit.state
    runtime = kit.runtime

    saved_position = state.window_position
    screen = app.primaryScreen()
    if saved_position is None or not window.restore_position(saved_position, app.screens()):
        if screen is not None:
            window.place_on_screen(screen)

    failures: list[BaseException] = []
    checks: dict[str, object] = {}
    mode = "restored" if restore is not None else "full"

    async def wait_until(predicate, label: str, timeout: float = 2.0) -> None:
        clock = asyncio.get_running_loop().time
        deadline = clock() + timeout
        while not predicate():
            if clock() >= deadline:
                raise AssertionError(f"等待超时：{label}")
            await asyncio.sleep(0.005)

    async def driver_restored() -> None:
        expected = dict(restore or {})
        await wait_until(lambda: window.isVisible(), "恢复进程显示窗口")
        assert state.current.activity.value == expected["activity"]
        assert state.current.energy == expected["energy"]
        assert state.current.curiosity == expected["curiosity"]
        assert window.state_name == expected["activity"]
        assert [window.x(), window.y()] == expected["position"]
        checks["mode"] = "restored"
        checks["restored_activity"] = expected["activity"]
        checks["restored_energy"] = state.current.energy
        checks["restored_position"] = [window.x(), window.y()]

        window._activity_actions["idle"].trigger()
        assert state.current.activity.value == "idle"
        assert window.state_name == "idle"
        await wait_until(lambda: window.frame_index > 0, "恢复后待机动画推进")
        checks["activity_after_restore"] = "idle"
        checks["frame_after_restore"] = window.frame_index

    async def driver_full() -> None:
        checks["mode"] = "full"
        await wait_until(lambda: window.isVisible(), "窗口显示")
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        await wait_until(lambda: window.frame_index > 0, "待机动画推进")
        await wait_until(lambda: runtime.heartbeat_tick_count >= 2, "后台异步心跳")
        checks["initial_activity"] = state.current.activity.value
        checks["idle_frame_advanced_to"] = window.frame_index

        window._activity_actions["sleep"].trigger()
        await wait_until(lambda: state.current.activity.value == "sleep", "切换到睡觉")
        assert window.state_name == "sleep"
        sleep_start = state.current.energy
        await wait_until(
            lambda: state.current.energy > sleep_start + 0.015,
            "睡觉时精力上升",
            timeout=2.5,
        )
        checks["sleep_energy_before"] = sleep_start
        checks["sleep_energy_after"] = state.current.energy
        await wait_until(lambda: window.frame_index > 0, "睡觉动画推进")
        checks["sleep_frame_advanced_to"] = window.frame_index

        window._pause_action.trigger()
        await wait_until(lambda: state.paused, "状态服务暂停")
        assert window.paused
        paused_frame = window.frame_index
        paused_energy = state.current.energy
        paused_curiosity = state.current.curiosity
        ticks_at_pause = runtime.heartbeat_tick_count
        await wait_until(
            lambda: runtime.heartbeat_tick_count >= ticks_at_pause + 3,
            "暂停时异步心跳仍继续",
        )
        await asyncio.sleep(0.22)
        assert state.current.energy == paused_energy
        assert state.current.curiosity == paused_curiosity
        assert window.frame_index == paused_frame
        assert not window._timer.isActive()
        assert window._pause_action.text() == "继续动画与状态"
        checks["paused_energy_unchanged"] = True
        checks["paused_frame_unchanged"] = True
        checks["heartbeat_ticks_since_pause"] = runtime.heartbeat_tick_count - ticks_at_pause

        # 暂停期间从菜单选择新活动：自动恢复，但不补算暂停期间的时间。
        window._activity_actions["happy"].trigger()
        await wait_until(
            lambda: state.current.activity.value == "happy" and not state.paused,
            "暂停时切换活动自动恢复",
        )
        assert not window.paused
        assert window.state_name == "happy"
        assert window._timer.isActive()
        checks["activity_while_paused"] = "happy"
        await wait_until(lambda: window.frame_index > 0, "开心动画推进")
        checks["happy_frame_advanced_to"] = window.frame_index

        runtime.toggle_visibility()
        await wait_until(lambda: not window.isVisible(), "窗口隐藏")
        hidden_count = runtime.heartbeat_tick_count
        await wait_until(
            lambda: runtime.heartbeat_tick_count >= hidden_count + 3,
            "窗口隐藏时异步心跳继续",
        )
        checks["heartbeat_ticks_while_hidden"] = runtime.heartbeat_tick_count - hidden_count
        runtime.toggle_visibility()
        await wait_until(lambda: window.isVisible(), "窗口重新显示")
        assert window._timer.isActive()
        checks["visible_again"] = True

        window.move(120, 110)
        window.position_committed.emit(120, 110)
        await wait_until(lambda: state.window_position == (120, 110), "位置写入状态")
        checks["saved_position"] = list(state.window_position or ())
        checks["heartbeat_ticks_before_quit"] = runtime.heartbeat_tick_count

    async def driver() -> None:
        try:
            if mode == "restored":
                await driver_restored()
            else:
                await driver_full()
        except BaseException as exc:
            failures.append(exc)
        finally:
            runtime.request_quit()

    outcome = run_loop(
        kit,
        seconds=30.0,
        driver=driver,
        failures=failures,
        cleanup_timeout=1.0,
        driver_name="smoke-driver",
    )
    runtime_task = outcome.runtime_task
    driver_task = outcome.driver_task

    if failures:
        raise RuntimeError(f"qasync 冒烟失败：{failures[0]}") from failures[0]
    assert runtime_task is not None and runtime_task.done()
    assert not runtime_task.cancelled()
    error = runtime_task.exception()
    assert error is None, f"运行时异常：{error!r}"
    assert driver_task is not None and driver_task.done()
    assert runtime.is_finished
    assert not runtime.heartbeat_running
    assert not window.isVisible()
    count_after_quit = runtime.heartbeat_tick_count
    time.sleep(0.05)
    assert runtime.heartbeat_tick_count == count_after_quit
    checks["heartbeat_stopped_at"] = count_after_quit
    checks["window_hidden_after_quit"] = not window.isVisible()
    return checks


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s | %(name)s | %(message)s",
        stream=sys.stderr,
    )
    restore_raw = os.environ.get("SMOKE_EXPECT_RESTORE")
    restore = json.loads(restore_raw) if restore_raw else None
    try:
        checks = run(data_dir=smoke_data_dir(), restore=restore)
    except BaseException:
        print(FAILED, file=sys.stderr)
        traceback.print_exc()
        return 1
    print(SENTINEL + " " + json.dumps(checks, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
