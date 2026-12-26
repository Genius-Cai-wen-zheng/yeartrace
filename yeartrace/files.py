"""Bounded text extraction. Files remain in place, and are never executed."""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from .chats import CST
from .db import dump

ASR = {".wav", ".mp3", ".flac", ".ogg", ".silk", ".slk"}
OCR = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
TEXT = {".md", ".markdown", ".txt", ".csv", ".tsv", ".log", ".rst"}
OFFICE = {".docx", ".xlsx", ".pptx", ".docm", ".xlsm", ".pptm", ".odt", ".ods", ".odp"}
LEGACY = {".doc", ".xls", ".ppt", ".rtf", ".wps", ".et", ".dps", ".m4a", ".amr", ".aac", ".pdf"}
SUPPORTED = TEXT | OFFICE | LEGACY | ASR | OCR
LIMIT = 64000
MAX_FILE = 512 * 1024**2
MAX_PDF = 32 * 1024**2


def safe_path(path, home, *, directory=False):
    text = str(path)
    if (
        not text
        or "\0" in text
        or text.startswith(("\\\\", "//"))
        or (os.name == "nt" and ":" in text[2:])
    ):
        raise ValueError("请使用本机常规路径，不能使用网络、设备或数据流路径")
    path = Path(path).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("需要绝对路径，且不能包含上级跳转")
    if os.name == "nt":
        # Test the drive type before the first filesystem read. UNC syntax alone
        # does not detect shares assigned to a local drive letter.
        from .protection import _local_path

        _local_path(path)
    if path == Path(path.anchor) or (directory and path == Path.home()):
        raise ValueError("范围过大，请选择具体工作子目录")
    for part in (*reversed(path.parents), path):
        s = part.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
            raise ValueError("跳过符号链接、联接点或云端占位文件")
    if path.resolve().is_relative_to(Path(home).resolve()):
        raise ValueError("禁止读取年迹自己的数据目录")
    if directory and not stat.S_ISDIR(s.st_mode):
        raise ValueError("请选择文件夹")
    if not directory and (not stat.S_ISREG(s.st_mode) or s.st_nlink > 1):
        raise ValueError("仅支持普通文件，不读取硬链接")
    return path


def media_kind(path):
    ext = Path(path).suffix.lower()
    return "ocr" if ext in OCR else "asr" if ext in ASR else ""


def family(name):
    stem = unicodedata.normalize("NFKC", Path(name).stem).casefold()
    return re.sub(
        r"(?:[\s._()\-]*(?:v(?:er)?\d+(?:\.\d+)*|第?\d+版|修订版?|终稿|最终版?|初稿|副本|定稿|草稿|final|\(\d+\)))+[\s)]*$",
        "",
        stem,
    ).strip("-_ .")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def iso(stamp):
    return datetime.fromtimestamp(stamp, CST).strftime("%Y-%m-%d %H:%M:%S")


def read_text(path):
    with path.open("rb") as f:
        b = f.read(LIMIT * 4 + 8)
    for enc in ("utf-16",) if b.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030"):
        try:
            import codecs

            s = codecs.getincrementaldecoder(enc)().decode(b, final=len(b) < LIMIT * 4 + 8)
            if "\0" in s:
                break
            return s[:LIMIT], ("正文已截断" if len(s) > LIMIT else "")
        except UnicodeError:
            pass
    return "", "无法确定文本编码"


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def xml_text(z, entry):
    raw = z.read(entry)
    if b"<!DOCTYPE" in raw.upper().replace(b"\x00", b"") or b"<!ENTITY" in raw.upper().replace(
        b"\x00", b""
    ):
        raise ValueError("不处理 XML 外部实体")
    return ET.fromstring(raw)


def read_office(path):
    with zipfile.ZipFile(path) as z:
        if len(z.infolist()) > 10000:
            raise ValueError("压缩包条目过多")
        selected = []
        for info in z.infolist():
            if re.fullmatch(
                r"(?:word/(?:document|header\d+|footer\d+|footnotes)|ppt/(?:slides/slide|notesSlides/notesSlide)\d+|xl/(?:worksheets/sheet\d+|sharedStrings)|content)\.xml",
                info.filename,
            ):
                selected.append(info)
        if len({i.filename for i in selected}) != len(selected):
            raise ValueError("Office 部件重复")
        if sum(i.file_size for i in selected) > 32 * 1024**2 or any(
            i.file_size > 8 * 1024**2 for i in selected
        ):
            raise ValueError("Office XML 超限，保留文件元数据")
        if not selected:
            raise ValueError("未找到可解析的 Office 正文")
        strings = []
        parts = []
        length = 0
        for entry in sorted(
            selected,
            key=lambda i: (
                i.filename != "xl/sharedStrings.xml",
                re.sub(r"\d+", lambda m: m[0].zfill(7), i.filename),
            ),
        ):
            doc = xml_text(z, entry)
            if entry.filename == "xl/sharedStrings.xml":
                strings = ["".join(x.text or "" for x in item.iter() if _tag(x) == "t") for item in doc]
                continue
            for elem in doc.iter():
                tag = _tag(elem)
                if tag == "row" and entry.filename.startswith("xl/"):
                    cells = []
                    row_len = 0
                    for cell in elem:
                        if _tag(cell) != "c":
                            continue
                        v = "".join(x.text or "" for x in cell.iter() if _tag(x) in ("v", "t"))
                        if cell.get("t") == "s":
                            if not v.isdigit() or int(v) >= len(strings):
                                raise ValueError("共享字符串缺失")
                            v = strings[int(v)]
                        if v:
                            cells.append(v)
                            row_len += len(v) + 3
                            if row_len + length > LIMIT + 4:
                                break
                    s = " | ".join(cells)
                elif tag in ("p", "h"):
                    s = (
                        "".join(elem.itertext())
                        if entry.filename == "content.xml"
                        else "".join(x.text or "" for x in elem.iter() if _tag(x) == "t")
                    )
                else:
                    continue
                if s:
                    parts.append(s)
                    length += len(s) + 1
                    if length > LIMIT:
                        return "\n".join(parts)[:LIMIT], "正文已截断"
        return "\n".join(parts), ("" if parts else "文档未提取到可读文字")


