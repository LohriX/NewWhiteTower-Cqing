from __future__ import annotations

from pathlib import Path

from project_pet.infrastructure.db import MIGRATIONS
from tests.process_acceptance import acceptance_payload, scenario_result

SHOT_NAMES = ("chat-ready.png", "chat-conversation.png", "chat-proactive.png")


def _run_chat_smoke(*, auto_open: bool = False) -> tuple[dict[str, object], str]:
    """从统一入口的合并 JSON 里取对话场景的一次运行结果（含入口 stderr）。"""

    scenario = scenario_result("chat")
    phase = scenario["phases"][1 if auto_open else 0]
    payload = phase["checks"]
    shots = Path(phase["screenshots"])
    for name in SHOT_NAMES:
        path = shots / name
        assert path.is_file() and path.stat().st_size > 3_000, path
        assert name in payload["screenshots"]
    return payload, acceptance_payload()["stderr"]


def test_qasync_chat_single_call_proactive_low_frequency_and_caps() -> None:
    payload, stderr = _run_chat_smoke()
    assert payload["auto_opened"] is False
    assert payload["db_user_version"] == max(
        migration.version for migration in MIGRATIONS
    )
    assert payload["request_paths"] == ["/v1/chat/completions"]
    assert payload["request_count"] == 2
    assert payload["usage_rows"] == 2
    assert payload["persisted_history"] == 3
    assert payload["persisted_proactive"] is True

    chat = payload["chat"]
    assert chat["user"] == "今天有点累，想和你聊聊。"
    assert chat["reply"] == "那就先歇一会儿，我陪着你。"
    assert chat["message_count"] == 2
    assert "调用 1/12" in chat["budget_text"]
    assert "/16000" in chat["budget_text"]
    assert "对话：" in chat["budget_tooltip"] and "记忆提炼" not in chat["budget_tooltip"]
    assert chat["tick_delta"] >= 2
    assert chat["memory_unchanged"] is True
    assert payload["proactive"]["unread_before_open"] == 1
    assert "夜深了" in payload["proactive"]["message"]
    assert payload["proactive"]["reused_window"] is True
    assert payload["reopen"] is True
    assert "主动交流已暂停至" in payload["proactive_mute"]
    assert "sk-smoke-secret" not in stderr


def test_qasync_chat_can_open_from_startup_flag() -> None:
    payload, stderr = _run_chat_smoke(auto_open=True)
    assert payload["auto_opened"] is True
    assert payload["chat"]["message_count"] == 2
    assert "sk-smoke-secret" not in stderr


def test_cli_parser_accepts_chat_flag_without_changing_old_flags() -> None:
    from project_pet.bootstrap import _build_parser

    parsed = _build_parser().parse_args(["--chat", "--inspector", "--changelog", "--debug"])
    assert parsed.chat is True and parsed.inspector is True
    assert parsed.changelog is True and parsed.debug is True
    default = _build_parser().parse_args([])
    assert default.chat is False and default.inspector is False
