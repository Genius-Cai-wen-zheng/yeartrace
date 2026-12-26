"""Opt-in native Windows tests for a built EXE and ZIP. Never use a real user profile."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

DIST = os.environ.get("YEARTRACE_TEST_DIST")


@unittest.skipUnless(os.name == "nt" and DIST, "requires a Windows release directory")
class WindowsReleaseTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="yt-")
        self.addCleanup(sandbox.cleanup)
        folder = Path(sandbox.name)
        profile = folder / "年迹 办公"
        self.local = profile / "AppData" / "Local"
        self.root = self.local / "YearTrace"
        self.data = self.root / "data"
        self.wb = profile / ".workbuddy"
        self.wb.mkdir(parents=True)
        self.config = self.wb / "mcp.json"
        self.temp = folder / "tmp"
        self.temp.mkdir()
        self.local.mkdir(parents=True)
        self.env = dict(
            os.environ,
            LOCALAPPDATA=str(self.local),
            APPDATA=str(profile / "AppData" / "Roaming"),
            USERPROFILE=str(profile),
            HOME=str(profile),
            HOMEDRIVE=profile.drive,
            HOMEPATH=str(profile)[len(profile.drive) :],
            TMP=str(self.temp),
            TEMP=str(self.temp),
        )
        self.env.pop("YEARTRACE_HOME", None)
        self.menu = Path(self.env["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/年迹 YearTrace"
        self.zip = Path(DIST).resolve() / "YearTrace-Windows-x64.zip"
        self.exe = self.zip.parent / "YearTrace-Setup-x64.exe"
        self.skill = self.zip.parent / "YearTrace-Skill.zip"
        self.unpack = folder / "解压 安装"
        with zipfile.ZipFile(self.zip) as z:
            self.assertNotIn("app/docs/reference.md", {path.casefold() for path in z.namelist()})
            self.assertEqual(
                [path for path in z.namelist() if path.startswith("app/docs/assets/")],
                ["app/docs/assets/review.png"],
            )
            self.assertIn("app/tests/test_media_fixtures/README.md", z.namelist())
            self.assertIn("app/tests/test_media_fixtures/MeloTTS-LICENSE.txt", z.namelist())
            z.extractall(self.unpack)
        self.command = self.root / "app" / "runtime" / "python.exe"

    def execute(self, *argv, cwd=None, content=None, expected=0):
        result = subprocess.run(
            list(map(str, argv)),
            cwd=cwd or self.unpack,
            env=self.env,
            input=content,
            capture_output=True,
            check=False,
            timeout=180,
        )
        self.assertEqual(
            result.returncode,
            expected,
            f"{argv}: {(result.stdout + result.stderr).decode('utf8', 'replace')}",
        )
        return result.stdout

    def batch(self, script, *args, cwd=None, expected=0):
        return self.execute(self.env["COMSPEC"], "/d", "/c", script, *args, cwd=cwd, expected=expected)

    @unittest.skipUnless(
        os.environ.get("YEARTRACE_TEST_BOOTSTRAP") == "1",
        "requires native Windows PowerShell with permission to run local scripts",
    )
    def test_powershell_local_bootstrap_and_diagnostic(self):
        program = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        self.execute(
            program,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            self.exe.parent / "Install-YearTrace.ps1",
            "-PackagePath",
            self.exe,
            "-Sha256",
            hashlib.sha256(self.exe.read_bytes()).hexdigest(),
            "-SkipMcp",
            "-SkipSkill",
            "-SkipShortcuts",
        )
        self.assertTrue(self.command.exists())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.menu.exists())
        self.assertFalse((self.wb / "skills").exists())
        self.batch("Uninstall.cmd", "--quiet", "--purge-data", "--confirm-purge")
        self.assertFalse(self.root.exists())

    def test_setup_repair_cli_mcp_and_removal(self):
        names = set()
        expected = {
            self.zip.name,
            self.exe.name,
            self.skill.name,
            "Install-YearTrace.ps1",
            "YearTrace-Agent.txt",
        }
        for line in (self.zip.parent / "SHA256SUMS.txt").read_text("ascii").splitlines():
            checksum, name = line.split()
            names.add(name)
            self.assertIn(name, expected)
            self.assertEqual(
                hashlib.sha256((self.zip.parent / name).read_bytes()).hexdigest(), checksum
            )
        self.assertEqual(names, expected)
        self.assertEqual(
            (self.unpack / "app" / "prompts" / "YearTrace-Agent.txt").read_bytes(),
            (self.zip.parent / "YearTrace-Agent.txt").read_bytes(),
        )
        self.assertFalse((self.unpack / "app" / "yeartrace" / "yeartrace-verify.exe").exists())
        self.assertEqual((self.unpack / "app" / self.skill.name).read_bytes(), self.skill.read_bytes())
        original = b'\xef\xbb\xbf{ "mcpServers": { "other": {"command": "other.exe"} } }\r\n'
        self.config.write_bytes(original)
        self.execute(self.exe, "--quiet")
        self.assertTrue(self.command.exists())
        for label in ("年迹 YearTrace", "年迹演示", "诊断年迹", "卸载年迹"):
            contents = (self.menu / f"{label}.lnk").read_bytes()
            self.assertEqual(contents[:20].hex(), "4c0000000114020000000000c000000000000046")
        self.assertTrue((self.root / "Demo.cmd").is_file())
        self.assertFalse(self.data.exists(), "setup probed real user data")
        self.assertTrue((self.root / "app/models/Check-Models.cmd").exists())
        report = self.execute(
            self.command, "-I", "-B", "-X", "utf8", "-m", "yeartrace.media.check", "--json", expected=1
        )
        self.assertFalse(json.loads(report)["ok"])
        self.assertFalse(self.data.exists(), "recognition check should not create an index")
        self.assertFalse(any(self.temp.glob("YearTrace-setup-*")))
        self.assertTrue((self.wb / "skills" / "yeartrace" / "SKILL.md").exists())
        self.assertEqual((self.root / self.skill.name).read_bytes(), self.skill.read_bytes())
        with zipfile.ZipFile(self.root / self.skill.name) as skill:
            self.assertEqual(skill.namelist(), ["yeartrace/SKILL.md", "yeartrace/manifest.yaml"])
            for name in skill.namelist():
                self.assertEqual(skill.read(name), (self.wb / "skills" / name).read_bytes())
        integrated = self.config.read_bytes()
        entry = json.loads(integrated)["mcpServers"]["yeartrace"]
        self.assertEqual(entry["command"], str(self.command))
        self.assertEqual(entry["args"][-3:], ["-m", "yeartrace", "mcp"])
        self.batch("Install.cmd", "--quiet")
        self.assertEqual(self.config.read_bytes(), integrated)
        self.batch("Diagnose.cmd", "--quiet")
        # Exercise the *installed* interpreter, DLLs and PDF Job Object, not the CI host Python.
        office_suite = Path(__file__).resolve().with_name("test_office.py")
        self.execute(self.command, "-I", "-B", "-X", "utf8", office_suite, "-v")
        self.batch("YearTrace.cmd", "demo", cwd=self.root)
        database = self.data / "demo" / "yeartrace.sqlite3"
        self.assertTrue(database.exists())
        con = sqlite3.connect(database)
        try:
            self.assertGreater(con.execute("SELECT count(*) FROM facts").fetchone()[0], 0)
        finally:
            con.close()
        self.data.mkdir(exist_ok=True)
        marker = self.data / "keep.txt"
        marker.write_bytes(b"keep")
        # A missing application module is caught by diagnostics and replaced from the ZIP.
        broken = self.root / "app" / "yeartrace" / "_pdf.py"
        broken.unlink()
        self.execute(self.exe, "--diagnose", "--quiet", expected=1)
        self.batch("Install.cmd", "--quiet")
        self.assertTrue(broken.is_file())
        self.assertEqual(marker.read_bytes(), b"keep")
        self.assertEqual(self.config.read_bytes(), integrated)
        self.batch("Diagnose.cmd", "--quiet", cwd=self.root)
        self.execute(self.exe, "--uninstall", "--quiet", "--purge-data", expected=1)
        self.assertEqual(marker.read_bytes(), b"keep")
        self.batch("Uninstall.cmd", "--quiet", cwd=self.root)
        self.assertFalse(self.command.exists())
        self.assertFalse(self.menu.exists())
        self.assertFalse((self.wb / "skills" / "yeartrace").exists())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), b"keep")
        self.assertFalse(any(self.local.glob("YearTrace-remove-*")))
        self.batch("Install.cmd", "--quiet", "--skip-mcp", "--skip-skill", "--skip-shortcuts")
        self.assertFalse(self.menu.exists())
        self.assertEqual(self.config.read_bytes(), original)
        self.execute(self.exe, "--uninstall", "--quiet", "--purge-data", "--confirm-purge")
        self.assertFalse(self.data.exists())
        self.assertFalse(self.root.exists())
        self.assertEqual(self.config.read_bytes(), original)

    def test_client_conflict_and_changed_files(self):
        original = b'{"mcpServers":{"yeartrace":{"command":"user-configured.exe"}}}'
        self.config.write_bytes(original)
        skill = self.wb / "skills" / "yeartrace" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("existing", encoding="utf8")
        self.menu.mkdir(parents=True)
        original_link = self.menu / "年迹 YearTrace.lnk"
        original_link.write_bytes(b"preexisting")
        self.execute(self.exe, "--quiet", expected=2)
        self.assertEqual(original_link.read_bytes(), b"preexisting")
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(skill.read_text("utf8"), "existing")
        self.assertTrue(self.command.exists())
        changed = self.menu / "诊断年迹.lnk"
        self.assertTrue(changed.exists())
        changed.write_bytes(b"user modified")
        self.batch("Uninstall.cmd", "--quiet", expected=2)
        self.assertEqual(original_link.read_bytes(), b"preexisting")
        self.assertEqual(changed.read_bytes(), b"user modified")
        self.assertFalse((self.menu / "年迹演示.lnk").exists())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(skill.read_text("utf8"), "existing")


if __name__ == "__main__":
    unittest.main()
