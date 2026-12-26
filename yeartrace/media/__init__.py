"""Offline recognizers with isolated, size-limited native workers.

The queue, cache and source permissions are owned by the caller. Merely
importing this module, checking status or processing a file never downloads.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from ._lock import GROUPS
from ._store import (
    _ENGINES,
    _NEEDS,
    PackageError,
    cuda_revision,
    hardware,
    install,
    status,
    verified_paths,
)
from .prepare import InputError, read_local

__all__ = ["cuda_revision", "decode_audio", "fingerprint", "hardware", "install", "recognize", "status"]

_RECIPE = "yeartrace-media-v1"


def _options(kind: str, hw: dict, profile: str, device: str):
    if kind not in ("asr", "ocr") or profile not in ("auto", "lite", "standard", "skip"):
        raise ValueError("未知识别类型或性能模式。")
    if device not in ("cpu", "cuda", "whisper", "auto"):
        raise ValueError("未知设备类型。")
    chosen = hw["profile"] if profile == "auto" else profile
    engine = device if kind == "asr" and device in ("cuda", "whisper") else kind
    return chosen, engine


def fingerprint(kind: str, model_dir: Path, *, profile: str = "auto", device: str = "cpu") -> str:
    """Use with the source hash. Cached results outlive model removal or relocation."""
    hw = hardware()
    chosen, engine = _options(kind, hw, profile, device)
    groups = GROUPS.get(hw["platform"], {})
    revisions = [groups.get(name, ("missing", ()))[0] for name in _NEEDS[engine]]
    return hashlib.sha256("|".join((_RECIPE, chosen, engine, *revisions)).encode("ascii")).hexdigest()


def _child(kind, data, paths, profile, threads, seconds):
    # Native libraries only see their own process, media bytes and model roots.
    # Do not propagate unrelated API keys, Python hooks or backend search paths.
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"WINDIR", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    }
    if os.name == "nt":
        env["PATH"] = str(Path(env.get("SYSTEMROOT", r"C:\Windows")) / "System32")
    env.update(
        OMP_THREAD_LIMIT=str(threads),
        OMP_NUM_THREADS=str(threads),
        OPENBLAS_NUM_THREADS="1",
        MALLOC_ARENA_MAX="2",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
    )
    config = {"kind": kind, "paths": paths, "profile": profile, "threads": threads, "seconds": seconds}
    header = json.dumps(config).encode("ascii") + b"\n"
    command = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "-X",
        "utf8",
        str(Path(__file__).with_name("_worker.py")),
    ]
    flags = (
        subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    )
    timeout = {"audio": 90, "ocr": 120, "asr": max(seconds * 2, 180), "cuda": 720, "whisper": 720}[kind]
    child = subprocess.run(
        command,
        input=header + data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=Path(__file__).parent,
        timeout=timeout,
        creationflags=flags,
        check=False,
    )
    if child.returncode:
        raise InputError("识别进程异常退出，可能内存不足或缺少运行库。请使用轻量模式并检查组件。")
    if kind == "audio" and child.stdout.startswith(b"\0"):
        return child.stdout[1:]
    result = json.loads(child.stdout.decode("ascii"))
    if not isinstance(result, dict) or result.get("status") not in ("ok", "error", "skipped"):
        raise InputError("识别结果不可用。")
    return result


def decode_audio(data: bytes, model_dir: Path, *, max_seconds: int) -> bytes:
    """Local conversion for cloud preview. Never split, truncate, use the network or write PCM."""
    if len(data) > 24_000_000 or not 1 <= max_seconds <= 600:
        raise InputError("音频超过解码限制。")
    try:
        paths = verified_paths(model_dir, "audio")
        result = _child("audio", data, paths, "lite", 1, max_seconds)
        if isinstance(result, dict):
            raise InputError(result.get("reason") or "音频解码失败。")
        return result
    except PackageError as exc:
        raise InputError(str(exc)) from exc
    except InputError:
        raise
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise InputError("音频无法在本地安全解码。") from exc


def recognize(
    path: Path,
    kind: str,
    model_dir: Path,
    *,
    profile: str = "auto",
    device: str = "cpu",
    expected_sha256: str | None = None,
) -> dict:
    """One bounded item, no retries or implicit fallback to cloud services."""
    reply = {"status": "skipped", "text": "", "engine": "", "reason": "", "partial": False}
    hw = hardware()
    chosen, engine = _options(kind, hw, profile, device)
    reply.update(engine=_ENGINES[engine], profile=chosen, device="cuda" if engine == "cuda" else "cpu")
    available = hw["available_mb"]
    if chosen == "skip":
        reply["reason"] = "本次已选择跳过识别。" if profile == "skip" else "可用内存过低，请稍后重试。"
        return reply
    if 0 < available < (1024 if engine in ("cuda", "whisper") else 512):
        reply["reason"] = "可用内存过低，已跳过本项，请稍后继续。"
        return reply
    if engine == "cuda" and not hw["nvidia_detected"]:
        reply["reason"] = "未检测到 NVIDIA 驱动，请使用 CPU 识别。"
        return reply
    lite = chosen == "lite"
    try:
        paths = verified_paths(model_dir, engine)
        cap = (
            (16_000_000 if lite else 32_000_000)
            if kind == "ocr"
            else (24_000_000 if lite else 64_000_000)
        )
        data = read_local(Path(path), cap)
        if expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256:
            raise InputError("文件已变化，请更新索引后再识别。")
        threads = 1 if lite else hw["threads"]
        result = _child(engine, data, paths, chosen, threads, 300 if lite else 1200)
        reply.update(result)
    except (PackageError, InputError) as exc:
        reply["reason"] = str(exc)
    except subprocess.TimeoutExpired:
        reply["reason"] = "识别超时，本项已停止，可稍后继续。"
    except (OSError, ValueError, MemoryError):
        reply.update(status="error", reason="无法读取文件或启动识别进程，请检查文件权限与运行环境。")
    return reply
