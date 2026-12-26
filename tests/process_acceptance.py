"""一次进程跑完多个进程级验收场景的统一入口。

四个场景分别由 ``tests/smoke_*_app.py`` 的 ``run()`` 实现，各自保留原来的
数据目录隔离、offscreen 环境、进程内超时兜底（qasync 30s / autonomy 25s /
observer 40s / chat 40s）与退出清理；本入口只负责三件事：

1. 按 ``--scenarios`` 的顺序在**同一个进程**里依次执行被选中的场景；
2. 阶段之间为 SQLite 留一份快照，供消费者测试读取“第一阶段结束时”的中间态
   （原来的两次 ``subprocess.run`` 之间由进程退出天然冻结）；
3. 把每个阶段的哨兵打到 stdout，最后把合并后的单一 JSON 输出一次。

用法::

    python -X utf8 tests/process_acceptance.py --scenarios qasync,autonomy
    python -X utf8 tests/process_acceptance.py --json

``--json`` 时 JSON 压成单行作为 stdout 最后一行（消费者测试按该行解析）；
默认带缩进，便于直接阅读。任一场景失败都会让退出码非 0，并在 JSON 顶层带
``failed`` 与错误摘要，其余场景仍会继续执行，便于一次看清全部失败。
"""

from __future__ import annotations

import argparse
import atexit
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCENARIO_ORDER = ("startup", "qasync", "autonomy", "observer", "chat")

LOGGING_FORMAT = "%(levelname)s | %(name)s | %(message)s"


class ScenarioFailure(RuntimeError):
    """场景内某个阶段失败；携带此前已完成阶段的结果，便于合并输出。"""

    def __init__(
        self,
        scenario: str,
        phase: str,
        error: BaseException,
        phases: list[dict[str, Any]],
    ) -> None:
        super().__init__(f"{scenario} 场景的 {phase} 阶段失败：{error}")
        self.scenario = scenario
        self.phase = phase
        self.error = error
        self.phases = phases


def normalise_scenarios(scenarios: str | Iterable[str] | None) -> tuple[str, ...]:
    """把 ``--scenarios`` 的逗号分隔串规整成有序去重的场景名元组。"""

    if scenarios is None:
        return SCENARIO_ORDER
    if isinstance(scenarios, str):
        raw = [item.strip() for item in scenarios.split(",") if item.strip()]
    else:
        raw = [str(item).strip() for item in scenarios if str(item).strip()]
    if not raw:
        return SCENARIO_ORDER
    unknown = [name for name in raw if name not in SCENARIO_ORDER]
    if unknown:
        raise ValueError(
            f"未知场景 {', '.join(unknown)}；可选：{', '.join(SCENARIO_ORDER)}"
        )
    return tuple(dict.fromkeys(raw))


def _snapshot_database(source: Path, destination: Path) -> str | None:
    """用 SQLite 在线备份把某阶段的数据库冻结成快照（WAL 下也安全）。"""

    source = Path(source)
    if not source.is_file():
        return None
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    with closing(sqlite3.connect(str(source))) as source_connection:
        with closing(sqlite3.connect(str(destination))) as destination_connection:
            source_connection.backup(destination_connection)
    return str(destination)


def _phase_payload(
    *,
    name: str,
    checks: dict[str, Any],
    data_dir: Path,
    screenshots: Path | None,
    snapshot: str | None,
    elapsed: float,
) -> dict[str, Any]:
    return {
        "name": name,
        "ok": True,
        "elapsed": round(elapsed, 3),
        "data_dir": str(data_dir),
        "screenshots": None if screenshots is None else str(screenshots),
        "db_snapshot": snapshot,
        "checks": checks,
        "error": None,
    }


def _call_phase(
    *,
    scenario: str,
    phase: str,
    phases: list[dict[str, Any]],
    data_dir: Path,
    runner: Callable[[], dict[str, Any]],
    screenshots: Path | None = None,
    snapshot: Path | None = None,
    sentinel: str | None = None,
) -> dict[str, Any]:
    """执行一个阶段，成功时把结果追加到 ``phases`` 并返回 checks。

    失败时抛 :class:`ScenarioFailure`，里面带着已经完成的阶段，供上层汇总。
    ``sentinel`` 是该场景原来的 stdout 哨兵，成功后照原样打印一行供人直看。
    """

    started = time.perf_counter()
    try:
        checks = runner()
    except BaseException as exc:  # noqa: BLE001 - 任何失败都要变成场景失败
        raise ScenarioFailure(scenario, phase, exc, phases) from exc
    elapsed = time.perf_counter() - started
    if snapshot is None:
        snapshot_path = None
    else:
        snapshot_path = _snapshot_database(Path(data_dir) / "pet.db", snapshot)
    phases.append(
        _phase_payload(
            name=phase,
            checks=dict(checks),
            data_dir=Path(data_dir),
            screenshots=screenshots,
            snapshot=snapshot_path,
            elapsed=elapsed,
        )
    )
    if sentinel is not None:
        print(sentinel)
    return checks


