"""在场感知的纯分类、样本校验与静默降级测试；不访问真实窗口内容。"""

from __future__ import annotations

import ctypes
import inspect
from datetime import datetime, timedelta, timezone

import pytest

import project_pet.environment.presence as presence
from project_pet.environment.presence import (
    PRESENCE_KINDS,
    PresenceSample,
    classify_process,
    sample_presence,
)

# 模拟 Windows 采样需要 ctypes.WinDLL；其他平台跳过，避免把环境差异当失败。
HAS_WINDLL = hasattr(ctypes, "WinDLL")
WINDOWS_SIMULATION = pytest.mark.skipif(
    not HAS_WINDLL, reason="需要 ctypes.WinDLL 才能模拟 Windows 采样"
)


def _patch_win32(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(presence.sys, "platform", "win32")


@pytest.mark.parametrize(
    ("process_stem", "expected"),
    [
        ("chrome", "browser"),
        ("msedge", "browser"),
        ("firefox", "browser"),
        ("brave", "browser"),
        ("opera", "browser"),
        ("code", "editor"),
        ("devenv", "editor"),
        ("pycharm", "editor"),
        ("idea", "editor"),
        ("sublime_text", "editor"),
        ("notepad++", "editor"),
        ("vim", "editor"),
        ("WindowsTerminal", "editor"),
        ("pwsh", "editor"),
        ("powershell", "editor"),
        ("cmd", "editor"),
        ("explorer", "desktop"),
        ("spotify", "media"),
        ("vlc", "media"),
        ("mpv", "media"),
        ("potplayer", "media"),
        ("music.ui", "media"),
        ("foobar2000", "media"),
        ("wechat", "chat"),
        ("weixin", "chat"),
        ("qq", "chat"),
        ("telegram", "chat"),
        ("discord", "chat"),
        ("feishu", "chat"),
        ("dingtalk", "chat"),
        ("slack", "chat"),
        ("teams", "chat"),
        ("projectpet", "pet"),
        ("python", "pet"),
        ("pythonw", "pet"),
    ],
)
def test_classify_process_maps_known_processes(
    process_stem: str, expected: str
) -> None:
    assert classify_process(process_stem) == expected


@pytest.mark.parametrize(
    ("process_stem", "expected"),
    [
        ("Chrome", "browser"),
        ("CHROME", "browser"),
        ("chrome.exe", "browser"),
        ("Chrome.EXE", "browser"),
        ("  MsEdge.EXE  ", "browser"),
        ("FIREFOX.EXE", "browser"),
        ("C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "browser"),
        ("C:\\Program Files\\BraveSoftware\\brave.exe", "browser"),
        ("notepad++.EXE", "editor"),
    ],
)
def test_classify_process_is_case_and_suffix_insensitive(
    process_stem: str, expected: str
) -> None:
    assert classify_process(process_stem) == expected


@pytest.mark.parametrize(
    ("class_name", "expected"),
    [
        ("Progman", "desktop"),
        ("WorkerW", "desktop"),
        ("Shell_TrayWnd", "desktop"),
        ("ConsoleWindowClass", "editor"),
    ],
)
def test_classify_process_falls_back_to_window_class(
    class_name: str, expected: str
) -> None:
    assert classify_process(None, class_name) == expected
    assert classify_process("", class_name) == expected
    assert classify_process("   ", class_name) == expected


def test_classify_process_unknown_inputs_are_other() -> None:
    assert classify_process("acrord32") == "other"
    # 进程名已知为未知进程时不回落到类名，避免"桌面"误判。
    assert classify_process("acrord32", "Progman") == "other"
    assert classify_process(None, "MysteryClass") == "other"
    assert classify_process(None) == "other"
    assert classify_process("", "") == "other"
    assert classify_process(None, None) == "other"  # type: ignore[arg-type]


def test_sample_presence_returns_none_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    def _must_not_run(*args: object, **kwargs: object) -> object:
        raise AssertionError("非 Windows 不应触碰系统 API")

    monkeypatch.setattr(presence.sys, "platform", "linux")
    monkeypatch.setattr(presence, "_read_idle_seconds", _must_not_run)
    monkeypatch.setattr(presence, "_read_foreground", _must_not_run)
    assert sample_presence() is None


@WINDOWS_SIMULATION
def test_sample_presence_builds_sample_from_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_win32(monkeypatch)
    monkeypatch.setattr(presence, "_read_idle_seconds", lambda: 12.5)
    monkeypatch.setattr(
        presence, "_read_foreground", lambda: ("chrome", "Chrome_WidgetWin_1")
    )
    sample = sample_presence()
    assert sample is not None
    assert sample.foreground_kind == "browser"
    assert sample.idle_seconds == 12.5
    assert sample.sampled_at.tzinfo is not None
    assert abs((datetime.now(timezone.utc) - sample.sampled_at).total_seconds()) < 30


@WINDOWS_SIMULATION
def test_sample_presence_uses_class_name_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_win32(monkeypatch)
    monkeypatch.setattr(presence, "_read_idle_seconds", lambda: 5.0)
    monkeypatch.setattr(presence, "_read_foreground", lambda: (None, "Progman"))
    sample = sample_presence()
    assert sample is not None
    assert sample.foreground_kind == "desktop"


@WINDOWS_SIMULATION
def test_sample_presence_returns_none_when_foreground_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_win32(monkeypatch)
    monkeypatch.setattr(presence, "_read_idle_seconds", lambda: 3.0)

    def _boom() -> tuple[str | None, str]:
        raise RuntimeError("前台窗口读取失败")

    monkeypatch.setattr(presence, "_read_foreground", _boom)
    assert sample_presence() is None


@WINDOWS_SIMULATION
def test_sample_presence_returns_none_when_idle_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_win32(monkeypatch)
    monkeypatch.setattr(presence, "_read_idle_seconds", lambda: None)
    assert sample_presence() is None


@WINDOWS_SIMULATION
def test_sample_presence_returns_none_for_invalid_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_win32(monkeypatch)
    monkeypatch.setattr(presence, "_read_foreground", lambda: ("chrome", ""))
    for bad_idle in (float("nan"), float("inf"), -1.0):
        monkeypatch.setattr(presence, "_read_idle_seconds", lambda value=bad_idle: value)
        assert sample_presence() is None


def test_presence_source_never_reads_window_title() -> None:
    """在场层自身永远不读标题；标题只允许 activity 层按需读取。"""

    source = inspect.getsource(presence)
    # 先确认拿到的是真实模块源码，再断言没有读取标题的 API 或调用。
    assert "classify_process" in source
    assert "GetWindowText" not in source
    assert "window_title" not in source
