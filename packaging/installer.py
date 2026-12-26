"""YearTrace per-user Windows setup, also used by the repair and removal entry points.

This script is bundled next to the application, isolated from user site-packages.
It must work before YearTrace can start. Keep it stdlib-only.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
FLAGS = ("-I", "-B", "-X", "utf8")
CLI = (*FLAGS, "-m", "yeartrace")
STATE = "yeartrace-install.json"
MANIFEST = "manifest.json"
SKILL = Path("skills") / "yeartrace"
SHORTCUTS = {
    "年迹 YearTrace.lnk": "YearTrace.cmd",
    "年迹演示.lnk": "Demo.cmd",
    "诊断年迹.lnk": "Diagnose.cmd",
    "卸载年迹.lnk": "Uninstall.cmd",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_control_file(path: Path) -> bytes:
    plain(path)
    with path.open("rb") as stream:
        data = stream.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("配置文件过大")
    return data


def mcp_config_bytes(path: Path) -> bytes:
    """Do not turn encrypted, shared or offline settings into a new local plaintext file."""
    plain(path)
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink > 1
        or getattr(info, "st_file_attributes", 0)
        & (stat.FILE_ATTRIBUTE_ENCRYPTED | stat.FILE_ATTRIBUTE_OFFLINE)
    ):
        raise ValueError("MCP 配置需为普通、未加密、非硬链接的本机文件")
    return read_control_file(path)


def encode(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def strict_json(data: bytes) -> dict:
    """Preserve unknown fields. Never guess at JSONC or silently drop duplicate keys."""

    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError("JSON 中的键重复")
        return result

    def invalid(_):
        raise ValueError("JSON 中包含非标准数值")

    if len(data) > 4 * 1024 * 1024:
        raise ValueError("配置文件过大")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("配置须为无注释、无重复键的 UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("配置顶层必须是 JSON 对象")  # noqa: TRY004 - invalid input file
    return value


def plain(path: Path) -> None:
    """Guard destructive writes and refuse Windows junctions, including ancestors."""
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path).startswith(("//", "\\\\"))
        or (os.name == "nt" and ":" in str(path)[2:])
    ):
        raise ValueError("仅允许本机普通绝对路径")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"拒绝操作链接或重解析点 {part.name}")


def check_tree(path: Path) -> None:
    plain(path)
    if path.exists() and not path.is_dir():
        raise ValueError(f"期望普通目录 {path.name}")
    for child in path.iterdir() if path.exists() else ():
        info = child.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"拒绝操作链接或重解析点 {child.name}")
        if stat.S_ISDIR(info.st_mode):
            check_tree(child)
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError(f"拒绝操作特殊文件 {child.name}")


def hashes(path: Path) -> dict[str, str]:
    check_tree(path)
    return {
        file.relative_to(path).as_posix(): sha_file(file) for file in path.rglob("*") if file.is_file()
    }


def verify(app: Path) -> dict:
    files = hashes(app)
    if MANIFEST not in files:
        raise ValueError("缺少应用清单，请完整解压官方构建包")
    files.pop(MANIFEST)
    manifest = strict_json(read_control_file(app / MANIFEST))
    if (
        manifest.get("product") != "YearTrace"
        or manifest.get("format") != 1
        or not files
        or files != manifest.get("files")
    ):
        raise ValueError("应用完整性验证失败，请重新从可信来源获取安装包")
    return manifest


def preserve_dacl(source: Path, destination: Path) -> None:
    """Copy Windows access restrictions *before* writing an existing client's private settings."""
    if os.name != "nt":
        return  # mkstemp already restricts the temporary file to the current POSIX user.
    import ctypes as ct

    security = ct.WinDLL("advapi32.dll", winmode=0x0800, use_last_error=True)
    get = security.GetFileSecurityW
    get.argtypes = [ct.c_wchar_p, ct.c_uint32, ct.c_void_p, ct.c_uint32, ct.POINTER(ct.c_uint32)]
    put = security.SetFileSecurityW
    put.argtypes = [ct.c_wchar_p, ct.c_uint32, ct.c_void_p]
    length = ct.c_uint32()
    get(str(source), 4, None, 0, ct.byref(length))  # DACL_SECURITY_INFORMATION
    if not length.value:
        raise ct.WinError(ct.get_last_error())
    descriptor = ct.create_string_buffer(length.value)
    if not get(str(source), 4, descriptor, len(descriptor), ct.byref(length)):
        raise ct.WinError(ct.get_last_error())
    control, revision = ct.c_uint16(), ct.c_uint32()
    if not security.GetSecurityDescriptorControl(descriptor, ct.byref(control), ct.byref(revision)):
        raise ct.WinError(ct.get_last_error())
    protection = 0x80000000 if control.value & 0x1000 else 0
    if not put(str(destination), 4 | protection, descriptor):
        raise ct.WinError(ct.get_last_error())


