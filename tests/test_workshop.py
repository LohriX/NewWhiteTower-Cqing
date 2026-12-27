"""生活工坊：兴趣轨迹、本地活动、作品收藏、房间与持久化。"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from _helpers import FakeClock, boot_engine

from project_pet.application.workshop import WorkshopService
from project_pet.autonomy.models import Behavior
from project_pet.environment.search import CURIOSITY_TEMPLATE, make_search_query
from project_pet.infrastructure.db import MIGRATIONS
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import MemoryService
from project_pet.state.service import PetStateService
from project_pet.workshop.engine import (
    apply_draft,
    generate_activity,
    generate_maze,
    random_walk_maze,
    simulate_2048,
    simulate_sudoku,
    solve_maze,
)
from project_pet.workshop.models import (
    Artifact,
    ArtifactKind,
    InterestThread,
    RoomItem,
    RoomSlot,
    ThreadStage,
    ThreadStatus,
    WorkshopActivity,
    WorkshopKind,
)


def _thread(title: str, category: str, clock: FakeClock) -> InterestThread:
    return InterestThread(
        title=title,
        category=category,
        question="这件事背后还有什么？",
        created_at=clock.now,
        updated_at=clock.now,
    )


def test_v19_repository_roundtrip_threads_artifacts_activities_and_room(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store, clock=clock)
    state.start()
    try:
        assert (
            store._connection.execute("PRAGMA user_version").fetchone()[0]
            == max(migration.version for migration in MIGRATIONS)
        )
        repo = store.workshop
        thread = InterestThread(
            title="测试线索",
            category="实验",
            question="如果换一种走法，会更快吗？",
            notes=("第一条笔记",),
            next_question="下一步试什么？",
            curiosity=0.7,
            familiarity=0.2,
            boredom=0.1,
            created_at=clock.now,
            updated_at=clock.now,
            last_explored_at=clock.now,
            last_web_at=clock.now,
            revisit_after=clock.now,
        )
        saved = repo.save_thread(thread)
        assert saved.id > 0
        assert repo.get_thread(saved.id) == saved
        assert repo.count_threads() == 1

        artifact = Artifact(
            kind=ArtifactKind.PIXEL_ART,
            title="像素画《一颗星星》",
            content="它画了一颗星星。",
            thread_id=saved.id,
            details={"pattern": ["00011000"], "palette": ["#0B1026", "#FDE68A"]},
            in_room=True,
            room_slot=RoomSlot.WALL,
            created_at=clock.now,
        )
        saved_artifact = repo.save_artifact(artifact)
        assert saved_artifact.id > 0
        assert repo.get_artifact(saved_artifact.id) == saved_artifact

        activity = WorkshopActivity(
            kind=WorkshopKind.CREATE,
            behavior="create",
            title="做点东西",
            summary="做了一张像素画。",
            thread_id=saved.id,
            artifact_id=saved_artifact.id,
            score=0.72,
            details={"artifact_kind": "pixel_art"},
            created_at=clock.now,
        )
        saved_activity = repo.save_activity(activity)
        assert saved_activity.id > 0
        assert repo.list_activities()[0] == saved_activity

        room_item = RoomItem(
            kind="artwork",
            name="像素画《一颗星星》",
            description="挂在墙上的小画。",
            slot=RoomSlot.WALL,
            artifact_id=saved_artifact.id,
            acquired_at=clock.now,
        )
        saved_room = repo.save_room_item(room_item)
        assert saved_room.id > 0
        assert repo.list_room_items() == (saved_room,)

        updated = replace(saved, curiosity=0.9, notes=("第一条笔记", "第二条笔记"))
        repo.save_thread(updated)
        assert repo.get_thread(saved.id) == updated
    finally:
        state.close()


def test_service_seeds_and_performs_all_workshop_behaviors(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(
            store.workshop, state, clock=clock, rng=random.Random(11)
        )
        workshop.start()
        initial = workshop.snapshot()
        assert len(initial.threads) == 6
        assert len(initial.room_items) == 4
        assert initial.active_thread is not None
        assert "正在惦记" in initial.status_line

        outcomes = []
        for behavior in (
            Behavior.PLAY,
            Behavior.CREATE,
            Behavior.STUDY,
            Behavior.TIDY,
            Behavior.REMEMBER,
        ):
            outcome = workshop.perform(behavior)
            assert outcome is not None
            assert outcome.activity.success is True
            assert outcome.thread.id > 0
            outcomes.append(outcome)

        snapshot = workshop.snapshot()
        assert snapshot.total_activities == 5
        assert snapshot.total_artifacts == 4
        assert len(snapshot.room_items) >= 9
        kinds = {artifact.kind for artifact in snapshot.artifacts}
        assert ArtifactKind.GAME_RECORD in kinds
        assert ArtifactKind.REVISIT_NOTE in kinds
        assert any(
            kind in kinds
            for kind in (ArtifactKind.RESEARCH_NOTE, ArtifactKind.EXPERIMENT_REPORT)
        )
        assert all(artifact.in_room for artifact in snapshot.artifacts)
        assert all(artifact.room_slot is not None for artifact in snapshot.artifacts)
        assert any(
            entry.kind == "workshop_activity" for entry in state.recent_history(50)
        )
        assert any(outcome.room_item is not None for outcome in outcomes)
        assert all(
            "看作品" in outcome.spoken_line
            for outcome in outcomes
            if outcome.artifact is not None
        )
    finally:
        state.close()


def test_engine_generates_real_games_art_and_experiments(tmp_path: Path) -> None:
    clock = FakeClock()
    rng = random.Random(3)

    game = simulate_2048(rng)
    assert len(game["board"]) == 4 and all(len(row) == 4 for row in game["board"])
    assert game["max_tile"] >= 2 and game["moves"] > 0 and game["score"] > 0

    sudoku = simulate_sudoku(rng)
    solution = sudoku["solution"]
    expected = [1, 2, 3, 4]
    for row in solution:
        assert sorted(row) == expected
    for col in range(4):
        assert sorted(solution[row][col] for row in range(4)) == expected
    for box_row in (0, 2):
        for box_col in (0, 2):
            values = [
                solution[r][c]
                for r in range(box_row, box_row + 2)
                for c in range(box_col, box_col + 2)
            ]
            assert sorted(values) == expected
    assert sudoku["clues"] == sum(1 for row in sudoku["puzzle"] for value in row if value)
    assert sudoku["backtracks"] >= 0

    grid = generate_maze(rng, 7)
    path = solve_maze(grid)
    assert len(path) > 1
    assert grid[path[0][0]][path[0][1]] == "S"
    assert grid[path[-1][0]][path[-1][1]] == "E"
    steps, _reached = random_walk_maze(grid, rng)
    assert steps >= 0

    pixel_thread = _thread("像素画的配色", "艺术", clock)
    pixel = generate_activity(pixel_thread, Behavior.CREATE, random.Random(5), clock.now)
    assert pixel.artifact_kind is ArtifactKind.PIXEL_ART
    pattern = pixel.artifact_details["pattern"]
    assert len(pattern) == 8 and all(len(row) == 8 for row in pattern)
    assert len(pixel.artifact_details["palette"]) == 4

    maze_thread = _thread("迷宫与寻路", "实验", clock)
    maze_draft = None
    for seed in range(20):
        candidate = generate_activity(maze_thread, Behavior.STUDY, random.Random(seed), clock.now)
        if candidate.kind is WorkshopKind.EXPERIMENT:
            maze_draft = candidate
            break
    assert maze_draft is not None
    assert maze_draft.artifact_kind is ArtifactKind.EXPERIMENT_REPORT
    assert maze_draft.artifact_details["experiment"] == "maze"
    assert maze_draft.artifact_details["shortest_steps"] > 0

    flight_thread = _thread("纸飞机的空气", "实验", clock)
    flight_draft = None
    for seed in range(20):
        candidate = generate_activity(flight_thread, Behavior.STUDY, random.Random(seed), clock.now)
        if candidate.kind is WorkshopKind.EXPERIMENT:
            flight_draft = candidate
            break
    assert flight_draft is not None
    assert flight_draft.artifact_details["experiment"] == "flight"
    assert len(flight_draft.artifact_details["averages"]) == 3

    poem_thread = _thread("小诗里的节奏", "文学", clock)
    for seed in range(20):
        candidate = generate_activity(poem_thread, Behavior.CREATE, random.Random(seed), clock.now)
        assert candidate.artifact_kind is ArtifactKind.POEM
        assert len(candidate.artifact_details["lines"]) >= 2

    literary_thread = _thread("故事里的转折", "文学", clock)
    literary_kinds = set()
    for seed in range(20):
        candidate = generate_activity(literary_thread, Behavior.CREATE, random.Random(seed), clock.now)
        literary_kinds.add(candidate.artifact_kind)
        if candidate.artifact_kind is ArtifactKind.STORY:
            assert len(candidate.artifact_details["paragraphs"]) == 3
    assert {ArtifactKind.POEM, ArtifactKind.STORY} <= literary_kinds

    melody_thread = _thread("一段旋律的形状", "音乐", clock)
    melody = generate_activity(melody_thread, Behavior.CREATE, random.Random(2), clock.now)
    assert melody.artifact_kind is ArtifactKind.MELODY
    assert len(melody.artifact_details["notes"]) == 8

    tool_thread = _thread("小工具与自动化", "编程", clock)
    card = generate_activity(tool_thread, Behavior.CREATE, random.Random(2), clock.now)
    assert card.artifact_kind is ArtifactKind.KNOWLEDGE_CARD
    assert card.artifact_details["verified"] is False


def test_apply_draft_clamps_values_and_keeps_notes_unique(tmp_path: Path) -> None:
    clock = FakeClock()
    thread = _thread("测试线索", "实验", clock)
    draft = generate_activity(thread, Behavior.STUDY, random.Random(1), clock.now)
    updated = apply_draft(thread, draft, clock.now)
    assert updated.explorations == thread.explorations + 1
    assert updated.artifacts == thread.artifacts + 1
    assert updated.notes
    assert updated.last_explored_at == clock.now
    again = apply_draft(updated, draft, clock.now)
    assert len(again.notes) == len(updated.notes)
    assert 0.0 <= again.curiosity <= 1.0
    assert 0.0 <= again.familiarity <= 1.0
    assert 0.0 <= again.boredom <= 1.0


def test_failure_is_recorded_without_artifact_or_room_item(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(
            store.workshop, state, clock=clock, rng=random.Random(4)
        )
        workshop.start()
        before = {thread.id: thread for thread in workshop.snapshot().threads}
        outcome = workshop.perform(Behavior.PLAY, success=False)
        assert outcome is not None
        assert outcome.activity.success is False
        assert outcome.artifact is None
        assert outcome.room_item is None
        assert outcome.thread.boredom > before[outcome.thread.id].boredom
        snapshot = workshop.snapshot()
        assert snapshot.total_artifacts == 0
        assert snapshot.total_activities == 1
        assert len(snapshot.room_items) == 4
    finally:
        state.close()


def test_bored_current_interest_rests_and_switches_direction(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(
            store.workshop, state, clock=clock, rng=random.Random(8)
        )
        workshop.start()
        current = workshop.snapshot().active_thread
        assert current is not None
        bored = replace(
            current,
            boredom=0.9,
            last_explored_at=clock.now,
            updated_at=clock.now,
        )
        store.workshop.save_thread(bored)
        outcome = workshop.perform(Behavior.PLAY)
        assert outcome is not None
        assert outcome.thread.id != bored.id
        rested = store.workshop.get_thread(bored.id)
        assert rested is not None
        assert rested.status is ThreadStatus.RESTING
        assert rested.stage is ThreadStage.RESTING
        assert rested.revisit_after is not None and rested.revisit_after > clock.now
        assert any(
            entry.kind == "workshop_interest_rested"
            for entry in state.recent_history(50)
        )
    finally:
        state.close()


def test_web_reading_and_search_questions_feed_interest_threads(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(
            store.workshop, state, clock=clock, rng=random.Random(6)
        )
        workshop.start()
        query = workshop.next_search_query()
        assert query is not None
        assert query.template == CURIOSITY_TEMPLATE
        before = next(
            thread for thread in workshop.snapshot().threads if thread.title == query.topic
        )
        assert workshop.mark_search_explored(query) is True
        after = store.workshop.get_thread(before.id)
        assert after is not None
        assert after.last_web_at == clock.now
        assert after.explorations == before.explorations + 1
        assert after.question != before.question
        assert workshop.mark_search_explored(make_search_query("测试", 0)) is False

        matched = workshop.observe_web_reading(
            SimpleNamespace(
                headline="深海热泉里发现新的管虫群落",
                summary="研究人员在热泉附近看到成片的管虫。",
                topic="自然",
                query="",
                source="测试源",
            )
        )
        assert matched is not None
        assert matched.title == "深海热泉"
        assert any("在网上看到" in note for note in matched.notes)
        assert any(
            entry.kind == "workshop_web_note" for entry in state.recent_history(50)
        )

        created = workshop.observe_web_reading(
            SimpleNamespace(
                headline="木星的风暴为什么能刮这么久",
                summary="一颗巨大的风暴已经持续了很多年。",
                topic="天文",
                query="",
                source="测试源",
            )
        )
        assert created is not None
        assert created.origin == "web"
        assert created.title.startswith("木星的风暴")
        assert created.category == "网上见闻"
        assert created.notes
    finally:
        state.close()


def test_workshop_persists_across_restart_and_writes_long_term_memory(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    db_path = tmp_path / "pet.db"
    store = SQLiteStateStore(db_path)
    state = PetStateService(store, clock=clock)
    state.start()
    memory = MemoryService(state, store.memory, clock=clock)
    workshop = WorkshopService(
        store.workshop,
        state,
        memory=memory,
        clock=clock,
        rng=random.Random(9),
    )
    workshop.start()
    outcome = workshop.perform(Behavior.CREATE)
    assert outcome is not None and outcome.artifact is not None
    first = workshop.snapshot()
    assert first.total_artifacts == 1
    assert len(memory.list_memories(limit=20)) >= 1
    state.close()

    reopened = SQLiteStateStore(db_path)
    reopened_state = PetStateService(reopened, clock=clock)
    reopened_state.start()
    try:
        resumed = WorkshopService(
            reopened.workshop,
            reopened_state,
            clock=clock,
            rng=random.Random(9),
        )
        resumed.start()
        second = resumed.snapshot()
        assert second.total_artifacts == first.total_artifacts
        assert second.total_activities == first.total_activities
        assert len(second.threads) == len(first.threads)
        assert len(second.room_items) == len(first.room_items)
        assert second.artifacts[0].title == first.artifacts[0].title
        assert second.artifacts[0].details == first.artifacts[0].details
        assert second.room_items[-1].name == first.room_items[-1].name
    finally:
        reopened_state.close()


def test_workshop_prompt_block_exposes_unique_room_items_and_work_content(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    store, state = built.store, built.state
    try:
        workshop = WorkshopService(store.workshop, state, clock=clock, rng=random.Random(5))
        workshop.start()
        thread = workshop.snapshot().active_thread
        assert thread is not None
        for step, at in enumerate((clock.now, clock.now + timedelta(seconds=1))):
            store.workshop.save_room_item(
                RoomItem(
                    kind="collectible",
                    name="手绘迷宫地图",
                    description=f"第 {step + 1} 张迷宫地图。",
                    slot=RoomSlot.SHELF,
                    acquired_at=at,
                )
            )
        store.workshop.save_room_item(
            RoomItem(
                kind="plant",
                name="窗台小盆栽",
                description="一盆慢慢长高的绿植，叶子朝着光。",
                slot=RoomSlot.WINDOW,
                acquired_at=clock.now,
            )
        )
        store.workshop.save_artifact(
            Artifact(
                kind=ArtifactKind.POEM,
                title="小诗《深海热泉》",
                content="在光照不到的地方，\n水压把时间压得很慢，\n它没有回答，只是亮了一会儿。",
                thread_id=thread.id,
                in_room=True,
                room_slot=RoomSlot.DESK,
                created_at=clock.now,
            )
        )
        block = workshop.prompt_block()
        assert "【它自己的生活工坊（本机真实记录，不是角色扮演）】" in block
        assert "当前最惦记的兴趣：" in block
        assert "窗台小盆栽（一盆慢慢长高的绿植，叶子朝着光。）" in block
        assert block.count("手绘迷宫地图") == 1
        assert "小诗《深海热泉》" in block
        assert "水压把时间压得很慢" in block
        assert len(block) <= 1600
    finally:
        state.close()
