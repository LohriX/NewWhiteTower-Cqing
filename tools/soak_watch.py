"""只读观测一个 Project Pet 进程，产出长稳验收证据（不启动、不终止、不控制系统键鼠）。

示例（先由验收者以隔离数据目录启动实例，并把其 PID 传入）：

    .venv\\Scripts\\python.exe -X utf8 tools\\soak_watch.py --pid 1234 ^
        --log build\\onscreen-check\\soak\\data\\logs\\project-pet.log ^
        --output build\\onscreen-check\\soak-report --duration-seconds 86400

省略 ``--duration-seconds`` 时观测到目标进程退出。工具只按 PID 读取进程资源、
退出码与指定 UTF-8 日志，不读取正式配置、不访问网络、不注入输入。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from project_pet.infrastructure.process_metrics import (  # noqa: E402
    process_is_alive,
    sample_process_metrics,
)

_HEARTBEAT = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \| INFO \| "
    r"project_pet\.application\.runtime \| 异步心跳 #(?P<count>\d+)"
)
_RESOURCE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \| INFO \| "
    r"project_pet\.application\.runtime \| 运行资源 #(?P<count>\d+)"
    r"（PID (?P<pid>\d+)，工作集 (?P<working>[\d.]+) MiB，"
    r"私有 (?P<private>[\d.]+) MiB，句柄 (?P<handles>\d+)，"
    r"累计 CPU (?P<cpu>[\d.]+) 秒）"
)
_STARTUP = re.compile(r"\| project_pet\.application\.runtime \| Project Pet 阶段 .+ 启动[：:]")
_CLEAN_EXIT = "Project Pet 已干净退出"


def parse_timestamp(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def find_lifecycle_offset(data: bytes) -> int:
    """返回最后一个 Project Pet 启动行的字节偏移；不存在时返回 0。"""

    offset = 0
    result = 0
    for raw in data.splitlines(keepends=True):
        line = raw.decode("utf-8", errors="replace")
        if _STARTUP.search(line):
            result = offset
        offset += len(raw)
    return result


@dataclass
class LogSummary:
    """按实例启动边界增量解析日志的汇总状态。"""

    lines_seen: int = 0
    started: bool = False
    clean_exit_observed: bool = False
    heartbeats: list[int] = field(default_factory=list)
    heartbeat_times: list[datetime] = field(default_factory=list)
    resources: list[dict[str, object]] = field(default_factory=list)
    error_lines: int = 0
    warning_lines: int = 0
    error_examples: list[str] = field(default_factory=list)

    def feed(self, lines: Iterable[str]) -> None:
        for raw in lines:
            line = raw.rstrip("\r\n")
            self.lines_seen += 1
            if _STARTUP.search(line):
                self.started = True
            if _CLEAN_EXIT in line:
                self.clean_exit_observed = True
            if " | ERROR | " in line or "Traceback" in line:
                self.error_lines += 1
                if len(self.error_examples) < 5:
                    self.error_examples.append(line[:240])
            elif " | WARNING | " in line:
                self.warning_lines += 1
            match = _HEARTBEAT.match(line)
            if match:
                self.heartbeats.append(int(match.group("count")))
                timestamp = parse_timestamp(match.group("ts"))
                if timestamp is not None:
                    self.heartbeat_times.append(timestamp)
            resource = _RESOURCE.match(line)
            if resource:
                timestamp = parse_timestamp(resource.group("ts"))
                self.resources.append(
                    {
                        "timestamp": timestamp.isoformat(timespec="seconds")
                        if timestamp is not None
                        else None,
                        "count": int(resource.group("count")),
                        "pid": int(resource.group("pid")),
                        "working_set_mib": float(resource.group("working")),
                        "private_mib": float(resource.group("private")),
                        "handles": int(resource.group("handles")),
                        "cpu_seconds": float(resource.group("cpu")),
                    }
                )

    def to_dict(self, *, now: datetime | None = None) -> dict[str, object]:
        gaps = [
            (later - earlier).total_seconds()
            for earlier, later in zip(self.heartbeat_times, self.heartbeat_times[1:])
        ]
        current = now or datetime.now()
        since_last = (
            round(max(0.0, (current - self.heartbeat_times[-1]).total_seconds()), 3)
            if self.heartbeat_times
            else None
        )
        return {
            "lines_seen_since_startup": self.lines_seen,
            "lifecycle_started": self.started,
            "clean_exit_observed": self.clean_exit_observed,
            "heartbeat_log_lines": len(self.heartbeats),
            "first_heartbeat": self.heartbeats[0] if self.heartbeats else None,
            "last_heartbeat": self.heartbeats[-1] if self.heartbeats else None,
            "max_heartbeat_log_gap_seconds": round(max(gaps), 3) if gaps else None,
            "seconds_since_last_heartbeat_log": since_last,
            "runtime_resource_log_lines": len(self.resources),
            "first_runtime_resource": self.resources[0] if self.resources else None,
            "last_runtime_resource": self.resources[-1] if self.resources else None,
            "max_runtime_working_set_mib": round(
                max((float(item["working_set_mib"]) for item in self.resources), default=0.0), 3
            ),
            "error_lines": self.error_lines,
            "warning_lines": self.warning_lines,
            "error_examples": self.error_examples,
        }


class LifecycleLogReader:
    """只增量读取当前实例日志，避免把上一次运行的心跳混入。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._position = 0
        self._pending = b""
        if path.is_file():
            data = path.read_bytes()
            self._position = find_lifecycle_offset(data)

    def read_new_lines(self) -> list[str]:
        if not self.path.is_file():
            return []
        size = self.path.stat().st_size
        if size < self._position:
            # 日志被截断/替换：从头开始，不沿用旧位置。
            self._position = 0
            self._pending = b""
        if size == self._position:
            return []
        with self.path.open("rb") as handle:
            handle.seek(self._position)
            chunk = handle.read(size - self._position)
        self._position += len(chunk)
        data = self._pending + chunk
        raw_lines = data.splitlines(keepends=True)
        if raw_lines and not raw_lines[-1].endswith(b"\n"):
            self._pending = raw_lines.pop()
        else:
            self._pending = b""
        return [line.rstrip(b"\r\n").decode("utf-8", errors="replace") for line in raw_lines]


