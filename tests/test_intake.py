"""Local-only batch and paste cases."""

import tempfile
import unittest
from pathlib import Path

from yeartrace import db, intake, jobs, review


class Intake(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.home = self.root / "vault"
        self.sample = {
            "authorized": True,
            "chat": "甲组",
            "project": "测试",
            "mode": "group",
            "text": "我 2025年5月7日 09:00\n验收完成\n第二行\n林舟 2025/5/8 10:20:30\n[图片]",
        }

    def test_paste_needs_verification(self):
        response = intake.paste(self.home, self.sample)
        self.assertEqual(len(response["preview"]), 2)
        self.assertFalse(self.home.exists())
        with self.assertRaises(ValueError):
            intake.paste(self.home, self.sample | {"text": "我 昨天 9:00\n待核对"})
        with self.assertRaises(ValueError):
            intake.paste(self.home, self.sample | {"confirm": response["digest"], "chat": "乙"})
        for n in (2, 0):
            self.assertEqual(
                intake.paste(self.home, self.sample | {"confirm": response["digest"]})["done"], n
            )
        with db.connect(self.home) as c:
            record = review.detail(c, 1)
            self.assertTrue(record["meta"]["pasted"])
            self.assertIn("第二行", record["body"])
            self.assertIn("定位", review.detail(c, 2)["warning"])

    def test_batch_atomic_selection(self):
        files = self.root / "files"
        files.mkdir()
        for name in ("合成一.jsonl", "合成二.jsonl", "不是聊天.txt"):
            (files / name).write_text(
                db.dump({"time": "2025-05-07", "sender": "我", "chat": name, "text": "进度"}),
                encoding="utf-8",
            )
        params = {"path": str(files), "authorized": True, "start": "2025-05-01", "end": "2025-06-01"}
        names = [r["name"] for r in intake.list_exports(self.home, str(files), True)["files"]]
        self.assertEqual(len(names), 2)
        for invalid in (names + ["../third.json"], [], names * 2):
            with self.assertRaises(ValueError):
                intake.batch(self.home, params | {"names": invalid})
        with self.assertRaises(ValueError):
            intake.batch(self.home, params | {"names": names, "authorized": False})
        indices = intake.batch(self.home, params | {"names": names})["ids"]
        self.assertEqual(len(indices), 2)
        for ix in indices:
            jobs.run_one(self.home, ix=ix)
        with db.connect(self.home) as c:
            self.assertEqual(jobs.reports(c)["count"], 2)
            self.assertEqual(review.search(c, {"year": 2025})["total"], 2)

    def test_project_review_separates_confirmed_progress(self):
        with db.connect(self.home) as c:
            for d, state in enumerate(("已确认", "推测", "已排除"), 1):
                review.save_fact(
                    c,
                    {
                        "title": "会审",
                        "project": "测试",
                        "date": f"2025-03-0{d}",
                        "category": "里程碑",
                        "people": "合成人员",
                        "uncertainty": state,
                    },
                )
            page = review.project_view(c, 2025, "测试")
            self.assertEqual(page["latest"]["date"], "2025-03-01")
            self.assertEqual(page["people"], ["合成人员"])
            self.assertEqual(len(page["milestones"]), 2)
            self.assertEqual(len(page["questions"]), 1)
            self.assertEqual(page["total"], 2)

    def test_database_upgrade_and_future_refusal(self):
        with db.connect(self.home) as c:
            c.execute("DROP INDEX active_source")
            c.execute("PRAGMA user_version=1")
        with db.connect(self.home) as c:
            self.assertTrue(
                c.execute("SELECT 1 FROM sqlite_master WHERE name='active_source'").fetchone()
            )
            c.execute("PRAGMA user_version=500")
        with self.assertRaises(ValueError), db.connect(self.home):
            pass

    def test_mcp_preview_is_read_only_and_masked(self):
        from yeartrace import bridge

        response = intake.paste(self.home, self.sample)
        intake.paste(self.home, self.sample | {"confirm": response["digest"]})
        with db.connect(self.home) as c:
            peek = bridge.preview(c, {"scope": "evidence", "year": 2025, "mask": ["验收"]})
            self.assertEqual(peek["count"], 2)
            self.assertNotIn("验收", str(peek))
            self.assertNotIn("林舟", str(peek))
            self.assertNotIn("source", str(peek))
        self.assertFalse(bridge.status(self.home)["authorized"])
        with self.assertRaises(ValueError):
            bridge.search(self.home, year=2025)
