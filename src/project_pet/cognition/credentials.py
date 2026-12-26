"""只读 API Key 解析：环境变量 → Windows 通用凭据 → 本机 DPAPI 加密文件。

精简版不再提供界面写入/删除凭据的功能；已有 Windows 凭据与 DPAPI 文件
仍可被读取。明文 Key 绝不写入配置、SQLite、日志或截图。
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path

from project_pet.infrastructure.paths import user_data_dir

CREDENTIAL_SOURCE_ENV = "env"
CREDENTIAL_SOURCE_WINDOWS = "credential_manager"
CREDENTIAL_SOURCE_DPAPI = "dpapi_file"

if os.name == "nt":
    from ctypes import wintypes

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME), ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(wintypes.BYTE)), ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
        ]

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _read_windows_credential(target: str) -> str | None:
    """只读读取 Windows 通用凭据；不可用或失败时安静返回 None。"""

    if os.name != "nt" or not target:
        return None
    try:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        cred_read = advapi32.CredReadW
        cred_read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
        cred_read.restype = wintypes.BOOL
        pointer = ctypes.POINTER(_CREDENTIALW)()
        if not cred_read(target, 1, 0, ctypes.byref(pointer)):
            return None
        try:
            credential = pointer.contents
            if credential.CredentialBlobSize == 0 or not credential.CredentialBlob:
                return None
            raw = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
            for encoding in ("utf-16-le", "utf-8"):
                try:
                    text = raw.decode(encoding).strip("\x00").strip()
                except UnicodeDecodeError:
                    continue
                if text:
                    return text
            return None
        finally:
            free = advapi32.CredFree
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            free(pointer)
    except Exception:
        return None


def _dpapi_unprotect(blob: bytes) -> str | None:
    if os.name != "nt" or not blob:
        return None
    try:
        raw = bytes(blob)
        buffer = ctypes.create_string_buffer(raw, len(raw))
        source = _DATA_BLOB(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        target = _DATA_BLOB()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        unprotect = crypt32.CryptUnprotectData
        unprotect.argtypes = [ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
        unprotect.restype = wintypes.BOOL
        if not unprotect(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
            return None
        try:
            return ctypes.string_at(target.pbData, target.cbData).decode("utf-8")
        finally:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            local_free = kernel32.LocalFree
            local_free.argtypes = [ctypes.c_void_p]
            local_free.restype = ctypes.c_void_p
            local_free(ctypes.cast(target.pbData, ctypes.c_void_p))
    except Exception:
        return None


def _secret_file(target: str, secret_dir: Path | str | None = None) -> Path:
    directory = Path(secret_dir) if secret_dir is not None else user_data_dir() / "secrets"
    digest = hashlib.sha256(target.encode("utf-8")).hexdigest()[:32]
    return directory / f"{digest}.secret"


def _read_dpapi_secret(target: str, *, secret_dir: Path | str | None = None) -> str | None:
    try:
        path = _secret_file(target, secret_dir)
        if not path.is_file() or path.stat().st_size > 8192:
            return None
        text = _dpapi_unprotect(path.read_bytes())
        return text.strip() if isinstance(text, str) and text.strip() else None
    except OSError:
        return None


def _resolve_credential(
    env_name: str,
    credential_target: str | None,
    *,
    environ: Mapping[str, str] | None = None,
    secret_dir: Path | str | None = None,
) -> tuple[str | None, str | None]:
    env = os.environ if environ is None else environ
    from_env = env.get(env_name)
    if isinstance(from_env, str) and from_env.strip():
        return from_env.strip(), CREDENTIAL_SOURCE_ENV
    if credential_target:
        if os.name == "nt":
            from_store = _read_windows_credential(credential_target)
            if from_store and from_store.strip():
                return from_store.strip(), CREDENTIAL_SOURCE_WINDOWS
        from_file = _read_dpapi_secret(credential_target, secret_dir=secret_dir)
        if from_file:
            return from_file, CREDENTIAL_SOURCE_DPAPI
    return None, None


def read_credential(
    env_name: str,
    credential_target: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    secret_dir: Path | str | None = None,
) -> str | None:
    """按“环境变量 → Windows 凭据管理器 → DPAPI 文件”的顺序取密钥。"""

    value, _source = _resolve_credential(env_name, credential_target, environ=environ, secret_dir=secret_dir)
    return value


def credential_source(
    env_name: str,
    credential_target: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    secret_dir: Path | str | None = None,
) -> str | None:
    """返回密钥来源标识，不暴露密钥内容。"""

    _value, source = _resolve_credential(env_name, credential_target, environ=environ, secret_dir=secret_dir)
    return source
