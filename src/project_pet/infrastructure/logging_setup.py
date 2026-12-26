"""控制台与 UTF-8 文件日志。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from project_pet.infrastructure.paths import log_dir

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"


def configure_logging(*, debug: bool = False) -> Path | None:
    """配置日志并返回日志文件路径；文件无法写入时仍保留控制台日志。"""

    level = logging.DEBUG if debug else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    log_file: Path | None = None
    try:
        target_dir = log_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        log_file = target_dir / "project-pet.log"
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    except OSError:
        # 这里不能依赖尚未配置的 logger 输出错误，因此保留控制台处理器即可。
        log_file = None
    logging.basicConfig(
        level=level,
        format=LOG_FORMAT,
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
        force=True,
    )
    if log_file is None:
        logging.getLogger(__name__).warning("日志文件不可写，仅输出到控制台")
    return log_file

