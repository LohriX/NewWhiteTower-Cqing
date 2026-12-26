from __future__ import annotations

from datetime import datetime, timedelta, timezone

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from project_pet.application.chat import ChatSnapshot, build_chat_snapshot
from project_pet.cognition.models import ChatMessage, LLMRole, MessageKind, MessageRole, RoleStatus, RoleUsageSummary
from project_pet.presentation.chat_window import ChatWindow

LOCAL_TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=LOCAL_TZ)


def _budgets() -> tuple[RoleUsageSummary, ...]:
    return (
        RoleUsageSummary(
            role=LLMRole.CHAT, calls=2, input_tokens=800, output_tokens=150,
            total_tokens=950, cost_usd=0.001, call_budget=12, token_budget=16_000,
            cost_budget_usd=0.50, exhausted=False,
        ),
    )


def _messages() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(id=1, role=MessageRole.USER, kind=MessageKind.CHAT, content="今天有点累。", created_at=NOW),
        ChatMessage(id=2, role=MessageRole.ASSISTANT, kind=MessageKind.CHAT, content="那就先歇一会儿，我陪你。", created_at=NOW + timedelta(seconds=2), provider="fake", model="fake-chat"),
        ChatMessage(id=3, role=MessageRole.ASSISTANT, kind=MessageKind.PROACTIVE, content="窗外的光变柔了，记得让眼睛歇一歇。", created_at=NOW + timedelta(minutes=20), provider="fake", model="fake-chat"),
        ChatMessage(id=4, role=MessageRole.ASSISTANT, kind=MessageKind.ERROR, content="今日模型预算已用完，先保持本地模式。", created_at=NOW + timedelta(minutes=21)),
    )


def test_chat_window_renders_only_chat_bubbles_and_signals(qapp: QApplication) -> None:
    window = ChatWindow()
    disabled = ChatSnapshot(status_text="未配置认知模型 · 本地自主运行中", available=False)
    window.set_snapshot(disabled)
    window.show_chat()
    qapp.processEvents()
    assert window.isVisible()
    assert window._status_badge.text() == "未配置认知模型 · 本地自主运行中"
    assert not window._input.isEnabled() and not window._send_button.isEnabled()
    assert window.message_count == 0
    assert "本地模式" in window._budget_label.text()
    assert not hasattr(window, "_suggestion_card")

    snapshot = ChatSnapshot(
        messages=_messages(), status_text="认知在线 · fake/fake-chat", notice="",
        available=True, busy=False, budgets=_budgets(), proactive_enabled=True,
    )
    window.set_snapshot(snapshot)
    qapp.processEvents()
    assert window.message_count == 4
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert "今天有点累。" in labels and "那就先歇一会儿，我陪你。" in labels
    assert "Project Pet · 主动来打个招呼" in labels
    assert "Project Pet · 这次没连上模型" in labels
    assert any("模型：fake / fake-chat" == text for text in labels)
    assert "调用 2/12 次" in window._budget_label.text()
    assert "tokens 950/16000" in window._budget_label.text()
    assert "对话：2/12 次" in window._budget_label.toolTip()
    assert window._input.isEnabled() and window._send_button.isEnabled()
    assert window._mute_button.isVisible()

    submitted: list[str] = []
    muted: list[bool] = []
    window.message_submitted.connect(submitted.append)
    window.proactive_mute_requested.connect(lambda: muted.append(True))
    window._input.setText("  你好呀  ")
    window._send_button.click()
    window._mute_button.click()
    assert submitted == ["你好呀"] and window._input.text() == ""
    assert muted == [True]

    busy = ChatSnapshot(
        messages=_messages(), status_text="认知在线 · fake/fake-chat", available=True,
        busy=True, budgets=_budgets(), proactive_enabled=True,
        proactive_muted_until=NOW + timedelta(hours=24),
    )
    window.set_snapshot(busy)
    qapp.processEvents()
    assert not window._input.isEnabled() and not window._send_button.isEnabled()
    assert window._notice_label.text() == "它正在想怎么回答…"
    assert "主动交流已暂停至" in window._mute_button.text()
    window.close()
    qapp.processEvents()


def test_build_chat_snapshot_is_read_only_and_has_no_suggestions() -> None:
    class FakeCognition:
        proactive_enabled = True

        def chat_status(self):
            return RoleStatus(role=LLMRole.CHAT, configured=True, credential_present=True, circuit_open=False, budget_available=True, provider="fake", model="chat-model")

        def usage_summary(self):
            return _budgets()

        def history(self, limit=200):
            return _messages()[:limit]

        def proactive_muted_until(self):
            return None

    snapshot = build_chat_snapshot(FakeCognition(), busy=False, notice="ok")
    assert snapshot.available is True
    assert snapshot.status_text == "认知在线 · fake/chat-model"
    assert len(snapshot.messages) == 4
    assert not hasattr(snapshot, "pending_suggestion")
    missing = build_chat_snapshot(None)
    assert missing.available is False and missing.messages == ()
    assert "未配置认知模型" in missing.status_text


def test_chat_keeps_latest_message_visible_after_refresh(qapp: QApplication) -> None:
    window = ChatWindow()
    window.resize(760, 460)
    messages = tuple(
        ChatMessage(
            id=index + 1,
            role=MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT,
            kind=MessageKind.CHAT,
            content=(f"第 {index + 1} 条消息。" * 12),
            created_at=NOW + timedelta(seconds=index),
        )
        for index in range(24)
    )
    snapshot = ChatSnapshot(
        messages=messages,
        status_text="认知在线 · fake/fake-chat",
        available=True,
        busy=False,
        budgets=_budgets(),
    )
    window.show_chat()
    window.set_snapshot(snapshot)
    qapp.processEvents()
    QTest.qWait(80)
    qapp.processEvents()

    bar = window._scroll.verticalScrollBar()
    assert bar.maximum() > 0
    assert bar.value() == bar.maximum()

    # 新一轮刷新（例如发送后忙碌态）仍应停在底部，而不是跳回最上面。
    window.set_snapshot(
        ChatSnapshot(
            messages=messages,
            status_text="认知在线 · fake/fake-chat",
            available=True,
            busy=True,
            budgets=_budgets(),
        )
    )
    qapp.processEvents()
    QTest.qWait(80)
    qapp.processEvents()
    assert bar.value() == bar.maximum()

    # 用户主动往上滚时，刷新不应把他拽回底部。
    bar.setValue(0)
    window.set_snapshot(snapshot)
    qapp.processEvents()
    QTest.qWait(80)
    qapp.processEvents()
    assert bar.value() == 0
    window.close()
    qapp.processEvents()
