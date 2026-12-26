from __future__ import annotations

import tomllib
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QLabel

import project_pet
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.changelog_window import ChangelogWindow
from project_pet.presentation.pet_window import PetWindow
from project_pet.presentation.tray import PetTray
from project_pet.release_notes import CURRENT_STAGE, CURRENT_VERSION, RELEASES

ROOT = Path(__file__).resolve().parents[1]


def test_release_notes_keep_current_and_two_recent_versions() -> None:
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["version"] == project_pet.__version__ == CURRENT_VERSION
    assert CURRENT_STAGE in metadata["project"]["description"]
    assert len(RELEASES) == 3
    assert [note.version for note in RELEASES] == ["0.31.0", "0.30.0", "0.29.0"]
    assert RELEASES[0].version == CURRENT_VERSION
    assert RELEASES[0].stage == CURRENT_STAGE
    for note in RELEASES:
        assert note.title and note.summary and note.date
        assert len(note.highlights) >= 2
        assert all(item.strip() for item in note.highlights)
    combined = "\n".join((RELEASES[0].summary, *RELEASES[0].highlights))
    assert "uia" in combined and "连续画面" in combined
    assert "50 次" in combined


def test_changelog_window_renders_three_versions(qapp: QApplication) -> None:
    window = ChangelogWindow()
    window.show_changelog()
    qapp.processEvents()
    assert window.isVisible()
    assert window.windowTitle() == "Project Pet · 更新日志"
    assert window.displayed_versions == tuple(note.version for note in RELEASES)
    assert len(window.release_cards) == len(RELEASES)
    assert window._current_badge.text() == f"当前版本 v{CURRENT_VERSION}"
    assert f"共 {len(RELEASES)} 个版本" in window._count_label.text()

    first_texts = [label.text() for label in window.release_cards[0].findChildren(QLabel)]
    assert f"v{CURRENT_VERSION}" in first_texts and CURRENT_STAGE in first_texts
    assert "当前版本" in first_texts and "历史版本" not in first_texts
    assert any(RELEASES[0].highlights[0][:8] in text for text in first_texts)

    last_texts = [label.text() for label in window.release_cards[-1].findChildren(QLabel)]
    assert f"v{RELEASES[-1].version}" in last_texts and RELEASES[-1].stage in last_texts
    assert "历史版本" in last_texts and "当前版本" not in last_texts
    for index, card in enumerate(window.release_cards[1:], start=1):
        texts = [label.text() for label in card.findChildren(QLabel)]
        assert "历史版本" in texts and "当前版本" not in texts
        assert f"v{RELEASES[index].version}" in texts
    assert not window.grab().isNull()

    window.close()
    qapp.processEvents()
    assert not window.isVisible()
    window.show_changelog()
    qapp.processEvents()
    assert window.isVisible()
    window.close()
