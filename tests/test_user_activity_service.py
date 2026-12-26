"""用户活动会话的落库、快照、记忆汇总与配置读写测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from project_pet.application.activity_settings import (
    ActivitySettings,
    load_activity_settings,
    save_activity_settings,
)
from project_pet.application.user_activity import (
    UserActivityService,
    format_duration,
)
from project_pet.environment.activity import ActivitySession, UserActivity
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.models import MemoryDraft, MemoryKind
from tests._helpers import LOCAL_TZ, START


class RecordingMemory:
    """只记录草稿的假记忆服务；避免为纯汇总逻辑拉起完整记忆管线。"""

    def __init__(self) -> None:
        self.drafts: list[MemoryDraft] = []

    def remember(self, draft: MemoryDraft, *, now=None, occurred_at=None) -> MemoryDraft:
        self.drafts.append(draft)
        return draft


def _activity(kind: str = "coding", app: str = "VS Code", topic: str | None = None) -> UserActivity:
    return UserActivity(kind=kind, app=app, process=app.lower(), topic=topic)


def _session(
    kind: str,
    start: datetime,
    minutes: float,
    *,
    app: str = "VS Code",
) -> ActivitySession:
    return ActivitySession(
        activity=_activity(kind, app),
        started_at=start,
        ended_at=start + timedelta(minutes=minutes),
    )


@pytest.fixture()
def store(tmp_path: Path):
    opened = SQLiteStateStore(tmp_path / "pet.db")
    try:
        yield opened
    finally:
        opened.close()


# ---------------------------------------------------------------- 仓储


def test_repository_roundtrip_and_aggregates(store: SQLiteStateStore) -> None:
    repository = store.user_activity
    repository.append_session(_session("coding", START, 30))
    repository.append_session(_session("coding", START + timedelta(hours=1), 30))
    repository.append_session(_session("browsing", START + timedelta(hours=2), 10, app="Edge"))

    sessions = repository.recent_sessions(limit=10)
    assert len(sessions) == 3
    # 最新在前。
    assert sessions[0].activity.kind == "browsing"
    assert repository.count_sessions() == 3

    window_end = START + timedelta(hours=4)
    totals = repository.totals_by_kind(START, window_end)
    assert totals["coding"] == pytest.approx(3600.0)
    assert totals["browsing"] == pytest.approx(600.0)
    assert repository.top_apps_for("coding", START, window_end) == ("VS Code",)


def test_repository_prunes_only_older_rows(store: SQLiteStateStore) -> None:
    repository = store.user_activity
    repository.append_session(_session("coding", START, 30))
    repository.append_session(_session("coding", START + timedelta(days=10), 30))
    removed = repository.prune_before(START + timedelta(days=5))
    assert removed == 1
    assert repository.count_sessions() == 1


def test_repository_skips_rows_with_unknown_kind(store: SQLiteStateStore) -> None:
    store.user_activity.append_session(_session("coding", START, 30))
    with store._connection:
        store._connection.execute(
            "INSERT INTO user_activity_sessions(kind, app, topic, started_at, ended_at, duration_seconds) "
            "VALUES ('已下线类别', 'X', NULL, ?, ?, 60)",
            (
                START.isoformat(),
                (START + timedelta(minutes=1)).isoformat(),
            ),
        )
    assert len(store.user_activity.recent_sessions(limit=10)) == 1


# ---------------------------------------------------------------- 服务


def test_service_persists_only_long_enough_sessions(store: SQLiteStateStore) -> None:
    settings = ActivitySettings(min_session_minutes=15)
    service = UserActivityService(store.user_activity, settings=settings, clock=lambda: START)
    service.observe(_activity(), now=START)
    # 2 分钟就切换：太短，不落库。
    service.observe(_activity("browsing", "Edge"), now=START + timedelta(minutes=2))
    assert store.user_activity.count_sessions() == 0
    # 这次撑满 20 分钟：落库。
    service.observe(_activity("writing", "Word"), now=START + timedelta(minutes=22))
    assert store.user_activity.count_sessions() == 1


def test_service_disabled_does_not_sample_or_store(store: SQLiteStateStore) -> None:
    service = UserActivityService(
        store.user_activity,
        settings=ActivitySettings(enabled=False),
        clock=lambda: START,
    )
    assert service.observe(_activity(), now=START) is None
    assert service.observe(_activity("writing", "Word"), now=START + timedelta(hours=1)) is None
    assert store.user_activity.count_sessions() == 0
    snapshot = service.snapshot(now=START)
    assert snapshot.enabled is False


def test_service_snapshot_reports_current_and_today(store: SQLiteStateStore) -> None:
    store.user_activity.append_session(_session("coding", START, 40))
    service = UserActivityService(store.user_activity, clock=lambda: START)
    service.observe(_activity("browsing", "Edge", "新闻"), now=START)
    snapshot = service.snapshot(now=START + timedelta(minutes=5))
    assert snapshot.kind == "browsing"
    assert snapshot.label == "浏览网页"
    assert snapshot.app == "Edge"
    assert snapshot.topic == "新闻"
    assert snapshot.duration_seconds == pytest.approx(300.0)
    assert snapshot.today_seconds == pytest.approx(2400.0)
    assert ("coding", "写代码", 2400.0) in snapshot.today_by_kind
    assert snapshot.recent and snapshot.recent[0].app == "VS Code"


def test_service_current_context_includes_window_topic_and_duration(
    store: SQLiteStateStore,
) -> None:
    now = [START]
    service = UserActivityService(store.user_activity, clock=lambda: now[0])
    assert service.current_context() is None
    service.observe(_activity("coding", "VS Code", "secret.py"), now=START)
    now[0] = START + timedelta(minutes=7)
    context = service.current_context()
    assert context is not None
    assert "写代码（VS Code）" in context
    # 用户要求"看得见我在干什么"：脱敏后的窗口主题与持续时间进入上下文。
    assert "secret.py" in context
    assert "已经持续 7 分钟" in context
    # 离开时不提供上下文。
    service.observe(None, now=START + timedelta(minutes=10), idle_seconds=900.0)
    assert service.current_context() is None


def test_media_context_says_what_is_playing(store: SQLiteStateStore) -> None:
    service = UserActivityService(store.user_activity, clock=lambda: START)
    service.observe(_activity("video", "Chrome", "猫和老鼠 第 1 集"), now=START)
    context = service.current_context() or ""
    assert "正在看视频「猫和老鼠 第 1 集」（Chrome）" in context

    service.observe(_activity("music", "网易云音乐", "晴天"), now=START)
    assert "正在听音乐「晴天」" in (service.current_context() or "")


def test_service_current_context_respects_read_titles_and_lists_earlier_windows(
    store: SQLiteStateStore,
) -> None:
    store.user_activity.append_session(
        ActivitySession(
            activity=_activity("browsing", "Edge", "bilibili 视频"),
            started_at=START - timedelta(minutes=20),
            ended_at=START - timedelta(minutes=5),
        )
    )
    quiet = UserActivityService(
        store.user_activity,
        clock=lambda: START,
        settings=ActivitySettings(read_titles=False),
    )
    quiet.observe(_activity("coding", "VS Code"), now=START)
    # 当前窗口不读标题时没有主题；历史上已经记下的窗口照旧可以提一句。
    assert (quiet.current_context() or "").startswith("写代码（VS Code）")
    assert "bootstrap.py" not in (quiet.current_context() or "")

    service = UserActivityService(store.user_activity, clock=lambda: START)
    service.observe(_activity("coding", "VS Code", "bootstrap.py"), now=START)
    context = service.current_context() or ""
    assert "「bootstrap.py」" in context
    assert "刚才还看过：在 Edge 浏览网页（bilibili 视频）" in context


def test_flush_memories_writes_one_summary_per_day_and_kind(store: SQLiteStateStore) -> None:
    memory = RecordingMemory()
    store.user_activity.append_session(_session("coding", START, 150))
    service = UserActivityService(store.user_activity, memory=memory, clock=lambda: START)
    moment = START + timedelta(hours=4)
    assert service.flush_memories(now=moment) == 1
    draft = memory.drafts[0]
    assert draft.kind is MemoryKind.ACTIVITY_SUMMARY
    assert draft.memory_key == f"user-activity:{START.date().isoformat()}:coding"
    assert "2 小时" in draft.content
    assert "VS Code" in draft.content
    assert draft.topic == "用户活动"
    assert draft.source == "system"
    # 同一台阶不再重复写。
    assert service.flush_memories(now=moment + timedelta(minutes=5)) == 0
    # 累计跨过下一个整点台阶后重写一次。
    store.user_activity.append_session(_session("coding", START + timedelta(hours=5), 70))
    assert service.flush_memories(now=START + timedelta(hours=7)) == 1
    assert "3 小时" in memory.drafts[-1].content
    assert len(memory.drafts) == 2


def test_flush_memories_ignores_short_totals(store: SQLiteStateStore) -> None:
    memory = RecordingMemory()
    store.user_activity.append_session(_session("coding", START, 10))
    service = UserActivityService(store.user_activity, memory=memory, clock=lambda: START)
    assert service.flush_memories(now=START + timedelta(hours=2)) == 0
    assert memory.drafts == []


def test_service_prune_uses_retain_days(store: SQLiteStateStore) -> None:
    store.user_activity.append_session(_session("coding", START, 30))
    service = UserActivityService(
        store.user_activity,
        settings=ActivitySettings(retain_days=7),
        clock=lambda: START,
    )
    assert service.prune(now=START + timedelta(days=6)) == 0
    assert service.prune(now=START + timedelta(days=8)) == 1


def test_service_survives_store_failures(store: SQLiteStateStore) -> None:
    class BrokenRepository:
        def append_session(self, session):  # noqa: ANN001 - 测试替身
            raise RuntimeError("磁盘满了")

    service = UserActivityService(BrokenRepository(), clock=lambda: START)  # type: ignore[arg-type]
    service.observe(_activity(), now=START)
    service.observe(_activity("writing", "Word"), now=START + timedelta(hours=1))
    assert service.last_error


# ---------------------------------------------------------------- 配置


def test_settings_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "activity.json"
    original = ActivitySettings(
        enabled=False,
        read_titles=False,
        comment=False,
        follow_audio=True,
        retain_days=30,
        min_session_minutes=5,
    )
    save_activity_settings(original, path)
    assert load_activity_settings(path) == original
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["read_titles"] is False
    assert payload["follow_audio"] is True
