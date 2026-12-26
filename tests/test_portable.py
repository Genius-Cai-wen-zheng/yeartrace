"""Synthetic, minimal derived tables only. Never use a user's application data."""

import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace import bridge, chats, db, jobs, portable, review

WHEN = 1750000000


def _initialize(c, version, prefix):
    c.execute(f"PRAGMA user_version={int(version)}")
    c.execute("CREATE TABLE meta(name TEXT PRIMARY KEY,value TEXT) WITHOUT ROWID")
    c.execute("INSERT INTO meta VALUES('key_prefix',?)", (prefix,))


def make_snapshot(path, version=3, prefix="wx.synthetic:"):
    """Minimal fixture with distinct local names for a shared synthetic actor."""
    with contextlib.closing(sqlite3.connect(path)) as c, c:
        _initialize(c, version, prefix)
        c.executescript(
            """
            CREATE TABLE chat(id INTEGER PRIMARY KEY, name TEXT, is_group INTEGER, ext TEXT);
            INSERT INTO chat VALUES(1,'示例同事',0,'peer'),(2,'合成项目组',1,'room');
            CREATE TABLE person(id INTEGER PRIMARY KEY,name TEXT,ext TEXT);
            INSERT INTO person VALUES(8,'同事甲','actor-a'),(9,'本人','actor-b');
            CREATE TABLE member(person INTEGER, chat INTEGER, name TEXT, PRIMARY KEY(chat,person)) WITHOUT ROWID;
            INSERT INTO member VALUES(8,1,'姓名甲'),(8,2,'项目组昵称'),(9,2,'无关昵称');
            CREATE TABLE place(chat INTEGER,name TEXT,id INTEGER PRIMARY KEY);
            INSERT INTO place VALUES(1,'one',6),(2,'two',7);
            CREATE TABLE message(
                id INTEGER PRIMARY KEY, local INTEGER, place INTEGER, ts INTEGER, server INTEGER,
                text TEXT, flags INTEGER, kind TEXT, chat INTEGER, sender INTEGER, more TEXT);
            CREATE TABLE media(kind TEXT,message INTEGER PRIMARY KEY,input BLOB,file_hash BLOB);
            INSERT INTO media VALUES('voice',12,x'0102',x'AA'),('image',13,x'0304',x'BB');
            """
        )
        c.executemany(
            "INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [
                (11, 1, 6, WHEN, 101, "已提交方案", 0, "text", 1, 8, None),
                (12, 2, 7, WHEN + 1, 102, "语音占位", 2, "voice", 2, 8, None),
                (
                    13,
                    3,
                    7,
                    WHEN + 2,
                    103,
                    "图片占位",
                    1,
                    "image",
                    2,
                    9,
                    json.dumps({"quote_server": "102", "quote": "不可代替原文"}),
                ),
            ],
        )
        if version == 4:
            c.execute(
                "CREATE TABLE wechat_parse(message INTEGER PRIMARY KEY, suspect INTEGER, pending INTEGER, fallback INTEGER, incomplete INTEGER)"
            )
            c.execute("INSERT INTO wechat_parse SELECT id,0,0,0,0 FROM message")
    return path


def make_recognition(path, prefix="wx.synthetic:"):
    with contextlib.closing(sqlite3.connect(path)) as c, c:
        _initialize(c, 2, prefix)
        c.execute("""CREATE TABLE recognition (
            place TEXT, local INTEGER, input BLOB, kind TEXT, engine TEXT, raw_text TEXT, correction TEXT,
            ts INTEGER, server INTEGER, file_hash BLOB, PRIMARY KEY(place, local, kind, input)) WITHOUT ROWID""")
        c.executemany(
            "INSERT INTO recognition VALUES(?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    "two",
                    2,
                    b"\x01\x02",
                    "voice",
                    "合成语音",
                    "旧稿",
                    "合成会议发言",
                    WHEN + 1,
                    102,
                    b"\xaa",
                ),
                (
                    "two",
                    3,
                    b"\x03\x04",
                    "image",
                    "合成图片",
                    "合成验收表",
                    None,
                    WHEN + 2,
                    103,
                    b"\xbb",
                ),
            ],
        )
    return path


