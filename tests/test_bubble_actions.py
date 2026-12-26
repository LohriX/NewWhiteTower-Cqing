"""气泡快捷按钮与即时表情的 Qt 行为测试（离屏运行）。"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QPushButton

from project_pet.presentation.bubble import SpeechBubble, fit_bubble_size
from project_pet.presentation.lines import BUZZ_ACTIONS, DEFAULT_ACTIONS
from project_pet.presentation.pet_window import PetWindow


@pytest.fixture
def bubble(qapp: QApplication):
    widget = SpeechBubble(max_width=240)
    yield widget
    widget.close()


def test_bubble_without_actions_stays_click_through(bubble: SpeechBubble) -> None:
    bubble.say("只是说一句话")
    assert bubble.actions == ()
    assert bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def test_bubble_with_actions_creates_buttons_and_accepts_mouse(
    bubble: SpeechBubble, qapp: QApplication
) -> None:
    bubble.say("你在写代码呀。", actions=BUZZ_ACTIONS)
    assert bubble.actions == BUZZ_ACTIONS
    assert not bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    buttons = bubble.findChildren(QPushButton)
    assert len(buttons) == len(BUZZ_ACTIONS)
    assert [button.text() for button in buttons] == [label for _key, label in BUZZ_ACTIONS]


def test_bubble_action_emits_key_and_clears(bubble: SpeechBubble) -> None:
    received: list[str] = []
    bubble.action_triggered.connect(received.append)
    bubble.say("看完了？", actions=BUZZ_ACTIONS)
    first = bubble.findChildren(QPushButton)[0]
    first.click()
    assert received == [BUZZ_ACTIONS[0][0]]
    assert bubble.actions == ()
    assert bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def test_pet_window_flash_state_restores_previous_animation(pet_window: PetWindow) -> None:
    original = pet_window.state_name
    pet_window.flash_state("happy", seconds=1.0)
    assert pet_window.state_name == "happy"
    assert pet_window.is_flashing is True
    pet_window._end_flash_state()
    assert pet_window.state_name == original
    assert pet_window.is_flashing is False


def test_pet_window_real_state_change_cancels_flash(pet_window: PetWindow) -> None:
    pet_window.flash_state("happy", seconds=5.0)
    pet_window.set_activity_state(pet_window.state_name)
    assert pet_window.is_flashing is False


def test_pet_window_bubble_buttons_forward_to_signal(pet_window: PetWindow) -> None:
    received: list[str] = []
    pet_window.bubble_action_requested.connect(received.append)
    pet_window.say("在呢。", actions=DEFAULT_ACTIONS)
    pet_window.bubble.findChildren(QPushButton)[0].click()
    assert received == [DEFAULT_ACTIONS[0][0]]