def pdf_worker(path):
    if os.name == "posix":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    elif os.name == "nt":
        # Bound decompression and document parser allocations in this disposable process.
        import ctypes as ct

        kernel = ct.WinDLL("kernel32")
        kernel.CreateJobObjectW.restype = ct.c_void_p
        job = ct.c_void_p(kernel.CreateJobObjectW(None, None))
        if ct.sizeof(ct.c_void_p) != 8:
            raise ValueError("PDF 需要 64 位环境")
        buf = ct.create_string_buffer(144)
        ct.c_uint32.from_buffer(buf, 16).value = 0x100
        ct.c_uint64.from_buffer(buf, 112).value = 512 * 1024**2
        if (
            not job
            or not kernel.SetInformationJobObject(job, 9, buf, len(buf))
            or not kernel.AssignProcessToJobObject(job, ct.c_void_p(-1))
        ):
            raise ValueError("无法设置 PDF 内存上限")
    from pypdf import PdfReader

    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        return "", "受密码保护的 PDF"
    output = ""
    missing = 0
    for n, page in enumerate(reader.pages):
        if n >= 120 or len(output) > LIMIT:
            return output[:LIMIT], "PDF 页数或正文已截断"
        content = page.extract_text() or ""
        if not content.strip():
            missing += 1
        output += content + "\n"
    return output[:LIMIT], (
        "部分页面无文本，扫描页需另行 OCR"
        if missing or not output.strip()
        else "正文已截断"
        if len(output) > LIMIT
        else ""
    )


def read_pdf(path):
    if path.stat().st_size > MAX_PDF:
        return "", "PDF 超过 32 MiB"
    try:
        # Do not use the source file's parent as cwd or Python import root.
        r = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "yeartrace._pdf", str(path)],
            capture_output=True,
            cwd=Path(__file__).resolve().parent.parent,
            timeout=25,
            check=True,
        )
        return json.loads(r.stdout)
    except (subprocess.SubprocessError, ValueError):
        return "", "PDF 读取失败、资源受限或缺少 pypdf"


def extract(path):
    ext = path.suffix.lower()
    try:
        if ext in TEXT:
            return read_text(path)
        if ext in OFFICE:
            return read_office(path)
        if ext == ".pdf":
            return read_pdf(path)
        if media_kind(path):
            return "", ""
        return "", "旧版或不支持的格式，仅索引元数据。可另存为现代 Office 或常用音频格式"
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        KeyError,
        RuntimeError,
        UnicodeError,
        ValueError,
        NotImplementedError,
    ):
        return "", "文档受保护、损坏或超出安全解析限制，仅保留元数据"


def file_row(c, path, config):
    s = path.stat()
    stamp = iso(s.st_mtime)
    created = iso(s.st_birthtime) if hasattr(s, "st_birthtime") else ""
    if not config.get("all_dates") and not config["start"] <= stamp[:10] <= config["end"]:
        return None, "不在指定修改时间范围"
    if s.st_size > MAX_FILE:
        return None, "文件超过 512 MiB"
    previous = c.execute(
        "SELECT * FROM evidence WHERE source=? AND locator='file' AND active=1", (str(path),)
    ).fetchone()
    if previous and not config.get("rehash"):
        meta = json.loads(previous["meta"])
        if (meta.get("mtime_ns"), meta.get("size"), meta.get("ctime_ns")) == (
            s.st_mtime_ns,
            s.st_size,
            s.st_ctime_ns,
        ) and (not config["project"] or previous["project"] == config["project"]):
            return None, "未变化"
    sha = digest(path)
    existing = c.execute(
        "SELECT body,warning FROM evidence WHERE kind='file' AND sha=? AND subtype=? LIMIT 1",
        (sha, path.suffix.lower()),
    ).fetchone()
    body, warning = tuple(existing) if existing and not config.get("rehash") else extract(path)
    after = path.stat()
    if (after.st_size, after.st_mtime_ns, after.st_ino) != (s.st_size, s.st_mtime_ns, s.st_ino):
        raise ValueError("索引时文件已变更，请重试")
    return {
        "kind": "file",
        "stamp": stamp,
        "source": str(path),
        "locator": "file",
        "signature": sha + ":" + str(s.st_mtime_ns),
        "project": config["project"],
        "title": path.name,
        "body": body,
        "subtype": path.suffix.lower(),
        "sha": sha,
        "warning": warning,
        "meta": dump(
            {
                "size": s.st_size,
                "mtime_ns": s.st_mtime_ns,
                "ctime_ns": s.st_ctime_ns,
                "created": created,
                "modified": stamp,
                "family": family(path.name),
                "media": media_kind(path),
            }
        ),
    }, warning
