"""End-to-end synthetic indexing, provenance, fixtures and scope tests."""

import csv
import hashlib
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from yeartrace import bridge, chats, db, demo, files, jobs, review


class Library(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "私有库"
        self.docs = self.root / "文档"
        self.docs.mkdir()
        self.chat = self.root / "聊天.jsonl"
        self.sample = {
            "time": "2025-05-01 10:00:00",
            "id": "msg1",
            "chat": "项目甲",
            "chat_type": "group",
            "sender": "我",
            "text": "西湖项目今日交付",
            "project": "西湖",
        }

    def write(self, *rows):
        self.chat.write_text(
            "\n".join(db.dump(x) if isinstance(x, dict) else x for x in rows), encoding="utf-8"
        )

    def doc(self, name, text):
        p = self.docs / name
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        d = datetime(2025, 5, 1, 11, tzinfo=chats.CST).timestamp()
        os.utime(p, (d, d))
        return p

    def add(self, module, **cfg):
        return jobs.enqueue(
            self.home,
            {
                "module": module,
                "path": str(self.chat if module == "chat" else self.docs),
                "start": "2025-01-01",
                "end": "2025-12-31",
                "authorized": True,
            }
            | cfg,
        )

    def run_job(self, ix):
        self.assertTrue(jobs.run_one(self.home, ix=ix))
        return self.job(ix)

    def job(self, ix):
        with db.connect(self.home) as c:
            return jobs.report(c, jobs._job(c, ix))

    def search(self, **cfg):
        with db.connect(self.home) as c:
            return review.search(c, {"year": 2025} | cfg)

    def test_plaintext_messages_filters_integrity_and_duplicate_import(self):
        self.write(
            self.sample,
            self.sample | {"id": "2", "chat": "私人"},
            self.sample | {"id": "3", "time": "2024-01-01"},
            "not-json",
            self.sample
            | {"id": "4", "type": "语音", "text": "", "attachment": r"D:\绝不自动读取\录音.silk"},
        )
        for expected in [2, 0]:
            j = self.run_job(self.add("chat", chats=["项目甲"], exclude=["私人"]))
            self.assertEqual((j["stats"]["done"], j["stats"]["failed"], j["total"]), (expected, 1, 5))
        self.assertEqual(self.search(person="我", month=5, day=1)["total"], 2)
        self.assertEqual(self.search(query="西湖项目")["total"], 1)
        self.assertEqual(self.search(query="西湖")["total"], 2)
        self.assertIn("附件需", self.search(gaps=True)["results"][0]["warning"])
        self.assertEqual(self.search(limit=1, offset=1)["results"][0]["attachment"], "")

    def test_streaming_chatlab_and_reply(self):
        self.write(
            {
                "_type": "header",
                "chatlab": {"version": "0.0.2"},
                "meta": {"name": "资料组", "type": "group", "groupId": "synthetic"},
            },
            {"_type": "member", "platformId": "A", "accountName": "阿松"},
            {
                "_type": "message",
                "sender": "A",
                "accountName": "阿松",
                "content": "评审",
                "timestamp": 1735660800,
                "type": 0,
                "platformMessageId": "01",
            },
            {
                "_type": "message",
                "sender": "A",
                "accountName": "阿松",
                "content": "交付",
                "timestamp": 1735660801000,
                "type": 25,
                "replyToMessageId": "01",
                "platformMessageId": "02",
            },
        )
        self.assertEqual(self.run_job(self.add("chat"))["stats"]["done"], 2)
        with db.connect(self.home) as c:
            r = review.detail(c, 2)
            self.assertEqual((r["chat"], r["sender"], r["subtype"]), ("资料组", "阿松", "引用"))
            self.assertIn("引用目标", r["related"][0]["reasons"])
        self.assertEqual(chats.timestamp("2024-12-31T16:00:00Z"), "2025-01-01 00:00:00")

    def test_weflow_echotrace_and_nested_content(self):
        p = self.chat.with_suffix(".json")
        p.write_text(
            db.dump(
                {
                    "session": {"displayName": "合作群", "type": "群聊", "wxid": "a@chatroom"},
                    "messages": [
                        {
                            "createTime": 1746093600,
                            "localId": 3,
                            "type": "转发",
                            "senderDisplayName": "阿竹",
                            "senderUsername": "id",
                            "isSend": 0,
                            "content": {"items": ["会议", "文档"]},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.run_job(self.add("chat", path=str(p)))
        r = self.search()["results"][0]
        self.assertEqual(r["sender"], "阿竹")
        self.assertIn("会议", r["body"])

    def test_csv_chinese_headers_and_fts_fallback(self):
        p = self.chat.with_suffix(".csv")
        with p.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["时间", "会话", "发送者", "接收者", "内容"])
            w.writerow(["2025/02/02 13:30:00", "私聊", "某人", "我", '含100%_符号与 "引号"\n第二行'])
        self.run_job(self.add("chat", path=str(p)))
        for term in ["100%_", '"引号"', "第二行", "_符", "私聊"]:
            self.assertEqual(self.search(query=term)["total"], 1)
            with patch("yeartrace.review.has_fts", return_value=False):
                self.assertEqual(self.search(query=term)["total"], 1)
        self.assertEqual(self.search(query="' OR 1=1 --")["total"], 0)

    def test_unsupported_database_and_invalid_formats_fail_closed(self):
        p = self.doc("msg.db", b"fake")
        with self.assertRaises(ValueError):
            self.add("chat", path=str(p))
        self.write(self.sample)
        with self.assertRaises(ValueError):
            self.add("chat", authorized=False)
        self.chat.write_bytes(b"\xff\xfa")
        self.assertEqual(self.run_job(self.add("chat"))["state"], "failed")
        self.assertEqual(self.search()["total"], 0)

    def test_file_revision_duplicate_and_evidence_link(self):
        body = "西湖项目复核清单"
        sha = hashlib.sha256(body.encode()).hexdigest()
        self.doc("交付清单-v1.md", body)
        self.doc("其他目录.md", body)
        self.doc("交付清单-v2.md", body + "已核对")
        self.write(self.sample | {"sha256": sha, "attachment": "交付清单-v1.md", "type": "文件"})
        self.run_job(self.add("chat"))
        self.run_job(self.add("files", project="西湖"))
        with db.connect(self.home) as c:
            self.assertEqual(review.overview(c, 2025)["counts"]["duplicates"], 1)
            rel = review.detail(c, 1)["related"]
            self.assertTrue(
                any("SHA-256 相同" in d["reasons"] and "文件名相同" in d["reasons"] for d in rel)
            )
            self.assertTrue(any("不同版本" in str(d) for d in rel))
            old = next(r["id"] for r in rel if r["title"] == "交付清单-v1.md")
            review.save_fact(
                c, {"title": "初稿", "date": "2025-05-01", "uncertainty": "已确认", "evidence": [old]}
            )
        self.doc("交付清单-v1.md", "文件已替换")
        self.run_job(self.add("files", project="西湖"))
        with db.connect(self.home) as c:
            proof = review.export(c, 2025)["facts"][0]["proofs"][0]
            self.assertEqual((proof["active"], proof["sha"]), (0, sha))
            self.assertEqual(review.detail(c, old)["body"], body)

    def test_exclusions_symbolic_and_hard_links(self):
        self.doc("ignore.md", "不要读取")
        self.doc("include.md", "纳入")
        secret = self.root / "private.txt"
        secret.write_text("private")
        try:
            (self.docs / "alias.md").symlink_to(secret)
        except OSError:
            pass
        try:
            os.link(secret, self.docs / "linked.txt")
        except OSError:
            pass
        self.run_job(self.add("files", exclude=["ig*.md"]))
        self.assertEqual(self.search()["total"], 1)
        self.assertEqual(self.search()["results"][0]["title"], "include.md")
        with self.assertRaises(ValueError):
            files.safe_path(self.home, self.home, directory=True)

    def test_proposals_and_user_review_end_to_end(self):
        self.write(self.sample, self.sample | {"id": "2", "text": "本期结论未定"})
        self.run_job(self.add("chat"))
        with db.connect(self.home) as c:
            bridge.grant(c, {"year": 2025, "ack": True, "scope": "evidence"})
        p = {"date": "2025-05-01", "title": "评审", "evidence": [1]}
        with self.assertRaises(ValueError):
            bridge.propose(self.home, **p)
        records = bridge.search(self.home, year=2025)["results"]
        self.assertEqual(records[0]["stamp"], "2025-05-01 10:00:00")
        self.assertEqual(bridge.propose(self.home, **p)["uncertainty"], "待确认")
        self.assertTrue(bridge.propose(self.home, **p)["duplicate"])
        with self.assertRaises(ValueError):
            bridge.propose(self.home, **p, uncertainty="已确认")
        bridge.propose(self.home, date=p["date"], title="同一会议", evidence=[2], uncertainty="冲突")
        with db.connect(self.home) as c:
            review.merge(c, 1, 2)
            self.assertEqual(len(review.export(c, 2025)["facts"]), 0)
            fact = review.search(c, {"year": 2025}, facts=True)["results"][0]
            self.assertEqual(fact["evidence"], [1, 2])
            review.save_fact(c, fact | {"uncertainty": "已确认"})
            with self.assertRaises(ValueError):
                review.save_fact(c, fact)
            self.assertEqual(len(review.export(c, 2025)["facts"]), 1)
            bridge.grant(c, {"year": 2025, "scope": "confirmed", "ack": True})
        self.assertEqual(bridge.confirmed(self.home, year=2025)["total"], 1)
        with self.assertRaises(ValueError):
            bridge.search(self.home, year=2025)
        db.purge(self.home)
        self.assertEqual(self.search()["total"], 0)
        self.assertFalse(bridge.status(self.home)["authorized"])

    def test_demo_isolated_idempotent(self):
        demo.create(self.home)
        demo.create(self.home)
        with db.connect(self.home) as c:
            self.assertEqual(
                sum(m["facts"] for m in review.overview(c, 2025)["months"]), len(demo.ROWS)
            )
        with self.assertRaises(ValueError):
            self.add("files")

    def test_display_name_from_participating_members_only(self):
        messages = [
            {"type": 0, "sender": "甲", "content": "确认提纲", "timestamp": 1736000000},
            {
                "type": 0,
                "sender": "甲",
                "accountName": "当时的名称",
                "content": "请校对",
                "timestamp": 1736000001,
            },
            {"sender": "乙", "isSend": 1, "content": "消息方向冲突", "timestamp": 1736000002},
        ]
        meta = {"name": "讨论", "ownerId": "本人", "type": "private"}
        roster = [
            {"platformId": "甲", "accountName": "小陶", "avatar": "头像不保留"},
            {"platformId": "乙", "accountName": "小米"},
            {"platformId": "丙", "accountName": "未参加者"},
        ]
        for fmt in ("json", "jsonl"):
            path = self.chat.with_suffix("." + fmt)
            if fmt == "json":
                path.write_text(
                    db.dump({"members": roster, "messages": messages, "meta": meta}), "utf8"
                )
            else:
                self.write(
                    {"_type": "header", "meta": meta},
                    *[m | {"_type": "member"} for m in roster],
                    *messages,
                )
            self.run_job(self.add("chat", path=str(path)))
            with db.connect(self.home) as c:
                rows = [
                    dict(r)
                    for r in c.execute(
                        "SELECT * FROM evidence WHERE source=? ORDER BY id", (str(path),)
                    )
                ]
            self.assertEqual(len(rows), 3)
            self.assertEqual((rows[0]["sender"], rows[0]["recipient"]), ("小陶", "我"))
            self.assertIn("成员表", rows[0]["warning"])
            self.assertEqual(rows[1]["sender"], "当时的名称")
            self.assertEqual(rows[2]["recipient"], "")
            self.assertIn("冲突", rows[2]["warning"])
            self.assertNotIn("未参加者", str(rows))
            self.assertNotIn("头像不保留", str(rows))
        with db.connect(self.home) as c:
            self.assertIn("疑似重复导出", str(review.detail(c, 1)["related"]))
            bridge.grant(c, {"year": 2025, "scope": "evidence", "ack": True})
        self.assertNotIn("疑似重复导出", str(bridge.search(self.home, year=2025, limit=1)))
        disclosed = bridge.search(self.home, year=2025)
        self.assertIn("疑似重复导出", str(disclosed))
        self.assertNotIn("小陶", str(disclosed))

    def test_references_bound_to_chat_id_and_source_even_with_same_names(self):
        self.write(
            self.sample | {"chat_id": "群1"},
            self.sample | {"chat_id": "群2"},
            self.sample | {"chat_id": "群1", "id": "ref", "reply_to": "msg1"},
        )
        self.run_job(self.add("chat"))
        with db.connect(self.home) as c:
            links = review.detail(c, 3)["related"]
            self.assertEqual([r["id"] for r in links if "引用目标" in r["reasons"]], [1])
            bridge.grant(c, {"year": 2025, "scope": "evidence", "ack": True})
        rows = bridge.search(self.home, year=2025)["results"]
        self.assertEqual(rows[0]["links"], [{"id": 1, "reasons": ["引用目标"]}])

    def test_rollback_to_historical_file_does_not_restore_model_grant(self):
        self.doc("记要.md", "旧材料")
        self.run_job(self.add("files"))
        with db.connect(self.home) as c:
            bridge.grant(c, {"year": 2025, "scope": "evidence", "ack": True})
        self.assertEqual(bridge.search(self.home, year=2025)["total"], 1)
        for text in ["新材料", "旧材料"]:
            self.doc("记要.md", text)
            self.run_job(self.add("files", rehash=True, project="新归档"))
            self.assertEqual(bridge.search(self.home, year=2025)["total"], 0)
        self.assertEqual(self.search()["results"][0]["project"], "新归档")
