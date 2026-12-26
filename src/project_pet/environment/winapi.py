"""Windows 只读窗口 API 的最小封装。

这里是整个项目**唯一**直接调用 ``user32``/``kernel32`` 的地方，上层
（``presence``、``screen``、``activity``）只消费本模块的函数。

约定：

- 只读：只取前台窗口句柄、类名、所属进程的可执行文件名、窗口标题、窗口矩形
  与系统空闲秒数；不发送任何输入、不修改任何窗口、不读写用户文件；
- 所有函数失败都返回 ``None``，不抛异常、不打印日志、不阻塞调用方；
- 非 Windows 平台（或缺少 ``ctypes.WinDLL``）一律返回 ``None``，让上层自然降级。

``window_title`` 是唯一会读取窗口标题的入口，调用方必须自己保证它符合
``project_pet.environment.activity`` 里声明的隐私边界。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import PureWindowsPath

MAX_CLASS_NAME = 256
MAX_IMAGE_PATH = 1024
MAX_TITLE = 512

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MIN_RECT_WIDTH = 80
_MIN_RECT_HEIGHT = 60

# 延迟加载的 DLL 句柄与已配置好签名/返回类型的函数对象；进程内只配置一次。
_user32: object | None = None
_kernel32: object | None = None
_functions: dict[str, object] = {}


def available() -> bool:
    """当前平台是否支持本模块的只读调用。"""

    return sys.platform == "win32" and hasattr(ctypes, "WinDLL")


def _load() -> tuple[object, object] | None:
    """加载并缓存 user32/kernel32；失败返回 ``None``。"""

    global _user32, _kernel32
    if _user32 is not None and _kernel32 is not None:
        return _user32, _kernel32
    try:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except Exception:  # noqa: BLE001 - 加载失败只允许静默降级
        _user32 = None
        _kernel32 = None
        return None
    return _user32, _kernel32


def _function(key: str, configure) -> object | None:
    """按需取一个已配置好签名的函数，并缓存；失败返回 ``None``。"""

    cached = _functions.get(key)
    if cached is not None:
        return cached
    loaded = _load()
    if loaded is None:
        return None
    try:
        function = configure(*loaded)
    except Exception:  # noqa: BLE001 - 属性缺失同样属于"不可用"
        return None
    if function is None:
        return None
    _functions[key] = function
    return function


def _configure_user32(user32, kernel32, name: str, argtypes, restype):
    function = getattr(user32, name)
    function.argtypes = argtypes
    function.restype = restype
    return function


def _configure_kernel32(user32, kernel32, name: str, argtypes, restype):
    function = getattr(kernel32, name)
    function.argtypes = argtypes
    function.restype = restype
    return function


def _user32_function(name: str, argtypes, restype):
    return _function(
        f"user32::{name}",
        lambda user32, kernel32: _configure_user32(
            user32, kernel32, name, argtypes, restype
        ),
    )


def _kernel32_function(name: str, argtypes, restype):
    return _function(
        f"kernel32::{name}",
        lambda user32, kernel32: _configure_kernel32(
            user32, kernel32, name, argtypes, restype
        ),
    )


def normalize_process_stem(value: str | None) -> str:
    """把进程名规整为小写、去目录、去 ``.exe`` 的形式；非法输入返回空串。"""

    if not isinstance(value, str):
        return ""
    name = value.strip()
    if not name:
        return ""
    name = PureWindowsPath(name).name or name
    name = name.strip()
    if name.lower().endswith(".exe"):
        name = name[:-4].strip()
    return name.lower()


def idle_seconds() -> float | None:
    """系统空闲秒数（距最后一次键鼠输入）；不可用返回 ``None``。"""

    if not available():
        return None
    try:
        from ctypes import wintypes

        class _LastInputInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("dwTime", wintypes.DWORD),
            ]

        get_last_input_info = _user32_function(
            "GetLastInputInfo",
            [ctypes.POINTER(_LastInputInfo)],
            wintypes.BOOL,
        )
        get_tick_count = _kernel32_function("GetTickCount64", [], ctypes.c_ulonglong)
        if get_last_input_info is None or get_tick_count is None:
            return None
        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(info)
        if not get_last_input_info(ctypes.byref(info)):  # type: ignore[operator]
            return None
        elapsed_ms = (int(get_tick_count()) - int(info.dwTime)) & 0xFFFFFFFF  # type: ignore[operator]
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None


def foreground_window() -> int | None:
    """前台窗口句柄；没有前台窗口时返回 ``None``。"""

    if not available():
        return None
    try:
        from ctypes import wintypes

        get_foreground_window = _user32_function(
            "GetForegroundWindow", [], wintypes.HWND
        )
        if get_foreground_window is None:
            return None
        return int(get_foreground_window() or 0) or None  # type: ignore[operator]
    except Exception:  # noqa: BLE001
        return None


def window_class(hwnd: int) -> str | None:
    """窗口类名；失败返回 ``None``。"""

    if not available():
        return None
    try:
        from ctypes import wintypes

        get_class_name_w = _user32_function(
            "GetClassNameW",
            [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int],
            ctypes.c_int,
        )
        if get_class_name_w is None:
            return None
        buffer = ctypes.create_unicode_buffer(MAX_CLASS_NAME)
        if get_class_name_w(int(hwnd), buffer, MAX_CLASS_NAME) <= 0:  # type: ignore[operator]
            return None
        return buffer.value or None
    except Exception:  # noqa: BLE001
        return None


def window_title(hwnd: int) -> str | None:
    """窗口标题；失败或为空返回 ``None``。

    这是本模块**唯一**读取窗口标题的入口；结果只应交给
    ``environment.activity`` 做一次性分类，不落盘、不进日志。
    """

    if not available():
        return None
    try:
        from ctypes import wintypes

        get_window_text_w = _user32_function(
            "GetWindowTextW",
            [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int],
            ctypes.c_int,
        )
        if get_window_text_w is None:
            return None
        buffer = ctypes.create_unicode_buffer(MAX_TITLE)
        length = int(get_window_text_w(int(hwnd), buffer, MAX_TITLE))  # type: ignore[operator]
        if length <= 0:
            return None
        return buffer.value[:MAX_TITLE] or None
    except Exception:  # noqa: BLE001
        return None


def window_process_stem(hwnd: int) -> str | None:
    """窗口所属进程的可执行文件名（小写、去目录与 ``.exe``）；失败返回 ``None``。"""

    if not available():
        return None
    try:
        from ctypes import wintypes

        get_window_thread_process_id = _user32_function(
            "GetWindowThreadProcessId",
            [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
            wintypes.DWORD,
        )
        open_process = _kernel32_function(
            "OpenProcess",
            [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
            wintypes.HANDLE,
        )
        query_full_process_image_name = _kernel32_function(
            "QueryFullProcessImageNameW",
            [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ],
            wintypes.BOOL,
        )
        close_handle = _kernel32_function(
            "CloseHandle", [wintypes.HANDLE], wintypes.BOOL
        )
        if (
            get_window_thread_process_id is None
            or open_process is None
            or query_full_process_image_name is None
            or close_handle is None
        ):
            return None
        process_id = wintypes.DWORD()
        get_window_thread_process_id(int(hwnd), ctypes.byref(process_id))  # type: ignore[operator]
        if not process_id.value:
            return None
        handle = open_process(  # type: ignore[operator]
            _PROCESS_QUERY_LIMITED_INFORMATION, False, process_id.value
        )
        if not handle:
            return None
        try:
            size = wintypes.DWORD(MAX_IMAGE_PATH)
            path_buffer = ctypes.create_unicode_buffer(MAX_IMAGE_PATH)
            if not query_full_process_image_name(  # type: ignore[operator]
                handle, 0, path_buffer, ctypes.byref(size)
            ):
                return None
            # 完整路径用完即丢，只保留 basename。
            return normalize_process_stem(path_buffer.value) or None
        finally:
            close_handle(handle)  # type: ignore[operator]
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """窗口的屏幕矩形 ``(x, y, 宽, 高)``；最小化或尺寸异常返回 ``None``。"""

    if not available():
        return None
    try:
        from ctypes import wintypes

        get_window_rect = _user32_function(
            "GetWindowRect", [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL
        )
        is_iconic = _user32_function("IsIconic", [wintypes.HWND], wintypes.BOOL)
        if get_window_rect is None or is_iconic is None:
            return None
        if is_iconic(int(hwnd)):  # type: ignore[operator]
            return None
        rect = wintypes.RECT()
        if not get_window_rect(int(hwnd), ctypes.byref(rect)):  # type: ignore[operator]
            return None
        width = int(rect.right) - int(rect.left)
        height = int(rect.bottom) - int(rect.top)
        if width < _MIN_RECT_WIDTH or height < _MIN_RECT_HEIGHT:
            return None
        return int(rect.left), int(rect.top), width, height
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None


def reset_cache() -> None:
    """仅供测试与诊断：丢弃已缓存的 DLL 与函数签名，下一次调用重新加载。"""

    global _user32, _kernel32
    _user32 = None
    _kernel32 = None
    _functions.clear()
