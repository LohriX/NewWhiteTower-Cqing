from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from project_pet.application import maintenance as maintenance_module
from project_pet.application.runtime import PetRuntime
from project_pet.infrastructure.paths import default_pet_dir
from project_pet.infrastructure.process_metrics import (
    ProcessMetrics,
    process_is_alive,
    sample_process_metrics,
)
from project_pet.infrastructure.repositories import SQLiteStateStore
from project_pet.memory.service import MemoryService
from project_pet.presentation.animation import load_animation_set
from project_pet.presentation.pet_window import PetWindow
from project_pet.state.service import PetStateService

ROOT = Path(__file__).resolve().parents[1]


def _load_soak_watch():
    spec = importlib.util.spec_from_file_location(
        "project_pet_tool_soak_watch", ROOT / "tools" / "soak_watch.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 只读进程采样")
def test_process_metrics_samples_current_process_and_rejects_invalid_pid() -> None:
    metrics = sample_process_metrics()
    assert metrics is not None
    assert metrics.process_id == os.getpid()
    assert metrics.working_set_bytes > 0
    assert metrics.peak_working_set_bytes >= metrics.working_set_bytes
    assert metrics.private_bytes > 0
    assert metrics.handles > 0
    assert metrics.cpu_seconds >= 0
    assert f"PID {os.getpid()}" in metrics.summary()

    # 无权限/不存在/非法 PID 都只返回 None，不抛出也不发送信号。
    assert sample_process_metrics(0) is None
    assert sample_process_metrics(999_999_999) is None
    assert sample_process_metrics(True) is None  # type: ignore[arg-type]
    assert process_is_alive(os.getpid())
    assert not process_is_alive(999_999_999)
    assert not process_is_alive(0)


def test_runtime_logs_periodic_process_health_and_survives_sampler_failure(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    initial = state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value
    )
    runtime = PetRuntime(
        qapp,
        window,
        state,
        autonomy=None,
        memory=MemoryService(state, store.memory),
        heartbeat_log_every=100,
        health_log_every=2,
    )
    fake = ProcessMetrics(
        process_id=4242,
        working_set_bytes=32 * 1024 * 1024,
        peak_working_set_bytes=40 * 1024 * 1024,
        private_bytes=16 * 1024 * 1024,
        handles=123,
        cpu_seconds=1.5,
    )
    monkeypatch.setattr(maintenance_module, "sample_process_metrics", lambda: fake)
    caplog.set_level(logging.INFO, logger="project_pet.application.runtime")

    runtime._on_heartbeat_tick(1)
    runtime._on_heartbeat_tick(2)
    runtime._on_heartbeat_tick(3)
    health_logs = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("运行资源 #")
    ]
    assert len(health_logs) == 2
    assert health_logs[0].startswith("运行资源 #1（PID 4242")
    assert "工作集 32.0 MiB" in health_logs[0]
    assert "私有 16.0 MiB" in health_logs[0]
    assert "句柄 123" in health_logs[0]
    assert "累计 CPU 1.5 秒" in health_logs[0]
    assert health_logs[1].startswith("运行资源 #2（PID 4242")
    # 采样器失败不得让心跳抛出或写入错误。
    caplog.clear()

    def failing_sampler() -> None:
        raise OSError("denied")

    monkeypatch.setattr(maintenance_module, "sample_process_metrics", failing_sampler)
    runtime._on_heartbeat_tick(4)
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert not [record for record in caplog.records if "运行资源" in record.getMessage()]
    runtime.motion.display_check_timer.stop()
    window.close()
    store.close()


def test_runtime_rejects_invalid_health_log_interval(
    qapp: QApplication, tmp_path: Path
) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    state = PetStateService(store)
    initial = state.start()
    asset_dir = default_pet_dir()
    window = PetWindow(
        load_animation_set(asset_dir), asset_dir, initial_state=initial.activity.value
    )
    for invalid in (0, -1, True):
        with pytest.raises(ValueError, match="health_log_every"):
            PetRuntime(
                qapp, window, state, autonomy=None, health_log_every=invalid
            )
    window.close()
    store.close()