def atomic(
    path: Path,
    data: bytes,
    *,
    previous: bytes | None = None,
    compare: bool = False,
    access_like: Path | None = None,
) -> None:
    plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".yeartrace-", delete=False) as f:
        temp = Path(f.name)
        try:
            if access_like is not None:
                preserve_dacl(access_like, temp)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if compare and (read_control_file(path) if path.exists() else None) != previous:
                raise ValueError("写入前检测到并发修改，已保留原文件")
            os.replace(temp, path)
        finally:
            f.close()
            temp.unlink(missing_ok=True)


def remove_tree(path: Path) -> None:
    check_tree(path)
    if path.exists():
        shutil.rmtree(path)


_RENAME_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.6, 0.8)


def move_directory(source: Path, target: Path, *, manifest_sha: str | None = None) -> None:
    """Allow Windows a short time to release the just-tested embedded runtime."""
    plain(source)
    original = source.lstat()
    if not stat.S_ISDIR(original.st_mode):
        raise ValueError("仅支持移动安装目录")
    for attempt in range(len(_RENAME_DELAYS) + 1):
        plain(source)
        plain(target)
        if not os.path.samestat(source.lstat(), original) or target.exists():
            raise ValueError("移动目录时发现并发更改，已停止")
        if manifest_sha is not None:
            # A self-test or a delayed move must not turn a modified staging tree
            # into an approved installation, even if the manifest also changed.
            verify(source)
            if sha_file(source / MANIFEST) != manifest_sha:
                raise ValueError("重试前应用清单已变化，已停止")
        try:
            # On Windows rename refuses to overwrite a concurrently created path.
            os.rename(source, target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == len(_RENAME_DELAYS):
                raise
            time.sleep(_RENAME_DELAYS[attempt])


def ensure_idle(app: Path) -> None:
    """Windows blocks writing in-use executable images. Check before touching integration files."""
    executable = app / "runtime" / "python.exe"
    plain(executable)
    if os.name == "nt" and executable.exists():
        try:
            with executable.open("r+b"):
                pass
        except PermissionError as exc:
            raise RuntimeError("年迹仍在使用中。请退出 WorkBuddy、年迹和本地识别进程。") from exc


def system_info() -> None:
    import ctypes

    # MEMORYSTATUSEX has two DWORDs and seven DWORDLONGs, 64 bytes in total.
    memory = (ctypes.c_uint64 * 8)()
    memory[0] = ctypes.sizeof(memory)
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x0800)
    if kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
        print(f"[硬件] {os.cpu_count() or 1} 个逻辑处理器，可用内存 {memory[2] / 2**30:.1f} GiB")
    try:
        ctypes.WinDLL("msvcp140.dll", winmode=0x0800)
    except OSError:
        print("[可选] 未检测到系统 MSVCP140.dll。SILK 解码和部分 GPU 功能可能需要微软 VC++ x64。")
        print("https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist")


def mcp_entry(app: Path) -> dict:
    return {"command": str(app / "runtime" / "python.exe"), "args": [*CLI, "mcp"]}


def mcp_servers(doc: dict) -> dict:
    result = doc.setdefault("mcpServers", {})
    if not isinstance(result, dict) or any(
        k.lower() == "yeartrace" and k != "yeartrace" for k in result
    ):
        raise ValueError("mcpServers 格式异常或同名连接器冲突")
    return result


