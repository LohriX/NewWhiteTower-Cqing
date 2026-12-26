from __future__ import annotations

from pathlib import Path

from project_pet.application.inspector import _COMPONENT_LABELS
from project_pet.release_notes import CURRENT_VERSION, RELEASES
from tests.process_acceptance import scenario_result

SHOT_NAMES = (
    "observer-decision.png",
    "observer-decision-explore.png",
    "observer-log.png",
    "observer-growth.png",
    "observer-paused.png",
    "observer-memory.png",
    "observer-memory-search.png",
    "observer-memory-scheduled.png",
    "observer-settings.png",
    "observer-manual.png",
    "changelog.png",
)


def _run_observer_smoke(*, auto_open: bool = False) -> dict[str, object]:
    """从统一入口的合并 JSON 里取观察窗场景的一次运行结果。"""

    scenario = scenario_result("observer")
    phase = scenario["phases"][1 if auto_open else 0]
    payload = phase["checks"]
    shots = Path(phase["screenshots"])
    for name in SHOT_NAMES:
        path = shots / name
        assert path.is_file() and path.stat().st_size > 2_000, path
        assert name in payload["screenshots"]
    return payload


def test_qasync_observer_follows_real_runtime_refreshes_filters_and_pause() -> None:
    payload = _run_observer_smoke()
    assert payload["auto_opened"] is False
    decision = payload["decision"]
    assert decision["behavior"] == "observe" and decision["label"] == "观察四周"
    assert decision["score"] > 1.0
    # 分项键从唯一的标签表推导：新增评分因素时不必再改这里。
    assert list(decision["components"]) == [key for key, _label in _COMPONENT_LABELS]
    assert decision["components"]["goal"] == 0.68
    assert decision["alternatives"] and all(
        alt["score"] <= decision["score"] for alt in decision["alternatives"]
    )
    assert decision["status"] == "自主生活中 · 正在观察四周"
    live = payload["live_update"]
    assert live["remaining_after"] < live["remaining_before"] - 0.05
    assert live["captured_after"] > live["captured_before"]
    log = payload["log"]
    assert log["visible_events"] >= 6 and log["goal_events"] >= 1
    assert {"behavior_started", "behavior_completed", "goal_created", "goal_progress"} <= set(
        log["kinds"]
    )
    stats = payload["stats"]
    assert stats and stats[0]["attempts"] >= 1
    assert any(item["behavior"] == "observe" and item["attempts"] == 1 for item in stats)
    assert all(abs(item["bias"] - item["avg_reward"] * 0.22) < 0.0001 for item in stats)
    assert "手动预览" in payload["manual_override"]
    assert payload["resumed"]
    assert payload["pause"]["remaining_resumed"] < payload["pause"]["remaining_frozen"] - 0.01
    assert payload["reopen"] is True
    memory = payload["memory"]
    assert memory["active"] >= 2 and memory["superseded"] == 0
    kinds = {item["kind"] for item in memory["kinds"]}
    assert {"episode", "preference"} <= kinds
    assert "完成了目标" in memory["episode"] and memory["episode_sources"]
    search = payload["memory_search"]
    assert search["query"] == "咖啡" and search["hits"] == 1 and search["score"] > 0
    deleted = payload["memory_delete"]
    assert deleted["remaining_active"] >= 1 and deleted["raw_events_retained"] >= 5
    scheduled = payload["memory_scheduled"]
    assert scheduled["requires_two_clicks"] is True
    assert scheduled["cancel_available"] is True
    assert "已排定定时删除" in scheduled["notice"]
    auto_deleted = payload["memory_scheduled_delete"]
    assert auto_deleted["auto_deleted_on_heartbeat"] is True
    assert auto_deleted["reason"] == "scheduled"
    assert auto_deleted["raw_events_retained"] >= 5
    changelog = payload["changelog"]
    assert changelog["current"] == CURRENT_VERSION
    assert changelog["versions"] == [note.version for note in RELEASES]
    assert changelog["cards"] == len(RELEASES)
    settings = payload["settings"]
    assert settings["mode"] == "本地模式"
    assert settings["provider_model"] == "尚未配置"
    assert settings["export_enabled"] is False
    assert "cognition.json" in settings["config_label"]
    assert payload["manual"]["steps"] == 6


def test_qasync_observer_can_open_from_startup_flag() -> None:
    payload = _run_observer_smoke(auto_open=True)
    assert payload["auto_opened"] is True
    assert "自主生活中" in payload["decision"]["status"]
    assert payload["reopen"] is True
