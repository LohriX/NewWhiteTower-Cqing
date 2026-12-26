from __future__ import annotations

from datetime import datetime, timedelta, timezone

from project_pet.application.companion import CompanionSnapshot
from project_pet.application.inspector import DecisionView
from project_pet.application.persona import PersonaSnapshot, TraitView, DEFAULT_PERSONA_CARD
from project_pet.presentation.observer import InspectorWindow


def _persona(card: str, *, custom: bool = True) -> PersonaSnapshot:
    return PersonaSnapshot(
        base_card=card,
        is_custom=custom,
        traits=(
            TraitView("curiosity", "好奇探索", 68, "比较明显", "探索、学习等经历 12 次"),
            TraitView("affinity", "亲近社交", 57, "适中，还会随经历变化", "你摸过、回应或陪它的记录 4 次"),
            TraitView("resilience", "韧性坚持", 61, "比较明显", "完成过 2 个目标，放下过 0 个"),
            TraitView("playfulness", "玩心创造", 44, "适中，还会随经历变化", "还没怎么玩开"),
            TraitView("orderliness", "条理秩序", 52, "适中，还会随经历变化", "整理、计划、回顾等经历 3 次"),
        ),
        recent_influences=("12-15 12:00 · 用户夸了夸我",),
    )


def test_persona_card_editor_refresh_preserves_draft_and_emits_signals(qapp) -> None:
    window = InspectorWindow()
    page = window._settings_page
    saved: list[str] = []
    window.persona_save_requested.connect(saved.append)
    page.refresh_persona(_persona("你叫阿团，慢热又心软。"))
    assert page._persona_editor.toPlainText() == "你叫阿团，慢热又心软。"
    assert "好奇探索 68/100" in page._persona_traits.text()
    assert "最近留下影响的事" in page._persona_influences.text()
    assert "已保存的自定义起点" in page._persona_status.text()

    page._persona_editor.setPlainText("我正在改：嘴硬但很会照顾人。")
    page.refresh_persona(_persona("不该覆盖草稿的旧文本"))
    assert page._persona_editor.toPlainText() == "我正在改：嘴硬但很会照顾人。"
    page._persona_save_button.click()
    assert saved == ["我正在改：嘴硬但很会照顾人。"]

    page._persona_example_button.click()
    assert page._persona_editor.toPlainText() and page._persona_editor.toPlainText() != DEFAULT_PERSONA_CARD
    page._persona_reset_button.click()
    assert page._persona_editor.toPlainText() == DEFAULT_PERSONA_CARD

    page.refresh_persona(None)
    assert not page._persona_editor.isEnabled() and not page._persona_save_button.isEnabled()
    window.close()


def test_companion_card_exposes_quick_actions_focus_note_and_status(qapp) -> None:
    window = InspectorWindow()
    page = window._settings_page
    actions: list[str] = []
    notes: list[str] = []
    window.companion_action_requested.connect(actions.append)
    window.note_leave_requested.connect(notes.append)
    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    page.refresh_companion(
        CompanionSnapshot(
            pending_note="记得喝水",
            pending_note_at=now,
            focus_active=True,
            focus_minutes=15,
            focus_ends_at=now + timedelta(minutes=15),
            focus_remaining_seconds=899,
            treats_today=2,
        )
    )
    assert "还剩 14 分 59 秒" in page._companion_status.text()
    assert "今天已经递过 2/3 次" in page._companion_status.text()
    assert "等它下一次空闲时发现" in page._note_status.text()
    assert page._focus_stop_button.isEnabled()
    for button, key in (
        (page._praise_button, "praise"),
        (page._treat_button, "treat"),
        (page._call_name_button, "call_name"),
        (page._rps_button, "rps"),
        (page._focus15_button, "focus15"),
        (page._focus25_button, "focus25"),
        (page._focus_stop_button, "focus_stop"),
    ):
        button.click()
        assert actions[-1] == key
    page._note_input.setText("晚安，做个好梦")
    page._note_leave_button.click()
    assert notes == ["晚安，做个好梦"] and page._note_input.text() == ""

    page.refresh_companion(CompanionSnapshot())
    assert not page._focus_stop_button.isEnabled()
    assert "当前没有等待发现的纸条" in page._note_status.text()
    page.refresh_companion(None)
    assert "未接入" in page._companion_status.text()
    window.close()


def test_decision_feedback_buttons_emit_behavior_and_disable_without_decision(qapp) -> None:
    window = InspectorWindow()
    page = window._decision_page
    feedback: list[tuple[str, str]] = []
    window.behavior_feedback_requested.connect(lambda behavior, kind: feedback.append((behavior, kind)))
    decision = DecisionView(
        behavior="explore",
        label="探索新角落",
        reason="好奇心上来了，去探索",
        goal_title=None,
        score=0.42,
        components=(),
        alternatives=(),
        decided_at=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
        planned_seconds=None,
    )
    page._update_decision(decision)
    assert page._like_button.isEnabled() and page._differ_button.isEnabled()
    page._like_button.click()
    page._differ_button.click()
    assert feedback == [("explore", "like"), ("explore", "differ")]
    page._update_decision(None)
    assert not page._like_button.isEnabled() and not page._differ_button.isEnabled()
    page._like_button.click()
    assert len(feedback) == 2
    window.close()
