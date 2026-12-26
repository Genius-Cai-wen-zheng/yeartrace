"""Small IShellLinkW wrapper for optional current-user Start Menu entries."""

from __future__ import annotations

import ctypes as ct
from pathlib import Path
from uuid import UUID


def _guid(value: str):
    return (ct.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def _check(result: int) -> None:
    if result < 0:  # HRESULT
        raise OSError(f"Shell Link HRESULT 0x{result & 0xFFFFFFFF:08X}")


def _method(obj, index, *types):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *types)(table[index])


def create(destination: Path, target: Path, label: str, icon: Path) -> None:
    """Persist one .lnk targeting a fixed, verified launcher with no shell arguments."""
    if not target.is_absolute() or destination.exists():
        raise ValueError("快捷方式目标异常或文件已存在")
    ole = ct.WinDLL("ole32.dll", winmode=0x0800)
    ole.CoInitializeEx.argtypes = [ct.c_void_p, ct.c_uint32]
    ole.CoCreateInstance.argtypes = [
        ct.c_void_p,
        ct.c_void_p,
        ct.c_uint32,
        ct.c_void_p,
        ct.POINTER(ct.c_void_p),
    ]
    clsid = _guid("00021401-0000-0000-c000-000000000046")
    shell_iid = _guid("000214f9-0000-0000-c000-000000000046")
    file_iid = _guid("0000010b-0000-0000-c000-000000000046")
    shell, file = ct.c_void_p(), ct.c_void_p()
    _check(ole.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
    try:
        _check(ole.CoCreateInstance(clsid, None, 1, shell_iid, ct.byref(shell)))
        # IShellLinkW::SetPath, SetWorkingDirectory, SetDescription, SetIconLocation.
        for index, value in ((20, str(target)), (9, str(target.parent)), (7, label)):
            _check(_method(shell, index, ct.c_wchar_p)(shell, value))
        _check(_method(shell, 17, ct.c_wchar_p, ct.c_int)(shell, str(icon), 0))
        # IUnknown::QueryInterface and IPersistFile::Save.
        _check(_method(shell, 0, ct.c_void_p, ct.c_void_p)(shell, file_iid, ct.byref(file)))
        _check(_method(file, 6, ct.c_wchar_p, ct.c_int)(file, str(destination), 1))
    finally:
        for obj in (file, shell):
            if obj:
                _method(obj, 2)(obj)  # IUnknown::Release
        ole.CoUninitialize()