def summarize_samples(samples: list[dict[str, object]]) -> dict[str, object]:
    if not samples:
        return {"count": 0}
    first = samples[0]
    last = samples[-1]
    return {
        "count": len(samples),
        "first": first,
        "last": last,
        "peak_working_set_mib": round(
            max(float(item["working_set_mib"]) for item in samples), 3
        ),
        "peak_private_mib": round(
            max(float(item["private_mib"]) for item in samples), 3
        ),
        "peak_handles": max(int(item["handles"]) for item in samples),
        "working_set_growth_mib": round(
            float(last["working_set_mib"]) - float(first["working_set_mib"]), 3
        ),
        "private_growth_mib": round(
            float(last["private_mib"]) - float(first["private_mib"]), 3
        ),
        "handle_growth": int(last["handles"]) - int(first["handles"]),
        "sampled_cpu_seconds": round(
            float(last["cpu_seconds"]) - float(first["cpu_seconds"]), 3
        ),
    }


def render_markdown(report: dict[str, object]) -> str:
    log = report["log"]  # type: ignore[assignment]
    external = report["external_process_samples"]  # type: ignore[assignment]
    lines = [
        "# Project Pet 长稳观测摘要",
        "",
        f"- 标签：`{report['label']}`",
        f"- 目标 PID：`{report['pid']}`",
        f"- 观测开始：{report['started_at_local']}；结束：{report['ended_at_local']}",
        f"- 请求窗口：{report['requested_duration_seconds']} 秒；实际观测：{report['observed_seconds']} 秒",
        f"- 开始/结束时进程存活：{report['alive_at_start']} / {report['alive_at_end']}",
        f"- 观测停止原因：`{report['stop_reason']}`；判定：`{report['harness_result']}`",
        f"- 日志实例：`{report['log_path']}`",
        "",
        "## 外部只读进程采样",
        "",
        f"- 样本数：{external['count']}",
    ]
    if external.get("count", 0):
        lines.extend(
            [
                f"- 工作集：初始 {external['first']['working_set_mib']} MiB，末次 {external['last']['working_set_mib']} MiB，峰值 {external['peak_working_set_mib']} MiB，净变化 {external['working_set_growth_mib']:+.3f} MiB",
                f"- 私有内存：峰值 {external['peak_private_mib']} MiB，净变化 {external['private_growth_mib']:+.3f} MiB",
                f"- 句柄：初始 {external['first']['handles']}，末次 {external['last']['handles']}，峰值 {external['peak_handles']}，净变化 {external['handle_growth']:+d}",
                f"- 采样区间累计 CPU：{external['sampled_cpu_seconds']} 秒",
            ]
        )
    lines.extend(
        [
            "",
            "## 应用日志（自最近一次启动行起）",
            "",
            f"- 读取行数：{log['lines_seen_since_startup']}；已见启动行：{log['lifecycle_started']}；已见干净退出：{log['clean_exit_observed']}",
            f"- 心跳日志行：{log['heartbeat_log_lines']}（首个 #{log['first_heartbeat']}，末个 #{log['last_heartbeat']}）；相邻心跳日志最大间隔：{log['max_heartbeat_log_gap_seconds']} 秒；末次心跳距结束：{log['seconds_since_last_heartbeat_log']} 秒",
            f"- 运行时资源日志行：{log['runtime_resource_log_lines']}；日志自报工作集峰值：{log['max_runtime_working_set_mib']} MiB",
            f"- ERROR/Traceback 行：{log['error_lines']}；WARNING 行：{log['warning_lines']}",
            "",
            "## 判定边界",
            "",
            "本摘要只证明指定 PID 在观测窗口内的存活与采样结果；`alive_at_window_end` 不等于持续运行目标已验收，也不等于正常退出。"
            "强制终止或仅观测短时窗口不得宣称为 24 小时长稳；真实物理多屏/混合 DPI 必须另由人工矩阵验收。",
            "",
        ]
    )
    if log["error_examples"]:
        lines.append("错误样例（截断）：")
        lines.extend(f"- `{example}`" for example in log["error_examples"])
        lines.append("")
    return "\n".join(lines)


