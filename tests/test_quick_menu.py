from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from project_pet.domain.models import ACTIVITY_LABELS
from project_pet.presentation.quick_menu import MENU_WIDTH, QuickMenu, parse_status

STATUS = (
    "精力 81/100 · 好奇心 61/100 · 社交 54/100 · 专注 49/100 · "
    "心情 好奇 · 活动 待机 · 正在探索（出发）"
)
COMPANION_LABELS = [
    "夸夸它",
    "递一口小零食",
    "叫叫它的名字",
    "玩一局猜拳",
    "陪我专注 15 分钟",
    "陪我专注 25 分钟",
    "结束陪伴专注",
]


@pytest.fixture
def menu(qapp: QApplication) -> QuickMenu:
    widget = QuickMenu(avatar=QIcon(), show_visibility=True)
    yield widget
    widget.close()
    widget.deleteLater()


def _submenu(menu: QMenu, title: str) -> QuickMenu:
    return next(action.menu() for action in menu.actions() if action.text() == title)


def _labels(menu: QMenu) -> list[str]:
    return [action.text() for action in menu.actions() if action.text()]


def test_parse_status_compacts_header_and_prefers_explicit_pause() -> None:
    title, badge, stats = parse_status(STATUS)
    assert title == "正在探索 · 出发"
    assert badge == "心情 好奇"
    assert stats == "精力 81 · 好奇 61 · 社交 54 · 专注 49"

    paused = parse_status(
        "精力 80/100 · 好奇心 55/100 · 心情 好奇 · 活动 待机 · 已暂停 · 自主活动已暂停"
    )
    assert paused == ("待机", "已暂停", "精力 80 · 好奇 55")
    autonomy_paused = parse_status(
        "精力 80/100 · 好奇心 55/100 · 活动 思考 · 自主活动已暂停"
    )
    assert autonomy_paused[:2] == ("思考", "自主已暂停")
    pending = parse_status("精力 80/100 · 好奇心 55/100 · 活动 待机 · 正在考虑要不要散步")
    assert pending[0] == "待机"
    assert parse_status("") == ("状态加载中…", "", "")


def test_root_menu_is_compact_and_groups_secondary_actions(menu: QuickMenu) -> None:
    assert menu.width() == MENU_WIDTH == 232
    assert menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert _labels(menu) == [
        "和宠物聊聊…",
        "和它互动",
        "暂停动画与状态",
        "暂停自主活动",
        "隐藏宠物",
        "更多",
        "退出 Project Pet",
    ]
    companion = _submenu(menu, "和它互动")
    more = _submenu(menu, "更多")
    activity = _submenu(more, "切换状态")
    assert _labels(companion) == COMPANION_LABELS
    assert _labels(more) == [
        "切换状态",
        "查看思维与行动…",
        "模型设置…",
        "查看更新日志…",
        "创建桌面快捷方式",
    ]
    assert _labels(activity) == list(ACTIVITY_LABELS.values())
    assert [action.isChecked() for action in activity.actions()] == [True] + [False] * 6
    assert menu.width() < 460
    assert companion.width() < MENU_WIDTH
    assert more.width() < MENU_WIDTH
    assert activity.width() < MENU_WIDTH


def test_pet_menu_without_visibility_action_stays_shorter(qapp: QApplication) -> None:
    pet_menu = QuickMenu()
    try:
        assert pet_menu.visibility_action is None
        assert "隐藏宠物" not in _labels(pet_menu)
        assert _labels(pet_menu) == [
            "和宠物聊聊…",
            "和它互动",
            "暂停动画与状态",
            "暂停自主活动",
            "更多",
            "退出 Project Pet",
        ]
    finally:
        pet_menu.deleteLater()


