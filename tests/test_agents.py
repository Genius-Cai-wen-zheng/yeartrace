"""Synthetic, no login or third-party client needed. Only temporary directories."""

import argparse
import json
import os
import stat
import sys
import tomllib
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from yeartrace import agents, mcp


class AgentProjectTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.library = self.base / "合成库 & 2025"
        self.workspace = self.base / "独立工作区"
        self.parser = argparse.ArgumentParser()
        agents.add_parser(self.parser.add_subparsers())

    def action(self, verb, client="codex", *, demo=False):
        args = ["agents", verb, client, "--workspace", str(self.workspace)]
        if demo:
            args.append("--demo")
        return agents.run(self.parser.parse_args(args), self.library)

    def config(self, client):
        path = self.workspace / agents.TARGETS[client][0]
        if client == "codex":
            return tomllib.loads(path.read_text("utf-8"))["mcp_servers"]["yeartrace"]
        return json.loads(path.read_text("utf-8"))["mcpServers"]["yeartrace"]

    def test_all_clients_idempotent_project_only_install_and_probe(self):
        source = (agents.ROOT / "skills/yeartrace/SKILL.md").read_bytes()
        for client, paths in {
            "codex": (".codex/config.toml", ".agents/skills/yeartrace/SKILL.md"),
            "claude": (".mcp.json", ".claude/skills/yeartrace/SKILL.md"),
            "kimi": (".kimi-code/mcp.json", ".kimi-code/skills/yeartrace/SKILL.md"),
            "workbuddy": (".workbuddy/mcp.json", "YearTrace-Skill.zip"),
        }.items():
            with self.subTest(client=client):
                self.assertEqual(agents.TARGETS[client], paths)
                self.assertFalse(self.action("check", client)["ok"])
                self.assertEqual("installed", self.action("install", client)["status"])
                saved = (self.workspace / paths[0]).stat().st_mtime_ns
                self.assertEqual("unchanged", self.action("install", client)["status"])
                self.assertEqual(saved, (self.workspace / paths[0]).stat().st_mtime_ns)
                cfg = self.config(client)
                self.assertEqual([cfg["command"], *cfg["args"]], agents._command(self.library, False))
                self.assertTrue(Path(cfg["command"]).is_absolute())
                self.assertEqual(cfg["args"][-3:], ["--home", str(self.library), "mcp"])
                self.assertEqual(cfg["args"][:4], ["-I", "-B", "-X", "utf8"])
                self.assertNotIn("env", cfg)
                if client == "claude":
                    self.assertEqual(cfg["type"], "stdio")
                skill = self.workspace / paths[1]
                if client == "workbuddy":
                    with zipfile.ZipFile(skill) as zf:
                        self.assertEqual(
                            set(zf.namelist()), {"yeartrace/SKILL.md", "yeartrace/manifest.yaml"}
                        )
                        self.assertEqual(zf.read("yeartrace/SKILL.md"), source)
                else:
                    self.assertEqual(skill.read_bytes(), source)
                result = self.action("check", client)
                self.assertEqual(result["probe"], "temporary-library")
                self.assertEqual(set(result["tools"]), set(mcp._SCHEMAS))
                self.assertNotIn(str(self.library), str(result))
                self.assertFalse(self.library.exists())
                self.assertEqual("removed", self.action("remove", client)["status"])
                self.assertFalse(list(self.workspace.iterdir()))
                self.assertEqual("absent", self.action("remove", client)["status"])

    def test_demo_is_explicit_and_never_converted(self):
        self.action("install", "claude", demo=True)
        self.assertEqual(["mcp", "--demo"], self.config("claude")["args"][-2:])
        self.assertTrue(self.action("check", "claude", demo=True)["demo"])
        self.assertFalse(self.library.exists())
        for operation in ("install", "check", "remove"):
            with self.assertRaises(ValueError):
                self.action(operation, "claude")
        self.assertEqual("removed", self.action("remove", "claude", demo=True)["status"])

    def test_existing_config_foreign_marker_and_modified_files_protected(self):
        self.workspace.mkdir()
        config = self.workspace / ".mcp.json"
        config.write_text("user-provided config", "utf-8")
        marker = self.workspace / agents.MARKER
        marker.write_text('{"files":["../outside"]}', "utf-8")
        for operation in ("install", "check", "remove"):
            with self.assertRaises(ValueError):
                self.action(operation, "claude")
        self.assertEqual(config.read_text("utf-8"), "user-provided config")
        config.unlink()
        marker.unlink()
        self.action("install", "claude")
        config.write_text("changed by user", "utf-8")
        with patch.object(agents.subprocess, "run") as spawn:
            for operation in ("install", "check", "remove"):
                with self.assertRaises(ValueError):
                    self.action(operation, "claude")
            spawn.assert_not_called()
        self.assertTrue(marker.is_file())
        self.assertEqual(config.read_text("utf-8"), "changed by user")
        self.assertTrue((self.workspace / ".claude/skills/yeartrace/SKILL.md").is_file())

    def test_remove_never_deletes_other_files_or_directories(self):
        self.action("install", "kimi")
        unrelated = [self.workspace / ".kimi-code/config.toml", self.workspace / "报告草稿.md"]
        for path in unrelated:
            path.write_text("preserve", "utf-8")
        self.action("remove", "kimi")
        for path in unrelated:
            self.assertEqual(path.read_text("utf-8"), "preserve")
        self.assertFalse((self.workspace / ".kimi-code/mcp.json").exists())

    def test_partial_install_is_rolled_back_without_overwrite(self):
        original = Path.open

        def intercept(path, mode="r", *args, **kwargs):
            if path.name == "config.toml" and mode == "xb":
                with original(path, "xb") as other:
                    other.write(b"existing")
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, "open", intercept), self.assertRaises(FileExistsError):
            self.action("install")
        self.assertEqual((self.workspace / ".codex/config.toml").read_bytes(), b"existing")
        self.assertFalse((self.workspace / ".agents").exists())

    def test_locked_workspace_file_restores_all_files_and_can_retry(self):
        self.action("install", "claude")
        snapshot = {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()}
        original = Path.unlink
        for locked in snapshot:

            def deny(path, *args, locked_file=locked, **kwargs):
                if path == locked_file:
                    raise PermissionError
                return original(path, *args, **kwargs)

            with (
                self.subTest(locked=locked),
                patch.object(Path, "unlink", deny),
                self.assertRaises((OSError, ValueError)),
            ):
                self.action("remove", "claude")
            self.assertEqual(
                snapshot, {p: p.read_bytes() for p in self.workspace.rglob("*") if p.is_file()}
            )
        self.assertEqual("removed", self.action("remove", "claude")["status"])

    def test_rollback_never_overwrites_a_new_user_edit(self):
        self.action("install", "claude")
        original = Path.unlink
        config, skill = [self.workspace / name for name in agents.TARGETS["claude"]]

        def concurrent(path, *args, **kwargs):
            if path.name == agents.MARKER:
                skill.write_text("changed by owner", "utf-8")
                raise PermissionError
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", concurrent), self.assertRaises(ValueError):
            self.action("remove", "claude")
        self.assertEqual("changed by owner", skill.read_text("utf-8"))
        self.assertTrue(config.exists())
        self.assertTrue((self.workspace / agents.MARKER).exists())

    def test_nested_library_variable_or_parent_jump_rejected(self):
        original = self.workspace
        for path in (
            self.library,
            self.library / "sub",
            self.base / ".." / "sub",
            self.base / "${TOKEN}",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.workspace = path
                self.action("install")
        self.workspace = original
        self.library = self.workspace / "private"
        with self.assertRaises(ValueError):
            self.action("install")
        self.assertFalse(self.workspace.exists())

    def test_symlink_ancestor_rejected(self):
        target = self.base / "real"
        target.mkdir()
        try:
            self.workspace.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks not permitted")
        if not self.workspace.is_symlink():
            self.skipTest("Host does not implement real symlinks")
        self.workspace = self.workspace / "project"
        with self.assertRaises(ValueError):
            self.action("install")
        self.assertFalse(list(target.iterdir()))

    def test_windows_junction_attributes_rejected(self):
        self.workspace.mkdir()
        ordinary = Path.lstat

        def fake(path):
            info = ordinary(path)
            if path == self.workspace:
                return argparse.Namespace(
                    st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
                )
            return info

        with patch.object(Path, "lstat", fake), self.assertRaises(ValueError):
            self.action("install")
        self.assertFalse(list(self.workspace.iterdir()))

    def test_distribution_uses_the_embedded_interpreter_and_no_inline_code(self):
        exe = agents.ROOT / "runtime/python.exe"
        with patch.object(sys, "executable", os.fspath(exe)):
            self.action("install")
            entry = self.config("codex")
            self.assertEqual(entry["command"], str(exe))
            self.assertEqual(
                entry["args"],
                ["-I", "-B", "-X", "utf8", "-m", "yeartrace", "--home", str(self.library), "mcp"],
            )


if __name__ == "__main__":
    unittest.main()
