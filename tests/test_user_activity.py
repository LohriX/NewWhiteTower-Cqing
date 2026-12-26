"""用户活动感知的纯规则测试：分类、脱敏、会话拼装与跨平台降级。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from project_pet.environment import activity, winapi
from project_pet.environment.activity import (
    ACTIVITY_KINDS,
    ACTIVITY_LABELS,
    APP_PROFILES,
    MAX_TOPIC_CHARS,
    ActivityTracker,
    UserActivity,
    activity_for_process,
    classify_window,
    read_user_activity,
    sanitize_topic,
)
from project_pet.environment.presence import PROCESS_KINDS

LOCAL_TZ = timezone(timedelta(hours=8))
START = datetime(2026, 12, 19, 10, 0, 0, tzinfo=LOCAL_TZ)


# ---------------------------------------------------------------- 表一致性


# ---------------------------------------------------------------- 应用与类别


def test_classify_window_uses_title_to_refine_browser_use() -> None:
    result = classify_window(
        "chrome", "Chrome_WidgetWin_1", "某个视频 - 哔哩哔哩 - Google Chrome"
    )
    assert result is not None
    assert result.kind == "video"
    assert result.app == "Chrome"
    assert result.topic is not None and "视频" in result.topic


def test_classify_window_without_titles_ignores_title_entirely() -> None:
    result = classify_window(
        "chrome",
        "",
        "某个视频 - 哔哩哔哩 - Google Chrome",
        read_titles=False,
    )
    assert result is not None
    assert result.kind == "browsing"
    assert result.topic is None


def test_classify_window_returns_none_without_any_signal() -> None:
    assert classify_window(None, "", None) is None
    assert classify_window("", "", "") is None


# ---------------------------------------------------------------- 主题脱敏


@pytest.mark.parametrize(
    ("title", "app", "expected"),
    [
        ("测试文档 - Visual Studio Code", "VS Code", "测试文档"),
        ("某个页面和另外 3 个标签页", "Chrome", "某个页面"),
        ("https://example.com/a?b=1 标题 - Microsoft Edge", "Edge", "… 标题"),
        ("C:\\Users\\someone\\secret\\报告.docx - Word", "Word", "报告.docx"),
        ("a@example.com 123456789 说明", "Word", "… … 说明"),
    ],
)
def test_sanitize_topic_removes_suffix_and_sensitive_parts(
    title: str, app: str, expected: str
) -> None:
    assert sanitize_topic(title, app) == expected


def test_sanitize_topic_drops_pure_app_name() -> None:
    assert sanitize_topic("Chrome", "Chrome") is None
    assert sanitize_topic("", "Chrome") is None
    assert sanitize_topic("   ", "") is None


def test_sanitize_topic_truncates_to_limit() -> None:
    topic = sanitize_topic("一" * 100, "x")
    assert topic is not None
    assert len(topic) <= MAX_TOPIC_CHARS
    assert topic.endswith("…")


# ---------------------------------------------------------------- 模型校验


def test_user_activity_summary_is_one_line() -> None:
    item = UserActivity(kind="coding", app="VS Code", process="code", topic="main.py")
    assert item.summary() == "在 VS Code 写代码（main.py）"
    assert UserActivity(kind="coding", app="VS Code").summary() == "在 VS Code 写代码"


# ---------------------------------------------------------------- 会话拼装


def _coding(topic: str | None = None) -> UserActivity:
    return UserActivity(kind="coding", app="VS Code", process="code", topic=topic)


def _browsing() -> UserActivity:
    return UserActivity(kind="browsing", app="Edge", process="msedge")


def test_tracker_keeps_one_session_while_activity_is_stable() -> None:
    tracker = ActivityTracker()
    assert tracker.observe(_coding("a.py"), now=START) is None
    assert tracker.observe(_coding("b.py"), now=START + timedelta(seconds=60)) is None
    assert tracker.current is not None
    assert tracker.current.topic == "b.py"
    assert tracker.duration_seconds(START + timedelta(seconds=90)) == 90.0


def test_tracker_closes_session_when_activity_changes() -> None:
    tracker = ActivityTracker()
    tracker.observe(_coding(), now=START)
    finished = tracker.observe(_browsing(), now=START + timedelta(minutes=10))
    assert finished is not None
    assert finished.activity.kind == "coding"
    assert finished.duration_seconds == 600.0
    assert tracker.current is not None and tracker.current.kind == "browsing"


def test_tracker_drops_sessions_shorter_than_minimum() -> None:
    tracker = ActivityTracker()
    tracker.observe(_coding(), now=START)
    assert tracker.observe(_browsing(), now=START + timedelta(seconds=20)) is None
    assert tracker.observed_sessions == ()


def test_tracker_treats_long_idle_as_away_and_returns_nothing() -> None:
    tracker = ActivityTracker(away_after_seconds=300.0)
    tracker.observe(_coding(), now=START)
    finished = tracker.observe(
        None, now=START + timedelta(minutes=5), idle_seconds=301.0
    )
    # 离开不产生可记录会话，但会把上一段结算掉。
    assert finished is None
    assert tracker.current is not None and tracker.current.kind == "away"
    assert tracker.observed_sessions == ()


# ---------------------------------------------------------------- 系统调用降级


def test_read_user_activity_returns_none_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(winapi, "available", lambda: False)
    assert read_user_activity() is None


def test_read_user_activity_degrades_when_window_lookup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(winapi, "available", lambda: True)

    def _boom() -> None:
        raise RuntimeError("读取前台窗口失败")

    monkeypatch.setattr(winapi, "foreground_window", _boom)
    assert read_user_activity() is None


def test_read_user_activity_skips_title_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(winapi, "available", lambda: True)
    monkeypatch.setattr(winapi, "foreground_window", lambda: 42)
    monkeypatch.setattr(winapi, "window_process_stem", lambda _hwnd: "code")
    monkeypatch.setattr(winapi, "window_class", lambda _hwnd: "Chrome_WidgetWin_1")

    calls: list[int] = []

    def _title(hwnd: int) -> str:
        calls.append(hwnd)
        return "秘密标题"

    monkeypatch.setattr(winapi, "window_title", _title)
    result = read_user_activity(read_titles=False)
    assert result is not None and result.topic is None
    assert calls == []
    titled = read_user_activity(read_titles=True)
    assert titled is not None and titled.topic == "秘密标题"
    assert calls == [42]


def test_activity_module_is_the_only_title_consumer() -> None:
    """结构性约束：只有 activity 层允许读取标题。"""

    import inspect

    from project_pet.environment import presence

    presence_source = inspect.getsource(presence)
    assert "window_title" not in presence_source
    assert callable(activity.read_user_activity)
