"""Local conversation mapping, narrowly scoped directory disclosure and evidence handoff."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yeartrace import bridge, chats, db, mcp, triage, web


class Directory(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "合成测试"
        self.cfg = {"year": 2025, "scope": "catalog", "ack": True}
        self.add(1, "蓝桥项目组", "G1", "group", 3, "收集项目意见")
        self.add(2, "蓝桥项目组", "G1", "group", 6, "项目验收待确认，蓝桥或其他字样，13800001234。")
        self.add(3, "蓝桥项目组", "G2", "group", 4, "同名未选内容")
        self.add(4, "张主管", "P1", "private", 1, "内部一对一")
        self.add(5, "家庭群", "F1", "group", 2, "私人消息")
        self.add(6, "其他", "O1", "", 12, "其他话题")
        self.add(7, "同学", "O2", "private", 4, "非本年", year=2024)

    def add(self, n, name, chatid, mode, month, body, year=2025):
        params = {"start": "2024-01-01", "end": "2026-01-01", "chats": [], "exclude": [], "project": ""}
        row = chats.adapt(
            "合成.jsonl",
            n,
            {
                "chat": name,
                "chat_id": chatid,
                "chat_type": mode,
                "time": f"{year}-{month:02}-01",
                "sender": "少量测试数据",
                "text": body,
                "id": n,
            },
            {},
            params,
        )
        with db.connect(self.home) as c:
            return db.save_evidence(c, row)

    def grant(self, **opts):
        with db.connect(self.home) as c:
            return bridge.grant(c, self.cfg | opts)

    def index(self, **opts):
        return bridge.conversations(self.home, year=2025, **opts)

    def test_catalog_is_distinct_from_both_other_grants(self):
        with self.assertRaises(ValueError):
            self.index()
        with db.connect(self.home) as c:
            local = triage.local_page(c, {"year": 2025, "priority": ["张主管"]})
            self.assertEqual(local["results"][0]["code"], "C4")
            self.assertEqual(local["counts"], {"group": 3, "private": 1, "unknown": 1})
            p = bridge.preview(c, self.cfg)
            self.assertNotIn("蓝桥", str(p))
        self.assertFalse(bridge.status(self.home)["authorized"])
        self.grant()
        r = self.index()
        self.assertEqual([x["code"] for x in r["results"]], ["C1", "C3", "C4", "C6", "C5"])
        self.assertEqual(r["results"][0]["months"], [3, 6])
        for token in (
            "蓝桥",
            "家庭群",
            "少量测试数据",
            "张主管",
            "内部一对一",
            "13800001234",
            "合成.jsonl",
            "G1",
            "验收待确认",
        ):
            self.assertNotIn(token, str(r))
        for fn in (bridge.search, bridge.confirmed):
            with self.assertRaises(ValueError):
                fn(self.home, year=2025)
        with self.assertRaises(ValueError):
            bridge.propose(self.home, date="2025-06-01", title="不允许", evidence=[2])
        with self.assertRaises(ValueError):
            bridge.conversations(self.home, year=2024)

    def test_redaction_latest_sample_budget_and_snapshot(self):
        self.grant(samples=True, names=True, budget=1, mask=["蓝桥"], catalog_kind="group")
        with self.assertRaises(ValueError):
            self.index(limit=2)
        r = self.index(limit=1)
        self.assertEqual((r["remaining"], r["total"]), (0, 3))
        first = r["results"][0]
        self.assertEqual(first["name"], "[已隐藏]项目组")
        self.assertIn("验收待确认", first["sample"])
        for token in ("蓝桥", "13800001234", "收集项目意见", "同名未选内容"):
            self.assertNotIn(token, str(r))
        self.add(8, "蓝桥项目组", "G1", "group", 12, "不得更新末条样例")
        self.assertEqual(self.index(limit=1), r)
        self.assertEqual(self.index(limit=1, kind="private")["total"], 0)
        with self.assertRaises(ValueError):
            self.index(offset=1, limit=1)
        with patch.object(bridge, "now", return_value=10**12), self.assertRaises(ValueError):
            self.index(limit=1)

    def test_agent_cannot_expand_chosen_channels_or_cross_same_name(self):
        self.grant(scope="evidence", channels=["C1", "C4"])
        with self.assertRaises(ValueError):
            self.index()
        selected = bridge.search(self.home, year=2025)
        self.assertEqual(selected["total"], 3)
        self.assertNotIn("同名未选", str(selected))
        self.assertEqual(bridge.search(self.home, year=2025, conversation="C1", month=6)["total"], 1)
        self.assertEqual(bridge.search(self.home, year=2025, conversation="C4")["total"], 1)
        for code in ("C5", "C7", "C9", "../", "C3"):
            with self.assertRaises(ValueError):
                bridge.search(self.home, year=2025, conversation=code)
        for value in (["C7"], ["C100"], ["C-0"], ["C2"] * 101, "C1"):
            with self.assertRaises(ValueError):
                self.grant(scope="evidence", channels=value)
        self.assertEqual(bridge.search(self.home, year=2025)["total"], 3)

    def test_budget_exhaustion_closes_unseen_text_matching(self):
        self.grant(scope="evidence", budget=1)
        item = bridge.search(self.home, year=2025, limit=1)
        self.assertEqual(item["remaining"], 0)
        self.assertEqual(bridge.search(self.home, year=2025, query="其他话题")["total"], 1)
        for offset in (0, 1000):
            hidden = bridge.search(self.home, year=2025, query="私人消息", offset=offset)
            self.assertEqual(hidden["total"], 0)

    def test_web_preview_and_unconfirmed_replacements_keep_grant_and_budget(self):
        server = SimpleNamespace(home=self.home)
        web.dispatch(server, "grant", self.cfg | {"channels": ["C1", "C4"], "budget": 2})
        original = self.index(limit=1)
        self.assertEqual(original["remaining"], 1)
        empty = {"year": 2025, "scope": "confirmed", "ack": True}
        self.assertEqual(web.dispatch(server, "preview", empty)["count"], 0)
        with self.assertRaises(ValueError):
            web.dispatch(server, "preview", self.cfg | {"channels": ["C2"]})
        self.assertEqual(self.index(limit=1), original)
        # Only the actual JSON boolean true can authorize replacement.
        for value in ({}, {"ack": False}, {"ack": 1}, {"ack": "true"}, {"ack": None}):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as failure:
                    web.dispatch(server, "grant", {"year": 2025, "scope": "evidence"} | value)
                self.assertNotIn("已撤销原授权", str(failure.exception))
                self.assertEqual(self.index(limit=1), original)
        self.assertEqual(self.index(limit=1, offset=1)["remaining"], 0)

    def test_web_confirmed_replacement_failure_revokes_persisted_grant(self):
        server = SimpleNamespace(home=self.home)
        for change in (
            {"year": 2025, "scope": "confirmed"},
            {"year": 2025, "scope": "evidence", "channels": ["C2"]},
            {"year": 2025, "scope": "catalog", "budget": 0},
            {"scope": "evidence"},
        ):
            with self.subTest(change=change):
                web.dispatch(server, "grant", self.cfg | {"channels": ["C4"]})
                self.assertEqual(self.index()["total"], 1)
                with self.assertRaisesRegex(ValueError, "已撤销原授权"):
                    web.dispatch(server, "grant", change | {"ack": True})
                # Verify the change from a new DB connection after the error.
                self.assertFalse(web.dispatch(server, "status", {})["authorized"])
                with self.assertRaises(ValueError):
                    self.index()
                with self.assertRaises(ValueError):
                    bridge.search(self.home, year=2025)

    def test_only_user_can_select_catalog_and_samples(self):
        self.grant(channels=["C4"])
        call = mcp.Session(self.home)

        def catalog(**kw):
            return call.handle(
                {
                    "id": 1,
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                            "io.modelcontextprotocol/clientCapabilities": {},
                        },
                        "name": "yeartrace_conversations",
                        "arguments": {"year": 2025, **kw},
                    },
                }
            )["result"]

        self.assertEqual(catalog(kind="private")["structuredContent"]["total"], 1)
        for opts in [
            {"limit": 21},
            {"samples": True},
            {"names": True},
            {"scope": "evidence"},
            {"kind": "file"},
        ]:
            self.assertTrue(catalog(**opts)["isError"])
        self.assertFalse(catalog()["isError"])
        with db.connect(self.home) as c:
            bridge.revoke(c)
        self.assertTrue(catalog()["isError"])