def test_menu_emits_every_user_intent(menu: QuickMenu) -> None:
    received: dict[str, list[object]] = {
        "chat": [], "pause": [], "autonomy": [], "visibility": [], "quit": [],
        "activity": [], "companion": [], "inspector": [], "settings": [],
        "changelog": [], "shortcut": [],
    }
    menu.chat_requested.connect(lambda: received["chat"].append(True))
    menu.pause_requested.connect(lambda: received["pause"].append(True))
    menu.autonomy_toggle_requested.connect(lambda: received["autonomy"].append(True))
    menu.visibility_toggle_requested.connect(lambda: received["visibility"].append(True))
    menu.quit_requested.connect(lambda: received["quit"].append(True))
    menu.activity_requested.connect(received["activity"].append)
    menu.companion_action_requested.connect(received["companion"].append)
    menu.inspector_requested.connect(lambda: received["inspector"].append(True))
    menu.settings_requested.connect(lambda: received["settings"].append(True))
    menu.changelog_requested.connect(lambda: received["changelog"].append(True))
    menu.shortcut_requested.connect(lambda: received["shortcut"].append(True))

    menu.chat_action.trigger()
    menu.pause_action.trigger()
    menu.autonomy_action.trigger()
    menu.visibility_action.trigger()
    menu.quit_action.trigger()
    menu.activity_actions["confused"].trigger()
    companion = _submenu(menu, "和它互动")
    for label in COMPANION_LABELS[:-1]:
        next(action for action in companion.actions() if action.text() == label).trigger()
    menu.set_focus_active(True)
    menu.focus_stop_action.trigger()
    more = _submenu(menu, "更多")
    for label, key in (
        ("查看思维与行动…", "inspector"),
        ("模型设置…", "settings"),
        ("查看更新日志…", "changelog"),
        ("创建桌面快捷方式", "shortcut"),
    ):
        next(action for action in more.actions() if action.text() == label).trigger()
        assert received[key] == [True]

    assert received["chat"] == [True]
    assert received["pause"] == [True]
    assert received["autonomy"] == [True]
    assert received["visibility"] == [True]
    assert received["quit"] == [True]
    assert received["activity"] == ["confused"]
    assert received["companion"] == [
        "praise", "treat", "call_name", "rps", "focus15", "focus25", "focus_stop",
    ]


def test_menu_state_sync_and_unread_badge(menu: QuickMenu) -> None:
    menu.set_status_text(STATUS)
    assert menu.info_action.text() == STATUS
    assert not menu.info_action.isEnabled()
    assert menu.header._title == "正在探索 · 出发"

    menu.set_chat_unread(3)
    assert menu.chat_action.text() == "和宠物聊聊…（3）"
    assert "3 条新消息" in menu.chat_action.toolTip()
    menu.set_chat_unread(0)
    assert menu.chat_action.text() == "和宠物聊聊…"
    assert "条新消息" not in menu.chat_action.toolTip()

    menu.set_paused(True)
    assert menu.pause_action.text() == "继续动画与状态"
    assert not menu.pause_action.icon().isNull()
    menu.set_paused(False)
    assert menu.pause_action.text() == "暂停动画与状态"
    menu.set_autonomy_enabled(False)
    assert menu.autonomy_action.text() == "恢复自主活动"
    menu.set_autonomy_enabled(True)
    assert menu.autonomy_action.text() == "暂停自主活动"
    menu.set_pet_visible(False)
    assert menu.visibility_action.text() == "显示宠物"
    menu.set_pet_visible(True)
    assert menu.visibility_action.text() == "隐藏宠物"

    assert not menu.focus_stop_action.isEnabled()
    menu.set_focus_active(True)
    assert menu.focus_stop_action.isEnabled()
    menu.set_focus_active(False)
    assert not menu.focus_stop_action.isEnabled()

    menu.set_activity("sleep")
    assert menu.activity_actions["sleep"].isChecked()
    assert not menu.activity_actions["idle"].isChecked()
    assert all(not action.icon().isNull() for action in menu.activity_actions.values())


def test_keyboard_navigation_starts_at_first_action(menu: QuickMenu, qapp: QApplication) -> None:
    menu.show()
    try:
        qapp.processEvents()
        assert not menu.grab().isNull()
        QTest.keyClick(menu, Qt.Key.Key_Down)
        assert menu.activeAction() is menu.chat_action
        QTest.keyClick(menu, Qt.Key.Key_Down)
        assert menu.activeAction().text() == "和它互动"
    finally:
        menu.hide()