def _run_qasync(work_root: Path, phases: list[dict[str, Any]]) -> None:
    """full → 读库构造期望快照 → 同目录 restored（两次启动相互独立）。"""

    from project_pet.infrastructure.repositories import SQLiteStateStore
    from tests import smoke_qasync_app

    root = work_root / "qasync"
    data_dir = root / "profile"
    _call_phase(
        scenario="qasync",
        phase="full",
        phases=phases,
        data_dir=data_dir,
        snapshot=root / "state-full" / "pet.db",
        sentinel=smoke_qasync_app.SENTINEL,
        runner=lambda: smoke_qasync_app.run(data_dir=data_dir),
    )
    with SQLiteStateStore(data_dir / "pet.db") as store:
        saved = store.load_state()
        position = store.load_window_position()
    if saved is None:
        raise ScenarioFailure(
            "qasync",
            "full",
            RuntimeError("full 阶段没有在数据库里留下宠物状态"),
            phases,
        )
    restore = {
        "activity": saved.activity.value,
        "energy": saved.energy,
        "curiosity": saved.curiosity,
        "position": list(position or (120, 110)),
    }
    _call_phase(
        scenario="qasync",
        phase="restored",
        phases=phases,
        data_dir=data_dir,
        snapshot=root / "state-restored" / "pet.db",
        sentinel=smoke_qasync_app.SENTINEL,
        runner=lambda: smoke_qasync_app.run(data_dir=data_dir, restore=restore),
    )


def _run_autonomy(work_root: Path, phases: list[dict[str, Any]]) -> None:
    """full → 用 full 给出的 expected_restore → 同目录 restored。"""

    from tests import smoke_autonomy_app

    root = work_root / "autonomy"
    data_dir = root / "profile"
    first = _call_phase(
        scenario="autonomy",
        phase="full",
        phases=phases,
        data_dir=data_dir,
        snapshot=root / "state-full" / "pet.db",
        sentinel=smoke_autonomy_app.SENTINEL,
        runner=lambda: smoke_autonomy_app.run(data_dir=data_dir),
    )
    restore = first.get("expected_restore")
    if not isinstance(restore, dict):
        raise ScenarioFailure(
            "autonomy",
            "full",
            RuntimeError("full 阶段没有产出 expected_restore 快照"),
            phases,
        )
    _call_phase(
        scenario="autonomy",
        phase="restored",
        phases=phases,
        data_dir=data_dir,
        snapshot=root / "state-restored" / "pet.db",
        sentinel=smoke_autonomy_app.SENTINEL,
        runner=lambda: smoke_autonomy_app.run(data_dir=data_dir, restore=restore),
    )


def _run_observer(work_root: Path, phases: list[dict[str, Any]]) -> None:
    """菜单打开 / 启动参数自动打开两次独立运行；截图目录各自隔离。"""

    from tests import smoke_observer_app

    root = work_root / "observer"
    for phase, auto_open, suffix in (
        ("menu", False, ""),
        ("startup", True, "-auto"),
    ):
        data_dir = root / f"profile{suffix}"
        screenshots = root / f"shots{suffix}"
        _call_phase(
            scenario="observer",
            phase=phase,
            phases=phases,
            data_dir=data_dir,
            screenshots=screenshots,
            snapshot=root / f"state-{phase}" / "pet.db",
            sentinel=smoke_observer_app.SENTINEL,
            runner=lambda data_dir=data_dir, screenshots=screenshots, auto_open=auto_open: (
                smoke_observer_app.run(
                    data_dir=data_dir,
                    screenshot_dir=screenshots,
                    auto_open=auto_open,
                )
            ),
        )


def _run_chat(work_root: Path, phases: list[dict[str, Any]]) -> None:
    """菜单打开 / 启动参数自动打开两次独立运行；截图目录各自隔离。"""

    from tests import smoke_chat_app

    root = work_root / "chat"
    for phase, auto_open, suffix in (
        ("menu", False, ""),
        ("startup", True, "-auto"),
    ):
        data_dir = root / f"profile{suffix}"
        screenshots = root / f"shots{suffix}"
        _call_phase(
            scenario="chat",
            phase=phase,
            phases=phases,
            data_dir=data_dir,
            screenshots=screenshots,
            snapshot=root / f"state-{phase}" / "pet.db",
            sentinel=smoke_chat_app.SENTINEL,
            runner=lambda data_dir=data_dir, screenshots=screenshots, auto_open=auto_open: (
                smoke_chat_app.run(
                    data_dir=data_dir,
                    screenshot_dir=screenshots,
                    auto_open=auto_open,
                )
            ),
        )


