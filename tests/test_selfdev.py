"""自改工坊：聊天提案、路径护栏、隔离测试、写回与撤销。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from _helpers import FakeClock, boot_engine
from project_pet.application.selfdev import (
    SelfDevConfigError,
    SelfDevService,
    editable_files,
    editable_reason,
    load_selfdev_config,
    wants_code_change,
)
from project_pet.application.runtime import PetRuntime
from project_pet.domain.selfdev import ProposalStatus, SelfDevChange, SelfDevProposal
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.presentation.observer import InspectorWindow
from project_pet.presentation.observer_window import TAB_SELFDEV
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow


def _make_workspace(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    lines = root / "src/project_pet/presentation/lines.py"
    lines.parent.mkdir(parents=True)
    lines.write_text(
        '"""台词。"""\n\nLINES = (\n    "早上好",\n    "晚安",\n)\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text("# 测试项目\n\n原有说明。\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "NOTE.md").write_text("# 笔记\n", encoding="utf-8")
    (root / "config").mkdir()
    (root / "config" / "web.example.json").write_text("{}\n", encoding="utf-8")
    (root / "config" / "cognition.json").write_text("{}\n", encoding="utf-8")
    (root / "tests").mkdir()
    for name in (
        "test_lines.py",
        "test_selfdev.py",
        "test_usage_ledger.py",
        "process_acceptance.py",
    ):
        (root / "tests" / name).write_text("# test\n", encoding="utf-8")
    # 这些文件必须永远不可被自动修改。
    for rel in (
        "src/project_pet/application/selfdev.py",
        "src/project_pet/application/runtime.py",
        "src/project_pet/cognition/budget.py",
        "src/project_pet/infrastructure/db.py",
        "src/project_pet/presentation/observer/selfdev_page.py",
        ".git/config",
        ".venv/lib/site.py",
        "build/old.py",
        ".env",
        "src/project_pet/secret_notes.py",
        "src/project_pet/data.db",
    ):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "project-pet"\nversion = "0.0.0"\n', encoding="utf-8"
    )
    return root, lines


class _FakeCognition:
    def __init__(self, responses: list[str | None]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, int]] = []

    async def generate_code_json(self, *, system: str, user: str, max_tokens: int = 2_000):
        self.calls.append((system, user, max_tokens))
        return self.responses.pop(0) if self.responses else None


def _pending_flows(title: str = "改台词") -> list[str]:
    return [
        json.dumps(
            {"files": ["src/project_pet/presentation/lines.py"], "reason": "改台词"},
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "title": title,
                "summary": "给早上的问候加一句喝水提醒。",
                "rationale": "让问候更贴合日常。",
                "edits": [
                    {
                        "path": "src/project_pet/presentation/lines.py",
                        "old_text": '    "早上好",',
                        "new_text": '    "早上好，记得喝水",\n    "记得喝水",',
                    }
                ],
            },
            ensure_ascii=False,
        ),
    ]


def _service(
    tmp_path: Path,
    *,
    responses: list[str | None],
    limit: int = 6,
    runner=None,
):
    workspace, lines = _make_workspace(tmp_path)
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    cognition = _FakeCognition(responses)
    service = SelfDevService(
        built.store.selfdev,
        built.state,
        cognition,
        workspace=workspace,
        backup_root=tmp_path / "backups",
        max_proposals_per_day=limit,
        clock=clock,
        command_runner=runner,
    )
    return built, service, cognition, workspace, lines, clock


@pytest.mark.parametrize(
    "text, expected",
    [
        ("给项目加一个喝水提醒的台词", True),
        ("帮我把桌宠的问候文案改得温柔一点", True),
        ("修改项目代码，修复这个界面显示的问题", True),
        ("打开自改工坊看看", True),
        ("今天天气怎么样", False),
        ("我们随便聊聊吧", False),
        ("我今天写代码写得有点累", False),
        ("", False),
    ],
)
def test_chat_intent_detection_is_local_and_narrow(text: str, expected: bool) -> None:
    assert wants_code_change(text) is expected


def test_selfdev_config_example_and_missing_are_safe(tmp_path: Path) -> None:
    assert load_selfdev_config(tmp_path / "missing.json").enabled is False
    example = Path(__file__).resolve().parents[1] / "config" / "selfdev.example.json"
    loaded = load_selfdev_config(example)
    assert loaded.enabled is False
    assert loaded.max_proposals_per_day == 6
    bad = tmp_path / "bad.json"
    for payload in (
        {"enabled": "yes"},
        {"enabled": True, "max_proposals_per_day": 99},
        {"enabled": True, "unknown": 1},
        [],
    ):
        bad.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(SelfDevConfigError):
            load_selfdev_config(bad)


def test_editable_paths_allow_source_docs_and_examples_but_block_guardrails(tmp_path: Path) -> None:
    workspace, _lines = _make_workspace(tmp_path)
    allowed = editable_files(workspace)
    assert "src/project_pet/presentation/lines.py" in allowed
    assert "README.md" in allowed
    assert "docs/NOTE.md" in allowed
    assert "config/web.example.json" in allowed
    assert "tests/test_lines.py" in allowed
    blocked = (
        "src/project_pet/application/selfdev.py",
        "src/project_pet/application/runtime.py",
        "src/project_pet/cognition/budget.py",
        "src/project_pet/infrastructure/db.py",
        "src/project_pet/presentation/observer/selfdev_page.py",
        "tests/test_selfdev.py",
        "tests/test_usage_ledger.py",
        "tests/process_acceptance.py",
        "config/cognition.json",
        "config/web.json",
        ".git/config",
        ".venv/lib/site.py",
        "build/old.py",
        ".env",
        "src/project_pet/secret_notes.py",
        "src/project_pet/data.db",
        "../outside.py",
        "src/project_pet/presentation/../../README.md",
        "src/project_pet/presentation/lines.pyc",
    )
    for rel in blocked:
        assert editable_reason(workspace, rel) is not None, rel
def test_proposal_generation_reads_only_selected_files_and_never_writes_before_approval(
    tmp_path: Path,
) -> None:
    built, service, cognition, workspace, lines, _clock = _service(
        tmp_path, responses=_pending_flows()
    )
    original = lines.read_text(encoding="utf-8")
    proposal = asyncio.run(service.maybe_propose("把早上的台词改得温柔一点"))
    assert proposal is not None and proposal.id > 0
    assert proposal.status is ProposalStatus.PROPOSED
    assert proposal.files == ("src/project_pet/presentation/lines.py",)
    assert "-    \"早上好\"," in proposal.diff and "+    \"早上好，记得喝水\"," in proposal.diff
    assert lines.read_text(encoding="utf-8") == original
    assert len(cognition.calls) == 2
    assert cognition.calls[0][2] == 220 and cognition.calls[1][2] == 2_000
    assert "<<<FILE src/project_pet/presentation/lines.py>>>" in cognition.calls[1][1]
    assert built.state.recent_history(20)[0].kind == "selfdev_proposed"
    assert built.store.selfdev.get(proposal.id) == proposal


def test_invalid_or_guardrail_patch_is_rejected_before_it_can_be_proposed(tmp_path: Path) -> None:
    bad = json.dumps(
        {
            "title": "改护栏",
            "edits": [
                {
                    "path": "src/project_pet/application/runtime.py",
                    "old_text": "x",
                    "new_text": "y",
                }
            ],
        },
        ensure_ascii=False,
    )
    built, service, _cognition, _workspace, _lines, _clock = _service(
        tmp_path, responses=[json.dumps({"files": ["src/project_pet/application/runtime.py"]}), bad]
    )
    assert asyncio.run(service.maybe_propose("修改运行时代码，让桌宠自己应用补丁")) is None
    assert service.list_proposals() == ()
    events = built.state.recent_history(20)
    assert any(entry.kind == "selfdev_failed" for entry in events)


def test_apply_runs_compile_and_full_pytest_in_isolated_copy_before_writing(
    tmp_path: Path,
) -> None:
    seen_in_isolation: dict[str, str] = {}
    seen_real_workspace: dict[str, str] = {}
    calls: list[list[str]] = []
    expected_workspace = (tmp_path / "repo").resolve()

    def runner(command: list[str], cwd: Path, timeout: float):
        calls.append(command)
        assert cwd != expected_workspace
        assert not (cwd / ".venv").exists()
        seen_in_isolation["lines"] = (cwd / "src/project_pet/presentation/lines.py").read_text(
            encoding="utf-8"
        )
        seen_real_workspace["lines"] = (
            expected_workspace / "src/project_pet/presentation/lines.py"
        ).read_text(encoding="utf-8")
        return 0, "passed"

    built, service, _cognition, workspace, lines, _clock = _service(
        tmp_path, responses=_pending_flows(), runner=runner
    )
    original = lines.read_text(encoding="utf-8")
    proposal = asyncio.run(service.maybe_propose("把问候改成提醒喝水"))
    assert proposal is not None
    applied = service.apply(proposal.id)
    assert applied is not None and applied.status is ProposalStatus.APPLIED
    assert applied.applied_at is not None and applied.backup_dir
    assert len(calls) == 2 and "compileall" in calls[0] and "pytest" in calls[1]
    # 测试运行时隔离副本已改，但真实工作区仍保持原样。
    assert "早上好，记得喝水" in seen_in_isolation["lines"]
    assert seen_real_workspace["lines"] == original
    # 全部通过后才写回真实文件。
    assert "早上好，记得喝水" in lines.read_text(encoding="utf-8")
    backup_file = Path(applied.backup_dir) / "files/src/project_pet/presentation/lines.py"
    assert backup_file.read_text(encoding="utf-8") == original
    assert any(entry.kind == "selfdev_applied" for entry in built.state.recent_history(20))
    # 再次应用不会重复跑测试或改文件。
    assert service.apply(proposal.id) == applied
    assert len(calls) == 2


def test_failed_isolation_test_leaves_real_workspace_untouched(tmp_path: Path) -> None:
    calls = 0

    def runner(command: list[str], cwd: Path, timeout: float):
        nonlocal calls
        calls += 1
        if "pytest" in command:
            return 1, "FAILED tests/test_lines.py::test_demo"
        return 0, "compile ok"

    built, service, _cognition, _workspace, lines, _clock = _service(
        tmp_path, responses=_pending_flows(), runner=runner
    )
    original = lines.read_text(encoding="utf-8")
    proposal = asyncio.run(service.maybe_propose("修改问候台词"))
    assert proposal is not None
    failed = service.apply(proposal.id)
    assert failed is not None and failed.status is ProposalStatus.FAILED
    assert "隔离测试" in failed.error and "FAILED" in failed.test_output
    assert failed.backup_dir == ""
    assert lines.read_text(encoding="utf-8") == original
    assert calls == 2
    assert any(entry.kind == "selfdev_failed" for entry in built.state.recent_history(20))


def test_stale_workspace_rejects_apply_before_any_test_or_write(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def runner(command: list[str], cwd: Path, timeout: float):
        calls.append(command)
        return 0, "ok"

    built, service, _cognition, _workspace, lines, _clock = _service(
        tmp_path, responses=_pending_flows(), runner=runner
    )
    proposal = asyncio.run(service.maybe_propose("修改问候台词"))
    assert proposal is not None
    lines.write_text("# 已被用户手动改掉\n", encoding="utf-8")
    failed = service.apply(proposal.id)
    assert failed is not None and failed.status is ProposalStatus.FAILED
    assert "已变化" in failed.error
    assert calls == [] and lines.read_text(encoding="utf-8") == "# 已被用户手动改掉\n"


def test_reject_and_revert_restore_or_preserve_workspace(tmp_path: Path) -> None:
    def runner(command: list[str], cwd: Path, timeout: float):
        return 0, "ok"

    built, service, _cognition, _workspace, lines, _clock = _service(
        tmp_path, responses=_pending_flows("一") + _pending_flows("二"), runner=runner
    )
    original = lines.read_text(encoding="utf-8")
    first = asyncio.run(service.maybe_propose("修改问候台词一点"))
    assert first is not None
    rejected = service.reject(first.id)
    assert rejected is not None and rejected.status is ProposalStatus.REJECTED
    assert lines.read_text(encoding="utf-8") == original
    assert service.apply(first.id) == rejected
    # 第二份同内容提案：应用后撤销应恢复原文。
    second = asyncio.run(service.maybe_propose("再修改一次问候台词"))
    assert second is not None and second.id != first.id
    applied = service.apply(second.id)
    assert applied is not None and applied.status is ProposalStatus.APPLIED
    changed = lines.read_text(encoding="utf-8")
    assert changed != original
    reverted = service.revert(second.id)
    assert reverted is not None and reverted.status is ProposalStatus.REVERTED
    assert lines.read_text(encoding="utf-8") == original
    events = built.state.recent_history(30)
    kinds = {entry.kind for entry in events}
    assert {"selfdev_rejected", "selfdev_applied", "selfdev_reverted"} <= kinds


def test_daily_proposal_limit_is_persisted(tmp_path: Path) -> None:
    built, service, cognition, _workspace, _lines, clock = _service(
        tmp_path, responses=_pending_flows("一") + _pending_flows("二"), limit=1
    )
    first = asyncio.run(service.maybe_propose("修改问候台词一"))
    assert first is not None
    clock.advance(60 * 60)
    second = asyncio.run(service.maybe_propose("修改问候台词二"))
    assert second is None and len(cognition.calls) == 2
    assert any(entry.kind == "selfdev_limited" for entry in built.state.recent_history(20))
    # 重启后的服务仍按数据库计数。
    restored = SelfDevService(
        built.store.selfdev,
        built.state,
        _FakeCognition([]),
        workspace=service.workspace,
        backup_root=tmp_path / "backups",
        max_proposals_per_day=1,
        clock=clock,
    )
    assert asyncio.run(restored.maybe_propose("修改问候台词三")) is None


def test_proposal_repository_round_trip_and_v20_schema(tmp_path: Path) -> None:
    _workspace, _lines = _make_workspace(tmp_path)
    db_path = tmp_path / "pet.db"
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    try:
        proposal = SelfDevProposal(
            source_message="给项目加一句台词",
            title="加台词",
            summary="加一句提醒。",
            rationale="更贴心",
            diff="--- a/README.md\n+++ b/README.md\n@@\n-原有说明。\n+新的说明。",
            changes=(SelfDevChange("README.md", "原有说明。", "新的说明。"),),
            created_at=clock.now,
        )
        saved = built.store.selfdev.save(proposal)
        assert saved.id > 0 and saved.status is ProposalStatus.PROPOSED
        assert built.store.selfdev.get(saved.id) == saved
        rejected = saved.with_status(ProposalStatus.REJECTED, decided_at=clock.now)
        assert built.store.selfdev.update(rejected) == rejected
        assert built.store.selfdev.count_since(clock.now - timedelta(hours=1)) == 1
    finally:
        built.store.close()
    reopened = SQLiteStateStore(db_path)
    try:
        assert reopened.selfdev.get(saved.id) == rejected
        assert reopened.selfdev.list(limit=10) == (rejected,)
        connection = sqlite3.connect(db_path)
        try:
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 20
        finally:
            connection.close()
    finally:
        reopened.close()


def test_proposal_model_rejects_invalid_shapes_and_duplicate_old_text(tmp_path: Path) -> None:
    duplicate = json.dumps(
        {
            "title": "重复片段",
            "edits": [
                {
                    "path": "src/project_pet/presentation/lines.py",
                    "old_text": '"早上好",',
                    "new_text": '"你好",',
                }
            ],
        },
        ensure_ascii=False,
    )
    built, service, _cognition, _workspace, _lines, _clock = _service(
        tmp_path,
        responses=[json.dumps({"files": ["src/project_pet/presentation/lines.py"]}), duplicate],
    )
    lines = tmp_path / "repo/src/project_pet/presentation/lines.py"
    lines.write_text(
        lines.read_text(encoding="utf-8").replace('    "晚安",', '    "早上好",\n    "晚安",'),
        encoding="utf-8",
    )
    assert asyncio.run(service.maybe_propose("改一下问候台词")) is None
    assert service.list_proposals() == ()


def test_selfdev_page_shows_diff_and_emits_approval_actions(qapp) -> None:
    pending = SelfDevProposal(
        id=7,
        source_message="给项目加一个喝水提醒台词",
        title="喝水提醒",
        summary="加一句喝水提醒。",
        rationale="更关心日常。",
        diff="--- a/lines.py\n+++ b/lines.py\n@@\n-早上好\n+早上好，记得喝水",
        changes=(
            SelfDevChange(
                "src/project_pet/presentation/lines.py", "早上好", "早上好，记得喝水"
            ),
        ),
        status=ProposalStatus.PROPOSED,
        created_at=FakeClock()(),
    )
    applied = pending.with_status(
        ProposalStatus.APPLIED,
        applied_at=FakeClock()(),
        test_output="compileall: exit 0\npytest: exit 0",
    )
    window = InspectorWindow()
    page = window._selfdev_page
    assert window.tabs.count() == 4
    assert window.tabs.tabText(TAB_SELFDEV) == "设置与项目"
    window.select_tab("selfdev")
    assert window.tabs.currentIndex() == TAB_SELFDEV
    assert window._settings_project_workspace.current_key == "selfdev"
    assert window._settings_project_workspace.pages["selfdev"] is page
    signals = QSignalSpy(window.selfdev_apply_requested)
    rejects = QSignalSpy(window.selfdev_reject_requested)
    reverts = QSignalSpy(window.selfdev_revert_requested)
    page.refresh(
        type(
            "Snapshot",
            (),
            {
                "selfdev_proposals": (applied, pending),
                "selfdev_status": "已启用 · 等待确认",
                "selfdev_notice": "",
            },
        )()
    )
    qapp.processEvents()
    assert len(page.proposal_cards) == 2
    assert len(page.diff_views) == 2
    assert page.diff_views[1].toPlainText().startswith("--- a/lines.py")
    assert page.diff_views[1].toPlainText() == pending.diff
    assert len(page.apply_buttons) == len(page.reject_buttons) == 1
    assert len(page.revert_buttons) == 1
    assert page.apply_buttons[0].text() == "应用改动（先跑测试）"
    page.apply_buttons[0].click()
    page.reject_buttons[0].click()
    page.revert_buttons[0].click()
    assert signals.count() == 1 and signals.at(0)[0] == 7
    assert rejects.count() == 1 and rejects.at(0)[0] == 7
    assert reverts.count() == 1 and reverts.at(0)[0] == 7


def test_runtime_schedules_proposal_from_chat_and_opens_selfdev_tab(
    qapp: QApplication, tmp_path: Path
) -> None:
    built, service, _cognition, _workspace, _lines, _clock = _service(
        tmp_path, responses=_pending_flows()
    )
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir),
        asset_dir,
        initial_state=built.state.current.activity.value,
    )
    runtime = PetRuntime(
        qapp,
        window,
        built.state,
        None,
        selfdev=service,
        heartbeat_log_every=100,
        health_log_every=100,
    )
    try:

        async def scenario() -> None:
            runtime._on_user_message("给项目加一个喝水提醒的台词")
            pending = list(runtime._selfdev_tasks)
            assert pending
            await asyncio.gather(*pending, return_exceptions=True)

        asyncio.run(scenario())
        snapshot = runtime._inspector_snapshot()
        assert len(snapshot.selfdev_proposals) == 1
        assert snapshot.selfdev_proposals[0].status is ProposalStatus.PROPOSED
        assert "等你确认" in snapshot.selfdev_notice
        assert "已启用" in snapshot.selfdev_status

        runtime._on_bubble_action("selfdev")
        inspector = runtime.window_lifecycle._inspector_window
        assert inspector is not None and inspector.tabs.currentIndex() == TAB_SELFDEV
        assert inspector._settings_project_workspace.current_key == "selfdev"
        assert len(inspector._selfdev_page.proposal_cards) == 1
        assert len(inspector._selfdev_page.apply_buttons) == 1
        inspector.close()
        # 普通聊天不触发提案任务。
        runtime._on_user_message("今天天气不错，聊聊天吧")
        assert not runtime._selfdev_tasks
    finally:
        runtime.motion.stop()
        window.close()
        built.state.close()
