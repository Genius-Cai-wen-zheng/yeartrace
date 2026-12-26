"""Pinned optional runtimes. Only install and the offline cache helper use HTTPS."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import stat
import sys
import sysconfig
import tarfile
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from ._lock import ASSETS, GROUPS

_ENGINES = {
    "audio": "miniaudio 1.73 + pysilk-mod 1.7.0",
    "asr": "Vosk 0.3.45 · small-cn 0.22",
    "ocr": "Tesseract fast · chi_sim + eng",
    "whisper": "whisper.cpp 1.9.2 · base Q5_1 · CPU",
    "cuda": "whisper.cpp 1.9.2 · base Q5_1 · CUDA 11.8",
}
_NEEDS = {
    "audio": ("audio",),
    "asr": ("audio", "asr"),
    "ocr": ("ocr",),
    "whisper": ("audio", "whisper"),
    "cuda": ("audio", "cuda"),
    "all": ("audio", "ocr", "asr"),
}
CUDA_LICENSE = "https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html"
# The Windows whisper.cpp CUDA archive requires cuBLAS but does not include it.
# Keep only the two runtime DLLs next to the CLI, never search the user's PATH.
_CUBLAS_ROOT = "libcublas-windows-x86_64-11.11.3.6-archive/"
_CUBLAS_FILES = {
    _CUBLAS_ROOT + "LICENSE": "NVIDIA-CUDA-LICENSE.txt",
    _CUBLAS_ROOT + "bin/cublas64_11.dll": "Release/cublas64_11.dll",
    _CUBLAS_ROOT + "bin/cublasLt64_11.dll": "Release/cublasLt64_11.dll",
}


class PackageError(Exception):
    """Safe local installation diagnosis, never includes signed redirect URLs."""


def _memory() -> tuple[int, int]:
    if os.name == "nt":

        class Memory(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_uint32),
                ("load", ctypes.c_uint32),
                ("total", ctypes.c_uint64),
                ("available", ctypes.c_uint64),
                ("rest", ctypes.c_uint64 * 5),
            ]

        state = Memory()
        state.length = ctypes.sizeof(state)
        api = ctypes.WinDLL("kernel32.dll", winmode=0x800)
        if api.GlobalMemoryStatusEx(ctypes.byref(state)):
            return state.total >> 20, state.available >> 20
        return 0, 0
    if sys.platform.startswith("linux"):
        with Path("/proc/meminfo").open(encoding="ascii") as info:
            values = {line.split(":")[0]: int(line.split()[1]) for line in info}
        total, available = values["MemTotal"] >> 10, values["MemAvailable"] >> 10
        with contextlib.suppress(ValueError, OSError):
            cgroup = Path("/sys/fs/cgroup")
            limit = int((cgroup / "memory.max").read_text()) >> 20
            used = int((cgroup / "memory.current").read_text()) >> 20
            total = min(total, limit)
            available = min(available, max(1, limit - used))
        return total, available
    return 0, 0


def _profile(total, available, cpus):
    if 0 < available < 512 or 0 < total < 1024:
        return "skip"
    if available < 3072 or total < 6144 or cpus < 4:
        return "lite"
    return "standard"


def hardware() -> dict:
    """Conservative on unknown machines. No WMI, shell or driver initialization."""
    try:
        total, available = _memory()
    except (OSError, ValueError, KeyError):
        total = available = 0
    cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    if hasattr(os, "sched_getaffinity"):
        with contextlib.suppress(OSError):
            cpus = min(cpus, len(os.sched_getaffinity(0)))
    profile = _profile(total, available, cpus)
    driver = False
    if os.name == "nt":
        root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        driver = (root / "nvcuda.dll").is_file()
    return {
        "platform": _target(),
        "cpu_count": cpus,
        "memory_mb": total,
        "available_mb": available,
        "profile": profile,
        "workers": 1,
        "threads": min(3, max(1, cpus // 2)) if profile == "standard" else 1,
        "nvidia_detected": driver,
    }


def _target():
    if (
        sys.implementation.name != "cpython"
        or sys.maxsize <= 2**32
        or platform.machine().lower() not in {"amd64", "x86_64"}
        or sysconfig.get_config_var("Py_GIL_DISABLED")
    ):
        return "unsupported"
    system = "windows" if os.name == "nt" else sys.platform
    return f"{system}-cp{sys.version_info.major}{sys.version_info.minor}"


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _safe_dir(path: Path, *, create=False) -> bool:
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        raise PackageError("模型目录须为本机普通目录。")
    for directory in (*reversed(path.parents), path):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            if not create:
                return False
            directory.mkdir(mode=0o700, exist_ok=True)
            info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or _linked(info):
            raise PackageError("模型目录不可使用链接、联接点或云端占位符。")
    return True


def _directory(base: Path, name: str, group) -> Path:
    # Keep multiple Python ABIs side by side for safe upgrades and rollback.
    return base / f"{name}-{group[0][:12]}"


def _tree(path: Path, component: str = "") -> str:
    """Include every extracted file. Reject hidden import paths and reparse points."""
    entries = []
    # Only the two independently pinned CUDA runtime archives need more space.
    remaining = 1_350_000_000 if component == "cuda" else 850_000_000
    pending = [path]
    count = 0
    while pending:
        directory = pending.pop()
        for child in directory.iterdir():
            count += 1
            info = child.lstat()
            if _linked(info) or count > 4096:
                raise PackageError("模型目录包含链接或异常文件。")
            if stat.S_ISDIR(info.st_mode):
                if len(child.relative_to(path).parts) > 12:
                    raise PackageError("模型目录层级异常。")
                pending.append(child)
                continue
            remaining -= info.st_size
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or remaining < 0:
                raise PackageError("模型文件类型或大小异常。")
            with child.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").digest()
            entries.append((child.relative_to(path).as_posix(), digest))
    checksum = hashlib.sha256()
    for name, digest in sorted(entries):
        checksum.update(name.encode("utf-8") + b"\0" + digest)
    return checksum.hexdigest()


def _ready(path, expected, component) -> bool:
    try:
        return _safe_dir(path) and _tree(path, component) == expected
    except (OSError, PackageError):
        return False


def _verified_file(path, size, sha) -> bool:
    try:
        info = path.lstat()
        if (
            _linked(info)
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size != size
        ):
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == sha
    except OSError:
        return False


class _HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlsplit(newurl)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise PackageError("拒绝非 HTTPS 模型地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def cache_asset(directory: Path, key: str, *, offline=False) -> Path:
    """Downloads are local content-addressed inputs, never pip or setup scripts."""
    _safe_dir(directory, create=True)
    url, size, sha = ASSETS[key]
    name = url.rsplit("/", 1)[-1]
    target = directory / name
    if _verified_file(target, size, sha):
        return target
    if offline:
        raise PackageError(f"离线缓存缺失或校验不符，需重新获取 {name}。")
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise PackageError("缓存目标不安全，拒绝写入。")
    opener = urllib.request.build_opener(_HTTPSOnly())
    # A temporary file on the same volume guarantees atomic replacement.
    with tempfile.TemporaryDirectory(dir=directory, prefix=".fetch-") as scratch:
        download = Path(scratch) / "payload"
        try:
            with opener.open(url, timeout=60) as source, download.open("xb") as output:
                received = 0
                while chunk := source.read(256 * 1024):
                    received += len(chunk)
                    if received > size:
                        raise PackageError(f"{name} 超过锁定大小。")
                    output.write(chunk)
        except (OSError, http.client.HTTPException, urllib.error.URLError, ValueError) as exc:
            raise PackageError(f"{name} 下载失败，请检查网络或使用离线缓存。") from exc
        if not _verified_file(download, size, sha):
            raise PackageError(f"{name} 长度或 SHA-256 不符，已拒绝安装。")
        os.replace(download, target)
    return target


def _linux_whisper(archive: Path, directory: Path) -> None:
    # Materialize only the required ELF binaries under stable SONAMEs. Ignore
    # links and all other upstream tools, including the HTTP server.
    destination = directory / "Release"
    destination.mkdir()
    names = {
        "whisper-cli": "whisper-cli",
        "libwhisper.so.1.9.2": "libwhisper.so.1",
        "libggml.so.0.18.1": "libggml.so.0",
        "libggml-base.so.0.18.1": "libggml-base.so.0",
        "LICENSE": "LICENSE",
    }
    with tarfile.open(archive, "r:gz") as tar:
        for row in tar:
            if not row.isfile() or row.size > 32_000_000:
                continue
            name = PurePosixPath(row.name).name
            if name in names:
                name = names[name]
            elif not re.fullmatch(r"libggml-cpu-[a-z0-9]+\.so", name):
                continue
            path = destination / name
            with tar.extractfile(row) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst, 256 * 1024)
            if name == "whisper-cli":
                path.chmod(0o700)


def _unpack(archive: Path, key: str, directory: Path) -> None:
    """Only audited archives reach this point. No links, ADS or path escapes."""
    if key == "whisper-linux":
        _linux_whisper(archive, directory)
        return
    if archive.suffix not in (".whl", ".zip"):
        shutil.copyfile(archive, directory / archive.name)
        return
    with zipfile.ZipFile(archive) as z:
        if len(z.infolist()) > 4096 or sum(row.file_size for row in z.infolist()) > 750_000_000:
            raise PackageError("安装包解压大小或文件数超限。")
        for member in z.infolist():
            name = member.filename
            if name != member.orig_filename:
                raise PackageError("安装包成员路径异常。")
            if member.is_dir():
                continue
            parts = PurePosixPath(name).parts
            if (
                not parts
                or PurePosixPath(name).is_absolute()
                or "\\" in name
                or ":" in name
                or any(p in ("", "..", ".") or p.endswith((" ", ".")) for p in parts)
                or any(
                    re.fullmatch(r"(?:con|nul|prn|aux|com\d|lpt\d)(?:\..*)?", p, re.IGNORECASE)
                    for p in parts
                )
                or stat.S_ISLNK(member.external_attr >> 16)
            ):
                raise PackageError("安装包路径异常，已停止。")
            if (
                key in ("whisper", "whisper-win")
                and name != "Release/whisper-cli.exe"
                and not name.endswith(".dll")
            ):
                continue
            if key == "whisper" and parts[-1] in {
                "cudart32_110.dll",
                "cuinj64_118.dll",
                "SDL2.dll",
                "parakeet.dll",
            }:
                continue
            if key == "cublas":
                if name not in _CUBLAS_FILES:
                    continue
                parts = PurePosixPath(_CUBLAS_FILES[name]).parts
            target = directory.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, 256 * 1024)


def _materialize(base: Path, name, group, cache: Path, offline: bool):
    digest, assets = group
    target = _directory(base, name, group)
    if _ready(target, digest, name):
        return
    _safe_dir(base, create=True)
    with tempfile.TemporaryDirectory(dir=base, prefix=".install-") as scratch:
        pending = Path(scratch) / "ready"
        pending.mkdir()
        for key in assets:
            _unpack(cache_asset(cache, key, offline=offline), key, pending)
        if _tree(pending, name) != digest:
            raise PackageError("解压后内容与锁定版本不符，已拒绝安装。")
        # Never destroy unknown content. Quarantine a stale directory only
        # after the replacement has been downloaded and fully verified.
        previous = None
        if _safe_dir(target):
            previous = base / f".invalid-{name}-{uuid.uuid4().hex[:12]}"
            os.replace(target, previous)
        try:
            os.replace(pending, target)
        except OSError:
            if previous is not None and not target.exists():
                os.replace(previous, target)
            raise


def select_groups(component, hw):
    if component == "auto":
        if hw["profile"] == "skip":
            return ()
        if 0 < hw["available_mb"] < 1024:
            return ("audio", "ocr")
        return _NEEDS["all"]
    if component not in _NEEDS:
        raise PackageError("未知识别组件。")
    return _NEEDS[component]


def cuda_revision() -> str:
    """A queued consent covers one platform, license and exact GPU download set."""
    target = _target()
    groups = GROUPS.get(target, {})
    manifest = [target, CUDA_LICENSE]
    for name in _NEEDS["cuda"]:
        if name not in groups:
            raise ValueError("当前平台没有可用的 CUDA 组件，请使用 CPU。")
        tree, assets = groups[name]
        manifest.append([name, tree, [(key, *ASSETS[key]) for key in assets]])
    return hashlib.sha256(json.dumps(manifest, separators=(",", ":")).encode()).hexdigest()


def verified_paths(model_dir: Path, component: str) -> dict:
    """Verify prior to every isolated child launch, even when status was checked."""
    definitions = GROUPS.get(_target(), {})
    result = {}
    for name in _NEEDS[component]:
        if name not in definitions:
            raise PackageError("当前平台没有此组件的固定版本，请使用 Windows x64 安装包。")
        group = definitions[name]
        path = _directory(Path(model_dir), name, group)
        if not _ready(path, group[0], name):
            raise PackageError(
                f"本地 {name} 未安装或校验失败，请运行 models install --component {component}。"
            )
        result[name] = str(path)
    return result


def status(model_dir: Path) -> dict:
    hw = hardware()
    groups = GROUPS.get(hw["platform"], {})
    ready = {
        name: _ready(_directory(Path(model_dir), name, group), group[0], name)
        for name, group in groups.items()
    }
    result = {"hardware": hw}
    for component, label in _ENGINES.items():
        needs = _NEEDS[component]
        supported = all(key in groups for key in needs)
        complete = all(ready.get(key) for key in needs)
        reason = ""
        if not supported:
            reason = "当前平台没有锁定的可选版本。"
        elif not complete:
            reason = "组件缺失或校验失败。"
        elif component == "cuda" and not hw["nvidia_detected"]:
            reason = "已安装，未检测到 NVIDIA 驱动。"
            complete = False
        size = sum(ASSETS[a][1] for key in needs if key in groups for a in groups[key][1])
        result[component] = {
            "ready": complete,
            "engine": label,
            "reason": reason,
            "download_bytes": size if supported else 0,
        }
        if component == "cuda" and supported:
            result[component]["license_url"] = CUDA_LICENSE
    return result


def install(
    model_dir: Path,
    component: str = "auto",
    *,
    cache_dir: Path | None = None,
    offline: bool = False,
) -> dict:
    """Explicit call only. Keep completed packages even if a sibling fails."""
    base = Path(model_dir).absolute()
    cache = Path(cache_dir).absolute() if cache_dir else base / "downloads"
    installed, errors = [], []
    result = {"status": "error", "installed": installed, "reason": ""}
    hw = hardware()
    groups = GROUPS.get(hw["platform"], {})
    try:
        names = select_groups(component, hw)
    except PackageError as exc:
        result["reason"] = str(exc)
        return result
    if not names:
        result.update(status="skipped", reason="内存紧张，保留本地索引功能，稍后可单独安装。")
        return result
    if not all(key in groups for key in names):
        result["reason"] = "当前平台没有锁定的识别组件。请使用 Windows x64 安装包。"
        return result
    for name in names:
        try:
            _materialize(base, name, groups[name], cache, offline)
            installed.append(name)
        except PackageError as exc:
            errors.append(f"{name} · {exc}")
        except (OSError, zipfile.BadZipFile, tarfile.TarError, RuntimeError):
            errors.append(f"{name} · 请检查磁盘空间、目录权限或缓存。")
    result["status"] = "error" if errors else "ok"
    result["reason"] = " ".join(errors)
    result["components"] = status(base)
    return result