def smoke(app: Path) -> None:
    """Do not touch a user's database or send test messages to any model."""
    entry = mcp_entry(app)
    with tempfile.TemporaryDirectory(prefix="YearTrace-check-") as temp:
        env = dict(os.environ, YEARTRACE_HOME=temp)
        command = [entry["command"], *CLI]
        for args in (
            [
                entry["command"],
                *FLAGS,
                "-c",
                (
                    "import pypdf,ssl,sqlite3; c=sqlite3.connect(':memory:'); "
                    "c.execute('create virtual table smoke using fts5(text)')"
                ),
            ],
            [*command, "doctor"],
        ):
            check = subprocess.run(
                args, env=env, cwd=temp, check=False, capture_output=True, timeout=60
            )
            if check.returncode:
                raise RuntimeError("运行环境或核心自检失败，请核对系统、磁盘空间与安装包完整性")
        packets = [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "YearTrace-Setup", "version": "1"},
                },
            },
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "yeartrace_status", "arguments": {}}},
        ]
        lines = b"".join(json.dumps({"jsonrpc": "2.0", **p}).encode() + b"\n" for p in packets)
        check = subprocess.run(
            [*command, "mcp"],
            env=env,
            cwd=temp,
            input=lines,
            check=False,
            capture_output=True,
            timeout=60,
        )
        replies = [strict_json(line) for line in check.stdout.splitlines() if line]
        if (
            check.returncode
            or [r.get("id") for r in replies] != [1, 2, 3]
            or any(not isinstance(r.get("result"), dict) for r in replies)
            or not any(
                t.get("name") == "yeartrace_status" for t in replies[1]["result"].get("tools", [])
            )
            or replies[2]["result"].get("isError")
        ):
            raise RuntimeError("MCP stdio 自检失败。请检查安装包和防护软件提示。")


def batch(lines: str, *, leave_install_dir: bool = False) -> bytes:
    # SETLOCAL restores the current directory at EXIT. On Windows the uninstall
    # command may have been launched with its soon-to-be-removed folder as cwd.
    before_scope = 'cd /d "%LOCALAPPDATA%" || exit /b 1\n' if leave_install_dir else ""
    return (
        ("@echo off\n" + before_scope + "setlocal DisableDelayedExpansion\n" + lines.strip() + "\n")
        .replace("\n", "\r\n")
        .encode("ascii")
    )


def launchers(app: Path) -> dict[str, bytes]:
    python = r'"%~dp0app\runtime\python.exe" -I -B -X utf8'
    setup = python + r' "%~dp0app\installer.py"'
    return {
        "YearTrace.cmd": batch(f"""
if "%~1"=="" goto web
{python} -m yeartrace %*
exit /b %errorlevel%
:web
echo YearTrace - Close this window to stop the local service.
{python} -m yeartrace web
if errorlevel 1 pause
"""),
        "Diagnose.cmd": batch(f"{setup} diagnose %*\nexit /b %errorlevel%"),
        "Demo.cmd": batch(f"{python} -m yeartrace web --demo\nif errorlevel 1 pause"),
        # EXIT /B searches for :EOF and reopens the current script on Windows.
        # Unwind the batch context *before* deleting this script. The remaining
        # command chain runs outside it and returns a status without closing a
        # user's interactive cmd.exe. Only the empty GOTO's diagnostic is hidden.
        "Uninstall.cmd": batch(
            rf"""
set "YT_REMOVE=%LOCALAPPDATA%\YearTrace-remove-%RANDOM%-%RANDOM%"
{setup} prepare-remove "%YT_REMOVE%"
if errorlevel 1 exit /b 1
(goto) 2>nul & (
"%YT_REMOVE%\runtime\python.exe" -I -B -X utf8 "%YT_REMOVE%\installer.py" uninstall %*
if errorlevel 2 (
    rmdir /s /q "%YT_REMOVE%"
    "%SystemRoot%\System32\cmd.exe" /d /c exit 2
) else if errorlevel 1 (
    rmdir /s /q "%YT_REMOVE%"
    "%SystemRoot%\System32\cmd.exe" /d /c exit 1
) else (
    rmdir /s /q "%YT_REMOVE%"
    if exist "%YT_REMOVE%" (
        "%SystemRoot%\System32\cmd.exe" /d /c exit 1
    ) else (
        "%SystemRoot%\System32\cmd.exe" /d /c exit 0
    )
)
)
""",
            leave_install_dir=True,
        ),
        "YearTrace-Skill.zip": (app / "YearTrace-Skill.zip").read_bytes(),
        "mcp.json": encode({"mcpServers": {"yeartrace": mcp_entry(app)}}),
    }


