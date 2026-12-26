"""后台用户画像：从既有活动会话派生事实、记住回答，且不依赖用户先开口。"""

from __future__ import annotations

from datetime import datetime, time as dtime, timedelta
from pathlib import Path

from _helpers import LOCAL_TZ, FakeClock

from project_pet.application.activity_settings import ActivitySettings
from project_pet.application.cognition_scheduler import CognitionScheduler
from project_pet.application.self_model import SelfModelService
from project_pet.application.user_activity import UserActivityService
from project_pet.application.user_portrait import UserPortraitService
from project_pet.environment.activity import ActivitySession, UserActivity
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.state.service import PetStateService


def _clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 15, 12, 0, 0, tzinfo=LOCAL_TZ))


def _session(
    clock: FakeClock,
    *,
    days_ago: int,
    hour: int,
    minute: int,
    minutes: int,
    app: str = "VS Code",
    kind: str = "coding",
    topic: str | None = "pet.py",
) -> ActivitySession:
    day = clock.now.date() - timedelta(days=days_ago)
    started = datetime.combine(day, dtime(hour, minute), tzinfo=LOCAL_TZ)
    return ActivitySession(
        activity=UserActivity(kind=kind, app=app, process="code", topic=topic),
        started_at=started,
        ended_at=started + timedelta(minutes=minutes),
    )


def _boot(tmp_path: Path, clock: FakeClock):
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    activity = UserActivityService(
        store.user_activity,
        clock=clock,
        settings=ActivitySettings(min_session_minutes=1),
    )
    return store, state, activity


def test_portrait_derives_facts_without_any_answer(tmp_path: Path) -> None:
    clock = _clock()
    store, state, activity = _boot(tmp_path, clock)
    try:
        for session in (
            _session(clock, days_ago=1, hour=23, minute=30, minutes=50),
            _session(clock, days_ago=2, hour=23, minute=40, minutes=40),
            _session(clock, days_ago=0, hour=10, minute=0, minutes=60),
        ):
            store.user_activity.append_session(session)
        portrait = UserPortraitService(state, activity, clock=clock).refresh()

        assert portrait.top_app == "VS Code"
        assert portrait.top_app_minutes == 150
        assert portrait.late_night_days == 2
        assert portrait.frequent_topic == "pet.py"
        assert portrait.has_facts
        summary = portrait.summary()
        assert summary is not None and "VS Code" in summary and "23 点" in summary
        assert portrait.last_answer is None
    finally:
        state.close()


def test_portrait_remembers_answer_and_stops_asking_after_two(tmp_path: Path) -> None:
    clock = _clock()
    store, state, activity = _boot(tmp_path, clock)
    try:
        store.user_activity.append_session(
            _session(clock, days_ago=0, hour=10, minute=0, minutes=90)
        )
        service = UserPortraitService(state, activity, clock=clock)
        service.refresh()

        assert service.note_question("你最近总在 VS Code 里忙？", "top_app")
        first = service.refresh(force=True)
        assert first.asks_for("top_app") == 1
        assert first.can_ask("top_app")

        assert service.note_user_message("我在做桌宠项目")
        answered = service.refresh(force=True)
        assert answered.last_answer == "我在做桌宠项目"
        assert answered.last_answer_at is not None
        assert "你上次回答我" in (answered.summary() or "")

        assert service.note_question("还是在 VS Code 吗？", "top_app")
        exhausted = service.refresh(force=True)
        assert not exhausted.can_ask("top_app")
    finally:
        state.close()


def test_stale_question_does_not_swallow_a_later_message(tmp_path: Path) -> None:
    clock = _clock()
    store, state, activity = _boot(tmp_path, clock)
    try:
        service = UserPortraitService(state, activity, clock=clock)
        service.refresh()
        assert service.note_question("最近在忙什么？", "top_app")
        clock.advance(91 * 60)
        assert service.note_user_message("随便聊聊") is False
    finally:
        state.close()


def test_portrait_without_activity_is_empty_not_broken(tmp_path: Path) -> None:
    clock = _clock()
    store, state, _activity = _boot(tmp_path, clock)
    try:
        portrait = UserPortraitService(state, None, clock=clock).refresh()
        assert not portrait.has_facts
        assert portrait.summary() is None
        assert portrait.answer_line() is None
    finally:
        state.close()


def test_history_since_merges_store_and_short_sessions(tmp_path: Path) -> None:
    clock = _clock()
    store, state, activity = _boot(tmp_path, clock)
    try:
        activity.observe(
            UserActivity(kind="coding", app="Cursor", process="cursor", topic="a.py"),
            now=clock.now,
        )
        clock.advance(20 * 60)
        activity.observe(
            UserActivity(kind="coding", app="VS Code", process="code", topic="b.py"),
            now=clock.now,
        )
        clock.advance(20 * 60)
        activity.observe(
            UserActivity(kind="coding", app="Cursor", process="cursor", topic="c.py"),
            now=clock.now,
        )
        history = activity.history_since(days=7, now=clock.now)
        assert len(history) == 2
        assert {session.activity.app for session in history} == {"Cursor", "VS Code"}
    finally:
        state.close()


def test_self_model_carries_portrait_and_answer(tmp_path: Path) -> None:
    clock = _clock()
    store, state, _activity = _boot(tmp_path, clock)
    try:
        model = SelfModelService(
            state,
            None,
            user_portrait_provider=lambda: "最近七天你常在 VS Code",
            user_answer_provider=lambda: "你上次回答我：「做桌宠」",
        )
        snapshot = model.snapshot(now=clock.now)
        block = snapshot.prompt_block()
        assert "- 我最近注意到你：最近七天你常在 VS Code" in block
        assert "你上次回答我：「做桌宠」" in block
        assert any(line.startswith("注意到：") for line in snapshot.detail_lines())
    finally:
        state.close()


def test_scheduler_records_user_message_before_model_call(tmp_path: Path) -> None:
    clock = _clock()
    store, state, _activity = _boot(tmp_path, clock)
    try:
        seen: list[str] = []
        scheduler = CognitionScheduler(
            None,
            state,
            on_chat_changed=lambda: None,
            on_chat_state_changed=lambda: None,
            on_mode_changed=lambda: None,
            on_proactive_delivered=lambda: None,
            on_chat_turn_delivered=lambda: None,
            is_finished=lambda: False,
            on_user_message=seen.append,
        )
        scheduler.send_chat_message("  你好  ")
        assert seen == ["你好"]
        assert "未配置认知模型" in scheduler.chat_notice
    finally:
        state.close()
