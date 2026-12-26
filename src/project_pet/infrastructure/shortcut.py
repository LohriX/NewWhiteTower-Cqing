"""Windows 桌面快捷方式：指向项目虚拟环境的 pythonw，无控制台启动桌宠。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from project_pet.infrastructure.paths import default_pet_dir, project_root

DEFAULT_SHORTCUT_NAME = "Project Pet.lnk"


def shortcut_launch_spec() -> tuple[Path, str, Path, Path, Path]:
    """返回 (根目录, 目标可执行文件, 参数, 工作目录, 图标)；兼容源码与冻结包。"""

    root = project_root()
    script = root / "scripts" / "create_shortcut.ps1"
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        return root, executable, "", executable.parent, default_pet_dir() / "pet.ico"
    executable = root / ".venv" / "Scripts" / "pythonw.exe"
    if not executable.is_file():
        executable = root / ".venv" / "Scripts" / "python.exe"
    return root, executable, "-m project_pet", root, root / "assets" / "pet" / "default" / "pet.ico"


def create_desktop_shortcut(
    *, shortcut_dir: Path | str | None = None, name: str = DEFAULT_SHORTCUT_NAME
) -> Path:
    """在桌面（或指定目录）创建/覆盖快捷方式；可重复执行。目前仅支持 Windows。"""

    if os.name != "nt":
        raise RuntimeError("桌面快捷方式目前仅支持 Windows")
    root, executable, arguments, working_directory, icon = shortcut_launch_spec()
    script = root / "scripts" / "create_shortcut.ps1"
    if not script.is_file():
        raise RuntimeError("找不到快捷方式创建脚本")
    if not name.lower().endswith(".lnk") or Path(name).name != name:
        raise ValueError("快捷方式名称必须是不含路径的 .lnk 文件名")
    command = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-Root",
        str(root),
        "-Name",
        name,
        "-Executable",
        str(executable),
        "-Arguments",
        arguments,
        "-WorkingDirectory",
        str(working_directory),
        "-IconPath",
        str(icon),
    ]
    if shortcut_dir is not None:
        command.extend(["-ShortcutDirectory", str(Path(shortcut_dir).resolve())])
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("启动快捷方式创建脚本失败") from exc
    if completed.returncode != 0:
        raise RuntimeError("创建桌面快捷方式失败，请检查项目虚拟环境是否完整")
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("快捷方式创建脚本没有返回路径")
    path = Path(lines[-1])
    if not path.is_file():
        raise RuntimeError("快捷方式创建后未找到文件")
    return path