def update(path, sql, params=()):
    with contextlib.closing(sqlite3.connect(path)) as c, c:
        c.execute(sql, params)


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.main = make_snapshot(self.root / "合成 #消息.sqlite")
        self.kept = make_recognition(self.root / "合成 #识别.sqlite")
        network = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.addCleanup(network.assert_not_called)

    def rows(self):
        return {n: row for n, row, _ in portable.records(self.main, self.kept)}

    def test_plain_v3_two_scopes_recognition_and_read_only(self):
        def inventory():
            return {
                p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in self.root.iterdir()
            }

        before = inventory()
        rows = self.rows()
        self.assertEqual([11, 12, 13], list(rows))
        self.assertEqual(
            ["姓名甲", "项目组昵称", "我"], [x["senderDisplayName"] for x in rows.values()]
        )
        self.assertEqual("合成会议发言", rows[12]["snapshot_text"])
        self.assertIn("已修订", rows[12]["snapshot_engine"])
        self.assertEqual("合成验收表", rows[13]["snapshot_text"])
        self.assertEqual("102", rows[13]["replyToMessageId"])
        self.assertNotIn("不可代替原文", repr(rows))
        self.assertNotIn("旧稿", repr(rows))
        self.assertNotIn("wx.synthetic:", repr(rows))
        self.assertEqual(before, inventory())

    def test_generic_chat_fields_scope_outgoing_incoming_and_attachment(self):
        update(
            self.main,
            "UPDATE message SET kind='file', more=? WHERE id=11",
            (
                json.dumps(
                    {"file_name": r"C:\非公开\验收单.docx", "url": "不可传播", "md5": "未知摘要"}
                ),
            ),
        )
        config = {
            "start": "2025-01-01",
            "end": "2025-12-31",
            "project": "项目甲",
            "chats": [],
            "exclude": [],
        }
        rows = {
            n: chats.adapt(self.main, n, row, meta, config)
            for n, row, meta in portable.records(self.main)
        }
        self.assertEqual("我", rows[11]["recipient"])
        self.assertEqual("验收单.docx", rows[11]["attachment"])
        self.assertEqual("", rows[11]["sha"])
        self.assertEqual("合成项目组", rows[12]["recipient"])
        self.assertEqual("我", rows[13]["sender"])
        self.assertEqual("102", json.loads(rows[13]["meta"])["reply_to"])
        self.assertNotIn("非公开", repr(rows))
        self.assertNotIn("不可传播", repr(rows))
        self.assertNotIn("未知摘要", repr(rows))
        for filter_opts in (
            {"chats": ["示例同事"]},
            {"exclude": ["合成项目组"]},
            {"end": "2025-01-02"},
        ):
            self.assertIsNone(chats.adapt(self.main, 12, self.rows()[12], {}, config | filter_opts))

    def test_unselected_auxiliary_is_never_opened_or_guessed(self):
        self.kept.write_bytes(b"not a plain index")
        rows = {n: row for n, row, _ in portable.records(self.main)}
        self.assertEqual("", rows[12]["snapshot_text"])
        self.assertIn("未选择", rows[13]["snapshot_note"])
        with self.assertRaisesRegex(ValueError, "明文"):
            self.rows()

    def test_recalled_gone_pending_and_unknown_sender_emit_no_body_or_recognition(self):
        update(
            self.main,
            "UPDATE message SET more=? WHERE id=12",
            (json.dumps({"quote_server": "101", "file_name": "机密.pdf"}),),
        )
        for flags, reason in ((8, "撤回"), (17, "失效"), (32, "待核实"), (64, "身份"), (128, "未知")):
            with self.subTest(flags=flags):
                update(self.main, "UPDATE message SET flags=? WHERE id=12", (flags,))
                row = self.rows()[12]
                self.assertIn(reason, row["snapshot_note"])
                self.assertEqual("", row["text"])
                self.assertEqual("", row["snapshot_text"])
                self.assertEqual("", row["snapshot_engine"])
                self.assertNotIn("replyToMessageId", row)
                self.assertNotIn("attachment", row)
                self.assertNotIn("合成会议发言", repr(row))
                self.assertNotIn("语音占位", repr(row))
        update(self.main, "UPDATE message SET flags=0,sender=999 WHERE id=12")
        row = self.rows()[12]
        self.assertIn("身份", row["snapshot_note"])
        self.assertEqual("", row["text"])
        self.assertEqual("", row["snapshot_text"])

    def test_malformed_extra_retraction_notice_and_wrong_room_omit_text(self):
        update(self.main, "UPDATE message SET kind='system', text='已撤回不可传播的文本' WHERE id=11")
        update(self.main, "UPDATE message SET more='not-json' WHERE id=12")
        update(self.main, "UPDATE message SET place=6 WHERE id=13")
        rows = self.rows()
        self.assertEqual("撤回", rows[11]["type"])
        self.assertIn("扩展字段", rows[12]["snapshot_note"])
        self.assertIn("会话不一致", rows[13]["snapshot_note"])
        self.assertTrue(all(not r["text"] and not r["snapshot_text"] for r in rows.values()))
        self.assertNotIn("不可传播", repr(rows))

    def test_v4_pending_suspect_and_partial_parse_marks(self):
        self.main = make_snapshot(self.root / "第二份.sqlite", version=4)
        update(self.main, "UPDATE wechat_parse SET fallback=1 WHERE message=11")
        update(self.main, "UPDATE wechat_parse SET pending=1 WHERE message=12")
        update(self.main, "UPDATE wechat_parse SET suspect=1 WHERE message=13")
        rows = self.rows()
        self.assertIn("部分解析", rows[11]["snapshot_note"])
        self.assertEqual("已提交方案", rows[11]["text"])
        for n in (12, 13):
            self.assertIn("待核实", rows[n]["snapshot_note"])
            self.assertEqual("", rows[n]["text"])
            self.assertEqual("", rows[n]["snapshot_text"])

    def test_mismatching_recognition_identity_and_cleared_correction_do_not_surface(self):
        for field, value in (
            ("place", "wrong"),
            ("local", 900),
            ("kind", "image"),
            ("input", b"other"),
            ("ts", WHEN),
            ("server", 101),
            ("file_hash", b"no"),
            ("correction", ""),
        ):
            with self.subTest(field=field):
                self.kept = make_recognition(self.root / f"{field}.sqlite")
                update(self.kept, f"UPDATE recognition SET {field}=? WHERE kind='voice'", (value,))
                row = self.rows()[12]
                self.assertEqual("", row["snapshot_text"])
                self.assertEqual("", row["snapshot_engine"])
                self.assertTrue(row["snapshot_note"])
                self.assertNotIn("旧稿", repr(row))

    def test_duplicate_server_is_scoped_and_does_not_link_an_arbitrary_sender(self):
        update(self.main, "UPDATE message SET server=102 WHERE id=11")
        self.assertEqual("102", self.rows()[13]["replyToMessageId"])
        update(self.main, "UPDATE message SET server=102 WHERE id=13")
        rows = self.rows()
        self.assertNotEqual(rows[12]["platformMessageId"], rows[13]["platformMessageId"])
        self.assertNotIn("replyToMessageId", rows[13])
        self.assertIn("重复", rows[12]["snapshot_note"])
        update(self.main, "UPDATE message SET local=2 WHERE id=13")
        with self.assertRaisesRegex(ValueError, "歧义"):
            self.rows()

    def test_unsupported_version_prefix_and_cross_source_refused(self):
        update(self.kept, "UPDATE meta SET value='wx.other:'")
        with self.assertRaisesRegex(ValueError, "来源不一致"):
            self.rows()
        update(self.kept, "PRAGMA user_version=3")
        with self.assertRaisesRegex(ValueError, "V2"):
            self.rows()
        for prefix in ("imessage:", "other", "wx.", "wx.\\n bad"):
            update(self.main, "UPDATE meta SET value=?", (prefix,))
            with self.assertRaisesRegex(ValueError, "来源"):
                list(portable.records(self.main))
        update(self.main, "PRAGMA user_version=1")
        with self.assertRaisesRegex(ValueError, "V3"):
            list(portable.records(self.main))

    def test_malformed_input_view_virtual_and_generated_column_fail_closed(self):
        for number, sql in enumerate(
            (
                "DROP TABLE member",
                "CREATE VIEW helper AS SELECT text FROM message",
                "ALTER TABLE person ADD COLUMN label TEXT GENERATED ALWAYS AS (name || name) VIRTUAL",
            )
        ):
            path = make_snapshot(self.root / f"malformed-{number}.sqlite")
            update(path, sql)
            with self.assertRaises(ValueError):
                list(portable.records(path))
        update(self.main, "DROP TABLE media")
        try:
            update(self.main, "CREATE VIRTUAL TABLE media USING fts5(kind,input,file_hash)")
        except sqlite3.OperationalError:
            self.skipTest("SQLite 未启用 FTS5")
        with self.assertRaises(ValueError):
            self.rows()

    def test_only_absolute_regular_sqlite_files_and_no_open_journal(self):
        for path in (
            Path("relative.sqlite"),
            self.root / "wrong.db",
            self.root / ".." / "sibling.sqlite",
        ):
            with self.assertRaises(ValueError):
                list(portable.records(path))
        for path in (self.main, self.kept):
            for suffix in ("-wal", "-journal", "-shm"):
                sidecar = path.with_name(path.name + suffix)
                sidecar.write_bytes(b"do not touch")
                with self.assertRaisesRegex(ValueError, "WAL"):
                    self.rows()
                self.assertEqual(b"do not touch", sidecar.read_bytes())
                sidecar.unlink()
        self.main.write_bytes(b"not sqlite")
        with self.assertRaisesRegex(ValueError, "明文"):
            self.rows()

    def test_reader_rejects_mutation_and_wal_appearing_midstream(self):
        for path in (self.main, self.kept):
            with contextlib.closing(portable.records(self.main, self.kept)) as stream:
                next(stream)
                new_time = path.stat().st_mtime_ns + 10_000_000_000
                os.utime(path, ns=(new_time, new_time))
                with self.assertRaisesRegex(ValueError, "变化"):
                    next(stream)
        with contextlib.closing(portable.records(self.main, self.kept)) as stream:
            next(stream)
            self.kept.with_name(self.kept.name + "-wal").touch()
            with self.assertRaisesRegex(ValueError, "WAL"):
                next(stream)

    def test_connection_is_read_only_no_attach_no_extensions(self):
        with portable._open(self.main, auxiliary=False) as (c, *_):
            for sql in (
                "UPDATE message SET text='x'",
                "ATTACH ':memory:' AS other",
                "SELECT load_extension('not-permitted')",
                "PRAGMA query_only=OFF",
                "SELECT sql FROM sqlite_schema",
            ):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.Error):
                    c.execute(sql)

    def test_count_does_not_read_body_and_offset_skips_completed_rows(self):
        with (
            patch.object(portable, "_adapt", side_effect=AssertionError),
            patch.object(portable, "_ambiguous_ids", side_effect=AssertionError),
        ):
            self.assertEqual(3, portable.count(self.main))
            self.assertEqual(3, portable.count(self.main, self.kept))
            update(self.kept, "UPDATE meta SET value='wx.other:'")
            with self.assertRaises(ValueError):
                portable.count(self.main, self.kept)
        with patch.object(portable, "_adapt", wraps=portable._adapt) as adapt:
            result = list(portable.records(self.main, skip=2, verify_every=200))
        self.assertEqual([13], [r[0] for r in result])
        self.assertEqual(1, adapt.call_count)
        for invalid in ({"skip": -1}, {"verify_every": 201}, {"skip": True}):
            with self.assertRaises(ValueError):
                list(portable.records(self.main, **invalid))

    def test_transactional_reader_checks_before_checkpoint_and_final_commit(self):
        for interval in (2, 200):
            with contextlib.closing(
                portable.records(self.main, self.kept, verify_every=interval)
            ) as stream:
                next(stream)
                sidecar = self.kept.with_name(self.kept.name + "-wal")
                sidecar.touch()
                if interval == 200:
                    next(stream)
                    next(stream)
                with self.assertRaisesRegex(ValueError, "WAL"):
                    next(stream)
                sidecar.unlink()

    def enqueue(self, **opts):
        self.home = self.root / "年迹临时资料"
        data = {
            "module": "chat",
            "authorized": True,
            "path": str(self.main),
            "recognition": str(self.kept),
            "start": "2025-01-01",
            "end": "2025-12-31",
        }
        return jobs.enqueue(self.home, data | opts)

    def run_job(self, ix, state="done", stop=None):
        self.assertTrue(jobs.run_one(self.home, ix=ix, stop=stop))
        with db.connect(self.home) as c:
            job = jobs.report(c, jobs._job(c, ix))
            self.assertEqual(state, job["state"], job)
            return job

    def test_job_scope_recognition_query_citations_and_grant_version(self):
        job = self.run_job(self.enqueue(chats=["合成项目组"]))
        self.assertEqual(2, job["stats"]["done"])
        self.assertEqual(1, job["stats"]["skipped"])
        self.assertEqual(3, job["total"])
        with db.connect(self.home) as c:
            result = review.search(c, {"year": 2025, "query": "合成会议发言"})
            self.assertEqual(1, result["total"], result)
            row = result["results"][0]
            self.assertEqual("合成会议发言", row["transcript"])
            self.assertIn("合成语音", row["engine"])
            replies = review.detail(c, row["id"])["related"]
            self.assertTrue(any("回复此消息" in item["reasons"] for item in replies), replies)
            self.assertEqual(0, review.search(c, {"year": 2025, "query": "已提交方案"})["total"])
            bridge.grant(c, {"scope": "evidence", "year": 2025, "ack": True})
        self.assertEqual(2, bridge.search(self.home, year=2025)["total"])
        update(self.kept, "UPDATE recognition SET correction='再次复核内容' WHERE kind='voice'")
        rerun = self.run_job(self.enqueue(chats=["合成项目组"]))
        self.assertEqual(1, rerun["stats"]["done"])
        self.assertEqual(1, bridge.search(self.home, year=2025)["total"])
        self.assertEqual(0, bridge.search(self.home, year=2025, query="再次复核内容")["total"])
        with db.connect(self.home) as c:
            self.assertEqual(1, review.search(c, {"year": 2025, "query": "再次复核内容"})["total"])
            self.assertEqual(0, review.search(c, {"year": 2025, "query": "合成会议发言"})["total"])

    def test_job_recalled_messages_keep_only_a_missing_content_warning(self):
        update(self.main, "UPDATE message SET flags=8,text='非公开已撤回内容' WHERE id=12")
        self.run_job(self.enqueue())
        with db.connect(self.home) as c:
            row = c.execute(
                "SELECT body,transcript,engine,warning FROM evidence WHERE subtype='撤回'"
            ).fetchone()
            self.assertEqual(("", "", ""), tuple(row[:3]))
            self.assertIn("已撤回", row["warning"])
            dump = "\n".join(c.iterdump())
            for omitted in (
                "非公开已撤回内容",
                "旧稿",
                "合成会议发言",
                "不可代替原文",
                "wx.synthetic:",
            ):
                self.assertNotIn(omitted, dump)

    def test_job_no_permission_wrong_pair_and_source_change_fail_closed(self):
        with self.assertRaises(ValueError):
            self.enqueue(authorized=False)
        with self.assertRaises(ValueError):
            self.enqueue(recognition=str(self.main))
        stale = self.enqueue()
        update(self.kept, "UPDATE meta SET value='wx.other-account:'")
        self.run_job(stale, state="failed")
        failed = self.run_job(self.enqueue(), state="failed")
        self.assertNotIn("wx.other-account", failed["note"])
        with db.connect(self.home) as c:
            self.assertEqual(0, c.execute("SELECT count(*) FROM evidence").fetchone()[0])
        self.run_job(self.enqueue(recognition=""))
        with db.connect(self.home) as c:
            row = c.execute("SELECT transcript,warning FROM evidence WHERE subtype='语音'").fetchone()
            self.assertEqual("", row["transcript"])
            self.assertIn("未选择", row["warning"])

    def test_nonunique_join_columns_and_mixed_key_types_refused_before_count(self):
        with contextlib.closing(sqlite3.connect(self.main)) as c, c:
            c.executescript("""
                ALTER TABLE member RENAME TO members_original;
                CREATE TABLE member(chat INTEGER,person INTEGER,name TEXT);
                INSERT INTO member SELECT chat,person,name FROM members_original;
                INSERT INTO member VALUES(2,8,'不应串入的名字');
            """)
        with self.assertRaises(ValueError):
            portable.count(self.main, self.kept)
        with self.assertRaises(ValueError):
            self.rows()
        self.main = make_snapshot(self.root / "数字字符串.sqlite")
        with contextlib.closing(sqlite3.connect(self.main)) as c, c:
            c.executescript("""
                DROP TABLE chat;
                CREATE TABLE chat(id TEXT PRIMARY KEY,name TEXT,is_group INTEGER,ext TEXT);
                INSERT INTO chat VALUES('1','第一条',0,'room1'),('01','不可混入',1,'room2');
            """)
        with self.assertRaises(ValueError):
            portable.count(self.main)
        with self.assertRaises(ValueError):
            self.rows()

    def paused_job(self):
        with contextlib.closing(sqlite3.connect(self.main)) as c, c:
            c.executemany(
                "INSERT INTO message VALUES(?,?,6,1750000000,?,'虚构示例',0,'text',1,8,NULL)",
                ((i, i, i + 500) for i in range(20, 220)),
            )
        ix = self.enqueue()
        stop = threading.Event()
        original = jobs.save_evidence

        def pause(c, row):
            stop.set()
            return original(c, row)

        with patch.object(jobs, "save_evidence", side_effect=pause):
            before = self.run_job(ix, "paused", stop=stop)
        self.assertEqual(200, before["cursor"])
        return ix

    def test_job_resume_reads_only_uncommitted_rows(self):
        ix = self.paused_job()
        jobs.action(self.home, ix, "resume")
        with patch.object(portable, "_adapt", wraps=portable._adapt) as adapt:
            report = self.run_job(ix)
        self.assertEqual(3, adapt.call_count)
        self.assertEqual(203, report["total"])
        self.assertEqual(203, report["stats"]["done"])
        self.assertEqual(203, report["cursor"])

    def test_job_digest_prevents_resuming_a_replaced_same_length_auxiliary(self):
        ix = self.paused_job()
        st = self.kept.stat()
        update(self.kept, "UPDATE recognition SET file_hash=x'CC' WHERE kind='voice'")
        self.assertEqual(st.st_size, self.kept.stat().st_size)
        os.utime(self.kept, ns=(st.st_atime_ns, st.st_mtime_ns))
        jobs.action(self.home, ix, "resume")
        self.run_job(ix, "failed")
        with db.connect(self.home) as c:
            self.assertEqual(200, c.execute("SELECT count(*) FROM evidence").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
