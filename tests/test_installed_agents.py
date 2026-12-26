"""Native distribution tests. No Agent client, account, network or actual workspace required."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

DIST = os.environ.get("YEARTRACE_TEST_DIST")
TARGETS = {
    "codex": (".codex/config.toml", ".agents/skills/yeartrace/SKILL.md"),
    "claude": (".mcp.json", ".claude/skills/yeartrace/SKILL.md"),
    "kimi": (".kimi-code/mcp.json", ".kimi-code/skills/yeartrace/SKILL.md"),
    "workbuddy": (".workbuddy/mcp.json", "YearTrace-Skill.zip"),
}
TOOLS = {
    "yeartrace_status",
    "yeartrace_open",
    "yeartrace_conversations",
    "yeartrace_search",
    "yeartrace_propose",
    "yeartrace_confirmed",
}


def snapshot(directory, *, include_time=True):
    return {
        file.relative_to(directory): (file.stat().st_mtime_ns if include_time else 0, file.read_bytes())
        for file in directory.rglob("*")
        if file.is_file()
    }


@unittest.skipUnless(os.name == "nt" and DIST, "requires a Windows release directory")
class InstalledAgentTests(unittest.TestCase):
    def setUp(self):
        box = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="yta-"))).resolve()
        self.profile = box / "年迹 & 办公"
        self.local = self.profile / "AppData/Local"
        self.root = self.local / "YearTrace"
        self.data = self.root / "data"
        self.temp = box / "临时 目录"
        self.local.mkdir(parents=True)
        self.temp.mkdir()
        # A clean environment, not a copy of CI credentials, real client homes or PATH.
        system = Path(os.environ["SystemRoot"])
        system32 = system / "System32"
        self.env = {
            "SystemRoot": str(system),
            "WINDIR": str(system),
            "PATH": str(system32),
            "COMSPEC": str(system32 / "cmd.exe"),
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "USERPROFILE": str(self.profile),
            "HOME": str(self.profile),
            "HOMEDRIVE": self.profile.drive,
            "HOMEPATH": str(self.profile)[len(self.profile.drive) :],
            "LOCALAPPDATA": str(self.local),
            "APPDATA": str(self.profile / "AppData/Roaming"),
            "TMP": str(self.temp),
            "TEMP": str(self.temp),
        }
        for key, name in (
            ("CODEX_HOME", ".codex"),
            ("CLAUDE_CONFIG_DIR", ".claude"),
            ("KIMI_HOME", ".kimi-code"),
            ("WORKBUDDY_HOME", ".workbuddy"),
        ):
            self.env[key] = str(self.profile / name)
        for name in (
            ".codex/config.toml",
            ".claude/settings.json",
            ".claude.json",
            ".kimi-code/mcp.json",
            ".workbuddy/mcp.json",
            ".workbuddy/skills/yeartrace/SKILL.md",
            ".agents/skills/yeartrace/SKILL.md",
        ):
            path = self.profile / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'{"owned_by":"user"}\r\n')
        self.original = self.globals_snapshot()
        self.setup = Path(DIST).resolve() / "YearTrace-Setup-x64.exe"
        self.menu = Path(self.env["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/年迹 YearTrace"
        self.execute(self.setup, "--quiet", "--skip-mcp", "--skip-skill", "--skip-shortcuts", cwd=box)
        self.assertTrue((self.root / "YearTrace.cmd").is_file())
        self.assertTrue((self.root / "app/docs/agents.md").is_file())
        self.assertFalse(self.data.exists())
        self.assertFalse(self.menu.exists())
        self.assertEqual(self.original, self.globals_snapshot())

    def globals_snapshot(self):
        return {p.name: snapshot(p) if p.is_dir() else p.read_bytes() for p in self.profile.glob(".*")}

    def execute(self, *argv, cwd=None, wire=b"", code=0):
        process = subprocess.run(
            [str(a) for a in argv],
            cwd=cwd or self.root,
            env=self.env,
            input=wire,
            timeout=120,
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            process.returncode,
            code,
            f"{argv}: {(process.stdout + process.stderr).decode('utf8', 'replace')}",
        )
        return process

    def cli(self, action, client, work, *, home=None, demo=True, code=0):
        process = self.execute(
            self.env["COMSPEC"],
            "/d",
            "/c",
            "YearTrace.cmd",
            *(["--home", home] if home else []),
            "agents",
            action,
            client,
            "--workspace",
            work,
            *(["--demo"] if demo else []),
            code=code,
        )
        if code:
            self.assertIn("error", json.loads(process.stderr))
            return
        result = json.loads(process.stdout)
        self.assertTrue(result["ok"])
        self.assertEqual((result["client"], result["demo"]), (client, demo))
        return result

    def verify_connection(self, client, work, home, demo):
        # Parse exactly what the app gave the client, and only launch after checking the
        # complete command against the freshly installed, isolated Python interpreter.
        config, skill = (work / path for path in TARGETS[client])
        if client == "codex":
            entry = tomllib.loads(config.read_text("utf8"))["mcp_servers"]["yeartrace"]
        else:
            entry = json.loads(config.read_bytes())["mcpServers"]["yeartrace"]
        args = ["-I", "-B", "-X", "utf8", "-m", "yeartrace", "--home", str(home), "mcp"]
        expected = {
            "command": str(self.root / "app/runtime/python.exe"),
            "args": args + (["--demo"] if demo else []),
        }
        if client == "claude":
            expected["type"] = "stdio"
        self.assertEqual(entry, expected)
        source = (
            Path(DIST).resolve() / "YearTrace-Skill.zip"
            if client == "workbuddy"
            else self.root / "app/skills/yeartrace/SKILL.md"
        )
        self.assertEqual(skill.read_bytes(), source.read_bytes())

        frames = [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "yeartrace-distribution-test", "version": "1"},
                },
            },
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "yeartrace_status", "arguments": {}}},
            {
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "yeartrace_search",
                    "arguments": {"year": 2025, "limit": 1},
                },
            },
        ]
        wire = "".join(json.dumps({"jsonrpc": "2.0", **frame}) + "\n" for frame in frames).encode()
        # A local lookalike must never take precedence over bundled modules.
        shadow = work / "yeartrace.py"
        shadow.write_text("raise RuntimeError('invalid import path')", "utf8")
        result = self.execute(entry["command"], *entry["args"], cwd=work, wire=wire)
        shadow.unlink()
        replies = {r["id"]: r["result"] for r in map(json.loads, result.stdout.splitlines())}
        self.assertEqual(replies[1]["protocolVersion"], "2025-11-25")
        self.assertEqual({t["name"] for t in replies[2]["tools"]}, TOOLS)
        status = replies[3]["structuredContent"]
        self.assertIs(status["demo"], demo)
        self.assertIs(status["authorized"], False)
        self.assertIs(replies[4]["isError"], True)
        self.assertNotIn("structuredContent", replies[4])

    def uninstall(self):
        self.execute(
            self.env["COMSPEC"],
            "/d",
            "/c",
            "Uninstall.cmd",
            "--quiet",
            "--purge-data",
            "--confirm-purge",
        )
        self.assertFalse(self.root.exists())
        self.assertFalse(self.menu.exists())
        self.assertEqual(list(self.local.glob("YearTrace-remove-*")), [])
        self.assertEqual(list(self.temp.glob("YearTrace-*")), [])
        self.assertEqual(self.original, self.globals_snapshot())

    def test_four_dedicated_workspaces_and_their_actual_stdio_commands(self):
        workspaces = {name: self.local / f"演示 工作区 {name}" for name in TARGETS}
        for name, work in workspaces.items():
            with self.subTest(client=name):
                self.assertEqual(self.cli("install", name, work)["status"], "installed")
                before = snapshot(work)
                self.assertEqual(self.cli("install", name, work)["status"], "unchanged")
                checked = self.cli("check", name, work)
                self.assertEqual(checked["probe"], "temporary-library")
                self.assertEqual(set(checked["tools"]), TOOLS)
                self.assertEqual(snapshot(work), before)
        self.assertFalse(self.data.exists(), "CLI verification must only open a temporary database")
        # Re-run ordinary setup using the options from the multi-client guide.
        existing = {work: snapshot(work) for work in workspaces.values()}
        self.execute(self.setup, "--quiet", "--skip-mcp", "--skip-skill", cwd=self.local)
        self.assertTrue((self.menu / "年迹 YearTrace.lnk").is_file())
        self.assertEqual(self.original, self.globals_snapshot())
        self.assertFalse(self.data.exists())
        for name, work in workspaces.items():
            with self.subTest(connection=name):
                self.assertEqual(snapshot(work), existing[work])
                self.verify_connection(name, work, self.data, True)
                self.assertTrue((self.data / "demo/yeartrace.sqlite3").is_file())
                self.assertFalse((self.data / "yeartrace.sqlite3").exists())
                draft = work / "年度 草稿.md"
                draft.write_bytes(b"keep")
                self.assertEqual(self.cli("remove", name, work)["status"], "removed")
                self.assertEqual(list(work.iterdir()), [draft])
        self.uninstall()
        for work in workspaces.values():
            self.assertEqual((work / "年度 草稿.md").read_bytes(), b"keep")

    def test_conflicts_locks_and_library_separation_in_local_mode(self):
        work = self.local / "正式 工作区"
        home = self.local / "另选 空资料库"
        home.mkdir()
        work.mkdir()
        config = work / ".mcp.json"
        config.write_bytes(b'{"existing":true}')
        before = snapshot(work)
        self.cli("install", "claude", work, home=home, demo=False, code=1)
        self.assertEqual(snapshot(work), before)
        config.unlink()
        for path in (home, home / "重叠", self.local, self.local / "工作区:附加流"):
            self.cli("install", "claude", path, home=home, demo=False, code=1)
        self.assertFalse(list(home.iterdir()))
        self.cli("install", "claude", work, home=home, demo=False)
        before = snapshot(work)
        self.cli("remove", "claude", work, home=home, demo=True, code=1)
        self.assertEqual(snapshot(work), before)
        self.verify_connection("claude", work, home, False)
        self.assertFalse(self.data.exists())
        self.assertTrue((home / "yeartrace.sqlite3").is_file())
        skill = work / TARGETS["claude"][1]
        # Lock each file in turn. A late failure must roll back earlier deletes,
        # leaving exactly the same bytes and a consistent, retryable workspace.
        original_files = snapshot(work, include_time=False)
        for locked in (skill, config, work / ".yeartrace-agent.json"):
            with self.subTest(locked=locked.name):
                with locked.open("rb"):
                    self.cli("remove", "claude", work, home=home, demo=False, code=1)
                self.assertEqual(snapshot(work, include_time=False), original_files)
        self.assertEqual(self.cli("check", "claude", work, home=home, demo=False)["status"], "verified")
        original = config.read_bytes()
        config.write_bytes(b'{"user_change":true}')
        changed = snapshot(work)
        for action in ("check", "install", "remove"):
            self.cli(action, "claude", work, home=home, demo=False, code=1)
            self.assertEqual(snapshot(work), changed)
        config.write_bytes(original)
        self.cli("remove", "claude", work, home=home, demo=False)
        self.assertFalse(list(work.iterdir()))
        self.uninstall()
        self.assertTrue((home / "yeartrace.sqlite3").is_file())

    def test_windows_junction_cannot_redirect_workspace_writes(self):
        import _winapi

        target = self.local / "目标"
        junction = self.local / "重解析"
        target.mkdir()
        try:
            _winapi.CreateJunction(str(target), str(junction))
        except OSError as exc:
            if exc.winerror == 50 and os.environ.get("GITHUB_ACTIONS") != "true":
                self.skipTest("This filesystem does not implement NTFS junctions")
            raise
        try:
            self.assertTrue(junction.is_junction())
            self.cli("install", "kimi", junction / "工作区", code=1)
            self.assertFalse(list(target.iterdir()))
        finally:
            junction.rmdir()
        self.uninstall()


if __name__ == "__main__":
    unittest.main()
