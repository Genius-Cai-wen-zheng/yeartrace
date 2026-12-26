"""Optional per-user DPAPI for confirmed exports, separate from the SQLite store.

No filesystem settings are changed. Only restore() writes plaintext, to the
explicitly selected new local file after unsealing and validating in memory.
"""

from __future__ import annotations

import ctypes as ct
import json
import os
import re
import stat
from pathlib import Path

from . import review
from .vault import _SYSTEM32, _UI_FORBIDDEN, _blob, _DataBlob

_WINDOWS = os.name == "nt"
_EXPORT = b"YearTrace-Confirmed-DPAPI-1\0"
_LOCAL = b"YearTrace-Local-DPAPI-1\0"
_MAX_CLEAR = 16 * 1024 * 1024
_MAX_SEALED = _MAX_CLEAR + 1024 * 1024
_BAD_BLOB = "无法解密。请检查文件是否完好，并使用原 Windows 用户配置。"
_BAD_PATH = "请填写本机普通文件的绝对路径，不能使用网络位置、链接、设备或数据流。"
_EXISTS = "目标已存在。请选择新的文件名，年迹不会覆盖已有文件。"
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.IGNORECASE)


def _system(name):
    if not _WINDOWS:
        raise ValueError("此功能需要 Windows 当前用户 DPAPI。")
    return ct.WinDLL(name, winmode=_SYSTEM32, use_last_error=True)


def _kernel(name, result, *types):
    func = getattr(_system("kernel32.dll"), name)
    func.restype = result
    func.argtypes = list(types)
    return func


def _wipe(data):
    if data:
        ct.memset(ct.addressof(ct.c_ubyte.from_buffer(data)), 0, len(data))


def _crypt(data: bytearray, purpose: bytes, *, decrypt: bool) -> bytearray:
    """Windows authenticates and protects the payload; purpose is public context."""
    if not data or len(data) > (_MAX_SEALED if decrypt else _MAX_CLEAR):
        raise ValueError("内容为空或超出加密导出大小限制。")
    message = _BAD_BLOB if decrypt else "无法使用 Windows 当前用户加密，请检查账户与系统策略。"
    try:
        dll = _system("crypt32.dll")
        action = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
        blob_ptr = ct.POINTER(_DataBlob)
        action.argtypes = [
            blob_ptr,
            ct.c_void_p,
            blob_ptr,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_uint32,
            blob_ptr,
        ]
        action.restype = ct.c_int
        free = _kernel("LocalFree", ct.c_void_p, ct.c_void_p)
        # Never enable CRYPTPROTECT_LOCAL_MACHINE. All prompts are forbidden.
        context = bytearray(purpose)
        source, entropy, dest = _blob(data), _blob(context), _DataBlob()
        try:
            ok = action(
                ct.byref(source), None, ct.byref(entropy), None, None, _UI_FORBIDDEN, ct.byref(dest)
            )
            limit = _MAX_CLEAR if decrypt else _MAX_SEALED - len(purpose)
            if not ok or not dest.pbData or not 0 < dest.cbData <= limit:
                raise ValueError(message)
            return bytearray((ct.c_ubyte * dest.cbData).from_address(dest.pbData))
        finally:
            if dest.pbData:
                ct.memset(dest.pbData, 0, dest.cbData)
                free(dest.pbData)
    except (OSError, AttributeError):
        raise ValueError(message) from None


def _unseal(data: bytes, purpose: bytes) -> bytearray:
    if not isinstance(data, bytes) or not len(purpose) < len(data) <= _MAX_SEALED:
        raise ValueError(_BAD_BLOB)
    if not data.startswith(purpose):
        raise ValueError(_BAD_BLOB)
    return _crypt(bytearray(memoryview(data)[len(purpose) :]), purpose, decrypt=True)


def seal_local(data: bytes) -> bytes:
    """Protect a local token. These bytes are not a confirmed-facts export."""
    if not isinstance(data, bytes) or not 0 < len(data) <= _MAX_CLEAR:
        raise ValueError("待保护的内容必须是 1 字节至 16 MiB 的字节串。")
    raw = bytearray(data)
    try:
        return _LOCAL + _crypt(raw, _LOCAL, decrypt=False)
    finally:
        _wipe(raw)


def unseal_local(data: bytes) -> bytes:
    """Open an opaque token under the current Windows user profile."""
    raw = _unseal(data, _LOCAL)
    try:
        return bytes(raw)
    finally:
        _wipe(raw)


