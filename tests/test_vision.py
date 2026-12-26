"""触发式视觉：只有明确说“看看这个”才截一帧，普通聊天不抓屏。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from _helpers import FakeClock, boot_engine

from project_pet.cognition.client import (
    OpenAICompatibleClient,
    _message_payload,
    estimate_message_tokens,
)
from project_pet.cognition.config import (
    CognitionConfig,
    ProviderConfig,
    RoleConfig,
    load_cognition_config,
)
from project_pet.cognition.models import (
    LLMResponse,
    LLMRole,
    PromptMessage,
    RoleStatus,
)
from project_pet.cognition.service import CognitionService
from project_pet.memory.service import MemoryService
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.screenshot import (
    ScreenFrame,
    capture_for_request,
    capture_virtual_desktop,
)
from project_pet.cognition.models import ScreenRequest


@dataclass(frozen=True)
class FakeFrame:
    data_url: str = "data:image/jpeg;base64,AAAA"
    width: int = 1600
    height: int = 900
    screens: int = 2
    kind: str = "single"
    frames: int = 1
    focus: str | None = None


class FakeScene:
    def prompt_block(self, *, limit: int = 2000) -> str:
        return "前台窗口：main.py - Visual Studio Code\n- 「main.py」：def hello(): print('hi')"


class FakeClient:
    def __init__(self, config: CognitionConfig, reply: str = "我看到左边是编辑器，右边是浏览器。") -> None:
        self.config = config
        self.reply = reply
        self.calls: list[tuple[LLMRole, tuple[PromptMessage, ...]]] = []

    def role_status(self, role: LLMRole, *, now: datetime | None = None) -> RoleStatus:
        return RoleStatus(
            role=role,
            configured=True,
            credential_present=True,
            circuit_open=False,
            budget_available=True,
            provider="p",
            model="vision-model",
        )

    def usage_summary(self, role: LLMRole, *, now: datetime | None = None):
        raise AssertionError("本测试不读用量账本")

    async def complete(
        self,
        role: LLMRole,
        messages: tuple[PromptMessage, ...],
        *,
        json_mode: bool = False,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        self.calls.append((role, tuple(messages)))
        return LLMResponse(
            content=self.reply,
            role=role,
            provider="p",
            model="vision-model",
            input_tokens=1200,
            output_tokens=30,
            cost_usd=0.001,
            latency_ms=10.0,
        )

    async def aclose(self) -> None:
        return None


def _service(tmp_path, clock, *, vision: bool = True, capture=None, reply: str = "", scene=None):
    built = boot_engine(tmp_path, clock)
    provider = ProviderConfig(base_url="https://example.com/v1")
    role = RoleConfig(provider="p", model="m")
    roles = {LLMRole.CHAT: role}
    if vision:
        roles[LLMRole.VISION] = role
    config = CognitionConfig(
        enabled=True, providers={"p": provider}, roles=roles
    )
    client = FakeClient(config, reply=reply or "我看到左边是编辑器，右边是浏览器。")
    memory = MemoryService(built.state, built.store.memory, clock=clock)
    capture_calls: list[int] = []

    def default_capture(request=None):
        capture_calls.append(1)
        return FakeFrame()

    service = CognitionService(
        built.state,
        memory,
        built.engine,
        built.store.cognition,
        client,
        config=config,
        clock=clock,
        screen_capture=capture if capture is not None else default_capture,
        scene_text_provider=(lambda: scene) if scene is not None else None,
    )
    return built, service, client, capture_calls


@pytest.mark.parametrize(
    "text",
    [
        "看看这个",
        "你看看这个",
        "帮我看看屏幕",
        "看一下我的屏幕",
        "瞧瞧这个画面",
        "你能看到我在看什么吗？",
        "右边这个窗口",
        "看看右边",
        "帮我瞄一眼屏幕",
        "把上面的字读一下",
        "上面写的是什么？",
    ],
)
def test_look_request_detection(text: str) -> None:
    assert CognitionService.looks_at_screen(text) is True


@pytest.mark.parametrize(
    "text",
    ["今天有点累", "看看你在干嘛", "看看你", "你最近怎么样", "我在看视频", "我在写代码"],
)
def test_normal_chat_does_not_capture(text: str) -> None:
    assert CognitionService.looks_at_screen(text) is False


def test_look_request_captures_once_and_uses_vision_role(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(tmp_path, clock)
    try:
        result = asyncio.run(service.send_chat_message("看看这个"))
        assert capture_calls == [1]
        assert len(client.calls) == 1
        role, messages = client.calls[0]
        assert role is LLMRole.VISION
        assert messages[-1].image_url == FakeFrame().data_url
        assert "不要读出密码" in messages[0].content
        assert result.assistant_message.metadata["vision"] is True
        assert result.assistant_message.metadata["screens"] == 2
        assert result.assistant_message.content.startswith("我看到")
    finally:
        built.store.close()


def test_followup_screen_question_also_uses_vision_role(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(tmp_path, clock)
    try:
        result = asyncio.run(service.send_chat_message("你能看到我在看什么吗？"))
        assert capture_calls == [1]
        assert [role for role, _ in client.calls] == [LLMRole.VISION]
        assert result.assistant_message.metadata["vision"] is True
    finally:
        built.store.close()


def test_bare_followup_after_vision_captures_again(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(tmp_path, clock)
    try:
        asyncio.run(service.send_chat_message("看看这个"))
        result = asyncio.run(service.send_chat_message("你再看看呢？"))
        assert capture_calls == [1, 1]
        assert [role for role, _ in client.calls] == [LLMRole.VISION, LLMRole.VISION]
        assert result.assistant_message.metadata["vision"] is True
    finally:
        built.store.close()


def test_followup_without_recent_vision_stays_chat(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(tmp_path, clock, reply="我在听。")
    try:
        result = asyncio.run(service.send_chat_message("你再看看呢？"))
        assert capture_calls == []
        assert [role for role, _ in client.calls] == [LLMRole.CHAT]
        assert result.assistant_message.content == "我在听。"
    finally:
        built.store.close()


def test_screen_request_reads_window_text_and_crops_to_window(tmp_path) -> None:
    clock = FakeClock()
    captured: list[ScreenRequest] = []

    def capture(request):
        captured.append(request)
        return FakeFrame()

    built, service, client, _ = _service(
        tmp_path, clock, capture=capture, scene=FakeScene()
    )
    try:
        asyncio.run(service.send_chat_message("右边这个窗口写了什么？"))
        assert captured == [ScreenRequest(focus="window", motion=False)]
        role, messages = client.calls[0]
        assert role is LLMRole.VISION
        system = messages[0].content
        assert "本机窗口与可读文字" in system
        assert "main.py" in system
        assert "可以读画面里的标题" in system
        assert "这次只看了当前前台窗口" in messages[-1].content
    finally:
        built.store.close()


def test_screen_request_detects_focus_and_motion() -> None:
    assert CognitionService.screen_request("看看右边在放什么视频") == ScreenRequest(
        focus="right", motion=True
    )
    assert CognitionService.screen_request("读一下上面的字").focus == "top"
    assert CognitionService.screen_request("看看这个").focus is None
    assert CognitionService.screen_follow_up("你再仔细看看") is True
    assert CognitionService.screen_follow_up("今天有点累") is False


def test_scene_window_rect_skips_pet_and_chat_windows() -> None:
    class Window:
        def __init__(self, title, x, y, width, height):
            self.title = title
            self.x = x
            self.y = y
            self.width = width
            self.height = height

    class Scene:
        windows = (
            Window("Project Pet · 聊天", 100, 100, 1200, 900),
            Window("宠物项目 — DeepSeek Harness", 0, 0, 1800, 1000),
            Window("main.py - Visual Studio Code", 300, 150, 1200, 800),
            Window("小窗口", 10, 10, 200, 150),
        )

    rect = CognitionService._scene_window_rect(Scene())
    assert rect == (300, 150, 1200, 800)


def test_chat_after_vision_can_reference_what_it_saw(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, _ = _service(tmp_path, clock, reply="我在听。")
    try:
        asyncio.run(service.send_chat_message("看看这个"))
        client.calls.clear()
        asyncio.run(service.send_chat_message("你刚才看到的是什么？"))
        role, messages = client.calls[0]
        assert role is LLMRole.CHAT
        assert "你刚才看过屏幕" in messages[0].content
    finally:
        built.store.close()


def test_look_request_without_vision_role_is_local_and_never_captures(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(tmp_path, clock, vision=False)
    try:
        result = asyncio.run(service.send_chat_message("看看这个"))
        assert capture_calls == []
        assert client.calls == []
        assert "还没有看屏幕的能力" in result.assistant_message.content
    finally:
        built.store.close()


def test_capture_failure_does_not_call_model(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(
        tmp_path, clock, capture=lambda request=None: None
    )
    try:
        result = asyncio.run(service.send_chat_message("看看屏幕"))
        assert capture_calls == []
        assert client.calls == []
        assert "没抓到屏幕" in result.assistant_message.content
    finally:
        built.store.close()


def test_normal_chat_still_uses_chat_role_without_capture(tmp_path) -> None:
    clock = FakeClock()
    built, service, client, capture_calls = _service(
        tmp_path, clock, reply="我在听。"
    )
    try:
        result = asyncio.run(service.send_chat_message("今天有点累"))
        assert capture_calls == []
        assert [role for role, _ in client.calls] == [LLMRole.CHAT]
        assert result.assistant_message.content == "我在听。"
    finally:
        built.store.close()


def test_vision_config_is_optional_and_can_use_a_different_model(tmp_path) -> None:
    path = tmp_path / "cognition.json"
    path.write_text(
        """
        {
          "enabled": true,
          "providers": {"p": {"base_url": "https://example.com/v1"}},
          "roles": {
            "chat": {"provider": "p", "model": "chat-model"},
            "vision": {"provider": "p", "model": "vision-model", "max_tokens": 300}
          }
        }
        """,
        encoding="utf-8",
    )
    config = load_cognition_config(path)
    assert config.role_for(LLMRole.VISION) is not None
    assert config.role_for(LLMRole.VISION).model == "vision-model"
    assert config.provider_for(LLMRole.VISION) is config.provider_for(LLMRole.CHAT)


def test_image_message_payload_and_token_estimate_do_not_count_base64_as_text() -> None:
    message = PromptMessage(
        role="user",
        content="看看这个",
        image_url="data:image/jpeg;base64," + "A" * 400_000,
    )
    payload = _message_payload(message)
    assert payload["content"][1]["type"] == "image_url"
    assert payload["content"][1]["image_url"]["detail"] == "high"
    # 40 万字符的 base64 不能按字符算成几十万 tokens。
    assert estimate_message_tokens(message) < 3_000


def test_virtual_desktop_capture_produces_bounded_jpeg(qapp) -> None:
    frame = capture_virtual_desktop(max_width=640, quality=60)
    assert frame is not None
    assert isinstance(frame, ScreenFrame)
    assert frame.width <= 640
    assert frame.height > 0 and frame.screens >= 1
    assert frame.data_url.startswith("data:image/jpeg;base64,")
    assert "data:image" not in frame.summary


def test_vision_budget_exhaustion_does_not_disable_chat(tmp_path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        # 预算按真实"今天"结算，所以用量时间必须相对当前时刻，不能用固定日期；
        # 否则跨过本地午夜时这条测试会随日期变化而假失败。
        now = datetime.now(timezone.utc)
        for index in range(2):
            store.cognition.append_usage(
                occurred_at=now - timedelta(minutes=1) + timedelta(seconds=index),
                role=LLMRole.VISION.value,
                provider="p",
                model="vision",
                input_tokens=100,
                output_tokens=20,
                cost_usd=0.0,
                success=True,
                failure_kind=None,
                latency_ms=1.0,
            )
        provider = ProviderConfig(base_url="https://example.com/v1", api_key_env="P_KEY")
        chat = RoleConfig(provider="p", model="chat", daily_call_budget=8)
        vision = RoleConfig(provider="p", model="vision", daily_call_budget=2, daily_token_budget=1000)
        config = CognitionConfig(
            enabled=True,
            providers={"p": provider},
            roles={LLMRole.CHAT: chat, LLMRole.VISION: vision},
        )
        client = OpenAICompatibleClient(config, store.cognition, environ={"P_KEY": "x"})
        assert client.budget_overview().local_only is False
        assert client.role_status(LLMRole.CHAT).ready is True
        assert client.role_status(LLMRole.VISION).budget_available is False
    finally:
        store.close()
