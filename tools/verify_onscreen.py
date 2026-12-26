"""在本机真实桌面（qwindows）上做阶段 1 的端到端验收。

使用独立的 build/onscreen-check/phase1-profile 数据目录，不会改动日常使用的
Project Pet 数据。鼠标操作通过向窗口发送 Qt 事件完成，不控制系统鼠标。
截图与结果只写到 build/onscreen-check/，属于可丢弃的诊断文件。
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import shutil
import sys
import traceback
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageFont, ImageGrab
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, qVersion
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from qasync import QEventLoop

from project_pet.application.runtime import PetRuntime
from project_pet.domain.models import ACTIVITY_LABELS, Activity
from project_pet.infrastructure.paths import default_pet_dir, project_root, user_data_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.presentation.tray import PetTray
from project_pet.state.service import PetStateService

OUTPUT_DIR = project_root() / "build" / "onscreen-check"
DATA_DIR = OUTPUT_DIR / "phase1-profile"
STATE_ORDER = tuple(ACTIVITY_LABELS)


def native_window_info(widget: PetWindow) -> dict[str, object]:
    hwnd = int(widget.winId())
    user32 = ctypes.windll.user32
    get_long = user32.GetWindowLongPtrW
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    ex_style = int(get_long(hwnd, -20))
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return {
        "ws_ex_layered": bool(ex_style & 0x00080000),
        "ws_ex_toolwindow": bool(ex_style & 0x00000080),
        "ws_ex_topmost": bool(ex_style & 0x00000008),
        "native_rect": [rect.left, rect.top, rect.right, rect.bottom],
    }


def capture_desktop_region(widget: PetWindow, filename: str) -> str:
    left, top, right, bottom = native_window_info(widget)["native_rect"]  # type: ignore[misc]
    margin = 28
    captured = ImageGrab.grab(
        bbox=(left - margin, top - margin, right + margin, bottom + margin),
        all_screens=True,
    )
    target = OUTPUT_DIR / filename
    captured.save(target)
    return filename


def build_contact_sheet(filenames: list[str], target_name: str) -> str:
    thumb_w, thumb_h, pad, label_h = 220, 220, 16, 24
    columns = 4
    rows = (len(filenames) + columns - 1) // columns
    sheet = Image.new(
        "RGB",
        (columns * (thumb_w + pad) + pad, rows * (thumb_h + label_h + pad) + pad),
        (32, 34, 42),
    )
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=16)
    for index, filename in enumerate(filenames):
        with Image.open(OUTPUT_DIR / filename) as raw:
            image = raw.convert("RGB")
        image.thumbnail((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        col, row = index % columns, index // columns
        x = pad + col * (thumb_w + pad)
        y = pad + row * (thumb_h + label_h + pad)
        sheet.paste(image, (x + (thumb_w - image.width) // 2, y))
        draw.text((x + 4, y + thumb_h + 3), STATE_ORDER[index], fill=(240, 240, 240), font=font)
    sheet.save(OUTPUT_DIR / target_name)
    return target_name


def send_mouse(
    widget: PetWindow,
    event_type: QEvent.Type,
    *,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
    local: QPoint,
    global_pos: QPoint,
) -> None:
    event = QMouseEvent(
        event_type,
        QPointF(local),
        QPointF(global_pos),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def main() -> int:
    if sys.platform != "win32":
        print("This on-screen check is intended for Windows.")
        return 2
    if OUTPUT_DIR.exists():
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
    os.environ["PROJECT_PET_DATA_DIR"] = str(DATA_DIR)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Project Pet")
    app.setOrganizationName("Project Pet")
    app.setQuitOnLastWindowClosed(False)
    asset_dir = default_pet_dir()
    store = SQLiteStateStore(user_data_dir() / "pet.db")
    state = PetStateService(store)
    initial = state.start()
    window = PetWindow(load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value)
    screen = app.primaryScreen()
    assert screen is not None
    saved_position = state.window_position
    if saved_position is None or not window.restore_position(saved_position, app.screens()):
        window.place_on_screen(screen)
    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    tray = PetTray(window.tray_icon(), parent=app, initial_activity=initial.activity.value) if tray_available else None
    if tray is not None:
        tray.show()
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    runtime = PetRuntime(
        app,
        window,
        state,
        tray,
        heartbeat_interval=0.05,
        heartbeat_log_every=100_000,
        save_every_ticks=2,
    )
    failures: list[BaseException] = []
    screenshot_files: list[str] = []
    result: dict[str, object] = {
        "platform": app.platformName(),
        "qt": qVersion(),
        "device_pixel_ratio": screen.devicePixelRatio(),
        "window_size": [window.width(), window.height()],
        "tray_available": tray_available,
        "states": {},
    }

    async def wait_until(predicate, label: str, timeout: float = 2.0) -> None:
        clock = asyncio.get_running_loop().time
        deadline = clock() + timeout
        while not predicate():
            if clock() >= deadline:
                raise AssertionError(f"等待超时：{label}")
            await asyncio.sleep(0.01)

    async def driver() -> None:
        try:
            await wait_until(lambda: window.isVisible(), "窗口在真实桌面显示")
            native = native_window_info(window)
            assert native["ws_ex_layered"], "未启用分层透明"
            assert native["ws_ex_toolwindow"], "缺少工具窗口样式"
            assert native["ws_ex_topmost"], "窗口未置顶"
            result["native"] = native
            result["initial_position"] = [window.x(), window.y()]

            states: dict[str, object] = {}
            for index, name in enumerate(STATE_ORDER):
                menu_owner = "tray" if index % 2 else "window"
                # sleep 放最后不会改变覆盖顺序；这里所有入口都走真实的 QAction.trigger。
                if menu_owner == "window" or tray is None:
                    window._activity_actions[name].trigger()
                else:
                    tray._activity_actions[name].trigger()
                    menu_owner = "tray"
                await wait_until(
                    lambda n=name: state.current.activity.value == n
                    and window.state_name == n,
                    f"真实桌面切换到 {name}",
                )
                assert window._activity_actions[name].isChecked()
                if tray is not None:
                    assert tray._activity_actions[name].isChecked()
                await wait_until(
                    lambda: window.frame_index > 0, f"{name} 动画真实计时器推进", timeout=1.3
                )
                filename = f"phase1_{name}.png"
                capture_desktop_region(window, filename)
                screenshot_files.append(filename)
                states[name] = {
                    "triggered_from": menu_owner,
                    "frame_advanced_to": window.frame_index,
                    "position": [window.x(), window.y()],
                }
            result["states"] = states
            assert len(states) == 7
            result["contact_sheet"] = build_contact_sheet(
                screenshot_files, "phase1_states.png"
            )

            # 在睡觉状态检查：精力真实回升、暂停冻结帧与状态时间、心跳继续。
            if tray is not None:
                tray._activity_actions["sleep"].trigger()
            else:
                window._activity_actions["sleep"].trigger()
            await wait_until(lambda: state.current.activity is Activity.SLEEP, "进入睡觉")
            sleep_start = state.current.energy
            await wait_until(lambda: state.current.energy > sleep_start + 0.015, "睡觉精力回升")
            await wait_until(lambda: window.frame_index > 0, "睡觉帧推进", timeout=1.3)
            result["sleep"] = {
                "energy_before": sleep_start,
                "energy_after": state.current.energy,
            }
            window._pause_action.trigger()
            await wait_until(lambda: state.paused and window.paused, "暂停")
            paused_energy = state.current.energy
            paused_curiosity = state.current.curiosity
            paused_frame = window.frame_index
            ticks_at_pause = runtime.heartbeat_tick_count
            assert tray is not None, "真实桌面上应能使用系统托盘"
            assert tray._pause_action.text() == "继续动画与状态"
            assert window._pause_action.text() == "继续动画与状态"
            await wait_until(
                lambda: runtime.heartbeat_tick_count >= ticks_at_pause + 3,
                "暂停时后台心跳继续",
            )
            await asyncio.sleep(0.3)
            assert state.current.energy == paused_energy
            assert state.current.curiosity == paused_curiosity
            assert window.frame_index == paused_frame
            assert not window._timer.isActive()
            result["pause"] = {
                "energy_unchanged": True,
                "frame_frozen_at": paused_frame,
                "heartbeat_ticks_while_paused": runtime.heartbeat_tick_count - ticks_at_pause,
            }

            # 暂停中手动选“开心”：自动继续，且不补算暂停期间的时间。
            window._activity_actions["happy"].trigger()
            await wait_until(
                lambda: state.current.activity is Activity.HAPPY and not state.paused,
                "暂停时选择新活动自动恢复",
            )
            assert not window.paused
            assert window._timer.isActive()
            assert window._pause_action.text() == "暂停动画与状态"
            assert tray._pause_action.text() == "暂停动画与状态"
            assert state.current.energy == paused_energy
            await wait_until(lambda: window.frame_index > 0, "恢复后开心帧推进")
            result["resume"] = {"activity": "happy", "auto_resumed": True}

            # 真实桌面拖动：向窗口发送 Qt 鼠标事件，检查原生窗口、日志与数据库位置。
            start = window.pos()
            local = QPoint(80, 80)
            global_start = window.frameGeometry().topLeft() + local
            delta = QPoint(-160, -90)
            for event_type, button, buttons, pos in (
                (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, global_start),
                (QEvent.Type.MouseMove, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, global_start + delta),
                (QEvent.Type.MouseButtonRelease, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, global_start + delta),
            ):
                send_mouse(window, event_type, button=button, buttons=buttons, local=local, global_pos=pos)
            await wait_until(
                lambda: [window.x(), window.y()] == [start.x() + delta.x(), start.y() + delta.y()],
                "窗口真实移动",
            )
            await wait_until(
                lambda: state.window_position == (window.x(), window.y()),
                "拖动位置即时写入状态服务",
            )
            result["drag"] = {
                "from": [start.x(), start.y()],
                "to": [window.x(), window.y()],
                "persisted_position": list(state.window_position or ()),
            }

            tray._visibility_action.trigger()
            await wait_until(lambda: not window.isVisible(), "托盘隐藏宠物")
            hidden_ticks = runtime.heartbeat_tick_count
            await wait_until(
                lambda: runtime.heartbeat_tick_count >= hidden_ticks + 3,
                "隐藏时状态心跳继续",
            )
            tray._visibility_action.trigger()
            await wait_until(lambda: window.isVisible(), "托盘重新显示宠物")
            assert window._timer.isActive()
            result["visibility"] = {"shown_again": True, "tray_available": True}

            # 通过真实托盘菜单退出。
            tray._quit_action.trigger()
        except BaseException as exc:
            failures.append(exc)
        finally:
            runtime.request_quit()

    runtime_task = None
    driver_task = None
    with loop:
        runtime_task = loop.create_task(runtime.run(), name="pet-runtime")
        driver_task = loop.create_task(driver(), name="onscreen-driver")
        loop.run_forever()
        pending = [task for task in (runtime_task, driver_task) if not task.done()]
        if pending:
            try:
                loop.run_until_complete(
                    asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=1.0)
                )
            except asyncio.TimeoutError:
                failures.append(AssertionError("退出清理超时"))

    if not failures:
        try:
            assert runtime_task is not None and runtime_task.done() and not runtime_task.cancelled()
            assert runtime_task.exception() is None, runtime_task.exception()
            assert runtime.is_finished and not runtime.heartbeat_running
            assert not window.isVisible()
            if tray is not None:
                assert not tray.is_visible
            result["clean_exit"] = True
            with SQLiteStateStore(DATA_DIR / "pet.db") as reopened:
                persisted = reopened.load_state()
                assert persisted is not None
                assert persisted.activity is Activity.HAPPY
                final_position = reopened.load_window_position()
                assert final_position == tuple(result["drag"]["persisted_position"])  # type: ignore[index]
                events = reopened.recent_events(limit=50)
                kinds = [entry.kind for entry in events]
                for required in (
                    "state_initialized", "app_started", "activity_changed",
                    "paused", "resumed", "pet_moved", "app_stopped",
                ):
                    assert required in kinds, kinds
                result["persisted"] = {
                    "activity": persisted.activity.value,
                    "energy": persisted.energy,
                    "curiosity": persisted.curiosity,
                    "mood": persisted.mood.value,
                    "revision": persisted.revision,
                    "window_position": list(final_position or ()),
                    "recent_event_kinds": kinds[:8],
                }
        except BaseException as exc:
            failures.append(exc)

    result["ok"] = not failures
    (OUTPUT_DIR / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if failures:
        print("ONSCREEN_FAILED", file=sys.stderr)
        for failure in failures:
            traceback.print_exception(type(failure), failure, failure.__traceback__, file=sys.stderr)
        return 1
    print("ONSCREEN_OK")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
