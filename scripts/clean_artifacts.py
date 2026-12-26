"""清理可再生成的缓存与本地开发日志，报告真正的体积大头。

用法：

    python scripts/clean_artifacts.py            # 只报告，不动文件（默认）
    python scripts/clean_artifacts.py --apply    # 删缓存，并把根目录 *.log 收进 build/logs

刻意不碰 ``build/backups/``、``dist/`` 与正式数据库：这些是用户数据或发布产物，
需要人自己确认后再处理；脚本只打印它们的体积，方便判断要不要清。
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _human(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _cache_targets() -> list[Path]:
    targets = [path for path in ROOT.rglob("__pycache__") if path.is_dir()]
    targets.append(ROOT / ".pytest_cache")
    targets.extend(ROOT.glob("*.egg-info"))
    targets.extend((ROOT / "src").glob("*.egg-info"))
    return sorted({path for path in targets if path.exists()})


def _dev_logs() -> list[Path]:
    return sorted(path for path in ROOT.glob("*.log") if path.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description="清理可再生成的缓存与开发日志")
    parser.add_argument("--apply", action="store_true", help="真的删除/移动；默认只报告")
    args = parser.parse_args()

    caches = _cache_targets()
    logs = _dev_logs()
    cache_bytes = sum(_size(path) for path in caches)
    log_bytes = sum(path.stat().st_size for path in logs)

    print(f"缓存目录 {len(caches)} 个，共 {_human(cache_bytes)}")
    print(f"根目录开发日志 {len(logs)} 个，共 {_human(log_bytes)}")
    for name in ("build", "dist", ".venv"):
        path = ROOT / name
        if path.exists():
            print(f"{name}/: {_human(_size(path))}（脚本不自动清，需要时手动确认）")

    if not args.apply:
        print("\n只报告；确认后加 --apply 执行。")
        return 0

    removed = 0
    for path in caches:
        try:
            shutil.rmtree(path)
            removed += 1
        except OSError as exc:
            print(f"跳过 {path}：{exc}")
    moved = 0
    if logs:
        destination = ROOT / "build" / "logs"
        destination.mkdir(parents=True, exist_ok=True)
        for path in logs:
            try:
                shutil.move(str(path), destination / path.name)
                moved += 1
            except OSError as exc:
                print(f"跳过 {path}：{exc}")
    print(f"\n已删除缓存目录 {removed} 个，移动日志 {moved} 个到 build/logs/。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
