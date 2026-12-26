from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture
def pet_window(qapp):
    """共享的真实桌面宠物窗口；各测试只读/驱动它，不再各复制一份构造。"""

    from project_pet.infrastructure.paths import default_pet_dir
    from project_pet.presentation.animation import load_animation_set
    from project_pet.presentation.pet_window import PetWindow

    asset_dir = default_pet_dir()
    window = PetWindow(load_animation_set(asset_dir), asset_dir)
    window.show()
    yield window
    window.close()
