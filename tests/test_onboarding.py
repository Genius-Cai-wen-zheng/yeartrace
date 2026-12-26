"""Project assistant actions run in a temporary synthetic LOCALAPPDATA only."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yeartrace import agents, db, mcp, onboarding, web


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "合成账号"
        self.root = self.profile / "AppData/Local"
        self.root.mkdir(parents=True)
        self.home = self.root / "YearTrace/data"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "LOCALAPPDATA": str(self.root),
                    "USERPROFILE": str(self.profile),
                    "HOME": str(self.profile),
                },
            )
        )
        # Avoid reaching any native or real login profile, including on Windows.
        self.enterContext(patch.object(onboarding, "_local_root", return_value=self.root))

    def call(self, action, client="codex", demo=False, **params):
        response = onboarding.dispatch(
            self.home / "demo" if demo else self.home,
            {"client": client, "action": action, **params},
            demo=demo,
        )
        self.assertEqual(
            [x["id"] for x in response["choices"]], ["workbuddy", "codex", "claude", "kimi"]
        )
        self.assertEqual(response["files"], list(agents.TARGETS[client]))
        self.assertEqual(response["client"], client)
        self.assertTrue(response["notice"])
        self.assertIs(response["demo"], demo)
        self.assertEqual(
            self.root / f"YearTrace-{client}-{'Demo' if demo else 'Local'}", Path(response["workspace"])
        )
        return response

    def test_fixed_workspaces_are_idempotent_and_leave_profile_untouched(self):
        for client in agents.TARGETS:
            with self.subTest(client=client):
                with patch.object(agents, "_probe") as probe:
                    result = self.call("select", client)
                    self.assertEqual("available", result["status"])
                    self.assertFalse(Path(result["workspace"]).exists())
                    self.assertFalse(self.call("check", client)["ok"])
                    self.assertEqual("installed", self.call("install", client, ack=True)["status"])
                    self.assertEqual("unchanged", self.call("install", client, ack=True)["status"])
                    self.assertEqual("configured", self.call("select", client)["status"])
                    probe.assert_not_called()
                tested = self.call("check", client)
                self.assertEqual("verified", tested["status"])
                self.assertEqual(set(mcp._SCHEMAS), set(tested["tools"]))
                self.assertEqual("removed", self.call("remove", client, ack=True)["status"])
                self.assertEqual("absent", self.call("remove", client, ack=True)["status"])
        self.assertFalse(self.home.exists())
        for other in (".workbuddy", ".claude", ".codex", ".kimi-code", ".agents"):
            self.assertFalse((self.profile / other).exists())

    def test_demo_isolated_and_chosen_by_the_server_only(self):
        formal = self.call("install", "kimi", ack=True)
        sample = self.call("install", "kimi", demo=True, ack=True)
        self.assertNotEqual(formal["workspace"], sample["workspace"])
        for obj in (sample, formal):
            cfg = Path(obj["workspace"]) / obj["files"][0]
            args = json.loads(cfg.read_text("utf-8"))["mcpServers"]["yeartrace"]["args"]
            self.assertEqual(str(self.home), args[args.index("--home") + 1])
            self.assertEqual(obj["demo"], "--demo" in args)
        self.assertTrue(self.call("check", "kimi", demo=True)["ok"])
        self.call("remove", "kimi", demo=True, ack=True)
        self.assertEqual("configured", self.call("select", "kimi")["status"])
        self.assertFalse(self.home.exists())
        with self.assertRaises(ValueError):
            onboarding.dispatch(
                self.home, {"action": "install", "client": "codex", "ack": True}, demo=True
            )

    def test_reject_arbitrary_targets_modes_and_unconfirmed_operations(self):
        for supplied in (
            {"client": "../other"},
            {"client": "cloud"},
            {"client": "Codex"},
            {"client": []},
            {"workspace": str(self.profile)},
            {"home": str(self.home)},
            {"demo": True},
            {"command": "not allowed"},
            {"action": "purge"},
        ):
            with self.subTest(supplied=supplied), self.assertRaises(ValueError):
                onboarding.dispatch(
                    self.home, {"action": "select", "client": "codex", **supplied}, demo=False
                )
        for value in (False, 1, "true", None, []):
            for operation in ("install", "remove"):
                with self.subTest(ack=value, operation=operation), self.assertRaises(ValueError):
                    self.call(operation, ack=value)
        self.assertEqual([], list(self.root.iterdir()))

    def test_changes_leave_work_and_unrelated_client_settings_intact(self):
        before = self.call("install", "claude", ack=True)
        work = Path(before["workspace"])
        document = work / "年度清单.md"
        document.write_text("本人保留材料", "utf-8")
        config = work / ".mcp.json"
        original = config.read_bytes()
        config.write_bytes(b"modified existing config")
        with patch.object(agents, "_probe") as probe:
            for action in ("select", "check", "install", "remove"):
                response = self.call(action, "claude", ack=True)
                self.assertFalse(response["ok"])
                self.assertEqual("conflict", response["status"])
                self.assertNotIn("modified existing config", str(response))
            probe.assert_not_called()
        self.assertEqual(config.read_bytes(), b"modified existing config")
        config.write_bytes(original)
        self.assertEqual("removed", self.call("remove", "claude", ack=True)["status"])
        self.assertEqual("absent", self.call("remove", "claude", ack=True)["status"])
        self.assertEqual("conflict", self.call("install", "claude", ack=True)["status"])
        self.assertEqual("本人保留材料", document.read_text("utf-8"))

    def test_invalid_parent_or_intersecting_library_refused(self):
        for root in (Path("relative"), self.root / "missing"):
            with (
                patch.object(onboarding, "_local_root", return_value=root),
                self.assertRaises(ValueError),
            ):
                self.call("install", ack=True)
        with self.assertRaises(ValueError):
            onboarding.dispatch(
                self.root / "YearTrace-codex-Local/private",
                {"action": "install", "client": "codex", "ack": True},
                demo=False,
            )
        self.assertEqual([], list(self.root.iterdir()))

    def test_web_uses_real_active_demo_mode_and_never_a_requested_mode(self):
        server = SimpleNamespace(home=self.home / "demo")
        with db.connect(server.home) as c:
            db.put(c, "demo", True)
        request = {"action": "install", "client": "codex", "ack": True}
        with self.assertRaises(ValueError):
            web.dispatch(server, "agent", request | {"demo": False})
        response = web.dispatch(server, "agent", request)
        self.assertTrue(response["demo"])
        self.assertEqual("installed", response["status"])
        self.assertFalse((self.root / "YearTrace-codex-Local").exists())
        self.assertFalse((self.home / "yeartrace.sqlite3").exists())
        with db.connect(server.home) as c:
            self.assertIsNone(db.get(c, "permission"))
        self.assertEqual(
            "removed", web.dispatch(server, "agent", request | {"action": "remove"})["status"]
        )

    def test_global_workbuddy_config_is_never_inspected_or_modified(self):
        global_cfg = self.profile / ".workbuddy/mcp.json"
        global_cfg.parent.mkdir()
        global_cfg.write_text("合成凭据，勿读取", "utf-8")
        for action in ("select", "install", "remove"):
            result = self.call(action, "workbuddy", ack=True)
            self.assertNotIn("合成凭据", str(result))
        self.assertEqual(global_cfg.read_text("utf-8"), "合成凭据，勿读取")


if __name__ == "__main__":
    unittest.main()
