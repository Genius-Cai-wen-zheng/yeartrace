"""Native pickers. Fixed executables only, no shell evaluation or file launching."""

import ctypes as ct
import os
import subprocess
from ctypes import wintypes as wt
from pathlib import Path

from .files import safe_path


def pick(directory):
    if os.name != "nt":
        raise ValueError("仅 Windows 提供本机选择框，请粘贴完整路径")
    buf = ct.create_unicode_buffer(32768)
    if directory:

        class Browse(ct.Structure):
            _fields_ = [
                ("owner", wt.HWND),
                ("root", ct.c_void_p),
                ("display", wt.LPWSTR),
                ("title", wt.LPCWSTR),
                ("flags", wt.UINT),
                ("callback", ct.c_void_p),
                ("param", wt.LPARAM),
                ("image", ct.c_int),
            ]

        ole = ct.WinDLL("ole32")
        shell = ct.WinDLL("shell32")
        shell.SHBrowseForFolderW.restype = ct.c_void_p
        ole.CoInitialize(None)
        try:
            info = Browse(title="只选择您有权处理的工作文件夹", flags=0x51)
            ptr = ct.c_void_p(shell.SHBrowseForFolderW(ct.byref(info)))
            if ptr:
                try:
                    shell.SHGetPathFromIDListW(ptr, buf)
                finally:
                    ole.CoTaskMemFree(ptr)
        finally:
            ole.CoUninitialize()
    else:

        class Dialog(ct.Structure):
            _fields_ = [
                ("size", wt.DWORD),
                ("owner", wt.HWND),
                ("instance", wt.HINSTANCE),
                ("filter", wt.LPCWSTR),
                ("custom", wt.LPWSTR),
                ("maxcustom", wt.DWORD),
                ("index", wt.DWORD),
                ("file", wt.LPWSTR),
                ("maxfile", wt.DWORD),
                ("title", wt.LPWSTR),
                ("maxtitle", wt.DWORD),
                ("initial", wt.LPCWSTR),
                ("caption", wt.LPCWSTR),
                ("flags", wt.DWORD),
                ("offset", wt.WORD),
                ("extension", wt.WORD),
                ("default", wt.LPCWSTR),
                ("data", wt.LPARAM),
                ("hook", ct.c_void_p),
                ("template", wt.LPCWSTR),
                ("reserved", ct.c_void_p),
                ("reserved2", wt.DWORD),
                ("ex", wt.DWORD),
            ]

        d = Dialog(
            size=ct.sizeof(Dialog),
            filter="明文聊天导出或好记信副本\0*.json;*.jsonl;*.csv;*.sqlite\0\0",
            file=ct.cast(buf, wt.LPWSTR),
            maxfile=len(buf),
            caption="选择本人有权使用的聊天导出",
            flags=0x1808,
        )
        if not ct.WinDLL("comdlg32").GetOpenFileNameW(ct.byref(d)):
            return ""
    return buf.value


def reveal(home, path):
    path = safe_path(path, home)
    if os.name != "nt":
        raise ValueError("请复制来源位置到本机文件管理器")
    system = ct.create_unicode_buffer(32768)
    if not ct.WinDLL("kernel32").GetWindowsDirectoryW(system, len(system)):
        raise ValueError("无法定位资源管理器")
    subprocess.Popen([str(Path(system.value) / "explorer.exe"), "/select,", str(path)], shell=False)
    return {"ok": True}
