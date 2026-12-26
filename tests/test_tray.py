from __future__ import annotations

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from project_pet.domain.models import ACTIVITY_LABELS, Activity
from project_pet.presentation.tray import PetTray


@pytest.fixture
def tray(qapp: QApplication) -> PetTray:
    widget = PetTray(QIcon(), initial_activity="idle")
    yield widget
    widget.hide()
    widget.deleteLater()


def test_tray_exposes_seven_activity_actions_and_emits_requests(tray: PetTray) -> None:
    assert tuple(tray._activity_actions) == tuple(ACTIVITY_LABELS)
    assert len(tray._activity_actions) == 7
    assert tray._activity_actions["idle"].isChecked()
    requests: list[str] = []
    tray.activity_requested.connect(requests.append)
    tray._activity_actions["confused"].trigger()
    assert requests == ["confused"]
    tray.set_activity("sleep")
    assert tray._activity_actions["sleep"].isChecked()
    assert not tray._activity_actions["idle"].isChecked()
    tray.set_activity(Activity.HAPPY.value)
    assert tray._activity_actions["happy"].isChecked()


def test_tray_visibility_pause_quit_and_status_text(tray: PetTray) -> None:
    visibility: list[bool] = []
    pauses: list[bool] = []
    quits: list[bool] = []
    tray.visibility_toggle_requested.connect(lambda: visibility.append(True))
    tray.pause_toggle_requested.connect(lambda: pauses.append(True))
    tray.quit_requested.connect(lambda: quits.append(True))
    assert tray.visibility_action_text == "隐藏宠物"
    tray.set_pet_visible(False)
    assert tray.visibility_action_text == "显示宠物"
    tray.set_pet_visible(True)
    assert tray.visibility_action_text == "隐藏宠物"
    tray.set_paused(True)
    assert tray._pause_action.text() == "继续动画与状态"
    tray.set_paused(False)
    assert tray._pause_action.text() == "暂停动画与状态"
    tray.set_status_text("精力 80/100 · 好奇心 55/100 · 活动 待机")
    assert tray._info_action.text().startswith("精力 80/100")
    assert not tray._info_action.isEnabled()
    assert "活动 待机" in tray._tray.toolTip()
    tray._visibility_action.trigger()
    tray._pause_action.trigger()
    tray._quit_action.trigger()
    assert visibility == [True]
    assert pauses == [True]
    assert quits == [True]


def test_tray_autonomy_action_emits_and_label_changes(tray: PetTray) -> None:
    requests: list[bool] = []
    tray.autonomy_toggle_requested.connect(lambda: requests.append(True))
    assert tray._autonomy_action.text() == "暂停自主活动"
    tray._autonomy_action.trigger()
    assert requests == [True]
    tray.set_autonomy_enabled(False)
    assert tray._autonomy_action.text() == "恢复自主活动"
    tray.set_autonomy_enabled(True)
    assert tray._autonomy_action.text() == "暂停自主活动"
