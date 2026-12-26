"""Short-lived, low-priority native worker. No user filenames in argv or logs."""

from __future__ import annotations

import contextlib
import ctypes as ct
import io
import json
import os
import re
import struct
import subprocess
import sys
import warnings
import wave
from pathlib import Path

_SAMPLE_RATE = 16000
_CHUNK = 8000  # 250 ms of 16-bit mono PCM
_MAX_TEXT = 64_000
_JOB = None


class Rejected(Exception):
    """Safe static message destined for the local operator."""


def _limit_memory(megabytes: int) -> bool:
    """A job may already be restricted by the host. Keep input limits in all cases."""
    global _JOB
    try:
        if os.name == "nt":
            from ctypes import wintypes as win

            class Basic(ct.Structure):
                _fields_ = [
                    ("time", ct.c_int64 * 2),
                    ("flags", win.DWORD),
                    ("minimum", ct.c_size_t),
                    ("maximum", ct.c_size_t),
                    ("active", win.DWORD),
                    ("affinity", ct.c_size_t),
                    ("priority", win.DWORD),
                    ("sched", win.DWORD),
                ]

            class Limits(ct.Structure):
                _fields_ = [
                    ("basic", Basic),
                    ("io", ct.c_uint64 * 6),
                    ("process_memory", ct.c_size_t),
                    ("more", ct.c_size_t * 3),
                ]

            api = ct.WinDLL("kernel32.dll", winmode=0x800)
            api.CreateJobObjectW.argtypes = [ct.c_void_p, win.LPCWSTR]
            api.CreateJobObjectW.restype = win.HANDLE
            api.SetInformationJobObject.argtypes = [win.HANDLE, ct.c_int, ct.c_void_p, win.DWORD]
            api.AssignProcessToJobObject.argtypes = [win.HANDLE, win.HANDLE]
            api.GetCurrentProcess.restype = win.HANDLE
            limits = Limits()
            limits.basic.flags = 0x100 | 0x2000  # process memory and kill descendants on close
            limits.process_memory = megabytes << 20
            _JOB = api.CreateJobObjectW(None, None)
            return bool(
                _JOB
                and api.SetInformationJobObject(_JOB, 9, ct.byref(limits), ct.sizeof(limits))
                and api.AssignProcessToJobObject(_JOB, api.GetCurrentProcess())
            )

        import resource

        with contextlib.suppress(OSError):
            os.nice(10)
        current, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = megabytes << 20
        if current != resource.RLIM_INFINITY:
            limit = min(limit, current)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
        return True
    except (OSError, ValueError, ImportError):
        return False


def _silk(data: bytes):
    """Bound envelope length and frame count before invoking the speech decoder."""
    pos = 10 if data.startswith(b"\x02") else 9
    count = 0
    while pos < len(data):
        if pos + 2 > len(data):
            raise Rejected("SILK 语音数据不完整。")
        size = struct.unpack_from("<h", data, pos)[0]
        pos += 2
        if size == -1 and pos == len(data):
            break
        if not 0 < size <= 1250 or pos + size > len(data):
            raise Rejected("SILK 语音分帧不受支持或不完整。")
        count += 1
        if count > 6000:
            raise Rejected("SILK 语音过长，请先转为 WAV。")
        pos += size
    if not count:
        raise Rejected("SILK 语音为空。")
    import pysilk

    return pysilk.decode(data, sample_rate=_SAMPLE_RATE)


def _decoded(data):
    if data.startswith((b"#!SILK_V3", b"\x02#!SILK_V3")):
        pcm = _silk(data)
        for pos in range(0, len(pcm), _CHUNK):
            yield pcm[pos : pos + _CHUNK]
    else:
        import miniaudio

        with contextlib.closing(
            miniaudio.stream_memory(
                data,
                nchannels=1,
                sample_rate=_SAMPLE_RATE,
                frames_to_read=_CHUNK // 2,
            )
        ) as frames:
            for frame in frames:
                yield frame.tobytes()


def _chunks(data, seconds, info, *, strict):
    remaining = seconds * 2 * _SAMPLE_RATE
    total = 0
    try:
        for chunk in _decoded(data):
            if len(chunk) % 2 or not chunk:
                raise Rejected("音频解码不完整。")
            if len(chunk) > remaining:
                if strict:
                    raise Rejected(f"音频超过 {seconds} 秒，本次不拆分上传。")
                if remaining:
                    yield chunk[:remaining]
                info.update(partial=True, reason=f"仅识别前 {seconds} 秒，请核对原始录音。")
                break
            yield chunk
            total += len(chunk)
            remaining -= len(chunk)
    except (ImportError, RuntimeError) as exc:
        raise Rejected("解码器启动失败，请检查组件和 Microsoft VC++ x64 运行库。") from exc
    except Rejected:
        raise
    except Exception as exc:
        raise Rejected("音频不完整、格式不受支持，或无法转换为 PCM。") from exc
    if not total:
        raise Rejected("没有可解码的语音。")


