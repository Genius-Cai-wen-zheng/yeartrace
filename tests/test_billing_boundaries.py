"""Synthetic preflight, stale reviews, mixed-engine queue and accounting checks.

Only DPAPI and the transport are stubbed. No real credentials or billable calls.
"""

import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from yeartrace import db, jobs, media, providers, vault
from yeartrace.media.prepare import pcm_to_wav

PNG = (Path(__file__).with_name("test_media_fixtures") / "report.png").read_bytes()
ROUTE = ("tencent", "ocr")
KEYS = {"secret_id": "test-payer-a", "secret_key": "synthetic-key"}
RESPONSE = ({"Response": {"TextDetections": [{"DetectedText": "合成云端识别"}]}}, None)


class BillingBoundaries(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "账本"
        self.docs = root / "合成资料"
        self.docs.mkdir()
        tokens = {}

        def protect(data, provider, *, decrypt):
            if decrypt:
                return bytearray(tokens[provider, bytes(data)])
            key = f"mock-{len(tokens)}".encode()
            tokens[provider, key] = bytes(data)
            return key

        self.enterContext(patch.object(vault, "_crypt", side_effect=protect))
        self.post = self.enterContext(patch.object(providers, "_post", return_value=RESPONSE))
        network = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.addCleanup(network.assert_not_called)
        vault.save(self.home, "tencent", KEYS)

    def run_job(self, ix):
        self.assertTrue(jobs.run_one(self.home, ix=ix))
        with db.connect(self.home) as c:
            return jobs.report(c, jobs._job(c, ix))

    def index(self, n=1):
        for i in range(n):
            (self.docs / f"测试{i:03d}.png").write_bytes(PNG + bytes([i]))
        ix = jobs.enqueue(
            self.home,
            {
                "module": "files",
                "path": str(self.docs),
                "authorized": True,
                "start": "1900-01-01",
                "end": "2100-12-31",
            },
        )
        self.assertEqual(len(list(self.docs.iterdir())), self.run_job(ix)["stats"]["done"])
        with db.connect(self.home) as c:
            self.year = int(c.execute("SELECT stamp FROM evidence LIMIT 1").fetchone()[0][:4])

    def enqueue(self, provider="tencent", *, repeat=False):
        return jobs.enqueue(
            self.home, {"module": "ocr", "year": self.year, "provider": provider, "repeat": repeat}
        )

    def preview(self, ix, offset=0):
        with db.connect(self.home) as c:
            return jobs.items(c, ix, state="quoted", offset=offset)

    def prepare(self, provider="tencent", repeat=False):
        ix = self.enqueue(provider, repeat=repeat)
        self.assertEqual("review", self.run_job(ix)["state"])
        return self.preview(ix)

    def approve(self, page, **overrides):
        report = page["job"]
        args = {
            "consent": True,
            "count": report["stats"]["quoted"],
            "cost": report["cost"],
            "cap": report["reserved"] + report["remaining_cost"],
            "provider": report["provider"],
            "review_id": page["review_id"],
        }
        return jobs.action(self.home, report["id"], "approve", **(args | overrides))

    def test_account_rotated_while_review_dialog_open_never_sends_new_payer(self):
        self.index()
        original = self.prepare()
        self.assertTrue(original["review_id"])
        revision = vault.revision(self.home, "tencent")
        for value in (*KEYS.values(), revision, "mock-0"):
            self.assertNotIn(value, json.dumps(original))
        vault.save(self.home, "tencent", KEYS | {"secret_id": "test-payer-b"})
        with self.assertRaisesRegex(ValueError, "重新打开费用清单"):
            self.approve(original)
        self.post.assert_not_called()
        fresh = self.preview(original["job"]["id"])
        self.assertNotEqual(fresh["review_id"], original["review_id"])
        self.assertEqual(0, fresh["job"]["reserved"])
        self.assertEqual(15, self.run_job(self.approve(fresh))["reserved"])
        self.post.assert_called_once()
        self.assertIn("test-payer-b", self.post.call_args.args[2]["Authorization"])

    def test_incomplete_or_foreign_review_cannot_authorize_an_equal_price_job(self):
        self.index()
        a, b = self.prepare(), self.prepare()
        for invalid in (None, "", True, "非标识符", b"1234", b["review_id"]):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.approve(a, review_id=invalid)
        self.post.assert_not_called()

    def test_review_covers_all_pages_even_when_count_and_fen_are_unchanged(self):
        self.index(51)
        first = self.prepare()
        ix = first["job"]["id"]
        last = self.preview(ix, 50)
        self.assertEqual(50, len(first["results"]))
        self.assertEqual(1, len(last["results"]))
        self.assertEqual(first["review_id"], last["review_id"])
        with db.connect(self.home) as c:
            c.execute("UPDATE tasks SET label='changed.png' WHERE id=?", (last["results"][0]["id"],))
        refreshed = self.preview(ix)
        self.assertEqual(first["job"]["cost"], refreshed["job"]["cost"])
        self.assertNotEqual(first["review_id"], refreshed["review_id"])
        with self.assertRaises(ValueError):
            self.approve(first)
        self.post.assert_not_called()

    def test_changed_or_legacy_route_cannot_inherit_the_old_review(self):
        self.index()
        page = self.prepare()
        ix = page["job"]["id"]
        old = providers._ROUTES[ROUTE]
        for change in (
            {"host": "ocr.agent.invalid"},
            {"path": "/other"},
            {"engine": "Different"},
            {"version": "new"},
            {"region": "new"},
            {"price": "0.1499"},
            {"hourly": True},
            {"max_seconds": 1},
        ):
            with (
                self.subTest(change=change),
                patch.dict(providers._ROUTES, {ROUTE: replace(old, **change)}),
            ):
                current = self.preview(ix)
                self.assertFalse(current["review_id"])
                self.assertIn("接口", current["review_error"])
                with self.assertRaises(ValueError):
                    self.approve(page)
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET config=json_remove(config,'$.route_id') WHERE id=?", (ix,))
        with self.assertRaises(ValueError):
            self.approve(page)
        self.assertFalse(self.preview(ix)["review_id"])
        self.post.assert_not_called()

    def test_interface_changed_after_approval_at_same_price_blocks_upload(self):
        self.index()
        ix = self.approve(self.prepare())
        changed = replace(providers._ROUTES[ROUTE], host="ocr.new.invalid")
        with patch.dict(providers._ROUTES, {ROUTE: changed}):
            job = self.run_job(ix)
        self.assertEqual((1, 0, "0"), (job["stats"]["failed"], job["reserved"], job["estimated"]))
        self.post.assert_not_called()

    def test_route_changed_while_signing_cannot_start_a_billable_operation(self):
        self.index()
        ix = self.approve(self.prepare())
        sign = providers._ADAPTERS["tencent"]

        def changed(*args):
            payload = sign(*args)
            providers._ROUTES[ROUTE] = replace(providers._ROUTES[ROUTE], engine="Other")
            return payload

        with patch.dict(providers._ROUTES), patch.dict(providers._ADAPTERS, tencent=changed):
            job = self.run_job(ix)
        self.assertEqual(0, job["reserved"])
        self.assertEqual(0, job["cost"])
        self.post.assert_not_called()

    def test_legacy_boolean_approval_is_not_a_credential_snapshot(self):
        self.index()
        ix = self.approve(self.prepare())
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET config=json_set(config,'$.approved',1) WHERE id=?", (ix,))
        job = self.run_job(ix)
        self.assertEqual(("review", 0), (job["state"], job["reserved"]))
        self.post.assert_not_called()

    def test_local_result_appears_in_queue_do_not_upload_without_repeat(self):
        self.index()
        pending = self.enqueue()
        quoted = self.prepare()
        approved = self.approve(quoted)
        local = self.enqueue("local")
        with patch.object(
            media, "recognize", return_value={"status": "ok", "text": "合成本机结果", "engine": "local"}
        ):
            self.assertEqual(1, self.run_job(local)["stats"]["done"])
        for ix in (pending, approved):
            job = self.run_job(ix)
            self.assertEqual(
                (1, 0, 0, "0"),
                (job["stats"]["skipped"], job["reserved"], job["cost"], job["estimated"]),
            )
        self.post.assert_not_called()
        with db.connect(self.home) as c:
            self.assertEqual("合成本机结果", c.execute("SELECT transcript FROM evidence").fetchone()[0])
        self.assertEqual(15, self.run_job(self.approve(self.prepare(repeat=True)))["reserved"])
        self.post.assert_called_once()

    def test_second_quoted_task_hits_cache_without_double_estimate_or_charge(self):
        self.index()
        a = self.approve(self.prepare(repeat=True))
        b = self.approve(self.prepare(repeat=True))
        self.assertEqual(15, self.run_job(a)["reserved"])
        job = self.run_job(b)
        self.assertEqual(
            (1, 0, 0, 0, "0"),
            (job["stats"]["done"], job["reserved"], job["cost"], job["units"], job["estimated"]),
        )
        with db.connect(self.home) as c:
            self.assertEqual(
                [{"provider": "tencent", "reserved": 15, "estimate": "0.15"}],
                jobs.reports(c)["spending"],
            )
        self.post.assert_called_once()

    def test_rate_only_change_preserves_cache_but_new_engine_needs_fresh_review(self):
        self.index()
        self.run_job(self.approve(self.prepare()))
        route = providers._ROUTES[ROUTE]
        with patch.dict(providers._ROUTES, {ROUTE: replace(route, price="0.16")}):
            job = self.run_job(self.enqueue(repeat=True))
            self.assertEqual(("done", 0), (job["state"], job["reserved"]))
        with patch.dict(providers._ROUTES, {ROUTE: replace(route, engine="OtherInterface")}):
            fresh = self.prepare(repeat=True)
            self.assertEqual(15, fresh["job"]["remaining_cost"])
        self.post.assert_called_once()

    def test_recovered_uncharged_item_requotes_and_needs_fresh_approval(self):
        self.index()
        ix = self.approve(self.prepare())
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET state='running' WHERE id=?", (ix,))
            c.execute("UPDATE tasks SET state='processing' WHERE job=?", (ix,))
        with db.connect(self.home) as c:
            jobs.recover(c)
        jobs.action(self.home, ix, "resume")
        job = self.run_job(ix)
        self.assertEqual(("review", 0, 15), (job["state"], job["reserved"], job["remaining_cost"]))
        self.post.assert_not_called()
        self.assertEqual(15, self.run_job(self.approve(self.preview(ix)))["reserved"])
        self.post.assert_called_once()

    def test_subcent_prices_sum_exactly_and_reserve_per_upload(self):
        self.index(3)
        vault.save(self.home, "baidu", {"api_key": "baidu-synthetic"})
        page = self.prepare("baidu")
        self.assertEqual(Decimal("0.015"), Decimal(page["job"]["remaining_estimate"]))
        self.assertEqual(3, page["job"]["remaining_cost"])
        with self.assertRaisesRegex(ValueError, "费用上限"):
            self.approve(page, cap=2)
        self.post.assert_not_called()
        self.post.return_value = ({"words_result": [{"words": "示例"}]}, None)
        result = self.run_job(self.approve(page))
        self.assertEqual(3, result["reserved"])
        self.assertEqual(Decimal("0.015"), Decimal(result["estimated"]))
        self.assertEqual(3, self.post.call_count)

    def test_audio_rates_call_and_second_boundaries_no_network(self):
        path = self.docs / "短语音.wav"
        for frames, seconds, fen in (
            (1, 1, 1),
            (8 * 16000, 8, 1),
            (8 * 16000 + 1, 9, 2),
            (60 * 16000, 60, 8),
        ):
            path.write_bytes(pcm_to_wav(bytes(frames * 2), 16000))
            for service, price in (("tencent", "0.0032"), ("aliyunasr", "0.0035")):
                quote = providers.quote(path, "asr", service)
                self.assertEqual(
                    (1, 1, price), (quote["units"], quote["price_fen"], quote["price_yuan"])
                )
            quote = providers.quote(path, "asr", "volcengine")
            self.assertEqual((seconds, fen), (quote["units"], quote["price_fen"]))
            expected = Decimal(frames) / 16000 * Decimal("4.50") / 3600
            self.assertEqual(expected, Decimal(quote["price_yuan"]))
        self.post.assert_not_called()

    def test_minimal_duration_price_never_converted_to_exponent_notation(self):
        path = self.docs / "极短.wav"
        path.write_bytes(pcm_to_wav(bytes(2), 16000))
        self.index(0)
        vault.save(self.home, "volcengine", {"api_key": "volc-synthetic"})
        ix = jobs.enqueue(self.home, {"module": "asr", "year": self.year, "provider": "volcengine"})
        self.assertEqual("review", self.run_job(ix)["state"])
        page = self.preview(ix)
        for value in (
            page["results"][0]["price"],
            page["job"]["remaining_estimate"],
            page["job"]["estimated"],
        ):
            self.assertEqual("0.000000078125", value)
        self.post.return_value = ({"result": {"text": "示例"}}, "20000000")
        self.assertEqual(1, self.run_job(self.approve(page))["reserved"])
        with db.connect(self.home) as c:
            self.assertEqual("0.000000078125", jobs.reports(c)["spending"][0]["estimate"])


if __name__ == "__main__":
    unittest.main()