def _log_files(data_dir: Path) -> list[Path]:
    logs = data_dir / "logs"
    return sorted(logs.glob("*.log")) if logs.is_dir() else []


def _log_contains(files: Sequence[Path], marker: str) -> bool:
    for path in files:
        try:
            if marker in path.read_text(encoding="utf-8", errors="replace"):
                return True
        except OSError:
            continue
    return False


def _spawn_real_app(*, data_dir: Path, timeout: float = 45.0) -> dict[str, Any]:
    """用生产入口 ``python -m project_pet`` 真正启动一次，等窗口显示出来再收掉。

    其余场景都走 ``tests/smoke_*_app.py`` 脚手架，绕开了 ``bootstrap.run`` 的装配：
    0.21.0 就因为没人跑这条路径，"构造器参数改名"这类错误一路绿到了用户机器上。
    """

    data_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PROJECT_PET_DATA_DIR"] = str(data_dir)
    env.pop("QT_QPA_PLATFORM", None)  # 用真实平台插件，offscreen 看不出装配问题
    marker = "宠物窗口已显示"
    started = time.perf_counter()
    process = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "project_pet"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    deadline = started + timeout
    seen = False
    try:
        while time.perf_counter() < deadline:
            if process.poll() is not None:
                break
            if _log_contains(_log_files(data_dir), marker):
                seen = True
                break
            time.sleep(0.25)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        output = process.stdout.read() if process.stdout is not None else ""
        if process.stdout is not None:
            process.stdout.close()
    elapsed = round(time.perf_counter() - started, 3)
    tail = (output or "")[-4000:]
    if "Traceback" in tail:
        raise RuntimeError(f"生产入口启动就抛异常：\n{tail}")
    if not seen:
        raise RuntimeError(
            f"{timeout}s 内没有看到「{marker}」（退出码 {process.returncode}）；输出尾部：\n{tail}"
        )
    return {
        "window_shown": True,
        "elapsed_seconds": elapsed,
        "output_tail": tail[-400:],
    }


def _run_startup(work_root: Path, phases: list[dict[str, Any]]) -> None:
    """只跑生产入口：真实 ``python -m project_pet`` 能起来、能显示窗口。"""

    root = work_root / "startup"
    data_dir = root / "profile"
    _call_phase(
        scenario="startup",
        phase="boot",
        phases=phases,
        data_dir=data_dir,
        runner=lambda: _spawn_real_app(data_dir=data_dir),
    )


_SCENARIO_RUNNERS: dict[str, Callable[[Path, list[dict[str, Any]]], None]] = {
    "startup": _run_startup,
    "qasync": _run_qasync,
    "autonomy": _run_autonomy,
    "observer": _run_observer,
    "chat": _run_chat,
}


def _failed_phase(scenario: str, phase: str, error: BaseException) -> dict[str, Any]:
    return {
        "name": phase,
        "ok": False,
        "elapsed": None,
        "data_dir": None,
        "screenshots": None,
        "db_snapshot": None,
        "checks": {},
        "error": f"{type(error).__name__}: {error}",
    }


def _error_summary(scenario: str, phase: str, error: BaseException) -> str:
    text = f"{scenario}.{phase}: {type(error).__name__}: {error}"
    return text[:2000]


def _execute_scenario(scenario: str, work_root: Path) -> dict[str, Any]:
    """执行一个场景的全部阶段，返回它在合并 JSON 里的条目。"""

    started = time.perf_counter()
    phases: list[dict[str, Any]] = []
    try:
        _SCENARIO_RUNNERS[scenario](work_root, phases)
    except ScenarioFailure as failure:
        traceback.print_exception(
            type(failure.error), failure.error, failure.error.__traceback__
        )
        phases = failure.phases + [
            _failed_phase(scenario, failure.phase, failure.error)
        ]
        return {
            "ok": False,
            "elapsed": round(time.perf_counter() - started, 3),
            "phases": phases,
            "error": _error_summary(scenario, failure.phase, failure.error),
        }
    except BaseException as exc:  # noqa: BLE001 - 汇总而非中断整个套件
        traceback.print_exc()
        phases.append(_failed_phase(scenario, "setup", exc))
        return {
            "ok": False,
            "elapsed": round(time.perf_counter() - started, 3),
            "phases": phases,
            "error": _error_summary(scenario, "setup", exc),
        }
    return {
        "ok": True,
        "elapsed": round(time.perf_counter() - started, 3),
        "phases": phases,
        "error": None,
    }