def test_soak_log_summary_ignores_previous_lifecycle_and_counts_health(
    tmp_path: Path,
) -> None:
    soak = _load_soak_watch()
    old_run = (
        "2026-12-16 10:00:00 | INFO | project_pet.application.runtime | "
        "异步心跳 #30（窗口显示，旧运行）\n"
    ).encode("utf-8")
    new_run = "\n".join(
        [
            "2026-12-17 23:00:00 | INFO | project_pet.application.runtime | Project Pet 阶段 7.0 启动：测试",
            "2026-12-17 23:00:01 | INFO | project_pet.application.runtime | 异步心跳 #1（窗口显示，测试）",
            "2026-12-17 23:00:31 | INFO | project_pet.application.runtime | 异步心跳 #30（窗口显示，测试）",
            "2026-12-17 23:00:31 | INFO | project_pet.application.runtime | 运行资源 #30（PID 4242，工作集 45.5 MiB，私有 21.2 MiB，句柄 155，累计 CPU 1.5 秒）",
            "2026-12-17 23:00:32 | WARNING | project_pet.test | 示例警告",
            "2026-12-17 23:00:33 | ERROR | project_pet.test | 示例错误",
            "Traceback (most recent call last):",
            "2026-12-17 23:00:34 | INFO | project_pet.application.runtime | Project Pet 已干净退出",
        ]
    ).encode("utf-8") + b"\n"
    log = tmp_path / "project-pet.log"
    log.write_bytes(old_run + new_run)
    reader = soak.LifecycleLogReader(log)
    summary = soak.LogSummary()
    summary.feed(reader.read_new_lines())
    result = summary.to_dict(now=soak.datetime(2026, 12, 17, 23, 1, 34))
    assert result["lines_seen_since_startup"] == 8
    assert result["lifecycle_started"] is True
    assert result["clean_exit_observed"] is True
    assert result["heartbeat_log_lines"] == 2
    assert result["first_heartbeat"] == 1 and result["last_heartbeat"] == 30
    assert result["max_heartbeat_log_gap_seconds"] == 30.0
    assert result["seconds_since_last_heartbeat_log"] == 63.0
    assert result["runtime_resource_log_lines"] == 1
    assert result["max_runtime_working_set_mib"] == 45.5
    assert result["last_runtime_resource"]["pid"] == 4242
    assert result["error_lines"] == 2
    assert result["warning_lines"] == 1
    assert "旧运行" not in json.dumps(result, ensure_ascii=False)
    assert result["error_examples"][0].endswith("示例错误")


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 只读进程采样")
def test_soak_watcher_observes_an_owned_child_without_signals(tmp_path: Path) -> None:
    target = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(15)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        output = tmp_path / "report"
        watcher = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(ROOT / "tools" / "soak_watch.py"),
                "--pid",
                str(target.pid),
                "--log",
                str(tmp_path / "missing.log"),
                "--output",
                str(output),
                "--duration-seconds",
                "0.5",
                "--interval-seconds",
                "0.1",
                "--label",
                "owned-child-test",
            ],
            cwd=ROOT,
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        assert watcher.returncode == 0, watcher.stdout + watcher.stderr
        assert "SOAK_RESULT=alive_at_window_end" in watcher.stdout
        report = json.loads((output / "soak-report.json").read_text(encoding="utf-8"))
        assert report["pid"] == target.pid
        assert report["alive_at_start"] is True and report["alive_at_end"] is True
        assert report["harness_result"] == "alive_at_window_end"
        assert report["observed_seconds"] >= 0.45
        assert report["external_process_samples"]["count"] >= 2
        assert report["external_process_samples"]["first"]["handles"] > 0
        assert (output / "soak-report.md").read_text(encoding="utf-8").startswith(
            "# Project Pet 长稳观测摘要"
        )
        # 仅观测，不终止：工具返回后子进程仍由测试自己结束。
        assert target.poll() is None
    finally:
        target.terminate()
        target.wait(timeout=10)


def test_soak_watcher_refuses_missing_process(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "tools" / "soak_watch.py"),
            "--pid",
            "999999999",
            "--log",
            str(tmp_path / "missing.log"),
            "--output",
            str(tmp_path / "report"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    assert completed.returncode == 2
    assert "未开始观测" in completed.stderr
    assert not (tmp_path / "report").exists()
