"""Build a Windows x64 offline distribution on Windows, Linux or macOS."""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import tomllib
import urllib.request
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "packaging"
ZIP_NAME = "YearTrace-Windows-x64.zip"
EXE_NAME = "YearTrace-Setup-x64.exe"
SKILL_NAME = "YearTrace-Skill.zip"
BOOTSTRAP = "Install-YearTrace.ps1"
PROMPT_NAME = "YearTrace-Agent.txt"
CHECKSUMS = "SHA256SUMS.txt"
RELEASE_FILES = (ZIP_NAME, EXE_NAME, SKILL_NAME, BOOTSTRAP, PROMPT_NAME, CHECKSUMS)
COMMERCIAL = "entitlements-v1"
PYTHON = "3.14.11"
PYPDF = "6.21.4"
PY_ZIP = f"python-{PYTHON}-embed-amd64.zip"
PDF_WHL = f"pypdf-{PYPDF}-py3-none-any.whl"
SPDX = PY_ZIP + ".spdx.json"
SYNTHETIC_MEDIA = {
    "report.png": "885fd09823d98c2535a39989165b815a171a59473c054f5fa81d3c9f2afa6fc6",
    "report.wav": "78289742c8ed33e92f433057e987f9eed76e94e67a3e58a3350c5c4b94467851",
    "report.silk": "6aa331960f1293a99cb82138c8b7dd63b4049d614f8591efff50da01ec8d7454",
}
SAMPLES = {
    "prompts/YearTrace-Agent.txt": "d03b4216b98ee3a4570e652a1bd465f80a511aec9282848beec0ebc9c4bbe5a5",
    "docs/assets/review.png": "7457954e2d2755edfe7db088617a0ab5d5f33d739bf482c3339af99a80ad4fe5",
    "examples/messages.jsonl": "9134f497077e139e18385cf49add39ba0d2a74ce85793f3cbab0b96c1b0867bb",
    "examples/files/春季交付清单-v1.md": "0acada851fa44219b1fa85d3d3be7f8ddff8efec29d261057bdc8c83eddab8d9",
    "examples/files/春季交付清单-v2.md": "ef40bc25b4d90d28a6f53614d4dcdd757e8109ab412330b6982205876ad0e936",
    **{f"tests/test_media_fixtures/{name}": sha for name, sha in SYNTHETIC_MEDIA.items()},
}
UNSAFE_COMPONENT = re.compile(
    r'(^$|[<>:"\\|?*\x00-\x1f]|[. ]$|^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$))',
    re.IGNORECASE,
)
SOURCES = {
    PY_ZIP: (
        f"https://www.python.org/ftp/python/{PYTHON}/{PY_ZIP}",
        "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    ),
    SPDX: (
        f"https://www.python.org/ftp/python/{PYTHON}/{SPDX}",
        "7183fc1df472e219e802993ea8d0bd71349e9abda58e4af4cee200f8d4c5b40a",
    ),
    PDF_WHL: (
        (
            "https://files.pythonhosted.org/packages/3f/4b/"
            f"77e8ad4ac42c9d93600f40541a50e9feb3a61d2bbee2d76f659346072051/{PDF_WHL}"
        ),
        "33e4fb41ca352810eb4e9838aa0d82d6888a5f8bf682f43e99cce5faa666255c",
    ),
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def valid_archive_name(name: str) -> bool:
    """Preserve one unambiguous relative name on NTFS and in the built-in ZIP extractor."""
    return all(not UNSAFE_COMPONENT.search(part) for part in name.split("/"))


def checked_sample(name: str) -> bytes:
    source = ROOT / name
    if source.resolve() != source or not source.is_file():
        raise ValueError(f"测试材料缺失或为链接 {name}")
    data = source.read_bytes()
    if source.suffix.lower() in (".jsonl", ".md", ".txt"):
        data = data.replace(b"\r\n", b"\n")
    if digest(data) != SAMPLES[name]:
        raise ValueError(f"合成样本摘要不符，为保护隐私已停止打包 {name}")
    return data


def fetch(filename: str, cache: Path, offline: bool) -> bytes:
    """Never execute downloaded build inputs. Check pins even on cache hits."""
    url, expected = SOURCES[filename]
    target = cache / filename
    if target.is_file():
        data = target.read_bytes()
    else:
        if offline:
            raise FileNotFoundError(f"缺少离线构建依赖 {filename}")
        with urllib.request.urlopen(url, timeout=90) as stream:
            if not stream.geturl().startswith("https://"):
                raise ValueError("拒绝 HTTP 重定向")
            data = stream.read(32 * 1024 * 1024)
    if digest(data) != expected:
        raise ValueError(f"{filename} SHA-256 与固定值不符，构建已停止。请核对来源和缓存。")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return data


def library_entries(archive: bytes, prefix: str) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for item in z.infolist():
            if item.is_dir():
                continue
            path = PurePosixPath(item.filename)
            key = f"{prefix}/{path}"
            if (
                not valid_archive_name(item.filename)
                or key in files
                or item.file_size > 32 * 1024 * 1024
            ):
                raise ValueError("依赖归档中有不安全的路径或文件大小")
            files[key] = z.read(item)
    return files


def encode(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def source_inventory() -> dict:
    """List exact mandatory and optional upstream assets without importing third-party code."""
    module = ast.parse((ROOT / "yeartrace/media/_lock.py").read_text("utf-8"))
    pins = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in module.body
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in {"ASSETS", "GROUPS"}
        )
    }
    optional = {}
    for key, (url, size, sha) in pins["ASSETS"].items():
        link = urlsplit(url)
        if (
            link.scheme != "https"
            or not link.hostname
            or link.username
            or link.password
            or size <= 0
            or len(sha) != 64
            or not set(sha) <= set("0123456789abcdef")
        ):
            raise ValueError(f"识别组件锁定记录无效 {key}")
        optional[key] = {"url": url, "bytes": size, "sha256": sha}
    groups = {}
    for platform, entries in pins["GROUPS"].items():
        groups[platform] = {}
        for key, (tree, assets) in entries.items():
            if set(assets) - optional.keys() or len(tree) != 64:
                raise ValueError(f"识别组件依赖清单不一致 {key}")
            groups[platform][key] = {"tree_sha256": tree, "assets": assets}
    return {
        "schema": 1,
        "license_guide": "docs/dependencies.md",
        "synthetic_sample_sha256": SAMPLES,
        "bundled": {name: {"url": url, "sha256": sha} for name, (url, sha) in SOURCES.items()},
        "optional_downloads": optional,
        "optional_compatibility": groups,
    }


def make_zip(files: dict[str, bytes], target: Path | io.BytesIO, *, compress: bool = True) -> None:
    """Fixed ordering and timestamps. The archive never contains user-side state."""
    names: set[str] = set()
    with zipfile.ZipFile(target, "w") as archive:
        for name in sorted(files):
            if not valid_archive_name(name):
                raise ValueError(f"Windows 文件名无效 {name}")
            if name.casefold() in names:
                raise ValueError(f"Windows 文件名冲突 {name}")
            names.add(name.casefold())
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            if compress:
                archive.writestr(info, files[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            else:
                archive.writestr(info, files[name], compress_type=zipfile.ZIP_STORED)


def skill_zip(app: dict[str, bytes]) -> bytes:
    """One archive for distribution and installation, independent of runtime ZIP defaults."""
    entries = {
        name.removeprefix("skills/"): data
        for name, data in app.items()
        if name.startswith("skills/yeartrace/")
    }
    if not {"yeartrace/SKILL.md", "yeartrace/manifest.yaml"}.issubset(entries):
        raise ValueError("技能包缺少 SKILL.md 或 manifest.yaml")
    output = io.BytesIO()
    # A few KB of text. Storing these verbatim also avoids different byte streams
    # from the zlib versions used by Windows and Linux CPython builders.
    make_zip(entries, output, compress=False)
    return output.getvalue()


def cmd(text: str) -> bytes:
    return (
        ("@echo off\nsetlocal DisableDelayedExpansion\n" + text.strip() + "\n")
        .replace("\n", "\r\n")
        .encode("ascii")
    )


def commercial_verifier(pin: Path, go: str) -> bytes:
    """Build only the verifying command, offline. Never read the vendor seed."""
    if pin.suffix.lower() != ".pub" or pin.is_symlink() or not pin.is_file() or pin.stat().st_size > 80:
        raise ValueError("请指定签发工具生成的 .pub 公钥文件")
    pub = pin.read_text(encoding="ascii").strip()
    if not re.fullmatch("[a-f0-9]{64}", pub) or pub == "0" * 64:
        raise ValueError("发布公钥格式错误")
    env = dict(
        os.environ,
        GOOS="windows",
        GOARCH="amd64",
        CGO_ENABLED="0",
        GOTOOLCHAIN="local",
        GOENV="off",
        GOPROXY="off",
        GOWORK="off",
        GOFLAGS="",
    )
    with tempfile.TemporaryDirectory() as name:
        exe = Path(name) / "yeartrace-verify.exe"
        subprocess.run(
            [
                go,
                "build",
                "-trimpath",
                "-buildvcs=false",
                "-ldflags=-s -w -X main.publicKey=" + pub,
                "-o",
                str(exe),
                "./cmd/verifier",
            ],
            check=True,
            env=env,
            cwd=ROOT / "licensing",
        )
        return exe.read_bytes()


def package(
    cache: Path, offline: bool, *, public_key: Path | None = None, go: str = "go"
) -> dict[str, bytes]:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if config["dependencies"] != [f"pypdf=={PYPDF}"]:
        raise ValueError("项目依赖已变化，请更新安装锁定清单后再打包")
    runtime = library_entries(fetch(PY_ZIP, cache, offline), "runtime")
    pdf = library_entries(fetch(PDF_WHL, cache, offline), "lib")
    app = runtime | pdf
    app["notices/" + SPDX] = fetch(SPDX, cache, offline)
    # Only the stdlib, shipped application and pinned wheel are on sys.path.
    # Do not import site, the current working directory, PYTHONPATH or user packages.
    app["runtime/python314._pth"] = b"python314.zip\r\n.\r\n..\r\n..\\lib\r\n"
    for name in ("installer.py", "windows_shortcut.py", "yeartrace.ico"):
        app[name] = (HERE / name).read_bytes()
    for name in ("go-LICENSE.txt", "go-PATENTS.txt"):
        app["notices/" + name] = (HERE / name).read_bytes()
    app["notices/sources.json"] = encode(source_inventory())
    for folder, allowed in (
        ("yeartrace", {".py", ".css", ".js", ".svg", ".html", ".ico", ".woff2", ".json"}),
        ("skills/yeartrace", {".md", ".yaml", ".json", ".txt", ".py"}),
        ("docs", {".md"}),
        ("models", {".py", ".md", ".cmd"}),
    ):
        if (ROOT / folder).resolve() != ROOT / folder:
            raise ValueError(f"拒绝打包重定向目录 {folder}")
        for src in (ROOT / folder).rglob("*"):
            if src.is_symlink():
                raise ValueError(f"拒绝打包软链接 {src}")
            if src.is_file() and src.suffix.lower() in allowed:
                name = src.relative_to(ROOT).as_posix()
                if name.casefold() == "docs/reference.md":
                    # Internal source review can name a private repository. Do not redistribute it.
                    continue
                if "__pycache__" not in name and not any(p.startswith(".") for p in Path(name).parts):
                    app[name] = src.read_bytes()
    # Never scoop up arbitrary exports or local attachments from examples/.
    for name in (
        "README.md",
        "LICENSE",
        "LICENSE.md",
        "yeartrace/visible.ps1",
        "tests/test_media_fixtures/README.md",
        "tests/test_media_fixtures/MeloTTS-LICENSE.txt",
    ):
        if (ROOT / name).resolve() != ROOT / name:
            raise ValueError(f"拒绝打包软链接 {name}")
        if (ROOT / name).is_file():
            app[name] = (ROOT / name).read_bytes()
    for name in SAMPLES:
        app[name] = checked_sample(name)
    required = {
        "yeartrace/__main__.py",
        "yeartrace/visible.py",
        "yeartrace/visible.ps1",
        "yeartrace/static/index.html",
        "yeartrace/static/app.js",
        "yeartrace/static/style.css",
        "skills/yeartrace/SKILL.md",
        "skills/yeartrace/manifest.yaml",
        "runtime/python.exe",
        "runtime/LICENSE.txt",
        "runtime/_sqlite3.pyd",
        "lib/pypdf/__init__.py",
        f"lib/pypdf-{PYPDF}.dist-info/licenses/LICENSE",
        "docs/windows.md",
        "docs/dependencies.md",
        "models/Check-Models.cmd",
        "models/Install-Models.cmd",
        "models/Prepare-Models.cmd",
        "models/offline.py",
        "docs/media.md",
        "yeartrace/media/check.py",
        "tests/test_media_fixtures/README.md",
        "tests/test_media_fixtures/MeloTTS-LICENSE.txt",
        "README.md",
    }
    if required - app.keys():
        raise ValueError(f"打包缺少文件 {sorted(required - app.keys())}")
    if public_key is not None:
        if config["version"].split(".")[0] not in ("0", "1"):
            raise ValueError("请先核对下一主版本签发政策")
        verifier = commercial_verifier(public_key, go)
        app["yeartrace/yeartrace-verify.exe"] = verifier
        app["yeartrace/edition.py"] = (
            f'"""Commercial distribution. Public verification only."""\nPAID = True\nVERIFIER_SHA256 = "{digest(verifier)}"\n'
        ).encode("ascii")
    app[SKILL_NAME] = skill_zip(app)
    app["manifest.json"] = encode(
        {
            "product": "YearTrace",
            "version": config["version"],
            "edition": COMMERCIAL if public_key is not None else "trial",
            "format": 1,
            "files": {name: digest(data) for name, data in app.items()},
        }
    )
    result = {f"app/{name}": data for name, data in app.items()}
    for name, action in {
        "Install": "install",
        "Diagnose": "diagnose",
        "Uninstall": "uninstall",
    }.items():
        result[f"{name}.cmd"] = cmd(
            rf'"%~dp0app\runtime\python.exe" -I -B -X utf8 "%~dp0app\installer.py" {action} %*'
            "\nexit /b %errorlevel%"
        )
    result["使用前请读.txt"] = b"\xef\xbb\xbf" + (HERE / "first-run.txt").read_bytes()
    return result


def make_exe(zip_path: Path, target: Path, go: str) -> None:
    # The Go wrapper uses only the standard library. Disable implicit network/toolchain changes.
    env = dict(
        os.environ,
        GOOS="windows",
        GOARCH="amd64",
        CGO_ENABLED="0",
        GOTOOLCHAIN="local",
        GOENV="off",
        GOPROXY="off",
        GOWORK="off",
        GOFLAGS="",
    )
    with tempfile.TemporaryDirectory(dir=target.parent) as name:
        folder = Path(name)
        shutil.copyfile(HERE / "windows_setup.go", folder / "windows_setup.go")
        shutil.copyfile(zip_path, folder / ZIP_NAME)
        subprocess.run(
            [
                go,
                "build",
                "-trimpath",
                "-buildvcs=false",
                "-ldflags=-s -w",
                "-o",
                str(target),
                "windows_setup.go",
            ],
            check=True,
            env=env,
            cwd=folder,
        )


class OutputError(ValueError):
    """A release destination cannot safely be reused."""


def output_directory(requested: Path | None, commercial: bool) -> Path:
    default = (ROOT / "dist").resolve()
    if commercial and requested is None:
        raise OutputError("商用构建需用 --out 指定独立目录，例如 --out dist-commercial")
    output = requested.resolve() if requested is not None else default
    if commercial and (output == default or default in output.parents or output in default.parents):
        raise OutputError("商用构建须与试用版 dist 分开，请用 --out 指定独立目录")
    if output.exists() and not output.is_dir():
        raise OutputError("--out 应指定一个目录")
    return output


def check_release(output: Path, edition: str, version: str, zip_only: bool) -> dict[str, str]:
    """Only replace a known, intact build from the same edition and version."""
    suffix = "。原文件已保留，请用 --out 指定独立的新目录"
    canonical = {name.casefold(): name for name in RELEASE_FILES}
    existing = set()
    for path in output.iterdir():
        name = canonical.get(path.name.casefold())
        if not name:
            continue
        info = path.lstat()
        if (
            path.name != name
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OutputError("输出文件名冲突，或目标是链接" + suffix)
        existing.add(name)
    if not existing:
        return {}
    if zip_only and existing.intersection({EXE_NAME, BOOTSTRAP}):
        raise OutputError("目录中已有完整安装包，不能混放仅 ZIP 的构建" + suffix)
    if not {ZIP_NAME, CHECKSUMS}.issubset(existing):
        raise OutputError("已有同名文件，无法识别原构建" + suffix)
    try:
        with zipfile.ZipFile(output / ZIP_NAME) as archive:
            item = "app/manifest.json"
            if archive.namelist().count(item) != 1 or archive.getinfo(item).file_size > 512 * 1024:
                raise ValueError
            manifest = json.loads(archive.read(item))
            if (
                not isinstance(manifest, dict)
                or manifest.get("product") != "YearTrace"
                or manifest.get("format") != 1
                or manifest.get("edition", "trial") != edition
                or manifest.get("version") != version
                or ("app/yeartrace/yeartrace-verify.exe" in archive.namelist())
                != (edition == COMMERCIAL)
            ):
                raise OutputError("目录中已有其他版本、试用版或商用版" + suffix)
        listing = output / CHECKSUMS
        if listing.stat().st_size > 4096:
            raise ValueError
        pins = {}
        for line in listing.read_text("ascii").splitlines():
            pin, name = line.split()
            if name in pins or name not in existing or name == CHECKSUMS:
                raise ValueError
            with (output / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != pin:
                    raise ValueError
            pins[name] = pin
        if set(pins) != existing - {CHECKSUMS}:
            raise ValueError
        return pins
    except OutputError:
        raise
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error):
        raise OutputError("已有文件不完整、发生过变化或无法确认所属版本" + suffix) from None


def publish(folder: Path, output: Path, original: dict[str, str]) -> None:
    """Preserve the previous distribution if a file is locked during replacement."""
    backup = Path(tempfile.mkdtemp(dir=output, prefix=".yeartrace-previous-"))
    saved, installed = [], []
    try:
        # Reserve every existing filename before any new release files appear.
        for name in RELEASE_FILES:
            if name in original or (name == CHECKSUMS and original):
                os.rename(output / name, backup / name)
                saved.append(name)
        for name in RELEASE_FILES:  # SHA256SUMS.txt is deliberately last
            if (folder / name).is_file():
                if (output / name).exists():
                    raise FileExistsError(name)
                os.rename(folder / name, output / name)
                installed.append(name)
    except BaseException as exc:
        try:
            for name in reversed(installed):
                os.rename(output / name, folder / name)
            for name in saved:
                if (output / name).exists():
                    raise FileExistsError(name)
                os.rename(backup / name, output / name)
            backup.rmdir()
        except OSError:
            raise OutputError(f"还原时文件被占用，请保留输出目录和其中的 {backup.name} 备份") from None
        if isinstance(exc, OSError):
            raise OutputError("发布目录被占用或发生变化，原文件已恢复。请另选 --out") from None
        raise
    for name in saved:
        (backup / name).unlink()
    backup.rmdir()


@contextlib.contextmanager
def release_target(output: Path, edition: str, zip_only: bool):
    output.mkdir(exist_ok=True, parents=True)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
    lock = output / ".yeartrace-build.lock"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        raise OutputError("目标目录存在构建锁，请等待其他构建完成或另选 --out") from None
    try:
        original = check_release(output, edition, version, zip_only)
        with tempfile.TemporaryDirectory(dir=output) as name:
            folder = Path(name)
            yield folder
            expected = set(RELEASE_FILES) - {CHECKSUMS}
            if zip_only:
                expected -= {EXE_NAME, BOOTSTRAP}
            if set(check_release(folder, edition, version, zip_only)) != expected:
                raise OutputError("新构建缺少分发文件，已保留原版本")
            if original != check_release(output, edition, version, zip_only):
                raise OutputError("构建期间目标目录已变更，未覆盖。请使用新的 --out 目录")
            publish(folder, output, original)
    finally:
        lock.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成可离线安装的 Windows x64 发布包")
    parser.add_argument("--cache", type=Path, default=ROOT / "build" / "cache")
    parser.add_argument("--out", type=Path, help="输出目录，试用版默认 dist，商用版须另选独立目录")
    parser.add_argument("--offline", action="store_true", help="禁止下载，要求缓存含全部固定依赖")
    parser.add_argument("--zip-only", action="store_true", help="仅构建应用与技能 ZIP，试用版无需 Go")
    parser.add_argument("--sources", action="store_true", help="仅列出软件和模型来源，不联网或构建")
    parser.add_argument(
        "--commercial-public-key", type=Path, help="可选，仅使用专用 .pub 公钥构建离线权益验证版本"
    )
    parser.add_argument("--go", default="go", help="Go 命令（可指定绝对路径）")
    args = parser.parse_args()
    if args.sources:
        print(json.dumps(source_inventory(), indent=2, sort_keys=True))
        return
    commercial = args.commercial_public_key is not None
    try:
        output = output_directory(args.out, commercial)
        with release_target(output, COMMERCIAL if commercial else "trial", args.zip_only) as folder:
            checksums = build(args, folder)
    except OutputError as exc:
        parser.error(str(exc))
    print("".join(checksums), end="")


def build(args, folder: Path) -> list[str]:
    zip_path, exe_path = folder / ZIP_NAME, folder / EXE_NAME
    files = package(args.cache, args.offline, public_key=args.commercial_public_key, go=args.go)
    make_zip(files, zip_path)
    skill_path = folder / SKILL_NAME
    skill_path.write_bytes(files[f"app/{SKILL_NAME}"])
    prompt_path = folder / PROMPT_NAME
    prompt_path.write_bytes(files[f"app/prompts/{PROMPT_NAME}"])
    artifacts = [zip_path, skill_path, prompt_path]
    if not args.zip_only:
        make_exe(zip_path, exe_path, args.go)
        artifacts.append(exe_path)
        bootstrap_path = folder / BOOTSTRAP
        shutil.copyfile(HERE / BOOTSTRAP, bootstrap_path)
        artifacts.append(bootstrap_path)
    checksums = []
    for item in artifacts:
        checksums.append(f"{digest(item.read_bytes())}  {item.name}\n")
    listing = folder / CHECKSUMS
    listing.write_text("".join(checksums), encoding="ascii", newline="\n")
    return checksums


if __name__ == "__main__":
    main()