def prepare_remove(temp: Path) -> None:
    """Run uninstall from a short-lived copy so Windows can release the installed .exe."""
    if temp.parent != Path(os.environ["LOCALAPPDATA"]) or not re.fullmatch(
        r"YearTrace-remove-\d+-\d+", temp.name
    ):
        raise ValueError("无效的卸载临时目录")
    plain(temp)
    temp.mkdir()
    try:
        shutil.copytree(SOURCE / "runtime", temp / "runtime")
        shutil.copyfile(SOURCE / "installer.py", temp / "installer.py")
    except BaseException:
        remove_tree(temp)
        raise


class Setup:
    def __init__(
        self, root: Path, profile: Path, source: Path = SOURCE, *, programs: Path | None = None
    ):
        self.root, self.profile, self.source = root, profile, source
        self.app = root / "app"
        self.workbuddy = profile / ".workbuddy"
        self.skill = self.workbuddy / SKILL
        self.config = self.workbuddy / "mcp.json"
        self.marker = root / STATE
        self.menu = programs / "年迹 YearTrace" if programs else None
        self.warnings: list[str] = []
        self.state: dict = {"product": "YearTrace", "format": 1, "files": {}, "mcp": {}}

    def warn(self, text: str) -> None:
        self.warnings.append(text)
        print(f"[需检查] {text}")

    @contextlib.contextmanager
    def exclusive(self):
        plain(self.root)
        self.root.mkdir(exist_ok=True, parents=True)
        lock = self.root / ".yeartrace.lock"
        plain(lock)
        with lock.open("a+b") as file:
            file.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("另一个安装或卸载正在运行") from exc
            plain(self.marker)
            if self.marker.exists():
                state = strict_json(read_control_file(self.marker))
                if (
                    state.get("product") != "YearTrace"
                    or state.get("format") != 1
                    or not isinstance(state.get("mcp"), dict)
                    or not isinstance(state.get("files"), dict)
                ):
                    raise ValueError("安装记录无效，保留现有文件")
                self.state = state
            yield
        if not self.marker.exists():
            with contextlib.suppress(OSError):
                lock.unlink(missing_ok=True)
                self.root.rmdir()

    def save(self) -> None:
        atomic(self.marker, encode(self.state))

    def guard_app(self) -> None:
        """Never erase accidentally placed personal files, even during a repair."""
        ensure_idle(self.app)
        check_tree(self.app)
        expected = self.state.get("application_files")
        if not isinstance(expected, list) or not expected:
            raise ValueError("应用所有权记录缺失，已保留应用目录")
        allowed = set(expected) | {MANIFEST}
        for file in self.app.rglob("*"):
            name = file.relative_to(self.app)
            if not file.is_file() or name.as_posix() in allowed:
                continue
            if "__pycache__" in name.parts and name.suffix == ".pyc":
                continue
            raise ValueError(f"应用目录内有额外文件 {name}，请先移出再继续")

    def deploy(self) -> None:
        manifest = verify(self.source)
        if manifest.get("edition", "trial") == "trial":
            print("[试用版] 年迹试用版不收取授权费。当前项目构建没有 Authenticode 发布者签名。")
            print("请从独立可信渠道核对安装包 SHA-256，勿关闭安全防护或绕过单位管理策略。")
        digest = sha_file(self.source / MANIFEST)
        stage, previous = self.root / "app.staging", self.root / "app.previous"
        if self.app.resolve() == self.source.resolve():
            raise ValueError("请从独立解压的安装包或安装 EXE 运行修复")
        for folder in (self.app, stage, previous):
            plain(folder)
            if folder.exists() and not self.marker.exists():
                raise ValueError(f"{folder.name} 缺少安装记录，已保留原目录")
        pending = self.state.get("pending")
        if (stage.exists() or previous.exists()) and not pending:
            raise ValueError("暂存目录已被其他文件占用，未覆盖")
        # A stopped copy cannot replace a working install. Recover a stopped rename first.
        if previous.exists() and not self.app.exists():
            move_directory(previous, self.app)
        # A failed same-version repair leaves the old, damaged tree with its
        # original manifest. Let the normal repair path handle it below.
        if (
            pending
            and (previous.exists() or self.state.get("manifest") != pending)
            and (self.app / MANIFEST).is_file()
            and sha_file(self.app / MANIFEST) == pending
        ):
            complete = verify(self.app)
            self.state.update(
                version=complete["version"], manifest=pending, application_files=list(complete["files"])
            )
            self.save()
        if previous.exists():
            verify(self.app)
            if sha_file(self.app / MANIFEST) != pending:
                raise ValueError("目标目录发生变化，已保留原版本")
            remove_tree(previous)
        if stage.exists():
            remove_tree(stage)
        if pending:
            self.state.pop("pending")
            self.save()
        if self.app.exists() and self.state.get("manifest") == digest:
            try:
                verify(self.app)
                if sha_file(self.app / MANIFEST) == digest:
                    smoke(self.app)
                    print("[通过] 已安装同版本，应用与 MCP 自检正常")
                    return
            except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired):
                print("[修复] 将从已核验的分发包刷新应用目录")
        if self.app.exists():
            self.guard_app()
        self.state["pending"] = digest
        self.save()
        try:
            shutil.copytree(self.source, stage)
            verify(stage)
            smoke(stage)
            if self.app.exists():
                move_directory(self.app, previous)
            swapped = False
            try:
                move_directory(stage, self.app, manifest_sha=digest)
                swapped = True
                self.state.update(
                    version=manifest["version"],
                    manifest=digest,
                    application_files=list(manifest["files"]),
                )
                self.save()
            except BaseException:
                if swapped:
                    move_directory(self.app, stage)
                if previous.exists() and not self.app.exists():
                    move_directory(previous, self.app)
                raise
        finally:
            if stage.exists():
                remove_tree(stage)
        if previous.exists():
            remove_tree(previous)
        self.state.pop("pending")
        self.save()
        print(f"[通过] 年迹 {manifest['version']} 已安装，SQLite FTS5、PDF 解析依赖和 MCP 可用")

    def integrate_mcp(self, path: Path) -> None:
        if path.suffix.lower() != ".json" or not path.is_absolute():
            raise ValueError("MCP 路径必须是本机 .json 文件的绝对路径")
        if self.root in path.parents:
            raise ValueError("请选择应用目录之外的 WorkBuddy MCP 配置文件")
        plain(path)
        original = mcp_config_bytes(path) if path.exists() else None
        doc = strict_json(original) if original is not None else {}
        servers = mcp_servers(doc)
        entry = mcp_entry(self.app)
        records = self.state["mcp"]
        owner = records.get(str(path))
        if "yeartrace" in servers:
            if servers["yeartrace"] == entry:
                return
            if not owner or servers["yeartrace"] != owner["entry"]:
                raise ValueError("同名 MCP 连接器已有其他配置，未覆盖")
            if sha(original) != owner.get("after"):
                owner["preserve_other_changes"] = True
        elif owner:
            # The user removed the connector or replaced the configuration. A fresh merge
            # must protect that new baseline, including changes made after the first install.
            owner = None
        servers["yeartrace"] = entry
        result = encode(doc)
        if not owner:
            owner = {"created": original is None, "entry": entry}
            if original is not None:
                backup = path.with_name(path.name + ".yeartrace.bak")
                plain(backup)
                if backup.exists():
                    backup = path.with_name(f"{path.name}.yeartrace.{secrets.token_hex(6)}.bak")
                atomic(backup, original, compare=True, access_like=path)
                owner["backup"] = sha(original)
                owner["backup_name"] = backup.name
                print(f"[备份] {backup}，可能含其他连接器的私密配置，请妥善保管")
        owner.update(entry=entry, after=sha(result))
        records[str(path)] = owner
        self.save()
        atomic(path, result, previous=original, compare=True, access_like=path if original else None)

    def remove_mcp(self, path: Path, owner: dict) -> None:
        if (
            path.suffix.lower() != ".json"
            or self.root in path.parents
            or owner.get("entry") != mcp_entry(self.app)
        ):
            raise ValueError("安装记录中存在无效的 MCP 配置，未删除任何连接器")
        plain(path)
        if not path.exists():
            return
        original = mcp_config_bytes(path)
        doc = strict_json(original)
        servers = mcp_servers(doc)
        if "yeartrace" not in servers:
            return
        if servers["yeartrace"] != owner.get("entry"):
            self.warn("用户已修改 yeartrace 连接器，卸载时保留该配置")
            return
        if sha(original) == owner.get("after") and not owner.get("preserve_other_changes"):
            if owner.get("created"):
                if mcp_config_bytes(path) != original:
                    raise ValueError("连接器配置已并发修改，请手动核对")
                path.unlink()
                return
            name = owner.get("backup_name", path.name + ".yeartrace.bak")
            if not re.fullmatch(re.escape(path.name) + r"\.yeartrace(?:\.[0-9a-f]{12})?\.bak", name):
                raise ValueError("备份文件名异常，原配置已保留")
            backup = path.with_name(name)
            plain(backup)
            if backup.is_file() and sha_file(backup) == owner.get("backup"):
                if mcp_config_bytes(path) != original:
                    raise ValueError("连接器配置已并发修改，请手动核对")
                os.replace(backup, path)
                return
        del servers["yeartrace"]
        atomic(path, encode(doc), previous=original, compare=True, access_like=path)
        print("[保留] MCP 配置已发生其他变更，仅移除了年迹条目。请妥善保管原有备份。")

    def integrate_skill(self) -> None:
        incoming = hashes(self.app / SKILL)
        existing = hashes(self.skill)
        if existing == incoming:
            return
        if existing and existing != self.state.get("skill"):
            raise ValueError("已有同名技能或本地更改，未覆盖。可从 YearTrace-Skill.zip 手动导入")
        self.skill.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=self.skill.parent, prefix=".yeartrace-") as tmp:
            new = Path(tmp) / "new"
            old = Path(tmp) / "old"
            shutil.copytree(self.app / SKILL, new)
            if self.skill.exists():
                os.replace(self.skill, old)
            try:
                os.replace(new, self.skill)
                self.state["skill"] = incoming
                self.save()
            except BaseException:
                if self.skill.exists():
                    os.replace(self.skill, new)
                if old.exists():
                    os.replace(old, self.skill)
                raise

    def integrate_shortcuts(self) -> None:
        from windows_shortcut import create

        plain(self.menu)
        if not self.menu.exists():
            self.menu.mkdir(parents=True)
            self.state["owns_menu"] = True
        links = self.state.setdefault("shortcuts", {})
        for name, command in SHORTCUTS.items():
            path, target = self.menu / name, self.root / command
            plain(path)
            if path.exists():
                if not path.is_file() or sha_file(path) != links.get(name):
                    self.warn(f"开始菜单中存在同名或修改后的快捷方式，已保留 {name}")
                continue
            if self.state["files"].get(command) != sha_file(target):
                continue  # do not create a shortcut to another program
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                staged = Path(temporary) / name
                create(staged, target, path.stem, self.app / "yeartrace.ico")
                data = staged.read_bytes()
            atomic(path, data, compare=True)
            links[name] = sha(data)
            self.save()
        if "年迹 YearTrace.lnk" in links:
            print("[启动] 可在开始菜单搜索「年迹 YearTrace」，同一目录还提供演示、诊断和卸载。")

    def remove_shortcuts(self) -> None:
        if not self.menu:
            return
        for name, expected in self.state.get("shortcuts", {}).items():
            if name not in SHORTCUTS:
                continue
            path = self.menu / name
            plain(path)
            if path.exists():
                if path.is_file() and sha_file(path) == expected:
                    path.unlink()
                else:
                    self.warn(f"开始菜单中的快捷方式已被修改，已保留 {name}")
        if self.state.get("owns_menu"):
            with contextlib.suppress(OSError):
                self.menu.rmdir()

    def install(self, *, config: Path | None, skill: bool, shortcuts: bool = True) -> None:
        self.deploy()
        for name, data in launchers(self.app).items():
            path = self.root / name
            plain(path)
            if path.exists() and sha_file(path) != self.state["files"].get(name):
                self.warn(f"保留已修改或同名的本地文件 {name}")
                continue
            atomic(path, data)
            self.state["files"][name] = sha(data)
            self.save()
        if self.menu and shortcuts:
            try:
                self.integrate_shortcuts()
            except (ImportError, OSError, ValueError) as exc:
                self.warn(f"开始菜单快捷方式创建不完整。可使用应用目录中的脚本。{exc}")
        if skill:
            try:
                self.integrate_skill()
                print(f"[通过] 技能文件已就绪 {self.skill}")
            except (OSError, ValueError) as exc:
                self.warn(f"技能自动配置未完成。{exc}")
        if config:
            try:
                self.integrate_mcp(config)
                print(f"[通过] MCP 配置已就绪 {config}")
            except (OSError, ValueError) as exc:
                self.warn(f"MCP 自动配置未完成。{exc}。可参考安装目录中的 mcp.json")
        print(f"[启动] {self.root / 'YearTrace.cmd'}")
        print("请重启 WorkBuddy 并检查技能和连接器。安装不授予任何聊天、文件或模型读取权限。")
        print("工作材料默认在本机存储。授权给 WorkBuddy 的片段可能由所选模型服务处理。")

    def diagnose(self) -> None:
        if not self.marker.exists():
            raise ValueError("未找到本用户的安装记录，请先运行 Install.cmd")
        verify(self.app)
        if sha_file(self.app / MANIFEST) != self.state.get("manifest"):
            raise ValueError("应用与安装记录不一致，请从原安装包修复")
        smoke(self.app)
        print(f"[通过] 版本 {self.state.get('version')}，文件完整性和 MCP stdio 正常")
        for name, digest in self.state["files"].items():
            if Path(name).name != name:
                raise ValueError("安装记录中的启动文件名无效")
            path = self.root / name
            plain(path)
            if not path.is_file() or sha_file(path) != digest:
                self.warn(f"启动文件缺失或已被修改 {name}")
        if "skill" in self.state and hashes(self.skill) != self.state["skill"]:
            self.warn("已登记技能内容发生变化")
        if self.menu:
            for name, digest in self.state.get("shortcuts", {}).items():
                if name in SHORTCUTS:
                    path = self.menu / name
                    plain(path)
                    if not path.is_file() or sha_file(path) != digest:
                        self.warn(f"快捷方式缺失或已被修改 {name}")
        for item, record in self.state["mcp"].items():
            path = Path(item)
            plain(path)
            if (
                not path.exists()
                or mcp_servers(strict_json(mcp_config_bytes(path))).get("yeartrace") != record["entry"]
            ):
                self.warn("WorkBuddy 配置项已更改或丢失。可从原安装包重试安装")
        subprocess.run([mcp_entry(self.app)["command"], *CLI, "doctor"], check=True, timeout=90)

    def uninstall(self, purge: bool) -> None:
        if not self.marker.exists():
            print("[跳过] 未安装或已卸载，不删除任何数据")
            return
        if self.app.exists():
            self.guard_app()
        if purge:
            check_tree(self.root / "data")
        for item, owner in self.state["mcp"].items():
            try:
                self.remove_mcp(Path(item), owner)
            except (OSError, ValueError) as exc:
                self.warn(f"MCP 配置已保留，请手动核对年迹连接器。{exc}")
        try:
            self.remove_shortcuts()
        except (OSError, ValueError) as exc:
            self.warn(f"请手动核对开始菜单，部分快捷方式未移除。{exc}")
        if "skill" in self.state and self.skill.exists():
            if hashes(self.skill) == self.state["skill"]:
                remove_tree(self.skill)
            else:
                self.warn("本地技能包含更改，已保留")
        if purge:
            remove_tree(self.root / "data")
            print("[已清理] 默认数据目录。其他位置的文件和导出结果保持原样。")
        else:
            print(f"[保留] 默认数据目录 {self.root / 'data'}，模型和凭据也可能仍在其中。")
        if self.state.get("pending"):
            for name in ("app.staging", "app.previous"):
                remove_tree(self.root / name)
        remove_tree(self.app)
        for name, digest in self.state["files"].items():
            if name not in (
                "YearTrace.cmd",
                "Demo.cmd",
                "Diagnose.cmd",
                "Uninstall.cmd",
                "YearTrace-Skill.zip",
                "mcp.json",
            ):
                continue
            path = self.root / name
            plain(path)
            if not path.exists():
                continue
            if sha_file(path) == digest:
                path.unlink()
            else:
                self.warn(f"本地文件已修改，已保留 {name}")
        self.marker.unlink()
        print("[完成] 已卸载年迹。请重启 WorkBuddy。")


