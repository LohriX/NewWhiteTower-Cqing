"""项目与用户数据路径。"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    """返回资源根目录：源码运行时是仓库根，PyInstaller 冻结包时是解包资源目录。

    用户数据始终另存于 ``user_data_dir()``，不会写进安装目录。
    """

    if getattr(sys, "frozen", False):
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            return Path(bundle_dir)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def default_pet_dir() -> Path:
    return project_root() / "assets" / "pet" / "default"




def user_data_dir() -> Path:
    """用户数据与代码分开存放，后续的记忆数据库也放在这里。"""

    override = os.environ.get("PROJECT_PET_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "ProjectPet"
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home) / "project-pet"
    return Path.home() / ".local" / "share" / "project-pet"


def log_dir() -> Path:
    return user_data_dir() / "logs"
