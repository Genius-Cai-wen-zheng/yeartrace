"""Per-user Windows DPAPI storage for optional service credentials.

No credential is accepted or returned over MCP. Only the local settings UI and
the media adapter should call this module. A file's existence is not proof that
the current Windows profile can decrypt it.
"""

from __future__ import annotations

import ctypes as ct
import hashlib
import hmac
import json
import os
import re
import stat
import tempfile
from pathlib import Path

_HEADER = b"YearTrace-DPAPI-1\0"
_MAX_PLAINTEXT = 32 * 1024
_MAX_FILE = 64 * 1024
_WINDOWS = os.name == "nt"
_UI_FORBIDDEN = 0x01
_SYSTEM32 = 0x0800


class _DataBlob(ct.Structure):
    _fields_ = [("cbData", ct.c_uint32), ("pbData", ct.c_void_p)]


def _blob(data: bytearray) -> _DataBlob:
    # The caller keeps data alive and does not resize it before the API returns.
    return _DataBlob(len(data), ct.addressof(ct.c_ubyte.from_buffer(data)))


def _crypt(data: bytearray, provider: str, *, decrypt: bool) -> bytearray:
    if not _WINDOWS:
        raise ValueError("此设备无法使用 Windows 当前用户凭据保护。请使用本地识别。")
    # Explicitly load Windows' copies, irrespective of the launch directory.
    crypt = ct.WinDLL("crypt32.dll", winmode=_SYSTEM32)
    kernel = ct.WinDLL("kernel32.dll", winmode=_SYSTEM32)
    # The optional description and prompt pointers are always null in both APIs.
    action = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob_ptr = ct.POINTER(_DataBlob)
    action.argtypes = [blob_ptr, ct.c_void_p, blob_ptr, ct.c_void_p, ct.c_void_p, ct.c_uint32, blob_ptr]
    action.restype = ct.c_int
    free = kernel.LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p

    # Bind a blob to this app, format and provider. The context is public.
    context = bytearray(_HEADER + provider.encode("ascii"))
    source, entropy, target = _blob(data), _blob(context), _DataBlob()
    # No CRYPTPROTECT_LOCAL_MACHINE flag. Never fall back to clear text.
    ok = action(ct.byref(source), None, ct.byref(entropy), None, None, _UI_FORBIDDEN, ct.byref(target))
    if not ok or not target.pbData:
        raise ValueError("Windows 凭据保护失败。请检查登录用户和凭据文件。")
    try:
        if not 0 < target.cbData <= (_MAX_PLAINTEXT if decrypt else _MAX_FILE - len(_HEADER)):
            raise ValueError("凭据长度异常。")
        return bytearray((ct.c_ubyte * target.cbData).from_address(target.pbData))
    finally:
        ct.memset(target.pbData, 0, target.cbData)
        free(target.pbData)


def _check_file(path: Path, *, directory: bool) -> bool:
    """Reject links and Windows junctions even when their targets exist."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if reparse or not expected(info.st_mode):
        raise ValueError("凭据位置不安全。请使用本机普通文件夹。")
    return True


def _path(home: Path, provider: str) -> Path:
    if not isinstance(provider, str) or not re.fullmatch("[a-z]{1,30}", provider):
        raise ValueError("服务标识无效。")
    home = Path(home)
    _check_file(home, directory=True)
    directory = home / "vault"
    _check_file(directory, directory=True)
    # Prefix avoids Windows device filenames such as "con" and "nul".
    return directory / f"provider-{provider}.dpapi"


def _validate(credentials: dict) -> None:
    if (
        not isinstance(credentials, dict)
        or not credentials
        or not all(
            isinstance(key, str)
            and key
            and isinstance(value, str)
            and value
            and len(value) <= 4096
            and value.isprintable()
            and not any(c.isspace() for c in value)
            for key, value in credentials.items()
        )
    ):
        raise ValueError("请填写有效的服务凭据。")


def save(home: Path, provider: str, credentials: dict) -> None:
    """Atomically replace a single provider's credentials, writing ciphertext only."""
    temporary = None
    try:
        path = _path(home, provider)
        _validate(credentials)
        _check_file(path, directory=False)
        record = {"provider": provider, "credentials": credentials}
        raw = bytearray(json.dumps(record, ensure_ascii=False), "utf-8")
        try:
            if len(raw) > _MAX_PLAINTEXT:
                raise ValueError("凭据过长。")
            protected = _crypt(raw, provider, decrypt=False)
        finally:
            raw[:] = b"\0" * len(raw)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _check_file(path.parent, directory=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(_HEADER)
            stream.write(protected)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    except (OSError, UnicodeError):
        raise ValueError("无法保存凭据。请检查 Windows 用户配置和磁盘权限。") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # The temporary file contains ciphertext only.


def _encrypted(home: Path, provider: str) -> bytes:
    """A single bounded read, shared by revision checks and unsealing."""
    try:
        path = _path(home, provider)
        if not _check_file(path, directory=False):
            raise ValueError("未保存此服务的凭据。")
        with path.open("rb") as stream:
            encrypted = stream.read(_MAX_FILE + 1)
    except OSError:
        raise ValueError("无法读取凭据。请在本机重新配置。") from None
    if not len(_HEADER) < len(encrypted) <= _MAX_FILE or not encrypted.startswith(_HEADER):
        raise ValueError("凭据文件格式无效。")
    return encrypted


def revision(home: Path, provider: str) -> str:
    """Bind consent to the opaque DPAPI ciphertext, never a hash of a secret."""
    return hashlib.sha256(_encrypted(home, provider)).hexdigest()


def load(home: Path, provider: str, *, expected_revision: str | None = None) -> dict:
    """Check the very bytes being decrypted, so a concurrent swap cannot change the payer."""
    encrypted = _encrypted(home, provider)
    if expected_revision is not None and (
        not isinstance(expected_revision, str)
        or not expected_revision.isascii()
        or not hmac.compare_digest(hashlib.sha256(encrypted).hexdigest(), expected_revision)
    ):
        raise ValueError("凭据已更改，请重新确认上传范围和费用。")
    try:
        raw = _crypt(bytearray(encrypted[len(_HEADER) :]), provider, decrypt=True)
        try:
            record = json.loads(raw)
            if not isinstance(record, dict) or record.get("provider") != provider:
                raise ValueError("凭据与服务不匹配。")
            credentials = record.get("credentials")
            _validate(credentials)
            return credentials
        finally:
            raw[:] = b"\0" * len(raw)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("无法读取凭据。请在本机重新配置。") from None


def exists(home: Path, provider: str) -> bool:
    """Check storage only. Do not unseal a credential for a status display."""
    try:
        return _check_file(_path(home, provider), directory=False)
    except OSError:
        raise ValueError("无法检查凭据文件权限。") from None


def remove(home: Path, provider: str) -> None:
    """Remove one provider file without reading its contents."""
    try:
        path = _path(home, provider)
        if _check_file(path, directory=False):
            path.unlink(missing_ok=True)
    except OSError:
        raise ValueError("无法删除凭据。请检查本机磁盘权限。") from None
