from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from project_pet.infrastructure.shortcut import create_desktop_shortcut

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "nt", reason="Windows 桌面快捷方式")
def test_create_windows_desktop_shortcut_uses_pythonw_and_project_icon(
    tmp_path: Path,
) -> None:
    shortcut = create_desktop_shortcut(
        shortcut_dir=tmp_path, name="Project Pet Test.lnk"
    )
    assert shortcut.is_file() and shortcut.stat().st_size > 200
    inspect_script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:SHORTCUT_TO_INSPECT);"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$s | Select-Object TargetPath,Arguments,WorkingDirectory,IconLocation,Description | ConvertTo-Json -Compress"
    )
    env = os.environ.copy()
    env["SHORTCUT_TO_INSPECT"] = str(shortcut)
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", inspect_script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    import json

    data = json.loads(completed.stdout.strip())
    assert data["TargetPath"].lower().endswith("pythonw.exe")
    assert data["Arguments"] == "-m project_pet"
    assert Path(data["WorkingDirectory"]).resolve() == ROOT
    assert (ROOT / "assets" / "pet" / "default" / "pet.ico").is_file()
    assert "pet.ico" in data["IconLocation"]
    assert "Project Pet" in data["Description"]
    # 重复执行安全覆盖同一快捷方式。
    again = create_desktop_shortcut(shortcut_dir=tmp_path, name="Project Pet Test.lnk")
    assert again == shortcut and again.is_file()
