"""Local, offline receipt checks. Never called by the read-only evidence API."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path

from . import edition, protection

_VERIFIER = Path(__file__).with_name("yeartrace-verify.exe")
_LOCK = threading.Lock()
_CODE = re.compile(r"YT1-[A-F0-9]{32}")
_TOKEN = re.compile(r"YT1\.[a-zA-Z0-9_-]{1,1600}\.[a-zA-Z0-9_-]{86}")
_INSTALL = b"installation/v1\0"
_RECEIPT = b"purchase/v1\0"
_DENIED = "需要有效的本机授权凭证。查阅、复核、导出和清理资料仍可使用。"
_BROKEN = "无法核验原有的授权文件，请使用原 Windows 账户和资料目录，或从原订单渠道申请补发。"
_INVALID = "未能核验凭证，请核对版本、安装码与完整的授权内容。"


class _MalformedEnvelope(ValueError):
    """Unmistakably not a protected record, even before Windows decrypts it."""


def _paths(home: Path, create=False):
    root = protection._local_path(Path(home) / "licensing")
    if create:
        for part in (*reversed(root.parents), root):
            try:
                protection._inspect(part, directory=True)
            except FileNotFoundError:
                part.mkdir(mode=0o700, exist_ok=True)
                protection._inspect(part, directory=True)
    protection._check_directory(root)
    return root / "installation.dpapi", root / "receipt.dpapi"


def _read(path: Path, prefix: bytes):
    info = protection._inspect(path, directory=False)
    if not 0 < info.st_size <= 16384:
        raise ValueError(_BROKEN)
    with path.open("rb") as stream:
        protection._verify_handle(stream, path)
        data = stream.read(16385)
    if len(data) != info.st_size:
        raise ValueError(_BROKEN)
    try:
        raw = protection.unseal_local(data)
    except ValueError as exc:
        if not data.startswith(protection._LOCAL):
            raise _MalformedEnvelope(_BROKEN) from exc
        raise
    if not raw.startswith(prefix):
        raise ValueError(_BROKEN)
    return raw[len(prefix) :].decode("ascii")


def _install(path):
    value = _read(path, _INSTALL)
    if not _CODE.fullmatch(value):
        raise ValueError(_BROKEN)
    return value


def _save(path, prefix, value):
    # No temporary plaintext or keys. Refuse a link and never overwrite the
    # original identity on an activation error or a concurrent first launch.
    sealed = protection.seal_local(prefix + value.encode("ascii"))
    tmp = path.with_name(secrets.token_hex(12) + ".tmp")
    stream = tmp.open("xb")
    try:
        with stream as f:
            protection._verify_handle(f, tmp)
            f.write(sealed)
            f.flush()
            os.fsync(f.fileno())
        if prefix == _INSTALL:
            # Windows rename fails if the destination exists. Also protect test
            # platforms from replacing an installation during first creation.
            if os.name == "nt":
                os.rename(tmp, path)
            else:
                os.link(tmp, path)
        else:
            try:
                protection._inspect(path, directory=False)
            except FileNotFoundError:
                pass
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _verify(install, token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token) or not _CODE.fullmatch(install):
        raise ValueError(_INVALID)
    try:
        info = protection._inspect(_VERIFIER, directory=False)
        if not 0 < info.st_size < 12 * 1024 * 1024:
            raise ValueError(_INVALID)
        with _VERIFIER.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != edition.VERIFIER_SHA256:
                raise ValueError(_INVALID)
        proc = subprocess.run(
            [str(_VERIFIER)],
            input=(install + "\n" + token).encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=7,
            check=False,
            cwd=_VERIFIER.parent,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or len(proc.stdout) > 512:
            raise ValueError(_INVALID)
        data = json.loads(proc.stdout)
        if (
            not isinstance(data, dict)
            or set(data)
            != {
                "major",
                "plan",
                "key_id",
                "issued",
                "access",
                "valid_until",
                "renewal",
                "revision",
                "state",
            }
            or not isinstance(data.get("plan"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", data["plan"])
            or data["state"] not in ("active", "revoked")
            or data["renewal"] not in ("none", "automatic", "cancelled")
            or data["access"] not in ("perpetual", "term")
            or type(data["revision"]) is not int
            or not 1 <= data["revision"] <= 2**53 - 1
            or (data["access"] == "perpetual" and (data["valid_until"] or data["renewal"] != "none"))
            or (data["access"] == "term" and not data["valid_until"])
            or data["major"] != 1
        ):
            raise ValueError(_INVALID)
        return data
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError(_INVALID) from None


def request(home):
    if not edition.PAID:
        raise ValueError("试用版无需激活。")
    with _LOCK:
        path, _ = _paths(home, True)
        try:
            code = _install(path)
        except FileNotFoundError:
            code = "YT1-" + secrets.token_hex(16).upper()
            _save(path, _INSTALL, code)
        except (OSError, ValueError):
            raise ValueError(_BROKEN) from None
        return {"install": code}


@contextlib.contextmanager
def _updating(folder):
    # Serialize the CLI and desktop process independently of the job database.
    from .jobs import worker_lock

    lock = folder / "worker.lock"
    try:
        protection._inspect(lock, directory=False)
    except FileNotFoundError:
        pass
    with worker_lock(folder):
        yield


def _effective(data, now=None):
    """A period ends at the signed UTC boundary even when a renewal is scheduled."""
    now = now or datetime.now(UTC)
    state = data["state"]
    if state == "active" and data["access"] == "term":
        until = datetime.fromisoformat(data["valid_until"])
        if until.tzinfo is None:
            raise ValueError(_INVALID)
        if now >= until:
            state = "expired"
    messages = {
        "active": "本机凭证有效。",
        "expired": "当前使用期已结束。如已续期，请导入新的凭证。",
        "revoked": "当前凭证已撤销。请通过原订单渠道核实。",
    }
    return {
        "paid": True,
        **data,
        "active": state == "active",
        "state": state,
        "message": messages[state],
    }


def activate(home, token):
    if not edition.PAID:
        raise ValueError("试用版无需激活。")
    if not isinstance(token, str) or len(token) > 2048:
        raise ValueError(_INVALID)
    with _LOCK:
        try:
            path, dest = _paths(home)
            installation = _install(path)
        except (OSError, ValueError):
            raise ValueError("请先在本机生成申请码。") from None
        token = token.strip()
        with _updating(path.parent):
            result = _verify(installation, token)
            effective = _effective(result)
            try:
                old_token = _read(dest, _RECEIPT)
                if old_token == token:
                    return effective
                previous = _verify(installation, old_token)
            except (FileNotFoundError, _MalformedEnvelope):
                # Only a missing file or a clearly invalid container permits
                # recovery without a prior version. A transient lock, DPAPI
                # failure or verifier timeout must preserve the original.
                previous = None
            except (OSError, ValueError):
                raise ValueError(
                    "无法核验原凭证，已保留现有记录。请检查文件占用、账户和程序完整性。"
                ) from None
            if previous and result["revision"] <= previous["revision"]:
                raise ValueError("凭证版本未更新，已保留本机较新的记录。")
            if effective["state"] == "expired":
                raise ValueError("这份凭证已经过期，请核对原订单状态。")
            _save(dest, _RECEIPT, token)
            return effective


def activate_file(home, path):
    path = protection._file(path, output=False, suffix=".ytpass")
    with path.open("rb") as f:
        protection._verify_handle(f, path)
        data = f.read(2049)
    if not data.isascii():
        raise ValueError(_INVALID)
    return activate(home, data.decode("ascii"))


def status(home):
    if not edition.PAID:
        return {
            "paid": False,
            "state": "trial",
            "active": True,
            "message": "试用版可直接使用，不收费，无需激活。",
        }
    locked = {"paid": True, "state": "inactive", "active": False, "message": _DENIED}
    try:
        path, receipt = _paths(home)
        code = _install(path)
        data = _verify(code, _read(receipt, _RECEIPT))
        return _effective(data)
    except FileNotFoundError:
        return locked
    except (OSError, ValueError):
        return {**locked, "state": "invalid", "message": _BROKEN}


def require(home):
    if edition.PAID and not status(home)["active"]:
        raise ValueError(_DENIED)


def offers():
    """The trial ships with no merchant catalog or payment channel."""
    return {
        "offers": [],
        "provider_connected": False,
        "checkout_available": False,
        "message": "未发布任何收费方案，未连接支付渠道。",
    }
