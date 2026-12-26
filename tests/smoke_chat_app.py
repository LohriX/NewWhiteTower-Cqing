"""真实 Qt + qasync + SQLite + 本机假 OpenAI：单次对话、本地记忆独立、低频主动交流。

本文件既可 ``__main__`` 直跑（打印 ``CHAT_SMOKE_OK`` 哨兵 + JSON），也可由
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from project_pet.autonomy.config import AutonomyConfig
from project_pet.cognition.client import OpenAICompatibleClient
from project_pet.cognition.config import CognitionConfig, ProactiveConfig, ProviderConfig, RoleConfig
from project_pet.cognition.models import LLMRole, MessageKind
from project_pet.cognition.service import CognitionService
from project_pet.infrastructure.repositories import SQLiteStateStore
from tests.fake_openai_server import FakeOpenAIServer, FakeResponse, chat_completion
from tests.smoke_support import (
    boot_smoke,
    fast_config as shared_fast_config,
    make_world_probe_factory,
    offscreen_env,
    run_loop,
    smoke_data_dir,
)

SENTINEL = "CHAT_SMOKE_OK"
FAILED = "CHAT_SMOKE_FAILED"

LOCAL_TZ = timezone(timedelta(hours=8))
SECRET = "sk-smoke-secret-0123456789abcdef-never-store"
USER_TEXT = "今天有点累，想和你聊聊。"
REPLY = "那就先歇一会儿，我陪着你。"
PROACTIVE = "夜深了，忙完记得让眼睛歇一歇；我就在桌面上。"


def fast_config() -> AutonomyConfig:
    return shared_fast_config(
        observe_seconds=1.0, explore_seconds=1.8, review_seconds=0.8, rest_seconds=0.7,
        plan_seconds=1.2, celebrate_seconds=0.7, reconsider_seconds=0.7,
        sleep_min_seconds=1.0, sleep_max_seconds=1.5, jitter=0.0,
        duration_jitter=0.0, misstep_chance=0.0, hesitation_chance=0.0,
    )


class MutableClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 16, 23, 0, 0, tzinfo=LOCAL_TZ)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


def _cognition_config(base_url: str) -> CognitionConfig:
    provider = ProviderConfig(
        base_url=base_url,
        api_key_env="PROJECT_PET_SMOKE_API_KEY",
        credential_target="ProjectPet:smoke-unused",
        timeout_seconds=3.0,
        max_retries=0,
        retry_backoff_seconds=0.0,
        circuit_failure_threshold=20,
        circuit_cooldown_seconds=60.0,
        input_price_per_million=1.0,
        output_price_per_million=2.0,
        json_mode=True,
    )
    chat = RoleConfig(
        provider="fake", model="fake-chat", max_tokens=320,
        daily_call_budget=12, daily_token_budget=16_000, daily_cost_budget_usd=0.50,
    )
    return CognitionConfig(
        enabled=True,
        providers={"fake": provider},
        roles={LLMRole.CHAT: chat},
        proactive=ProactiveConfig(
            enabled=True, quiet_start_hour=22, quiet_end_hour=8, cooldown_minutes=60,
            after_user_minutes=0, daily_limit=2, ignore_limit=2,
            ignore_window_minutes=30, mute_hours=24,
        ),
    )


def run(
    *,
    data_dir: str | os.PathLike[str] | None = None,
    screenshot_dir: str | os.PathLike[str] | None = None,
    auto_open: bool | None = None,
) -> dict[str, Any]:
    """执行一次对话冒烟并返回原来的 checks 字典（含本地假 OpenAI server 断言）。

    ``data_dir``/``screenshot_dir``/``auto_open`` 缺省时取原来的环境变量与临时
    目录语义。失败一律抛异常：独立运行由 ``main()`` 转成失败哨兵，合并运行由
    入口记为场景失败。
    """

    data_path = Path(data_dir) if data_dir is not None else smoke_data_dir()
    screenshot_path = Path(screenshot_dir) if screenshot_dir is not None else None
    if auto_open is None:
        auto_open = os.environ.get("CHAT_SMOKE_AUTO_OPEN") == "1"
    screenshot_dir = screenshot_path
    if screenshot_dir is not None:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    def responder(payload: Any) -> FakeResponse:
        system = payload["messages"][0]["content"] if isinstance(payload, dict) else ""
        if "主动对用户说一句" in system:
            return FakeResponse(body=chat_completion(PROACTIVE))
        return FakeResponse(body=chat_completion(REPLY))

    with FakeOpenAIServer() as server:
        server.responder = responder
        os.environ.update(offscreen_env(data_path, screenshot_dir, screenshot_var="CHAT_SMOKE_SCREENSHOT_DIR"))
        cognition_clock = MutableClock()
        cognition_config = _cognition_config(server.base_url)

        def make_cognition(*, autonomy, memory, store, state):
            client = OpenAICompatibleClient(
                cognition_config, store.cognition, clock=cognition_clock,
                environ={"PROJECT_PET_SMOKE_API_KEY": SECRET})
            return CognitionService(
                state, memory, autonomy, store.cognition, client,
                config=cognition_config, clock=cognition_clock)

        kit = boot_smoke(
            config=fast_config(), data_dir=data_path, open_chat=auto_open,
            cognition_factory=make_cognition, screenshots=screenshot_dir,
            world_probe_factory=make_world_probe_factory(cursor_x=650, cursor_y=300, local_hour=14),
            runtime_kwargs={"save_every_ticks": 5}, rng_seed=20261216,
        )
        window = kit.window
        window.move(160, 120)
        state = kit.state
        runtime = kit.runtime
        autonomy = kit.autonomy
        memory = kit.memory
        assert memory is not None and autonomy is not None
        failures: list[BaseException] = []
        checks: dict[str, object] = {}

        async def wait_until(predicate, label: str, timeout: float = 8.0) -> None:
            clock = asyncio.get_running_loop().time
            deadline = clock() + timeout
            while not predicate():
                if clock() >= deadline:
                    raise AssertionError(f"等待超时：{label}")
                await asyncio.sleep(0.005)

        async def screenshot(name: str, widget=None) -> None:
            if screenshot_dir is None:
                return
            await asyncio.sleep(0.05)
            target = widget if widget is not None else runtime.chat_window
            pixmap = target.grab() if target is not None else None
            assert pixmap is not None and not pixmap.isNull()
            path = screenshot_dir / name
            assert pixmap.save(str(path), "PNG")
            assert path.stat().st_size > 3000
            checks.setdefault("screenshots", []).append(path.name)

        async def driver() -> None:
            try:
                await wait_until(lambda: window.isVisible(), "宠物窗口显示")
                await wait_until(lambda: autonomy.active is not None and autonomy.goal is not None, "本地自主引擎选择首个行为")
                if auto_open:
                    await wait_until(lambda: runtime.chat_window is not None and runtime.chat_window.isVisible(), "启动参数自动打开聊天窗口")
                else:
                    assert runtime.chat_window is None
                    assert window._chat_action.text() == "和宠物聊聊…"
                    window._chat_action.trigger()
                    await wait_until(lambda: runtime.chat_window is not None and runtime.chat_window.isVisible(), "菜单信号打开聊天窗口")
                view = runtime.chat_window
                assert view is not None
                await wait_until(lambda: view.snapshot.available, "聊天窗口认知在线")
                assert view._status_badge.text() == "认知在线 · fake/fake-chat"
                assert not hasattr(view, "_suggestion_card")
                await screenshot("chat-ready.png")
                memories_before = {m.id for m in memory.list_memories(limit=100)}

                ticks_before_chat = runtime.heartbeat_tick_count
                active_before = autonomy.active
                view._input.setText(USER_TEXT)
                view._send_button.click()
                await wait_until(
                    lambda: view.snapshot.messages and view.snapshot.messages[-1].role.value == "assistant"
                    and view.snapshot.messages[-1].kind is MessageKind.CHAT and not runtime.chat_busy,
                    "异步聊天得到回复并结束忙碌状态",
                )
                await wait_until(lambda: runtime.heartbeat_tick_count >= ticks_before_chat + 2, "聊天期间本地自主心跳继续")
                history = view.snapshot.messages
                assert len(history) == 2
                assert history[0].role.value == "user" and history[0].content == USER_TEXT
                assert history[1].content == REPLY
                assert view.message_count == 2
                assert view.snapshot.budgets and view.snapshot.overview is not None
                assert view.snapshot.overview.calls == 1
                budget_text = view._budget_label.text()
                assert "调用 1/12" in budget_text and "tokens " in budget_text and "/16000" in budget_text, budget_text
                assert "对话：" in view._budget_label.toolTip() and "记忆提炼" not in view._budget_label.toolTip()
                assert len(server.requests) == 1
                assert server.requests[0]["path"] == "/v1/chat/completions"
                assert server.requests[0]["headers"]["authorization"] == f"Bearer {SECRET}"
                # 对话只回复一次：没有第二个记忆角色请求，也没有把对话强行写进长期记忆。
                assert {m.id for m in memory.list_memories(limit=100)} == memories_before
                assert all(USER_TEXT not in m.content for m in memory.list_memories(limit=100))
                assert view._input.isEnabled() and view._send_button.isEnabled()
                await screenshot("chat-conversation.png")
                checks["chat"] = {
                    "user": USER_TEXT, "reply": history[-1].content, "message_count": len(history),
                    "budget_text": budget_text, "budget_tooltip": view._budget_label.toolTip(),
                    "tick_delta": runtime.heartbeat_tick_count - ticks_before_chat,
                    "active_before": active_before.label if active_before else None,
                    "memory_unchanged": True,
                }

                view.close()
                await asyncio.sleep(0.02)
                assert not view.isVisible()
                cognition_clock.advance(hours=11)
                # 主动开口每 300 个心跳检查一次；把当前检查点对齐到真实调度节拍，由运行时自己判断时机与调用。
                current_tick = runtime.heartbeat_tick_count
                next_check = ((current_tick // 300) + 1) * 300
                runtime._on_heartbeat_tick(next_check)
                await wait_until(
                    lambda: runtime.chat_unread >= 1
                    and window._chat_action.text().endswith(f"（{runtime.chat_unread}）")
                    and "条新消息" in window._chat_action.toolTip()
                    and any(message.kind is MessageKind.PROACTIVE for message in view.snapshot.messages),
                    "夜间安静时段结束后按本地策略主动交流并提示未读",
                    timeout=8.0,
                )
                assert view.isVisible() is False
                unread_before = runtime.chat_unread
                window._chat_action.trigger()
                await wait_until(lambda: view.isVisible() and runtime.chat_unread == 0, "从菜单打开含主动消息的聊天窗")
                assert runtime.chat_window is view
                proactive = [m for m in view.snapshot.messages if m.kind is MessageKind.PROACTIVE]
                assert proactive and proactive[-1].content == PROACTIVE
                await screenshot("chat-proactive.png")
                checks["proactive"] = {"unread_before_open": unread_before, "message": proactive[-1].content, "reused_window": runtime.chat_window is view}
                assert len(server.requests) == 2
                assert all(req["path"] == "/v1/chat/completions" for req in server.requests)

                view._mute_button.click()
                await wait_until(lambda: view.snapshot.proactive_muted_until is not None and "主动交流已暂停至" in view._notice_label.text(), "静音按钮暂停主动交流")
                assert "主动交流已暂停至" in view._mute_button.text()
                checks["auto_opened"] = auto_open
                checks["reopen"] = runtime.chat_window is view
                checks["proactive_mute"] = view._notice_label.text()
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
            cleanup_timeout=3.0,
            driver_name="chat-smoke-driver",
        )
        with SQLiteStateStore(kit.data_dir / "pet.db") as reopened:
            history_after = reopened.cognition.list_messages(limit=500)
            checks["persisted_history"] = len(history_after)
            checks["persisted_proactive"] = reopened.cognition.load_proactive_state().muted_until is not None
            checks["usage_rows"] = reopened.cognition.usage_between(
                datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc),
            ).calls
            checks["db_user_version"] = reopened._connection.execute("PRAGMA user_version").fetchone()[0]
            dump = "\n".join(reopened._connection.iterdump())
            assert SECRET not in dump
        checks["request_count"] = len(server.requests)
        checks["request_paths"] = sorted({req["path"] for req in server.requests})
        if failures:
            raise RuntimeError(f"对话冒烟失败：{failures[0]}") from failures[0]
        return checks


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(name)s | %(message)s", stream=sys.stderr)
    screenshot_raw = os.environ.get("CHAT_SMOKE_SCREENSHOT_DIR")
    screenshot_dir = Path(screenshot_raw) if screenshot_raw else None
    try:
        checks = run(
            data_dir=smoke_data_dir(),
            screenshot_dir=screenshot_dir,
            auto_open=os.environ.get("CHAT_SMOKE_AUTO_OPEN") == "1",
        )
    except BaseException:
        print(f"{FAILED}: 见上方 traceback", file=sys.stderr)
        traceback.print_exc()
        return 1
    print(SENTINEL + " " + json.dumps(checks, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
