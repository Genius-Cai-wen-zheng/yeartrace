"""Synthetic end-to-end checks of the local UI and the distinct MCP disclosure boundary."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from yeartrace import bridge, db, demo, jobs, mcp, review, triage, vault, web


def _sample(day=1, **changes):
    return {
        "kind": "chat",
        "stamp": f"2025-03-{day:02d} 11:00:00",
        "source": r"C:\模拟路径\导出.jsonl",
        "locator": f"微信内部标识-{day}",
        "signature": f"version-{day}",
        "title": "某发送者 · 项目私群",
        "chat": "项目私群",
        "sender": "某发送者",
        "recipient": "模拟联系人",
        "project": "海棠计划",
        "body": "仅限本机，记得开会。",
        "attachment": "某个私有附件.pdf",
        **changes,
    }


class LocalLibrary(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "Boundary 年迹"
        with db.connect(self.home) as c:
            for day in (1, 2):
                db.save_evidence(c, _sample(day))

    def grant(self, **extra):
        config = {"scope": "evidence", "year": 2025, "ack": True, **extra}
        with db.connect(self.home) as c:
            return bridge.grant(c, config)

    def search(self, **extra):
        return bridge.search(self.home, year=2025, **extra)


class DisclosureTests(LocalLibrary):
    def test_explicit_consent_and_narrow_limits(self):
        for invalid in (
            {"ack": False},
            {"ack": 1},
            {"ack": "true"},
            {"scope": "all"},
            {"minutes": 0},
            {"minutes": 121},
            {"budget": 0},
            {"budget": 5001},
            {"day": 1},
            {"month": 13},
            {"year": True},
            {"mask": ["x"] * 81},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.grant(**invalid)
            self.assertFalse(bridge.status(self.home)["authorized"])

    def test_expiry_applies_to_reads_and_proposals(self):
        with patch.object(bridge, "now", return_value=500):
            self.grant(minutes=1)
            self.search(day=1, month=3)
        with patch.object(bridge, "now", return_value=560):
            self.assertFalse(bridge.status(self.home)["authorized"])
            with self.assertRaises(ValueError):
                self.search()
            with self.assertRaises(ValueError):
                bridge.propose(self.home, date="2025-03-01", title="草稿", evidence=[1])
        with db.connect(self.home) as c:
            self.assertEqual(0, c.execute("SELECT count(*) FROM facts").fetchone()[0])

    def test_expiry_during_query_does_not_consume_slots_or_return_results(self):
        with patch.object(bridge, "now", return_value=500):
            self.grant(minutes=1, budget=2)
        with patch.object(bridge, "now", side_effect=[559, 560]), self.assertRaises(ValueError):
            self.search()
        with db.connect(self.home) as c:
            self.assertEqual(0, c.execute("SELECT sum(seen) FROM grants").fetchone()[0])

    def test_expiry_while_saving_a_proposal_rolls_back_fact_and_evidence(self):
        with patch.object(bridge, "now", return_value=100):
            self.grant(minutes=1)
            self.search(month=3, day=1)
        with patch.object(bridge, "now", side_effect=[159, 160]), self.assertRaises(ValueError):
            bridge.propose(self.home, date="2025-03-01", title="过期写入", evidence=[1])
        with db.connect(self.home) as c:
            self.assertEqual(0, c.execute("SELECT count(*) FROM facts").fetchone()[0])
            self.assertEqual(0, c.execute("SELECT count(*) FROM proofs").fetchone()[0])

    def test_ambiguous_chat_label_cannot_authorize_another_conversation(self):
        name = "同名工作组"
        with db.connect(self.home) as c:
            for day, ident, mode, source in (
                (3, "G1", "group", "甲.jsonl"),
                (4, "G2", "group", "甲.jsonl"),
                (5, "G1", "group", "乙.jsonl"),
                (6, "G1", "private", "甲.jsonl"),
            ):
                db.save_evidence(
                    c,
                    _sample(
                        day,
                        chat=name,
                        source=source,
                        meta=db.dump({"mode": mode, "chat_id": ident}),
                        body=f"组内片段{day}",
                    ),
                )
        self.grant(channels=["C3"])
        self.assertEqual([3], [r["id"] for r in self.search()["results"]])
        with self.assertRaises(ValueError):
            self.grant(chat=name, kind="chat")
        with db.connect(self.home) as c, self.assertRaises(ValueError):
            bridge.preview(c, {"scope": "evidence", "year": 2025, "kind": "chat", "chat": name})
        self.assertEqual([3], [r["id"] for r in self.search()["results"]])

    def test_only_directory_codes_may_select_a_chat_in_a_given_year(self):
        # Evidence 1, 2 and 3 belong to one conversation. Earlier/later messages
        # are not extra selectable channels even when only one month is visible.
        with db.connect(self.home) as c:
            db.save_evidence(c, _sample(3, stamp="2025-04-01 09:30:00", body="四月材料"))
            db.save_evidence(c, _sample(4, stamp="2024-12-31 23:59:59", body="上年材料"))
            yearly = triage.local_page(c, {"year": 2025})
            self.assertEqual(["C1"], [x["code"] for x in yearly["results"]])
        self.grant(scope="catalog", month=4)
        directory = bridge.conversations(self.home, year=2025)
        self.assertEqual(["C1"], [x["code"] for x in directory["results"]])
        for wrong in ("C2", "C3", "C4"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.grant(channels=[wrong])
            with self.subTest(wrong=wrong), db.connect(self.home) as c, self.assertRaises(ValueError):
                bridge.preview(c, {"scope": "evidence", "year": 2025, "channels": ["C1", wrong]})
        self.grant(channels=["C1"], month=4)
        self.assertEqual([3], [r["id"] for r in self.search(conversation="C1")["results"]])

    def test_project_limited_proposal_cannot_target_an_unselected_project(self):
        self.grant(project="海棠计划")
        self.search(month=3, day=1)
        draft = {"date": "2025-03-01", "title": "例会结论", "evidence": [1]}
        with self.assertRaises(ValueError):
            bridge.propose(self.home, project="其他客户", **draft)
        bridge.propose(self.home, project="海棠计划", **draft)
        with db.connect(self.home) as c:
            self.assertEqual(["海棠计划"], [row[0] for row in c.execute("SELECT project FROM facts")])

    def test_proposal_project_validation_uses_the_visible_label_only(self):
        hidden = "海棠计划"
        self.grant(project=hidden, mask=[hidden])
        label = self.search(month=3, day=1)["results"][0]["project"]
        self.assertEqual("[已隐藏]", label)
        draft = {"title": "项目例会", "date": "2025-03-01", "evidence": [1]}
        for guess in ("其他计划", hidden):
            with self.subTest(guess=guess), self.assertRaises(ValueError):
                bridge.propose(self.home, project=guess, **draft)
        saved = bridge.propose(self.home, project=label, **draft)
        self.assertNotIn(hidden, str(saved))
        with db.connect(self.home) as c:
            self.assertEqual([hidden], [row[0] for row in c.execute("SELECT project FROM facts")])

    def test_mcp_batch_rechecks_each_write_against_selected_year_and_seen_proofs(self):
        with db.connect(self.home) as c:
            db.save_evidence(c, _sample(3, stamp="2024-12-31 23:59:59", body="上年私人事项"))
        self.grant(channels=["C1"], month=3, budget=1)
        session = mcp.Session(self.home)

        def rpc(ix, name, **args):
            return {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": ix,
                "params": {"name": "yeartrace_" + name, "arguments": args},
            }

        session.handle(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            }
        )
        session.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        batch = [
            rpc(1, "search", year=2025, month=3, day=1),
            rpc(2, "propose", date="2025-03-01", title="月内候选", evidence=[1]),
            rpc(3, "propose", date="2025-03-01", title="未返回", evidence=[1, 2]),
            rpc(4, "propose", date="2024-12-31", title="上年日期", evidence=[1]),
            rpc(5, "propose", date="2025-03-01", title="上年证明", evidence=[1, 3]),
            rpc(6, "propose", date="2025-04-01", title="四月候选", evidence=[1]),
            rpc(7, "search", year=2024, conversation="C3"),
        ]
        replies = session.handle(batch)
        self.assertEqual(
            [False, False, True, True, True, True, True], [x["result"]["isError"] for x in replies]
        )
        self.assertNotIn("上年私人事项", str(replies))
        with db.connect(self.home) as c:
            self.assertEqual(["月内候选"], [row[0] for row in c.execute("SELECT title FROM facts")])
            self.assertEqual([1], [row[0] for row in c.execute("SELECT evidence FROM proofs")])
            bridge.revoke(c)
        self.assertTrue(all(x["result"]["isError"] for x in session.handle(batch)))

    def test_links_only_refer_to_already_returned_in_scope_items(self):
        # A chat attachment is related to two local copies. Neither is initially disclosed.
        secret = "合成保密文件名-甲.pdf"
        digest = "1a" * 32
        with db.connect(self.home) as c:
            chat_id, _ = db.save_evidence(c, _sample(3, sha=digest, attachment=secret))
            copies = [
                db.save_evidence(
                    c,
                    _sample(
                        day,
                        kind="file",
                        sha=digest,
                        title=secret,
                        source=f"本机路径-{day}",
                        attachment="",
                        chat="",
                        project="对照组" if day == 5 else "海棠计划",
                    ),
                )[0]
                for day in (4, 5)
            ]
        self.grant(mask=[secret], project="海棠计划", budget=2)
        first = self.search(month=3, day=3)["results"][0]
        self.assertEqual(chat_id, first["id"])
        self.assertEqual([], first["links"])
        file = self.search(month=3, day=4)["results"][0]
        self.assertEqual(copies[0], file["id"])
        self.assertEqual([chat_id], [link["id"] for link in file["links"]])
        reread = self.search(month=3, day=3)
        links = reread["results"][0]["links"]
        self.assertEqual([copies[0]], [link["id"] for link in links])
        self.assertIn("SHA-256 相同", links[0]["reasons"])
        self.assertEqual(0, reread["remaining"])
        for hidden in (secret, digest, "本机路径"):
            self.assertNotIn(hidden, str([file, reread]))
        self.grant(month=3, day=3)
        self.assertEqual([], self.search()["results"][0]["links"])

    def test_masked_terms_and_hidden_fields_do_not_match_filters(self):
        self.grant(mask=["仅限本机", "海棠计划", "   "])
        page = self.search()
        self.assertEqual(2, page["total"])
        for private in (
            "某发送者",
            "项目私群",
            "模拟联系人",
            "仅限本机",
            "海棠计划",
            "某个私有附件",
            "微信内部标识",
            "模拟路径",
            "version-1",
        ):
            with self.subTest(private=private):
                self.assertNotIn(private, str(page))
                self.assertEqual(0, self.search(query=private)["total"])
        self.assertEqual(0, self.search(project="海棠计划")["total"])
        self.assertEqual(2, self.search(query="记得开会")["total"])
        with self.assertRaises(ValueError):
            self.search(person="模拟联系人")
        self.grant(names=True, mask=["模拟联系人"])
        self.assertEqual(0, self.search(person="模拟联系人")["total"])
        self.assertEqual("某发送者", self.search(person="某发送者")["results"][0]["sender"])

    def test_redaction_before_clipping_and_query_context(self):
        with db.connect(self.home) as c:
            db.save_evidence(
                c,
                _sample(
                    3,
                    body="甲" * 355 + "13812345678" + "乙" * 1200 + "验收日程",
                    transcript="联系 user@example.org。打开https://example.org/private。",
                    warning=r"附件为C:\演示 目录\企业材料.pdf",
                ),
            )
        self.grant(month=3, day=3)
        row = self.search()["results"][0]
        self.assertTrue(row["truncated"])
        self.assertLessEqual(len(row["body"]), 360)
        self.assertNotIn("138", row["body"])
        self.assertNotIn("example.org", str(row))
        self.assertNotIn("企业材料", row["warning"])
        self.assertEqual(0, self.search(query="12345678")["total"])
        self.assertIn("验收日程", self.search(query="验收日程")["results"][0]["body"])

    def test_overlapping_terms_and_builtin_filters(self):
        masked = bridge.redact("需要遮住甲乙和甲", {"mask": ["  ", "甲", "甲乙", "已隐藏"]})
        self.assertNotIn("乙", masked)
        self.assertLess(len(masked), 60)
        for raw, word, private in (
            ("密码：fake-secret-value", "密码", "fake-secret-value"),
            ("13812345678", "1234", "5678"),
            ("user@example.org", "user", "example.org"),
            ("网址https://example.org/private", "https", "example.org"),
        ):
            with self.subTest(private=private):
                self.assertNotIn(private, bridge.redact(raw, {"mask": [word]}))

    def test_later_records_revisions_and_recategorization_require_new_grant(self):
        self.grant()
        self.assertEqual(2, self.search()["total"])
        with db.connect(self.home) as c:
            db.save_evidence(c, _sample(3, body="新增材料"))
            db.save_evidence(c, _sample(1, project="重新分类"))
            db.save_evidence(c, _sample(2, signature="changed-2", body="更新内容"))
        self.assertEqual(0, self.search()["total"])
        with self.assertRaises(ValueError):
            bridge.propose(self.home, date="2025-03-02", title="旧证据", evidence=[2])
        self.grant()
        self.assertEqual(3, self.search()["total"])

    def test_revised_and_merged_facts_drop_out_until_reviewed(self):
        items = [
            {
                "title": f"事项{i}",
                "date": f"2025-03-0{i}",
                "evidence": [i],
                "people": "私有姓名",
                "uncertainty": "已确认",
            }
            for i in (1, 2)
        ]
        with db.connect(self.home) as c:
            ids = [review.save_fact(c, item)["id"] for item in items]
        self.grant(scope="confirmed")
        self.assertEqual(0, self.search(kind="fact", query="私有姓名")["total"])
        self.assertNotIn("私有姓名", str(bridge.confirmed(self.home, year=2025)))
        with db.connect(self.home) as c:
            review.save_fact(c, {**items[0], "id": ids[0], "revision": 1, "title": "新标题"})
        self.assertEqual(1, bridge.confirmed(self.home, year=2025)["total"])
        with db.connect(self.home) as c:
            review.merge(c, ids[0], ids[1])
        self.assertEqual(0, bridge.confirmed(self.home, year=2025)["total"])
        with db.connect(self.home) as c:
            self.assertEqual([], review.export(c, 2025)["facts"])

    def test_revisions_do_not_refill_prior_disclosure_budget(self):
        with db.connect(self.home) as c:
            for i in (1, 2):
                review.save_fact(
                    c,
                    {
                        "title": f"事项{i}",
                        "date": f"2025-03-0{i}",
                        "uncertainty": "已确认",
                        "evidence": [i],
                    },
                )
        for filters in ({"kind": "file"}, {"chat": "项目私群"}):
            with self.assertRaises(ValueError):
                self.grant(scope="confirmed", **filters)
        self.grant(scope="confirmed", budget=1)
        self.assertEqual(0, self.search(kind="fact", month=3, day=1)["remaining"])
        with db.connect(self.home) as c:
            review.save_fact(
                c,
                {
                    "id": 1,
                    "revision": 1,
                    "title": "更新",
                    "date": "2025-03-01",
                    "uncertainty": "已确认",
                    "evidence": [1],
                },
            )
        self.assertEqual(0, self.search(kind="fact", month=3, day=1)["total"])
        with self.assertRaises(ValueError):
            self.search(kind="fact", month=3, day=2)

    def test_multiple_readers_cannot_overspend_one_record(self):
        self.grant(budget=1)
        start = threading.Barrier(2, timeout=10)

        def reader(day):
            start.wait()
            try:
                return self.search(month=3, day=day)["results"][0]["id"]
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            values = list(executor.map(reader, [1, 2]))
        self.assertEqual(1, values.count(None))
        seen = next(value for value in values if value is not None)
        self.assertEqual(0, self.search(month=3, day=seen)["remaining"])
        with db.connect(self.home) as c:
            self.assertEqual(1, c.execute("SELECT sum(seen) FROM grants").fetchone()[0])

    def test_demo_is_not_an_alias_for_an_authorized_library(self):
        self.grant()
        sample = self.home / "demo"
        demo.create(sample)
        self.assertTrue(bridge.status(sample)["demo"])
        self.assertFalse(bridge.status(sample)["authorized"])
        self.assertFalse(bridge.status(self.home)["demo"])
        with self.assertRaises(ValueError):
            bridge.search(sample, year=2025)
        self.assertEqual(2, self.search()["total"])


class LoopbackTests(LocalLibrary):
    def setUp(self):
        super().setUp()
        server = self.server = web.create_server(self.home, 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.headers = {
            "Origin": "http://" + server.host,
            "X-YearTrace": server.token,
            "Content-Type": "application/json",
        }

    def request(self, path, body=None, **overrides):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {key: value for key, value in (self.headers | overrides).items() if value is not None}
        try:
            if body is None:
                conn.request("GET", path, headers=overrides)
            else:
                conn.request("POST", path, json.dumps(body).encode(), headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_static_ui_has_no_private_payload_or_token(self):
        self.assertEqual("127.0.0.1", self.server.server_address[0])
        code, headers, page = self.request("/")
        self.assertEqual(200, code)
        self.assertEqual("no-store", headers["Cache-Control"])
        self.assertEqual("no-referrer", headers["Referrer-Policy"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn(self.server.token.encode(), page)
        self.assertNotIn("仅限本机".encode(), page)
        self.assertEqual(404, self.request("/api/search")[0])
        self.assertEqual(404, self.request("/session.json")[0])
        self.assertEqual(403, self.request("/", Host="foreign.invalid")[0])

    def test_grant_requires_origin_local_token_and_owner_acknowledgment(self):
        grant = {"year": 2025, "scope": "evidence", "ack": True}
        for override in (
            {"Origin": None},
            {"Origin": "https://foreign.invalid"},
            {"X-YearTrace": None},
            {"X-YearTrace": "wrong"},
            {"Host": "foreign.invalid"},
            {"Content-Type": "text/plain"},
        ):
            with self.subTest(overrides=tuple(override)):
                code, headers, _ = self.request("/api/grant", grant, **override)
                self.assertEqual(403, code)
                self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual(400, self.request("/api/grant", {**grant, "ack": False})[0])
        self.assertFalse(bridge.status(self.home)["authorized"])
        self.assertEqual(400, self.request("/api/purge", {})[0])
        self.assertEqual(200, self.request("/api/grant", grant)[0])
        self.assertEqual(2, self.search()["total"])

    def test_local_revoke_invalidates_two_open_mcp_sessions(self):
        clients = [mcp.Session(self.home), mcp.Session(self.home)]
        req = {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "yeartrace_search",
                "arguments": {"year": 2025, "month": 3, "day": 1},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        for client in clients:
            self.assertTrue(client.handle(req)["result"]["isError"])
        self.assertEqual(
            200,
            self.request(
                "/api/grant",
                {
                    "year": 2025,
                    "scope": "evidence",
                    "month": 3,
                    "day": 1,
                    "ack": True,
                    "budget": 1,
                },
            )[0],
        )
        for client in clients:
            result = client.handle(req)["result"]["structuredContent"]
            self.assertEqual(1, result["total"])
            self.assertEqual(0, result["remaining"])
        self.assertEqual(200, self.request("/api/revoke", {})[0])
        for client in clients:
            self.assertTrue(client.handle(req)["result"]["isError"])

    def test_demo_cannot_preview_user_exports_or_save_credentials(self):
        sample = self.home / "demo"
        demo.create(sample)
        self.server.home = sample
        data = {"authorized": True, "path": str(self.home), "names": ["导出.jsonl"]}
        excerpt = {
            "authorized": True,
            "text": "林舟 2025-03-01 09:00\n手工片段",
            "mode": "private",
            "chat": "林舟",
        }
        with patch("yeartrace.files.safe_path") as inspect, patch.object(vault, "save") as save:
            for name, args in (
                ("list_exports", data),
                ("batch", data),
                ("paste", excerpt),
                ("credentials", {"provider": "baidu", "credentials": {"api_key": "test-key"}}),
            ):
                with self.subTest(endpoint=name):
                    self.assertEqual(400, self.request("/api/" + name, args)[0])
            inspect.assert_not_called()
            save.assert_not_called()

    def test_no_credential_echo_or_network_action(self):
        key = "synthetic-example-credential-only"
        config = {"provider": "baidu", "credentials": {"api_key": key}}
        with patch.object(vault, "save") as save, patch.object(vault, "load") as load:
            code, _, body = self.request("/api/credentials", config)
            self.assertEqual(200, code)
            self.assertNotIn(key.encode(), body)
            save.assert_called_once_with(self.home, "baidu", config["credentials"])
            for endpoint in ("status", "overview", "jobs"):
                code, _, body = self.request("/api/" + endpoint, {})
                self.assertEqual(200, code)
                self.assertNotIn(key.encode(), body)
            load.assert_not_called()
        self.assertFalse(bridge.status(self.home)["authorized"])

    def test_model_scope_does_not_authorize_paid_upload(self):
        self.grant()
        with db.connect(self.home) as c:
            ix = jobs._new(c, "ocr", "baidu", {})
            c.execute("UPDATE jobs SET state='review' WHERE id=?", (ix,))
            c.execute(
                "INSERT INTO tasks(job,label,state,cost,price,unit) VALUES(?,?,'quoted',1,'0.005',1)",
                (ix, "合成占位项.png"),
            )
        authorization = {
            "ix": ix,
            "command": "approve",
            "cap": 1,
            "count": 1,
            "cost": 1,
            "provider": "baidu",
            "consent": True,
        }
        with patch.object(vault, "exists", return_value=True), patch.object(vault, "load") as load:
            for changes in (
                {"consent": False},
                {"provider": "tencent"},
                {"count": 2},
                {"cost": 0},
                {"cap": 0},
            ):
                self.assertEqual(400, self.request("/api/control", authorization | changes)[0])
            load.assert_not_called()
        with db.connect(self.home) as c:
            job = jobs._job(c, ix)
            self.assertEqual("review", job["state"])
            self.assertEqual(0, job["reserved"])


if __name__ == "__main__":
    unittest.main()