def run_scenarios(
    scenarios: str | Iterable[str] | None = None,
    *,
    work_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """在**当前进程**里依次执行场景，返回合并结果（不打印 JSON）。"""

    names = normalise_scenarios(scenarios)
    root = Path(work_root) if work_root is not None else Path(
        tempfile.mkdtemp(prefix="pet-acceptance-")
    )
    root.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    results: dict[str, Any] = {}
    failed: str | None = None
    error: str | None = None
    for name in names:
        scenario = _execute_scenario(name, root)
        results[name] = scenario
        if not scenario["ok"] and failed is None:
            failed = name
            error = scenario["error"]
    return {
        "ok": failed is None,
        "scenarios": results,
        "elapsed": round(time.perf_counter() - started, 3),
        "work_root": str(root),
        "failed": failed,
        "error": error,
    }


def _extract_payload(stdout: str) -> dict[str, Any]:
    """从入口 stdout 里取出最后一行合并 JSON。"""

    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{"):
            payload = json.loads(stripped)
            if isinstance(payload, dict):
                return payload
    raise AssertionError(f"入口没有输出合并 JSON\n--- stdout ---\n{stdout}")


_CACHE: dict[tuple[str, ...], dict[str, Any]] = {}


def acceptance_payload(
    scenarios: str | Iterable[str] | None = None,
    *,
    timeout: float = 240.0,
) -> dict[str, Any]:
    """跑一次统一入口并缓存合并结果，供消费者测试共享同一个进程。

    缓存按场景集合做键：同一 pytest 进程里多个测试文件请求同一集合时只启动
    一次子进程，返回的合并 JSON、入口 stdout/stderr 都原样带出（stderr 仍有
    日志，供“不泄漏密钥”之类断言使用）。
    """

    names = normalise_scenarios(scenarios)
    cached = _CACHE.get(names)
    if cached is not None:
        return cached
    work_root = Path(tempfile.mkdtemp(prefix="pet-acceptance-"))
    atexit.register(shutil.rmtree, work_root, True)
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = env.get("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(Path(__file__).resolve()),
            "--scenarios",
            ",".join(names),
            "--json",
            "--work-dir",
            str(work_root),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    payload = _extract_payload(completed.stdout)
    payload["returncode"] = completed.returncode
    payload["stdout"] = completed.stdout
    payload["stderr"] = completed.stderr
    _CACHE[names] = payload
    return payload


def scenario_result(name: str) -> dict[str, Any]:
    """取出某个场景的合并结果；该场景失败时抛 ``AssertionError`` 汇总原因。"""

    if name not in SCENARIO_ORDER:
        raise ValueError(f"未知场景 {name}")
    payload = acceptance_payload()
    scenario = payload["scenarios"].get(name)
    if scenario is None:
        raise AssertionError(
            f"统一入口没有执行 {name} 场景；stderr 末尾：\n{payload['stderr'][-4000:]}"
        )
    if not scenario["ok"]:
        raise AssertionError(
            f"{name} 场景失败：{scenario['error']}\n"
            f"--- stdout ---\n{payload['stdout']}\n"
            f"--- stderr ---\n{payload['stderr']}"
        )
    return scenario


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format=LOGGING_FORMAT, stream=sys.stderr)
    parser = argparse.ArgumentParser(description="一次进程跑完多个进程级验收场景")
    parser.add_argument(
        "--scenarios",
        default=",".join(SCENARIO_ORDER),
        help=f"逗号分隔的场景集合，可选：{','.join(SCENARIO_ORDER)}",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="把合并 JSON 压成单行（消费者测试按最后一行解析）",
    )
    parser.add_argument("--work-dir", default=None, help="数据目录根，缺省用临时目录")
    args = parser.parse_args(argv)
    try:
        names = normalise_scenarios(args.scenarios)
    except ValueError as exc:
        parser.error(str(exc))
        raise AssertionError("unreachable") from exc

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    merged = run_scenarios(names, work_root=args.work_dir)
    if merged["failed"] is not None:
        print(
            f"ACCEPTANCE_FAILED: {merged['failed']} 场景失败 | {merged['error']}",
            file=sys.stderr,
        )
    print(json.dumps(merged, ensure_ascii=False, indent=None if args.json else 2))
    return 0 if merged["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