def _vosk(path: str, chunks) -> str:
    """Stable C ABI. Do not import Vosk's Python wrapper or its network helpers."""
    os.chdir(path)
    filename = "libvosk.dll" if os.name == "nt" else "libvosk.so"
    api = ct.CDLL(str(Path(path) / "vosk" / filename))
    ptr = ct.c_void_p
    declarations = {
        "vosk_set_log_level": (None, [ct.c_int]),
        "vosk_model_new": (ptr, [ct.c_char_p]),
        "vosk_model_free": (None, [ptr]),
        "vosk_recognizer_new": (ptr, [ptr, ct.c_float]),
        "vosk_recognizer_free": (None, [ptr]),
        "vosk_recognizer_accept_waveform": (ct.c_int, [ptr, ct.c_char_p, ct.c_int]),
        "vosk_recognizer_result": (ct.c_char_p, [ptr]),
        "vosk_recognizer_final_result": (ct.c_char_p, [ptr]),
    }
    for name, (return_type, args) in declarations.items():
        func = getattr(api, name)
        func.restype, func.argtypes = return_type, args
    api.vosk_set_log_level(-1)
    # ASCII relative paths also work with older C runtimes on non-ASCII user profiles.
    model = api.vosk_model_new(b"vosk-model-small-cn-0.22")
    if not model:
        raise Rejected("无法载入本地语音模型。")
    rec = None
    lines = []
    try:
        rec = api.vosk_recognizer_new(model, _SAMPLE_RATE)
        if not rec:
            raise Rejected("语音识别器初始化失败。")
        for pcm in chunks:
            state = api.vosk_recognizer_accept_waveform(rec, pcm, len(pcm))
            if state < 0:
                raise Rejected("语音识别未完成。")
            if state:
                lines.append(json.loads(api.vosk_recognizer_result(rec)).get("text", ""))
        lines.append(json.loads(api.vosk_recognizer_final_result(rec)).get("text", ""))
    finally:
        if rec:
            api.vosk_recognizer_free(rec)
        api.vosk_model_free(model)
    return "\n".join(line.strip() for line in lines if line.strip())


def _whisper(path, chunks, threads, *, gpu) -> str:
    """Pass PCM via stdin to pinned whisper.cpp. Never persist decoded speech."""
    stream = io.BytesIO()
    audible = False
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, _SAMPLE_RATE, 0, "NONE", "NONE"))
        for part in chunks:
            if not audible:
                audible = any(abs(sample) > 128 for sample in memoryview(part).cast("h"))
            wav.writeframesraw(part)
    if not audible:
        raise Rejected("音频静音或音量过低，请核对原件。")
    executable = Path(path) / "Release" / ("whisper-cli.exe" if os.name == "nt" else "whisper-cli")
    completed = subprocess.run(
        [
            str(executable),
            "-m",
            "../ggml-base-q5_1.bin",
            "-l",
            "zh",
            "-t",
            str(threads),
            "-nt",
            *([] if gpu else ["-ng"]),
            # In 1.9.2 an input basename of '-' disables stdout callbacks.
            # No file output switches are set, so no artifact is written.
            "-of",
            "transcript",
            "-f",
            "-",
        ],
        cwd=executable.parent,
        input=stream.getvalue(),
        capture_output=True,
        timeout=660,
        creationflags=(subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW)
        if os.name == "nt"
        else 0,
        check=False,
    )
    if completed.returncode:
        raise Rejected("Whisper 未完成，请检查 CPU、内存或 Microsoft VC++ 运行库。")
    if gpu and not re.search(rb"using (?:device )?CUDA\d", completed.stderr, re.IGNORECASE):
        raise Rejected("未确认 CUDA 成功工作，请检查显卡驱动或改用 CPU 识别。")
    return completed.stdout.decode("utf-8").strip()


