"""Store local application secrets using Windows DPAPI (CurrentUser scope)."""
from __future__ import annotations
import ctypes
import os
from ctypes import wintypes
from pathlib import Path

class SecretStoreError(RuntimeError):
    pass

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer

def _protect(data: bytes) -> bytes:
    if os.name != "nt":
        raise SecretStoreError("Mã hóa khóa yêu cầu Windows DPAPI; không lưu khóa dạng văn bản thường.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    source, keepalive = _blob(data)
    target = _DATA_BLOB()
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    if not crypt32.CryptProtectData(ctypes.byref(source), "CyanDeal TinyFish API Key", None, None, None, 0, ctypes.byref(target)):
        raise SecretStoreError(f"Windows không mã hóa được khóa (lỗi {ctypes.get_last_error()}).")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(target.pbData)

def _unprotect(data: bytes) -> bytes:
    if os.name != "nt":
        raise SecretStoreError("Giải mã khóa yêu cầu đúng tài khoản Windows đã lưu khóa.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    source, keepalive = _blob(data)
    target = _DATA_BLOB()
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise SecretStoreError(f"Không giải mã được khóa bằng tài khoản Windows hiện tại (lỗi {ctypes.get_last_error()}).")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(target.pbData)

def save_secret(value: str, path: str | Path) -> None:
    value = value.strip()
    target = Path(path)
    if not value:
        return
    encrypted = _protect(value.encode("utf-8"))
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_bytes(encrypted)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(target)

def load_secret(path: str | Path) -> str:
    target = Path(path)
    if not target.exists():
        return ""
    try:
        return _unprotect(target.read_bytes()).decode("utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise SecretStoreError(f"Không đọc được khóa đã mã hóa: {exc}") from exc


def default_secret_path(app_name: str = "CyanDealScanner") -> Path:
    """Use the per-user LocalAppData folder on Windows, not the install directory."""
    root = os.environ.get("LOCALAPPDATA")
    if root:
        return Path(root) / app_name / "tinyfish_api_key.dpapi"
    return Path.home() / f".{app_name.lower()}" / "tinyfish_api_key.dpapi"
