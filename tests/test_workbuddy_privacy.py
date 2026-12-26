"""Installed Skill and existing grants, with a synthetic library and no real user profile."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from yeartrace import __version__, bridge, db, mcp

ROOT = Path(__file__).resolve().parents[1]


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "packaging" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = load_module("installer")
builder = load_module("build_windows")


class WorkBuddyPrivacyTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.profile = Path(temporary).resolve() / "合成安装账户"
        self.root = self.profile / "AppData/Local/YearTrace"
        self.home = self.root / "data"
        self.package = self.profile / "synthetic-release"
        self.client = self.profile / ".workbuddy"
        # Exercise the real installer and actual shipped Skill. No native runtime is
        # packaged by this unit test, so only its subprocess smoke check is replaced.
        self.enterContext(patch.object(installer, "smoke"))
        self.console = self.enterContext(patch("builtins.print"))
        shutil.copytree(ROOT / installer.SKILL, self.package / installer.SKILL)
        skill_files = {k: (self.package / k).read_bytes() for k in installer.hashes(self.package)}
        (self.package / builder.SKILL_NAME).write_bytes(builder.skill_zip(skill_files))
        manifest = {
            "product": "YearTrace",
            "format": 1,
            "version": __version__,
            "files": installer.hashes(self.package),
        }
        (self.package / installer.MANIFEST).write_bytes(installer.encode(manifest))
        with db.connect(self.home) as conn:
            for day in (1, 2):
                db.save_evidence(
                    conn,
                    {
                        "kind": "chat",
                        "stamp": f"2025-02-0{day} 10:00:00",
                        "source": "隐私测试专用来源.jsonl",
                        "locator": f"合成数据行-{day}",
                        "signature": f"合成签名-{day}",
                        "title": "仅本机标题",
                        "chat": "合成资料会话",
                        "sender": "本机身份字段",
                        "project": "合成资料项目",
                        "body": f"样例隐藏词 片段{day}",
                    },
                )

    def setup_action(self, *, remove=False):
        run = installer.Setup(self.root, self.profile, self.package)
        with run.exclusive():
            if remove:
                run.uninstall(purge=False)
            else:
                run.install(config=run.config, skill=True, shortcuts=False)
        self.assertFalse(run.warnings)

    def grant(self):
        with db.connect(self.home) as conn:
            bridge.grant(
                conn,
                {
                    "scope": "evidence",
                    "year": 2025,
                    "kind": "chat",
                    "chat": "合成资料会话",
                    "mask": ["样例隐藏词"],
                    "budget": 1,
                    "ack": True,
                },
            )

    def call(self, client, name, **arguments):
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "yeartrace_" + name,
                "arguments": arguments,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        return client.handle(request)["result"]

    def test_installed_skill_and_zip_are_static_and_match_the_tool_contract(self):
        self.grant()
        self.setup_action()
        destination = self.client / installer.SKILL
        expected = {"SKILL.md", "manifest.yaml"}
        self.assertEqual({p.name for p in destination.iterdir()}, expected)
        with zipfile.ZipFile(self.root / "YearTrace-Skill.zip") as archive:
            self.assertEqual(sorted(archive.namelist()), sorted("yeartrace/" + n for n in expected))
            for name in expected:
                data = (ROOT / installer.SKILL / name).read_bytes()
                self.assertEqual((destination / name).read_bytes(), data)
                self.assertEqual(archive.read("yeartrace/" + name), data)
        skill = (destination / "SKILL.md").read_text("utf-8")
        self.assertEqual(set(re.findall(r"\byeartrace_[a-z_]+\b", skill)), set(mcp._SCHEMAS))
        self.assertIn("authorized=true", skill)
        self.assertIn("立即撤销", skill)
        servers = json.loads((self.client / "mcp.json").read_text("utf-8"))["mcpServers"]
        self.assertEqual(set(servers["yeartrace"]), {"command", "args"})
        self.assertEqual(
            servers["yeartrace"]["args"], ["-I", "-B", "-X", "utf8", "-m", "yeartrace", "mcp"]
        )
        # Paths may appear on stdout or in the connector command. The synthetic
        # content, mask terms and grant filters must never enter these files.
        metadata = [skill, str(self.console.call_args_list), str(servers)]
        for name in ("yeartrace-install.json", "mcp.json"):
            metadata.append((self.root / name).read_text("utf-8"))
        for private in (
            "样例隐藏词",
            "合成资料会话",
            "本机身份字段",
            "隐私测试专用来源",
            "合成资料项目",
        ):
            self.assertNotIn(private, str(metadata))

    def test_repair_and_reinstall_never_expand_an_existing_grant(self):
        self.setup_action()
        self.assertFalse(bridge.status(self.home)["authorized"])
        self.grant()
        client = mcp.Session(self.home)
        state = self.call(client, "status")["structuredContent"]
        self.assertEqual(set(state), {"authorized", "demo", "scope", "year", "expires_at"})
        first = self.call(client, "search", year=2025, month=2, day=1)["structuredContent"]
        self.assertEqual(first["remaining"], 0)
        self.assertNotIn("样例隐藏词", str(first))
        self.setup_action()
        self.setup_action(remove=True)
        self.setup_action()
        fresh = mcp.Session(self.home)
        self.assertEqual(self.call(fresh, "status")["structuredContent"], state)
        self.assertTrue(self.call(fresh, "search", year=2025, month=2, day=2)["isError"])
        same = self.call(fresh, "search", year=2025, month=2, day=1)["structuredContent"]
        self.assertEqual(first, same)
        with db.connect(self.home) as conn:
            bridge.revoke(conn)
        for existing in (client, fresh):
            self.assertFalse(self.call(existing, "status")["structuredContent"]["authorized"])
            self.assertTrue(self.call(existing, "search", year=2025, month=2, day=1)["isError"])

    def test_local_preview_does_not_grant_or_replace_model_access(self):
        requested = {"year": 2025, "scope": "evidence", "names": True, "mask": ["片段"]}
        with db.connect(self.home) as conn:
            sample = bridge.preview(conn, requested)
        self.assertIn("本机身份字段", str(sample))
        self.assertNotIn("片段1", str(sample))
        self.assertFalse(bridge.status(self.home)["authorized"])
        self.grant()
        before = bridge.status(self.home)
        with db.connect(self.home) as conn:
            bridge.preview(conn, requested)
            self.assertEqual(0, conn.execute("SELECT sum(seen) FROM grants").fetchone()[0])
        self.assertEqual(before, bridge.status(self.home))
        after = self.call(mcp.Session(self.home), "search", year=2025, limit=1)["structuredContent"]
        self.assertNotIn("本机身份字段", str(after))
        self.assertNotIn("样例隐藏词", str(after))
        self.assertIn("片段2", str(after))


if __name__ == "__main__":
    unittest.main()
