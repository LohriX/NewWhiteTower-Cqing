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
from project_pet.workshop.models import (
    Artifact,
    ArtifactKind,
    RoomSlot,
    ThreadStage,
    ThreadStatus,
)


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
        long_content = "第一行：这是一首很长的诗。\n" + "它把今天看到的小事写进句子里。" * 30
        store.workshop.save_artifact(
            Artifact(
                kind=ArtifactKind.STORY,
                title="长诗",
                content=long_content,
                thread_id=pixel_thread.id,
                in_room=True,
                room_slot=RoomSlot.SHELF,
                created_at=clock.now,
            )
        )

        inspector = InspectorService(state, None, workshop=workshop, clock=clock)
        snapshot = inspector.snapshot()
        assert snapshot.workshop is not None
        assert snapshot.workshop.total_artifacts == 3

        window = InspectorWindow()
        window.set_snapshot(snapshot)
        qapp.processEvents()
        assert window.tabs.count() == 4
        assert window.tabs.tabText(TAB_WORKSHOP) == "生活与探索"
        window.select_tab("workshop")
        assert window.tabs.currentIndex() == TAB_WORKSHOP == 1
        assert window._life_workspace.current_key == "workshop"
        assert window._life_workspace.buttons["workshop"].isChecked()
        page = window._workshop_page
        assert page.status_label is not None
        assert "正在惦记" in page.status_label.text()
        assert len(page.thread_cards) >= 1
        assert len(page.activity_cards) >= 3
        assert len(page.artifact_cards) >= 3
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
        assert any(label.text() == long_content for label in labels)
        assert any("正文默认折叠" in label.text() for label in labels)
        assert any("最新作品" in label.text() for label in labels)

        # 作品正文默认折叠：每张卡都有独立开关，只留一行摘要。
        assert len(page.artifact_toggles) == len(page.artifact_cards) == 3
        assert len(page.artifact_bodies) == len(page.artifact_cards)
        assert len(page.artifact_previews) == len(page.artifact_cards)
        assert all(not body.isVisibleTo(page) for body in page.artifact_bodies)
        assert all(preview.isVisibleTo(page) for preview in page.artifact_previews)
        assert all(toggle.text() == "展开正文 ▾" for toggle in page.artifact_toggles)
        assert not any(
            label.isVisibleTo(page) and label.text() == long_content for label in labels
        )

        # 展开第一件（刚保存的长诗）：完整正文出现，预览隐藏。
        first_toggle = page.artifact_toggles[0]
        first_toggle.click()
        qapp.processEvents()
        assert first_toggle.text() == "收起正文 ▴"
        assert page.artifact_bodies[0].isVisibleTo(page)
        assert not page.artifact_previews[0].isVisibleTo(page)
        assert any(
            label.isVisibleTo(page) and label.text() == long_content for label in labels
        )

        # 再次点击收起：恢复紧凑摘要，正文重新隐藏。
        first_toggle.click()
        qapp.processEvents()
        assert first_toggle.text() == "展开正文 ▾"
        assert not page.artifact_bodies[0].isVisibleTo(page)
        assert page.artifact_previews[0].isVisibleTo(page)
        assert not any(
            label.isVisibleTo(page) and label.text() == long_content for label in labels
        )

        # 像素画也跟随正文一起展开；折叠时不可见。
        pixel = page.pixel_widgets[0]
        assert not pixel.isVisibleTo(page)
        pixel_toggle = next(
            toggle
            for toggle, body in zip(page.artifact_toggles, page.artifact_bodies)
            if body.findChild(type(pixel)) is not None
        )
        pixel_toggle.click()
        qapp.processEvents()
        assert pixel.isVisibleTo(page)
        assert pixel_toggle.text() == "收起正文 ▴"
        window.close()
    finally:
        state.close()
