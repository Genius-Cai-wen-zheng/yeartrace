"""One-shot, explicitly authorized reads of visible WeChat UI Automation text.

The helper enumerates only verified, same-user WeChat windows. Process and window
identifiers stay here and are never accepted from the browser. No database access.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

_HELPER = Path(__file__).with_suffix(".ps1")
_TIMEOUT = 14
_MAX_RESPONSE = 200_000
_TTL = 90
_MAX_WINDOWS = 20
_MAX_COUNT = 200
_MAX_TEXT = 16_000
_TITLE = 120
_TOKEN = re.compile(r"[a-zA-Z0-9_-]{32}")
_LOCK = threading.Lock()
_CHOICES: dict[str, tuple[float, dict]] = {}
_UNAVAILABLE = "Windows 无障碍读取不可用或受设备策略限制。请手动复制并核对片段。"
_EXPIRED = "所选微信窗口已变更、失效或已读取。请重新列出并选择窗口。"
_EMPTY = "没有安全可读的文字。请将独立微信窗口与浏览器并排显示，或手动复制片段。"


def _system_shell() -> Path:
    if os.name != "nt":
        raise ValueError(_UNAVAILABLE)
    buf = ctypes.create_unicode_buffer(32768)
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x0800)
    length = kernel.GetSystemDirectoryW(buf, len(buf))
    if not 0 < length < len(buf):
        raise ValueError(_UNAVAILABLE)
    return Path(buf.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _run(operation: str, selection: dict | None = None):
    # No caller-supplied strings on the command line. Do not echo helper output,
    # exceptions, paths, process details or window titles in diagnostic errors.
    try:
        shell = _system_shell()
        request = {"authorized": True, "selection": selection}
        payload = json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n"
        output = subprocess.run(
            [
                str(shell),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(_HELPER),
                operation,
            ],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            timeout=_TIMEOUT,
            check=False,
            cwd=str(shell.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if output.returncode == 3:
            raise _WindowChanged
        if output.returncode or len(output.stdout) > _MAX_RESPONSE:
            raise ValueError
        return json.loads(output.stdout.decode("utf-8-sig"))
    except _WindowChanged:
        raise ValueError(_EXPIRED) from None
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise ValueError(_UNAVAILABLE) from None


class _WindowChanged(Exception):
    pass


def _enter(authorized: bool) -> None:
    if authorized is not True:
        raise ValueError("仅在本人明确同意后才能查看所选微信窗口。")
    if not _LOCK.acquire(blocking=False):
        raise ValueError("正在检查所选微信窗口，请稍后重试。")


def _choice(data) -> dict:
    if not isinstance(data, dict):
        raise ValueError(_UNAVAILABLE)  # noqa: TRY004 - malformed helper response
    for key in ("handle", "pid", "thread", "created"):
        value = data.get(key)
        if type(value) is not int or not 0 < value < 2**63:
            raise ValueError(_UNAVAILABLE)
    title = data.get("title")
    if (
        not isinstance(title, str)
        or not title.strip()
        or len(title) > _TITLE
        or any(not c.isprintable() and c not in ("　", "\u200d") for c in title)
    ):
        raise ValueError(_UNAVAILABLE)
    return {name: data[name] for name in ("handle", "pid", "thread", "created", "title")}


def windows(authorized: bool) -> list[dict]:
    """Authorization to list titles does not authorize a subsequent read."""
    _enter(authorized)
    try:
        _CHOICES.clear()
        choices = _run("list")
        if not isinstance(choices, list) or len(choices) > _MAX_WINDOWS:
            raise ValueError(_UNAVAILABLE)
        valid = [_choice(row) for row in choices]
        expiry = time.monotonic() + _TTL
        result = []
        for row in valid:
            token = secrets.token_urlsafe(24)
            title = row.pop("title")
            row["titleHash"] = hashlib.sha256(title.encode("utf-8")).hexdigest()
            _CHOICES[token] = (expiry, row)
            result.append({"id": token, "title": title})
        return result
    finally:
        _LOCK.release()


def read(id: str, authorized: bool) -> dict:
    """Consume a single short-lived choice, including on failure or timeout."""
    _enter(authorized)
    try:
        if not isinstance(id, str) or not _TOKEN.fullmatch(id):
            raise ValueError(_EXPIRED)
        item = _CHOICES.pop(id, None)
        if not item or time.monotonic() >= item[0]:
            raise ValueError(_EXPIRED)
        data = _run("read", item[1])
        if not isinstance(data, dict):
            raise ValueError(_UNAVAILABLE)  # noqa: TRY004 - malformed helper response
        rows = data.get("rows")
        truncated = data.get("truncated")
        if not isinstance(rows, list) or type(truncated) is not bool:
            raise ValueError(_UNAVAILABLE)
        kept, size = [], 0
        for value in rows:
            if not isinstance(value, str):
                raise ValueError(_UNAVAILABLE)  # noqa: TRY004 - malformed helper response
            value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
            if not value:
                continue
            if "\x00" in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
                raise ValueError(_UNAVAILABLE)
            # Never split a fragment into an apparently complete message.
            size += len(value) + bool(kept)
            if len(kept) >= _MAX_COUNT or size > _MAX_TEXT or len(value) > 2048:
                truncated = True
                break
            kept.append(value)
        if not kept:
            raise ValueError(_EMPTY)
        return {"text": "\n".join(kept), "count": len(kept), "truncated": truncated}
    finally:
        _LOCK.release()
