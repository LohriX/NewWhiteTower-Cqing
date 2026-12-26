"""只读的进程资源采样，供长时间运行观测使用。

不引入 psutil 等新依赖；Windows 上用标准库 ``ctypes`` 读取当前进程或具有
查询权限的本机进程。其他平台或采样失败时返回 ``None``，不得影响心跳。
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass

_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010
_STILL_ACTIVE = 259


@dataclass(frozen=True)
class ProcessMetrics:
    """一个进程在采样时刻的资源快照；大小为字节，CPU 为累计秒。"""

    process_id: int
    working_set_bytes: int
    peak_working_set_bytes: int
    private_bytes: int
    handles: int
    cpu_seconds: float

    @property
    def working_set_mib(self) -> float:
        return self.working_set_bytes / (1024 * 1024)

    @property
    def private_mib(self) -> float:
        return self.private_bytes / (1024 * 1024)

    def summary(self) -> str:
        return (
            f"PID {self.process_id}，工作集 {self.working_set_mib:.1f} MiB，"
            f"私有 {self.private_mib:.1f} MiB，句柄 {self.handles}，"
            f"累计 CPU {self.cpu_seconds:.1f} 秒"
        )


def _filetime_seconds(low: int, high: int) -> float:
    return ((high << 32) | low) / 10_000_000.0


def sample_process_metrics(pid: int | None = None) -> ProcessMetrics | None:
    """采样指定 PID（省略则当前进程）；不可用/无权限/失败时返回 ``None``。"""

    if sys.platform != "win32":
        return None
    if pid is not None and (
        isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0
    ):
        return None
    try:
        from ctypes import wintypes

        class _ProcessMemoryCountersEx(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        get_memory_info = psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_ProcessMemoryCountersEx),
            wintypes.DWORD,
        ]
        get_memory_info.restype = wintypes.BOOL
        get_times = kernel32.GetProcessTimes
        get_times.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        get_times.restype = wintypes.BOOL
        get_handle_count = kernel32.GetProcessHandleCount
        get_handle_count.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_handle_count.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE

        owns_handle = pid is not None
        if owns_handle:
            handle = open_process(
                _PROCESS_QUERY_INFORMATION | _PROCESS_VM_READ, False, pid
            )
            if not handle:
                handle = open_process(
                    _PROCESS_QUERY_LIMITED_INFORMATION, False, pid
                )
        else:
            handle = kernel32.GetCurrentProcess()
        if not handle:
            return None
        try:
            counters = _ProcessMemoryCountersEx()
            counters.cb = ctypes.sizeof(counters)
            if not get_memory_info(handle, ctypes.byref(counters), counters.cb):
                return None
            creation = wintypes.FILETIME()
            exit_time = wintypes.FILETIME()
            kernel_time = wintypes.FILETIME()
            user_time = wintypes.FILETIME()
            if not get_times(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_time),
                ctypes.byref(kernel_time),
                ctypes.byref(user_time),
            ):
                return None
            handles = wintypes.DWORD()
            if not get_handle_count(handle, ctypes.byref(handles)):
                return None
            return ProcessMetrics(
                process_id=os.getpid() if pid is None else pid,
                working_set_bytes=int(counters.WorkingSetSize),
                peak_working_set_bytes=int(counters.PeakWorkingSetSize),
                private_bytes=int(counters.PrivateUsage),
                handles=int(handles.value),
                cpu_seconds=round(
                    _filetime_seconds(kernel_time.dwLowDateTime, kernel_time.dwHighDateTime)
                    + _filetime_seconds(user_time.dwLowDateTime, user_time.dwHighDateTime),
                    3,
                ),
            )
        finally:
            if owns_handle:
                close_handle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def process_is_alive(pid: int) -> bool:
    """只查询退出码，不发送信号；PID 无效或已退出时返回 ``False``。"""

    if sys.platform != "win32" or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_exit_code.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        handle = open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            close_handle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return False