def _local_path(value) -> Path:
    if not isinstance(value, (str, Path)) or not value:
        raise ValueError(_BAD_PATH)
    text = str(value)
    if not text or text.startswith(("\\\\", "//")) or any(ord(c) < 32 for c in text):
        raise ValueError(_BAD_PATH)
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(_BAD_PATH)
    for part in path.parts[1:]:
        if (
            part.endswith((" ", "."))
            or any(ch in part for ch in ':*?"<>|')
            or _RESERVED.fullmatch(part.split(".")[0].rstrip())
        ):
            raise ValueError(_BAD_PATH)
    if _WINDOWS:
        if not re.fullmatch("[a-zA-Z]:", path.drive):
            raise ValueError(_BAD_PATH)
        drive = _kernel("GetDriveTypeW", ct.c_uint, ct.c_wchar_p)(path.anchor)
        if drive not in (2, 3, 6):  # removable, fixed, RAM disk
            raise ValueError(_BAD_PATH)
    return path


def _inspect(path: Path, *, directory: bool):
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    regular = (
        stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if reparse or not regular:
        raise ValueError(_BAD_PATH)
    return info


def _check_directory(path: Path):
    for parent in reversed(path.parents):
        _inspect(parent, directory=True)
    return _inspect(path, directory=True)


def _file(value, *, output: bool, suffix: str) -> Path:
    path = _local_path(value)
    if path.suffix.lower() != suffix:
        raise ValueError(f"请选择扩展名为 {suffix} 的文件。")
    _check_directory(path.parent)
    if output:
        try:
            path.lstat()
        except FileNotFoundError:
            return path
        raise ValueError(_EXISTS)
    info = _inspect(path, directory=False)
    if not 0 < info.st_size <= _MAX_SEALED:
        raise ValueError(_BAD_BLOB)
    return path


def _verify_handle(file, path: Path):
    """Check the actual open file, including any parent swap after the path checks."""
    if not _WINDOWS:
        return
    import msvcrt

    handle = msvcrt.get_osfhandle(file.fileno())
    final = _kernel(
        "GetFinalPathNameByHandleW", ct.c_uint32, ct.c_void_p, ct.c_wchar_p, ct.c_uint32, ct.c_uint32
    )
    buf = ct.create_unicode_buffer(32768)
    length = final(handle, buf, len(buf), 0)
    if not 0 < length < len(buf):
        raise ValueError(_BAD_PATH)
    actual = Path(buf.value.removeprefix("\\\\?\\"))
    if actual == path:
        return
    # Some Windows profiles use a DOS 8.3 alias in TEMP. An open handle
    # reports its long name. Expand *only* an ordinary, verified parent
    # directory with the OS API; never resolve a symlink or junction here.
    if "~" not in str(path.parent) or actual.name != path.name:
        raise ValueError(_BAD_PATH)
    _check_directory(path.parent)
    expand = _kernel("GetLongPathNameW", ct.c_uint32, ct.c_wchar_p, ct.c_wchar_p, ct.c_uint32)
    length = expand(str(path.parent), buf, len(buf))
    if not 0 < length < len(buf) or Path(buf.value) / path.name != actual:
        raise ValueError(_BAD_PATH)
    _check_directory(actual.parent)


def _create(path: Path):
    """CREATE_NEW, no sharing, with DELETE rights for rollback via the same handle."""
    if not _WINDOWS:
        # DPAPI always rejects non-Windows use before this point.
        raise ValueError("此功能需要 Windows 当前用户 DPAPI。")
    import msvcrt

    create = _kernel(
        "CreateFileW",
        ct.c_void_p,
        ct.c_wchar_p,
        ct.c_uint32,
        ct.c_uint32,
        ct.c_void_p,
        ct.c_uint32,
        ct.c_uint32,
        ct.c_void_p,
    )
    close = _kernel("CloseHandle", ct.c_int, ct.c_void_p)
    # GENERIC_WRITE | DELETE | FILE_READ_ATTRIBUTES, FILE_FLAG_OPEN_REPARSE_POINT
    handle = create(str(path), 0x40010080, 0, None, 1, 0x00200080, None)
    if handle in (None, ct.c_void_p(-1).value):
        if ct.get_last_error() in (80, 183):
            raise ValueError(_EXISTS)
        raise OSError
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_WRONLY | os.O_NOINHERIT)
    except BaseException:
        close(handle)
        raise
    try:
        return os.fdopen(fd, "wb", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def _discard(file):
    import msvcrt

    handle = msvcrt.get_osfhandle(file.fileno())
    dispose = _kernel(
        "SetFileInformationByHandle", ct.c_int, ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_uint32
    )
    remove = ct.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile
    if not dispose(handle, 4, ct.byref(remove), ct.sizeof(remove)):  # FileDispositionInfo
        raise OSError


def _publish(path: Path, data: bytes | bytearray):
    # No temporary plaintext file. In case of an error, truncate first, then
    # mark the *opened* file for deletion. Never unlink an independently swapped path.
    with _create(path) as stream:
        try:
            _verify_handle(stream, path)
            if stream.write(data) != len(data):
                raise OSError
            os.fsync(stream.fileno())
        except BaseException:
            try:
                stream.truncate(0)
            finally:
                _discard(stream)
            raise


def _facts(data):
    if not isinstance(data, dict) or data.get("format") != "yeartrace/1":
        raise ValueError(_BAD_BLOB)
    year = data.get("year")
    facts = data.get("facts")
    if type(year) is not int or not 1900 <= year <= 2100 or not isinstance(facts, list):
        raise ValueError(_BAD_BLOB)
    if any(
        not isinstance(row, dict)
        or row.get("uncertainty") != "已确认"
        or row.get("merged_into") is not None
        or not isinstance(row.get("date"), str)
        or not row["date"].startswith(f"{year}-")
        for row in facts
    ):
        raise ValueError(_BAD_BLOB)
    return {"year": year, "count": len(facts)}


def export(c, year: int, output: str | Path) -> dict:
    """Protect a fresh snapshot of the ordinary confirmed-only export in memory."""
    raw = bytearray()
    try:
        target = _file(output, output=True, suffix=".dpapi")
        data = review.export(c, year)
        summary = _facts(data)
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        for chunk in encoder.iterencode(data):
            raw.extend(chunk.encode("utf-8"))
            if len(raw) > _MAX_CLEAR:
                raise ValueError("确认事项超过 16 MiB，本次未生成加密文件。")
        sealed = _EXPORT + _crypt(raw, _EXPORT, decrypt=False)
        _publish(target, sealed)
        return summary | {"path": str(target), "encrypted": True}
    except (OSError, UnicodeError, AttributeError):
        raise ValueError("加密导出失败。请检查目标文件夹、权限和磁盘空间。") from None
    finally:
        _wipe(raw)


def restore(source: str | Path, output: str | Path) -> dict:
    """Only an explicit local destination may receive the restored UTF-8 JSON."""
    raw = bytearray()
    try:
        target = _file(output, output=True, suffix=".json")
        path = _file(source, output=False, suffix=".dpapi")
        with path.open("rb") as stream:
            _verify_handle(stream, path)
            data = stream.read(_MAX_SEALED + 1)
        raw = _unseal(data, _EXPORT)
        try:
            summary = _facts(json.loads(raw))
        except (ValueError, RecursionError):
            raise ValueError(_BAD_BLOB) from None
        _publish(target, raw)
        return summary | {"path": str(target), "encrypted": False}
    except (OSError, UnicodeError, AttributeError):
        raise ValueError("恢复失败。请检查文件、目标文件夹、权限和磁盘空间。") from None
    finally:
        _wipe(raw)


def _efs_support(path: Path) -> bool:
    volume = ct.create_unicode_buffer(32768)
    get_path = _kernel("GetVolumePathNameW", ct.c_int, ct.c_wchar_p, ct.c_wchar_p, ct.c_uint32)
    info = _kernel(
        "GetVolumeInformationW",
        ct.c_int,
        ct.c_wchar_p,
        ct.c_wchar_p,
        ct.c_uint32,
        ct.c_void_p,
        ct.c_void_p,
        ct.POINTER(ct.c_uint32),
        ct.c_wchar_p,
        ct.c_uint32,
    )
    flags = ct.c_uint32()
    if not get_path(str(path), volume, len(volume)):
        raise OSError
    if not info(volume.value, None, 0, None, None, ct.byref(flags), None, 0):
        raise OSError
    return bool(flags.value & 0x00020000)  # FILE_SUPPORTS_ENCRYPTION


def _encrypted(info):
    attributes = getattr(info, "st_file_attributes", None)
    return None if attributes is None else bool(attributes & stat.FILE_ATTRIBUTE_ENCRYPTED)


def status(home: Path) -> dict:
    """Read metadata only. Do not create the data directory or open SQLite."""
    result = {
        "windows": _WINDOWS,
        "dpapi_available": False,
        "efs_supported": None,
        "index_encrypted": None,
        "directory_encrypted": None,
        "bitlocker": None,
        "note": "未检查 BitLocker。年迹未对数据库本身加密，文件属性仅反映 EFS。",
    }
    if not _WINDOWS:
        result["note"] = "仅 Windows 支持此加密导出。磁盘保护状态未知。"
        return result
    try:
        dll = _system("crypt32.dll")
        result["dpapi_available"] = all(
            hasattr(dll, api) for api in ("CryptProtectData", "CryptUnprotectData")
        )
    except (AttributeError, OSError):
        pass
    try:
        directory = _local_path(home)
        result["directory_encrypted"] = _encrypted(_check_directory(directory))
    except (AttributeError, ValueError, OSError):
        return result
    try:
        result["efs_supported"] = _efs_support(directory)
    except (AttributeError, ValueError, OSError):
        pass
    try:
        info = _inspect(directory / "yeartrace.sqlite3", directory=False)
        result["index_encrypted"] = _encrypted(info)
    except (AttributeError, ValueError, OSError):
        pass
    return result
