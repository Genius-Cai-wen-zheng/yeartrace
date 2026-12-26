"""Prepare a single in-memory upload. Never follow URLs or send paths."""

from __future__ import annotations

import io
import os
import re
import stat
import struct
import wave
import zlib
from pathlib import Path


class InputError(ValueError):
    """Contains only a local, safe-to-display message."""


def read_local(path: Path, limit: int) -> bytes:
    """Read one bounded, regular, non-linked file. The caller also checks scope."""
    path = Path(path)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path).startswith(("//", "\\\\"))
        or (os.name == "nt" and ":" in str(path)[2:])
    ):
        raise InputError("请使用已授权的本机普通文件。")
    for ancestor in (*reversed(path.parents), path):
        info = ancestor.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise InputError("请先将文件存到本地，不能使用链接或云端占位文件。")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise InputError("仅支持普通文件。")
    if not 0 < info.st_size <= limit:
        raise InputError(f"文件为空或超过 {limit // 1_000_000} MB 上限。")
    with path.open("rb") as src:
        opened = os.fstat(src.fileno())
        if not os.path.samestat(info, opened):
            raise InputError("读取时文件发生变化，请重新选择。")
        data = src.read(limit + 1)
        after = os.fstat(src.fileno())
        if len(data) != info.st_size or info.st_mtime_ns != after.st_mtime_ns:
            raise InputError("读取时文件发生变化，请重新选择。")
    return data


def audio_snapshot(raw: bytes, model_dir: Path | None, max_seconds: int) -> tuple[bytes, int, int]:
    """Return clean WAV, rate and sample count. Refuse truncation or splitting."""
    if raw.startswith(b"RIFF") and raw[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw), "rb") as src:
                frames = src.getnframes()
                rate = src.getframerate()
                if (
                    src.getnchannels() == 1
                    and src.getsampwidth() == 2
                    and rate in (8000, 16000)
                    and src.getcomptype() == "NONE"
                ):
                    if not 0 < frames <= rate * max_seconds:
                        raise InputError(f"音频为空或超过 {max_seconds} 秒。本次不拆分上传。")
                    pcm = src.readframes(frames)
                    if len(pcm) != frames * 2:
                        raise InputError("音频数据不完整。")
                    return pcm_to_wav(pcm, rate), rate, frames
        except (wave.Error, EOFError, struct.error, OSError):
            raise InputError("WAV 文件损坏或编码不支持。") from None

    if not model_dir:
        raise InputError("请使用 8/16 kHz 单声道 16 位 PCM WAV，或安装本地音频解码组件。")
    from . import decode_audio

    pcm = decode_audio(raw, model_dir, max_seconds=max_seconds)
    if not pcm or len(pcm) % 2 or len(pcm) > 32_000 * max_seconds:
        raise InputError(f"无法核对时长，或音频超过 {max_seconds} 秒。未发送。")
    return pcm_to_wav(pcm, 16000), 16000, len(pcm) // 2


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return stream.getvalue()


def image_snapshot(data: bytes) -> bytes:
    """Discard comments, EXIF, GPS, thumbnails, text chunks and trailing bytes.

    This does not hide what is visible in the image or pixel-level steganography.
    Accept a conservative common subset of the vendors' supported formats.
    """
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return _png(data)
        if data.startswith(b"\xff\xd8"):
            return _jpeg(data)
    except (IndexError, struct.error):
        raise InputError("图片数据不完整。") from None
    raise InputError("云端当前只接收有效的单张 PNG 或 JPEG 图片。")


def _dimensions(width: int, height: int) -> None:
    if (
        min(width, height) < 16
        or max(width, height) > 4096
        or max(width, height) >= 50 * min(width, height)
    ):
        raise InputError("图片须为 16 至 4096 像素，最长边小于短边的 50 倍。")


def _png(data: bytes) -> bytes:
    out = bytearray(data[:8])
    pos = 8
    has_data = False
    for i in range(4096):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 12 + size
        if (
            end > len(data)
            or zlib.crc32(data[pos + 4 : end - 4]) != struct.unpack_from(">I", data, end - 4)[0]
        ):
            break
        if i == 0 and kind == b"IHDR" and size == 13:
            _dimensions(*struct.unpack_from(">II", data, pos + 8))
        elif i == 0 or kind in (b"IHDR", b"acTL", b"fcTL", b"fdAT"):
            break
        elif kind == b"IEND" and size == 0 and has_data:
            return bytes(out) + data[pos:end]
        elif kind == b"IDAT":
            has_data |= size > 0
        elif kind not in (b"PLTE", b"tRNS"):
            if not 97 <= kind[0] <= 122:  # unknown critical chunk
                break
            pos = end
            continue
        out.extend(data[pos:end])
        pos = end
    raise InputError("PNG 格式不完整，或图片包含多帧。")


# Byte-stuffed data and restart markers are part of a JPEG entropy-coded scan.
_SCAN_END = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


def _jpeg(data: bytes) -> bytes:
    out = bytearray(data[:2])
    pos = 2
    dimensions = scan = False
    for _ in range(4096):
        if data[pos] != 0xFF:
            break
        while data[pos + 1] == 0xFF:
            pos += 1
        marker = data[pos + 1]
        if marker == 0xD9 and dimensions and scan:
            return bytes(out) + b"\xff\xd9"
        size = struct.unpack_from(">H", data, pos + 2)[0]
        end = pos + 2 + size
        if size < 2 or end > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2):
            if size < 8 or dimensions:
                break
            _dimensions(*struct.unpack_from(">HH", data, pos + 5))
            dimensions = True
        elif marker == 0xFE or 0xE0 <= marker <= 0xEF:
            pos = end
            continue
        elif marker == 0xDA:
            match = _SCAN_END.search(data, end)
            if not dimensions or not match or match.start() == end:
                break
            scan = True
            end = match.start()
        elif marker not in (0xC4, 0xDB, 0xDD):
            break
        out.extend(data[pos:end])
        pos = end
    raise InputError("JPEG 文件不完整，或使用了不支持的编码。")
