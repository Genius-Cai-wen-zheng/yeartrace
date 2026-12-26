"""Terminal-to-terminal interoperability checks on synthetic forward exports."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace import db, demo, intake, jobs, review, web


class WindowExport(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.path / "store"
        self.msg = {"time": "2026年1月15日 9:25", "sender": "林舟", "texts": ["合成测试", "第二行"]}
        self.payload = {
            "title": "项目纪要",
            "exported_at": "2026-11-16 11:20:12",
            "message_count": 4,
            "messages": [self.msg, dict(self.msg, time="昨天 10:25"), dict(self.msg, texts="错误类型")],
        }

    def load(self, title, payload):
        src = self.path / title
        src.write_text(payload, encoding="utf-8-sig")
        jid = jobs.enqueue(
            self.home,
            {
                "path": str(src),
                "module": "chat",
                "start": "2026-01-01",
                "end": "2026-12-31",
                "authorized": True,
            },
        )
        self.assertTrue(jobs.run_one(self.home, ix=jid))
        with db.connect(self.home) as c:
            rows = c.execute("SELECT * FROM evidence ORDER BY id").fetchall()
            errors = c.execute(
                "SELECT count(*) FROM tasks WHERE state='failed' AND job=?", (jid,)
            ).fetchone()[0]
        return rows, errors

    def test_exact_json_export_envelope_time_and_integrity_warning(self):
        rows, errors = self.load("记录.json", db.dump(self.payload))
        self.assertEqual((len(rows), errors), (1, 2))
        with db.connect(self.home) as c:
            message = review.detail(c, rows[0]["id"])
        self.assertEqual(message["body"], "合成测试\n第二行")
        self.assertEqual(message["stamp"], "2026-01-15 09:25:00")
        self.assertEqual(message["chat"], "项目纪要")
        self.assertIn("转发窗口", message["warning"])
        self.assertIn("不一致", message["warning"])
        self.assertTrue(message["meta"]["forward_window"])

    def test_combined_exports_deduplicate_at_the_right_row_and_piece(self):
        pack = dict(self.payload, messages=[self.msg, dict(self.msg, texts=["独立"])], message_count=2)
        payload = db.dump(pack) + "\n" + db.dump(pack) + "\n"
        for _ in range(2):
            rows, errors = self.load("合并.jsonl", payload)
            self.assertEqual(errors, 0)
            self.assertEqual(len(rows), 4)
            self.assertEqual(len({r["locator"] for r in rows}), 4)
            self.assertTrue(all(r["active"] for r in rows))

    def test_paste_txt_md_and_no_relative_year_or_day(self):
        def parse(text):
            return intake.parse_paste(text, "项目", "group", "")

        records = parse(
            "[2026年1月15日 20:25] 林舟: 测试\n- **[2026-01-16 9:15] 张工**: 确认\n  第二行"
        )
        self.assertEqual([m["sender"] for m in records], ["林舟", "张工"])
        self.assertEqual(records[1]["time"], "2026-01-16 09:15:00")
        self.assertIn("第二行", records[1]["text"])
        with self.assertRaises(ValueError):
            parse("[2026-01-16 10:00] 甲: 合成测试\n[昨天 9:15] 乙: 不能合并")

    def test_demo_never_touches_windows(self):
        demo.create(self.home)
        server = web.create_server(self.home)
        self.addCleanup(server.server_close)
        with patch("yeartrace.visible.read") as read, patch("yeartrace.visible.windows") as windows:
            for route in ("visible_list", "visible_read"):
                with self.assertRaises(ValueError):
                    web.dispatch(server, route, {"id": "unused", "authorized": True})
            read.assert_not_called()
            windows.assert_not_called()