def _ocr(path, data, lite, info):
    os.chdir(path)
    sys.path.insert(0, path)
    import tesserocr
    from PIL import Image, ImageOps

    cap = 16_000_000 if lite else 32_000_000
    Image.MAX_IMAGE_PIXELS = cap
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    try:
        with Image.open(
            io.BytesIO(data), formats=("PNG", "JPEG", "GIF", "BMP", "WEBP", "TIFF")
        ) as source:
            if not 0 < source.width * source.height <= cap or max(source.size) > 32_768:
                raise Rejected("图片像素过多，请缩小图片或切换识别模式。")
            if getattr(source, "is_animated", False):
                info.update(partial=True, reason="多帧或多页图片只处理了首帧。")
            edge = 1600 if lite else 3200
            source.thumbnail((edge, edge))
            ImageOps.exif_transpose(source, in_place=True)
            if "A" in source.getbands() or "transparency" in source.info:
                rgba = source.convert("RGBA")
                gray = Image.new("L", rgba.size, 255)
                gray.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
            else:
                gray = source.convert("L")
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise Rejected("图片超过当前安全像素上限。") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise Rejected("图片损坏或编码不支持。") from exc

    language = "chi_sim" if lite else "chi_sim+eng"
    psm = tesserocr.PSM.SINGLE_BLOCK if lite or gray.width > gray.height * 3 else tesserocr.PSM.AUTO
    with tesserocr.PyTessBaseAPI(path=".", lang=language, psm=psm) as api:
        pixels = gray.tobytes()
        api.SetImageBytes(pixels, gray.width, gray.height, 1, gray.width)
        api.SetSourceResolution(180)
        text = api.GetUTF8Text()
        if not text.strip() and not lite:
            api.SetPageSegMode(tesserocr.PSM.SPARSE_TEXT)
            text = api.GetUTF8Text()
        info["confidence"] = int(api.MeanTextConf())
    return text


def _run(config: dict, data: bytes) -> dict | bytes:
    kind, paths = config["kind"], config["paths"]
    lite = config["profile"] == "lite"
    cap = {
        "ocr": 512 if lite else 896,
        "asr": 768 if lite else 1280,
        "cuda": 4096,
        "whisper": 1400,
        "audio": 384,
    }[kind]
    # Vosk on Linux maps a large native thread pool during model setup.
    # RLIMIT_AS includes reserved (untouched) stacks, unlike Windows commit limits.
    if sys.platform == "linux" and kind == "asr":
        cap = max(cap, 2048)
    info = {"partial": False, "reason": "", "memory_limited": _limit_memory(cap)}
    if kind == "ocr":
        text = _ocr(paths["ocr"], data, lite, info)
    else:
        sys.path.insert(0, paths["audio"])
        parts = _chunks(data, config["seconds"], info, strict=kind == "audio")
        if kind == "audio":
            return b"\0" + b"".join(parts)
        if kind in ("cuda", "whisper"):
            text = _whisper(paths[kind], parts, config["threads"], gpu=kind == "cuda")
        else:
            text = _vosk(paths["asr"], parts)
    text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", text).strip()
    if not text:
        raise Rejected("没有识别出可靠的文字，请核对原件。")
    if len(text) > _MAX_TEXT:
        info["partial"] = True
        info["reason"] += "识别结果仅保留前 64000 字。"
    return {"status": "ok", "text": text[:_MAX_TEXT], **info}


def main():
    try:
        config = json.loads(sys.stdin.buffer.readline(32768))
        data = sys.stdin.buffer.read()
        reply = _run(config, data)
    except Rejected as exc:
        reply = {"status": "skipped", "reason": str(exc)}
    except (ImportError, OSError):
        reply = {
            "status": "error",
            "reason": "原生组件未能加载，请核对组件和 Microsoft VC++ x64 运行库。",
        }
    except MemoryError:
        reply = {"status": "skipped", "reason": "资源不足，请稍后重试或使用轻量模式。"}
    except Exception:  # noqa: BLE001 - native worker boundary, never export private errors
        reply = {"status": "error", "reason": "识别进程无法处理此文件，请检查格式与运行环境。"}
    raw = reply if isinstance(reply, bytes) else json.dumps(reply).encode("ascii")
    sys.stdout.buffer.write(raw)


def _bound_thread_stacks():
    # glibc reads RLIMIT_STACK at process startup. Kaldi may briefly reserve
    # one stack per physical host CPU, even inside a tiny Linux container.
    # Re-exec before consuming stdin so that the address-space cap stays useful.
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
        if soft == resource.RLIM_INFINITY or soft > 2 << 20:
            resource.setrlimit(resource.RLIMIT_STACK, (2 << 20, hard))
            os.execv(sys.executable, sys.orig_argv)


if __name__ == "__main__":
    _bound_thread_stacks()
    main()
