from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from project_pet.infrastructure import paths
from project_pet.infrastructure.shortcut import shortcut_launch_spec
from project_pet.release_notes import CURRENT_STAGE, CURRENT_VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_frozen_resource_root_and_shortcut_target_use_bundle_and_exe(
    tmp_path: Path, monkeypatch
) -> None:
    bundle = tmp_path / "bundle"
    (bundle / "assets" / "pet" / "default").mkdir(parents=True)
    (bundle / "assets" / "pet" / "default" / "manifest.json").write_text("{}", encoding="utf-8")
    (bundle / "scripts").mkdir()
    (bundle / "scripts" / "create_shortcut.ps1").write_text("# test", encoding="utf-8")
    exe = tmp_path / "install" / "ProjectPet.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert paths.project_root() == bundle
    assert paths.default_pet_dir() == bundle / "assets" / "pet" / "default"
    root, executable, arguments, working_directory, icon = shortcut_launch_spec()
    assert root == bundle
    assert executable == exe.resolve()
    assert arguments == ""
    assert working_directory == exe.parent.resolve()
    assert icon == bundle / "assets" / "pet" / "default" / "pet.ico"


def test_cli_version_exits_before_gui_and_matches_release_metadata() -> None:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    completed = subprocess.run(
        [sys.executable, "-m", "project_pet", "--version"],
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
    output = completed.stdout + completed.stderr
    assert CURRENT_VERSION in output
    assert CURRENT_STAGE in output
    assert "Project Pet" in output


def test_windows_packaging_contract_is_onedir_windowed_and_hash_verified() -> None:
    script = (ROOT / "scripts" / "package.ps1").read_text(encoding="utf-8")
    build_lock = (ROOT / "requirements-build.lock").read_text(encoding="utf-8")
    assert "pyinstaller==6.22.3" in build_lock.lower()
    assert "PyInstaller" in script and "--windowed" in script and "--onedir" not in script
    # PyInstaller 6 的默认布局是 onedir；脚本显式校验 EXE、素材与快捷方式脚本均在输出目录。
    for needle in (
        "ProjectPet.exe",
        "--add-data",
        "assets\\pet\\default",
        "scripts\\create_shortcut.ps1",
        "VERSION.txt",
        "SHA256SUMS.txt",
        "Compress-Archive",
        "Get-FileHash",
        ".sha256",
        "requirements-build.lock",
    ):
        assert needle in script
    assert "Remove-Item -LiteralPath $Root" not in script
