"""观察窗「生活工坊」页：真实快照渲染、像素画与房间画布。"""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

from _helpers import FakeClock, boot_engine

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from project_pet.application.inspector import InspectorService
from project_pet.application.workshop import WorkshopService
from project_pet.autonomy.models import Behavior
from project_pet.presentation.observer_window import TAB_WORKSHOP, InspectorWindow
from project_pet.workshop.models import ArtifactKind, ThreadStage, ThreadStatus


def test_workshop_tab_renders_status_threads_activities_artifacts_and_room(
    qapp: QApplication, tmp_path: Path
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(
            store.workshop, state, clock=clock, rng=random.Random(5)
        )
        workshop.start()
        # 只留下“像素画的配色”这条线索，让 CREATE 稳定产出可渲染的像素画。
        threads = store.workshop.list_threads(status="active")
        pixel_thread = next(thread for thread in threads if thread.title == "像素画的配色")
        for thread in threads:
            if thread.id != pixel_thread.id:
                store.workshop.save_thread(
                    replace(
                        thread,
                        status=ThreadStatus.RESTING,
                        stage=ThreadStage.RESTING,
                    )
                )
        created = workshop.perform(Behavior.CREATE)
        assert created is not None and created.artifact is not None
        assert created.artifact.kind is ArtifactKind.PIXEL_ART
        assert workshop.perform(Behavior.PLAY) is not None
        assert workshop.perform(Behavior.TIDY) is not None

        inspector = InspectorService(state, None, workshop=workshop, clock=clock)
        snapshot = inspector.snapshot()
        assert snapshot.workshop is not None
        assert snapshot.workshop.total_artifacts == 2

        window = InspectorWindow()
        window.set_snapshot(snapshot)
        qapp.processEvents()
        assert window.tabs.count() == 6
        assert window.tabs.tabText(TAB_WORKSHOP) == "生活工坊"
        window.select_tab("workshop")
        assert window.tabs.currentIndex() == TAB_WORKSHOP == 5
        page = window._workshop_page
        assert page.status_label is not None
        assert "正在惦记" in page.status_label.text()
        assert len(page.thread_cards) >= 1
        assert len(page.activity_cards) >= 3
        assert len(page.artifact_cards) >= 2
        assert page.room_canvas is not None
        assert len(page.room_canvas.items) >= 7
        assert page.room_items == page.room_canvas.items
        assert len(page.pixel_widgets) == 1
        pixel = page.pixel_widgets[0]
        assert len(pixel.pattern) == 8
        assert all(len(row) == 8 for row in pixel.pattern)
        assert len(pixel.palette) == 4

        # 动态文本（包括以后可能来自网页的见闻）必须按纯文本显示。
        labels = page.findChildren(QLabel)
        assert any(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
        assert any("像素画" in label.text() for label in labels)
        assert any("小房间" in label.text() for label in labels)
        window.close()
    finally:
        state.close()
