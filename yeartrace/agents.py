"""Project-only MCP and Skill setup. Never edit a host's global configuration."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "codex": (".codex/config.toml", ".agents/skills/yeartrace/SKILL.md"),
    "claude": (".mcp.json", ".claude/skills/yeartrace/SKILL.md"),
    "kimi": (".kimi-code/mcp.json", ".kimi-code/skills/yeartrace/SKILL.md"),
    "workbuddy": (".workbuddy/mcp.json", "YearTrace-Skill.zip"),
}
MARKER = ".yeartrace-agent.json"


def add_parser(sub):
    parser = sub.add_parser("agents", help="在专属空目录配置或检查本机 Agent")
    parser.add_argument("action", choices=("install", "check", "remove"))
    parser.add_argument("client", choices=tuple(TARGETS))
    parser.add_argument("--workspace", required=True, type=Path, help="新建或留空的专属本机工作区")
    parser.add_argument("--demo", action="store_true", help="仅连接独立演示库")


def _local(path):
    value = str(path)
    if any(not char.isprintable() for char in value) or "${" in value:
        raise ValueError("路径含不可见字符或变量，无法安全配置")
    if os.name == "nt" and (value.startswith(("\\\\", "//")) or ":" in value[2:]):
        raise ValueError("请使用本机普通盘符路径")
    if ".." in path.parts:
        raise ValueError("请使用不含上级跳转的本机路径")
    return path.absolute()


def _ordinary(path: Path):
    """Inspect every ancestor without traversing a symlink or Windows junction."""
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("工作区含符号链接或 Windows 重解析点，已停止")
        if part != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("工作区的上级路径不是普通目录")
    return info


def _command(home, demo):
    # The distribution's embedded Python is bound to app/ via python*._pth.
    # When running from source, keep -I and pass the trusted source root as a
    # separate argument so an Agent's working directory cannot shadow imports.
    python = _local(Path(sys.executable))
    flags = ["-I", "-B", "-X", "utf8"]
    if python.parent == ROOT / "runtime":
        args = ["-m", "yeartrace"]
    else:
        loader = (
            "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));"
            "runpy.run_module('yeartrace',run_name='__main__',alter_sys=True)"
        )
        args = ["-c", loader, str(_local(ROOT))]
    return [
        str(python),
        *flags,
        *args,
        "--home",
        str(_local(home)),
        "mcp",
        *(["--demo"] if demo else []),
    ]


def _json(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def _files(client, home, demo):
    config, skill = TARGETS[client]
    command, *args = _command(home, demo)
    if client == "codex":
        # For printable strings these JSON escapes are also valid TOML basic strings.
        lines = [
            "[mcp_servers.yeartrace]",
            "command = " + json.dumps(command, ensure_ascii=False),
            "args = " + json.dumps(args, ensure_ascii=False),
        ]
        cfg = ("\n".join(lines) + "\n").encode()
    else:
        entry = {"command": command, "args": args}
        if client == "claude":
            entry["type"] = "stdio"
        cfg = _json({"mcpServers": {"yeartrace": entry}})
    base = ROOT / "skills" / "yeartrace"
    content = (base / "SKILL.md").read_bytes()
    if client == "workbuddy":
        # The documented portable Skill import is a folder ZIP. Avoid assuming
        # that a particular WorkBuddy build discovers project Skill folders.
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for name in ("SKILL.md", "manifest.yaml"):
                entry = zipfile.ZipInfo("yeartrace/" + name, date_time=(2026, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, (base / name).read_bytes())
        content = buf.getvalue()
    files = {skill: content, config: cfg}
    files[MARKER] = _json(
        {
            "format": 1,
            "client": client,
            "demo": demo,
            "sha256": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
        }
    )
    return files


def _matches(path, content):
    info = _ordinary(path)
    if not info or not stat.S_ISREG(info.st_mode) or info.st_size != len(content):
        return False
    with path.open("rb") as f:
        return f.read(len(content) + 1) == content


def _install(work, files):
    created = []
    folders = []
    try:
        if not work.exists():
            work.mkdir(mode=0o700)
            folders.append(work)
        for name, content in files.items():
            dest = work / name
            _ordinary(dest)
            for parent in reversed(dest.parents):
                if work in parent.parents and not parent.exists():
                    parent.mkdir(mode=0o700)
                    folders.append(parent)
            _ordinary(dest)
            with dest.open("xb") as stream:
                created.append((dest, os.fstat(stream.fileno())))
                stream.write(content)
    except (OSError, ValueError):
        for dest, original in reversed(created):
            with suppress(OSError, ValueError):
                current = _ordinary(dest)
                if current and os.path.samestat(current, original):
                    dest.unlink()
        for folder in reversed(folders):
            with suppress(OSError, ValueError):
                if _ordinary(folder):
                    folder.rmdir()
        raise


def _remove(work, files):
    # Never use a path from a workspace marker. Only remove files whose bytes
    # match this installation and library. Defer directory cleanup until all
    # files have gone, so a Windows sharing violation remains retryable.
    removed = {}
    try:
        for name, content in files.items():
            path = work / name
            if not _matches(path, content):
                raise ValueError("文件已改变，已停止移除")
            path.unlink()
            removed[name] = content
    except (OSError, ValueError) as exc:
        failures = []
        for name, content in removed.items():
            try:
                # Restore independently, using exclusive creation. A concurrent
                # edit may block one file but must not prevent restoring others.
                if not _matches(work / name, content):
                    _install(work, {name: content})
            except (OSError, ValueError):
                failures.append(name)
        if failures:
            raise ValueError(
                "工作区文件被占用或同时发生变化，未完全恢复。请保留个人文件并核对原配置"
            ) from exc
        raise
    for name in files:
        for folder in (work / name).parents:
            if folder == work:
                break
            with suppress(OSError):
                if _ordinary(folder):
                    folder.rmdir()


def _probe(demo):
    """Run our own launcher against a new library, never an arbitrary client command."""
    from .mcp import _SCHEMAS

    frames = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "YearTrace-Check", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "yeartrace_status", "arguments": {}}},
    ]
    wire = "".join(json.dumps({"jsonrpc": "2.0", **f}) + "\n" for f in frames).encode()
    try:
        with tempfile.TemporaryDirectory(prefix="YearTrace-MCP-") as temporary:
            process = subprocess.run(
                _command(Path(temporary), demo),
                cwd=temporary,
                input=wire,
                timeout=45,
                capture_output=True,
                check=True,
            )
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        tools = [t["name"] for t in replies[1]["result"]["tools"]]
        status = replies[2]["result"]["structuredContent"]
        if (
            [r["id"] for r in replies] != [1, 2, 3]
            or "error" in replies[0]
            or set(tools) != set(_SCHEMAS)
            or status["authorized"] is not False
            or status["demo"] is not demo
        ):
            raise ValueError
        return tools
    except (ValueError, LookupError, TypeError, OSError, subprocess.SubprocessError):
        raise ValueError("独立临时库 MCP 自检未通过，请运行本机诊断") from None


def run(args, home):
    client, action, demo = args.client, args.action, args.demo
    if client not in TARGETS or action not in ("install", "check", "remove"):
        raise ValueError("不支持该客户端或操作")
    work = _local(args.workspace.expanduser())
    info = _ordinary(work)
    if info and not stat.S_ISDIR(info.st_mode):
        raise ValueError("请选择本机普通目录")
    if not work.parent.is_dir():
        raise ValueError("上级目录不存在，请选已有上级目录")
    private = _local(home)
    if private == work or private in work.parents or work in private.parents:
        raise ValueError("工作区与年迹资料库必须分开，不能互相包含")
    mode = {"client": client, "demo": demo}
    if not info or not any(work.iterdir()):
        if action == "remove":
            return {**mode, "ok": True, "status": "absent"}
        if action == "check":
            return {**mode, "ok": False, "status": "absent"}
        files = _files(client, private, demo)
        _install(work, files)
        status = "installed"
    else:
        files = _files(client, private, demo)
        if not all(_matches(work / name, content) for name, content in reversed(files.items())):
            raise ValueError("工作区已有其他内容、配置变更或模式不符。未覆盖，请选新的专属空目录")
        if action == "remove":
            _remove(work, files)
            return {**mode, "ok": True, "status": "removed"}
        status = "unchanged" if action == "install" else "verified"
    out = {**mode, "ok": True, "status": status, "files": list(TARGETS[client])}
    if action == "check":
        out.update(probe="temporary-library", tools=_probe(demo))
    if client == "workbuddy":
        out["notice"] = "项目 MCP 已写入。未安装技能时，请在 WorkBuddy 手动导入 YearTrace-Skill.zip"
    return out