def _positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("必须大于 0")
    return value


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("必须大于 0")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="只读观测 Project Pet 进程并输出长稳摘要")
    parser.add_argument("--pid", required=True, type=_positive_int, help="待观测的本机进程 PID")
    parser.add_argument("--log", required=True, type=Path, help="该实例独占的 UTF-8 project-pet.log")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="摘要输出目录（默认 build/onscreen-check/soak-observations/<时间>）",
    )
    parser.add_argument("--duration-seconds", type=_positive_float, default=None, help="观测窗口；省略则直到进程退出")
    parser.add_argument("--interval-seconds", type=_positive_float, default=30.0, help="采样间隔，最小 0.05")
    parser.add_argument("--label", default="soak", help="写进摘要的标签")
    args = parser.parse_args(argv)
    if args.interval_seconds < 0.05:
        parser.error("--interval-seconds 不能小于 0.05")
    if args.output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        args.output = ROOT / "build" / "onscreen-check" / "soak-observations" / stamp
    return args


def watch(args: argparse.Namespace) -> int:
    pid: int = args.pid
    log_path: Path = args.log.resolve()
    output: Path = args.output.resolve()
    duration: float | None = args.duration_seconds
    interval: float = args.interval_seconds
    started_wall = datetime.now().astimezone()
    started = time.monotonic()
    alive_at_start = process_is_alive(pid)
    if not alive_at_start:
        print(f"PID {pid} 不存在或已退出，未开始观测", file=sys.stderr)
        return 2
    reader = LifecycleLogReader(log_path)
    log_summary = LogSummary()
    log_summary.feed(reader.read_new_lines())
    samples: list[dict[str, object]] = []

    def take_sample() -> None:
        metrics = sample_process_metrics(pid)
        if metrics is None:
            return
        samples.append(
            {
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "working_set_mib": round(metrics.working_set_mib, 3),
                "private_mib": round(metrics.private_mib, 3),
                "handles": metrics.handles,
                "cpu_seconds": metrics.cpu_seconds,
            }
        )

    take_sample()
    stop_reason = "duration_elapsed" if duration is not None else "process_exited"
    try:
        while True:
            elapsed = time.monotonic() - started
            log_summary.feed(reader.read_new_lines())
            alive = process_is_alive(pid)
            if duration is not None and elapsed >= duration:
                stop_reason = "duration_elapsed"
                break
            if not alive:
                stop_reason = "process_exited"
                break
            remaining = (duration - elapsed) if duration is not None else interval
            time.sleep(min(interval, max(0.01, remaining)))
            take_sample()
    except KeyboardInterrupt:
        stop_reason = "interrupted"
    finally:
        log_summary.feed(reader.read_new_lines())
        alive_at_end = process_is_alive(pid)
        ended_wall = datetime.now().astimezone()
        observed = round(time.monotonic() - started, 3)
        if stop_reason == "interrupted":
            result = "interrupted"
            exit_code = 130
        elif alive_at_end:
            result = "alive_at_window_end"
            exit_code = 0
        elif log_summary.clean_exit_observed:
            result = "exited_cleanly"
            exit_code = 0
        else:
            result = "exited_without_clean_exit"
            exit_code = 3
        report: dict[str, object] = {
            "schema_version": 1,
            "label": args.label,
            "pid": pid,
            "log_path": str(log_path),
            "started_at_local": started_wall.isoformat(timespec="seconds"),
            "ended_at_local": ended_wall.isoformat(timespec="seconds"),
            "requested_duration_seconds": duration,
            "observed_seconds": observed,
            "interval_seconds": interval,
            "alive_at_start": alive_at_start,
            "alive_at_end": alive_at_end,
            "stop_reason": stop_reason,
            "harness_result": result,
            "log": log_summary.to_dict(now=ended_wall.replace(tzinfo=None)),
            "external_process_samples": summarize_samples(samples),
            "samples": samples,
        }
        output.mkdir(parents=True, exist_ok=True)
        json_path = output / "soak-report.json"
        md_path = output / "soak-report.md"
        json_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        md_path.write_text(render_markdown(report), encoding="utf-8")
        print(f"SOAK_RESULT={result}")
        print(f"PID={pid} OBSERVED_SECONDS={observed} SAMPLES={len(samples)}")
        print(f"HEARTBEAT_LOGS={len(log_summary.heartbeats)} LAST_HEARTBEAT={log_summary.heartbeats[-1] if log_summary.heartbeats else None}")
        print(f"ERROR_LINES={log_summary.error_lines} WARNING_LINES={log_summary.warning_lines}")
        print(f"JSON={json_path}")
        print(f"MARKDOWN={md_path}")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return watch(parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
