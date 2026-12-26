"""Render the self-contained YearTrace first-run page without running release files."""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXE = "YearTrace-Setup-x64.exe"
PROMPT = "YearTrace-Agent.txt"
CHECKSUMS = "SHA256SUMS.txt"
SCREENS = (
    (
        "review",
        "年度回顾",
        "先看哪些事项已经确认，哪些还要复核。打开条目检查聊天和文件，不能只凭修改时间认定完成日期。",
    ),
    (
        "channels",
        "会话筛选",
        "在本机优先检查工作群、项目和汇报对象。6 个演示会话里包含家庭群，练习只勾选有工作线索的会话。",
    ),
    (
        "projects",
        "项目进展",
        "查看项目里程碑、协作人和成果。核对工作证据后再确认，团队成果和个人贡献分开记录。",
    ),
)


def revision(commit: str | None) -> str:
    if commit is not None:
        if not re.fullmatch("[0-9a-fA-F]{40}", commit):
            raise ValueError("--commit 需要完整的 40 位十六进制提交号")
        return commit[:12].lower()
    # An extracted archive might itself be inside an unrelated Git checkout.
    if not (ROOT / ".git").exists():
        raise ValueError("源码归档请通过 --commit 指定完整提交号")
    result = subprocess.run(
        ["git", "rev-parse", "--short=12", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    sha = result.stdout.strip()
    if not re.fullmatch("[0-9a-f]{12,40}", sha):
        raise ValueError("无法确定当前提交号，请通过 --commit 指定")
    return sha[:12]


def release_file(dist: Path, name: str) -> Path:
    path = dist / name
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not info.st_size
    ):
        raise ValueError(f"{name} 必须是非空的本机普通文件")
    return path


def verify(dist: Path) -> tuple[str, int, str]:
    """Read only the two fixed inputs. Never follow paths from the manifest."""
    with release_file(dist, CHECKSUMS).open("rb") as stream:
        data = stream.read(4097)
    if len(data) > 4096:
        raise ValueError("发布校验清单过大")
    pins = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if not match:
            raise ValueError("发布校验清单格式错误")
        digest, name = match.groups()
        if name.casefold() in pins:
            raise ValueError("发布校验清单存在重复文件名")
        pins[name.casefold()] = (name, digest)

    with release_file(dist, EXE).open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if pins.get(EXE.casefold()) != (EXE, digest):
        raise ValueError(f"{EXE} 缺少有效的 SHA-256 记录")

    reference = (ROOT / "prompts" / PROMPT).read_bytes()
    with release_file(dist, PROMPT).open("rb") as stream:
        prompt = stream.read(len(reference) + 1)
    if pins.get(PROMPT.casefold()) != (PROMPT, hashlib.sha256(prompt).hexdigest()):
        raise ValueError(f"{PROMPT} 缺少有效的 SHA-256 记录")
    if prompt != reference:
        raise ValueError("发布提示词与本版仓库中的原文不同")
    return digest, size, reference.decode("utf-8-sig").replace("\r\n", "\n")


def image(part: str, width: int) -> str:
    data = (HERE / "screens" / f"{part}-{width}.png").read_bytes()
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def render(digest: str, size: int, text: str, sha: str) -> bytes:
    parts = re.split(r"(?m)^([1-9])　(.+)\n\n", text)
    sections = [(parts[i], parts[i + 1], parts[i + 2].strip()) for i in range(1, len(parts), 3)]
    if [n for n, _, body in sections if body] != list("123456789") or len(sections) != 9:
        raise ValueError("提示词应依次包含第 1 至 9 段")
    tabs = []
    figures = []
    for i, (part, name, message) in enumerate(SCREENS):
        tabs.append(
            f'<button type="button" data-screen="{i}" aria-pressed="{str(i == 0).lower()}">{name}</button>'
        )
        figures.append(
            f'<figure id="s{i}" {"" if i == 0 else "hidden"}><picture>'
            f'<source media="(max-width: 590px)" srcset="{image(part, 390)}">'
            f'<img loading="lazy" src="{image(part, 1366)}" alt="年迹的{name}，合成数据">'
            f"</picture><figcaption>{message}</figcaption></figure>"
        )
    fields = {
        "DIGEST": digest,
        "SIZE": str(size),
        "COMMIT": sha,
        "TABS": "".join(tabs),
        "IMAGES": "".join(figures),
        "SECTIONS": json.dumps(sections, ensure_ascii=False).replace("<", r"\u003c"),
        "STEPS": "".join(
            f'<option value="{n}">{n}　{html.escape(title)}</option>' for n, title, _ in sections
        ),
        "FALLBACK": html.escape(sections[0][2]),
    }
    template = (HERE / "start-page.html").read_text(encoding="utf-8")
    slot = re.compile(r"\{\{([A-Z]+)\}\}")
    if set(slot.findall(template)) != set(fields) or "{{" in slot.sub("", template):
        raise ValueError("离线图解模板字段不完整或存在未知字段")
    # A single pass keeps prompt text literal, even if it contains template syntax.
    return slot.sub(lambda match: fields[match[1]], template).encode("utf-8")


def build(dist: Path, target: Path, commit: str | None = None) -> None:
    digest, size, text = verify(dist)
    page = render(digest, size, text, revision(commit))
    destination = target.resolve()
    if (
        destination in (ROOT / "prompts" / PROMPT, HERE / "start-page.html", Path(__file__).resolve())
        or destination.parent == HERE / "screens"
        or (
            destination.parent == dist.resolve()
            and destination.is_file()
            and destination.suffix.lower() not in (".htm", ".html")
        )
    ):
        raise ValueError("不能用离线图解覆盖已有输入或发布文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(page)
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)
    print(target.name, digest, len(page))


def main() -> None:
    parser = argparse.ArgumentParser(description="生成可离线打开的年迹安装与首次使用图解")
    parser.add_argument("dist", type=Path, help="已生成的 Windows 试用包目录")
    parser.add_argument("target", type=Path, help="输出 HTML 文件路径")
    parser.add_argument("--commit", help="来自源码归档的完整 40 位提交号")
    args = parser.parse_args()
    try:
        build(args.dist, args.target, args.commit)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