def main() -> int:
    parser = argparse.ArgumentParser(description="年迹本地安装和诊断")
    parser.add_argument("action", choices=["install", "diagnose", "uninstall", "prepare-remove"])
    parser.add_argument("temp", nargs="?", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--quiet", action="store_true", help="不暂停或启动浏览器，保留诊断输出")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mcp-config", type=Path, help="使用指定的 WorkBuddy MCP JSON")
    group.add_argument("--skip-mcp", action="store_true")
    parser.add_argument("--skip-skill", action="store_true")
    parser.add_argument("--skip-shortcuts", action="store_true")
    parser.add_argument(
        "--models",
        choices=["auto", "asr", "ocr", "all", "audio", "cuda", "whisper"],
        help="联网安装可选模型",
    )
    parser.add_argument("--purge-data", action="store_true", help="卸载时删除默认数据目录")
    parser.add_argument("--confirm-purge", action="store_true", help="确认永久删除默认数据目录")
    opts = parser.parse_args()
    interactive = not opts.quiet and sys.stdin is not None and sys.stdin.isatty()
    try:
        if os.name != "nt" or sys.getwindowsversion().major < 10 or sys.maxsize < 2**32:
            raise RuntimeError("此安装包需要 Windows 10/11 x64")
        if opts.action == "prepare-remove" and opts.temp is not None:
            prepare_remove(opts.temp)
            return 0
        if opts.temp or opts.action == "prepare-remove":
            raise ValueError("无效的命令参数")
        if opts.action != "uninstall" and (opts.purge_data or opts.confirm_purge):
            raise ValueError("仅在卸载时可指定清理数据")
        root = Path(os.environ["LOCALAPPDATA"]) / "YearTrace"
        roaming = os.environ.get("APPDATA")
        programs = Path(roaming) / "Microsoft/Windows/Start Menu/Programs" if roaming else None
        setup = Setup(root, Path.home(), programs=programs)
        print(f"年迹 YearTrace · Windows x64 · 目标位置 {root}")
        if opts.action != "uninstall":
            system_info()
        with setup.exclusive():
            if opts.action == "install":
                config = None if opts.skip_mcp else (opts.mcp_config or setup.config)
                setup.install(
                    config=config, skill=not opts.skip_skill, shortcuts=not opts.skip_shortcuts
                )
                if opts.models:
                    command = [
                        mcp_entry(setup.app)["command"],
                        *CLI,
                        "models",
                        "install",
                        "--component",
                        opts.models,
                    ]
                    if subprocess.run(command, check=False).returncode:
                        setup.warn("可选模型未全部安装。其余功能仍可用，稍后可重试。")
            elif opts.action == "uninstall":
                if opts.purge_data and not opts.confirm_purge:
                    raise ValueError(
                        "将永久删除本地资料库、模型及凭据。请确认后同时指定 --confirm-purge"
                    )
                if interactive:
                    scope = (
                        "永久删除默认本地资料库、模型与凭据"
                        if opts.purge_data
                        else "保留默认资料库与模型"
                    )
                    if input(f"即将卸载年迹并{scope}。输入 Y 确认，回车取消。").strip().lower() != "y":
                        print("已取消卸载。")
                        return 0
                setup.uninstall(purge=opts.purge_data)
            else:
                setup.diagnose()
        if interactive and opts.action == "install":
            if input("按回车进入本地授权与首次使用，输入 N 暂不打开。").strip().lower() != "n":
                subprocess.Popen(
                    [mcp_entry(setup.app)["command"], *CLI, "web"],
                    cwd=root,
                    creationflags=subprocess.CREATE_NEW_CONSOLE,
                )
        elif interactive:
            input("按回车关闭。")
        return 2 if setup.warnings else 0
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[未完成] {exc}")
        print("请先关闭年迹和 WorkBuddy，再从原始安装包重新运行。无需管理员权限。")
        if interactive:
            input("按回车关闭。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
