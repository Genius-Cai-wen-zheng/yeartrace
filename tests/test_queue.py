"""Deterministic queue tests. Every credential and cloud response is synthetic."""

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yeartrace import bridge, db, jobs, providers, review, vault, web

SAMPLE_PNG = (Path(__file__).with_name("test_media_fixtures") / "report.png").read_bytes()


class WorkerInterrupted(BaseException):
    """Escape the worker's per-item Exception handler, like abrupt process exit."""


class Queue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "store"
        self.docs = self.root / "docs"
        self.docs.mkdir()
        network = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.addCleanup(network.assert_not_called)

    def enqueue(self, module, **opts):
        return jobs.enqueue(
            self.home,
            {
                "module": module,
                "path": str(self.docs),
                "authorized": True,
                "start": "1900-01-01",
                "end": "2100-12-31",
            }
            | opts,
        )

    def run_job(self, ix):
        self.assertTrue(jobs.run_one(self.home, ix=ix))
        return self.job(ix)

    def job(self, ix):
        with db.connect(self.home) as c:
            return jobs.report(c, jobs._job(c, ix))

    def prepare(self, count=2):
        for n in range(count):
            (self.docs / f"sample{n}.png").write_bytes(SAMPLE_PNG + bytes([n]))
        self.run_job(self.enqueue("files"))
        with db.connect(self.home) as c:
            self.year = int(c.execute("SELECT stamp FROM evidence LIMIT 1").fetchone()[0][:4])

    def mock(self, name, **kw):
        p = patch("yeartrace." + name, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def approve(self, ix, **opts):
        with db.connect(self.home) as c:
            page = jobs.items(c, ix, state="quoted")
        r = page["job"]
        return jobs.action(
            self.home,
            ix,
            "approve",
            **(
                {
                    "cost": r["cost"],
                    "count": r["stats"]["quoted"],
                    "provider": "tencent",
                    "cap": r["cost"],
                    "consent": True,
                    "review_id": page["review_id"],
                }
                | opts
            ),
        )

    def mock_cloud(self):
        # Exercise real quoting, signing, the one-shot reservation gate and the
        # snapshot read. Only DPAPI and the actual HTTPS transport are simulated.
        records = {}

        def protect(raw, provider, *, decrypt):
            if decrypt:
                return bytearray(records[bytes(raw)])
            token = f"synthetic-{len(records)}".encode()
            records[token] = bytes(raw)
            return token

        self.mock("vault._crypt", side_effect=protect)
        self.keys = {"secret_id": "example", "secret_key": "synthetic-secret"}
        vault.save(self.home, "tencent", self.keys)
        self.response = ({"Response": {"TextDetections": [{"DetectedText": "验收清单"}]}}, None)
        self.post = self.mock("providers._post", return_value=self.response)
        return self.mock("providers.recognize", wraps=providers.recognize)

    def cloud(self):
        return self.enqueue("ocr", provider="tencent", year=self.year)

    def test_cuda_queue_requires_current_consent_without_changing_cpu_downloads(self):
        self.mock("media._store._target", return_value="windows-cp314")
        acquire = self.mock("media.install", return_value={"status": "ok"})
        for ack in (None, False, "true", 1):
            with self.assertRaisesRegex(ValueError, "许可"):
                self.enqueue("models", component="cuda", download=True, gpu_ack=ack)
        with self.assertRaisesRegex(ValueError, "本人同意"):
            self.enqueue("models", component="cuda", download=False, gpu_ack=True)
        with db.connect(self.home) as c:
            self.assertEqual(0, jobs.reports(c)["count"])
        cuda = self.enqueue("models", component="cuda", download=True, gpu_ack=True)
        jobs.action(self.home, cuda, "pause")
        jobs.action(self.home, cuda, "resume")
        self.assertEqual(1, self.run_job(cuda)["stats"]["done"])
        acquire.assert_called_once_with(self.home / "models", "cuda")
        acquire.reset_mock()
        cpu = self.enqueue("models", component="all", download=True)
        self.assertEqual(1, self.run_job(cpu)["stats"]["done"])
        acquire.assert_called_once_with(self.home / "models", "all")

    def test_old_cuda_queue_must_not_silently_download_new_assets_on_upgrade(self):
        from yeartrace.media import _store

        self.mock("media._store._target", return_value="windows-cp314")
        acquire = self.mock("media.install", return_value={"status": "ok"})

        def request():
            return self.enqueue("models", component="cuda", download=True, gpu_ack=True)

        legacy, changed, paused, terms = request(), request(), request(), request()
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET config=? WHERE id=?", (db.dump({"component": "cuda"}), legacy))
        self.assertEqual(1, self.run_job(legacy)["stats"]["failed"])
        with db.connect(self.home) as c:
            self.assertIn("新建", jobs.items(c, legacy)["results"][0]["message"])
        with self.assertRaisesRegex(ValueError, "新建"):
            jobs.action(self.home, legacy, "retry")

        jobs.action(self.home, paused, "pause")
        url, size, checksum = _store.ASSETS["cublas"]
        with patch.dict(_store.ASSETS, {"cublas": (url, size, "0" * 64)}):
            self.assertNotEqual(checksum, _store.ASSETS["cublas"][2])
            self.assertEqual(1, self.run_job(changed)["stats"]["failed"])
            with self.assertRaisesRegex(ValueError, "新建"):
                jobs.action(self.home, paused, "resume")
            with self.assertRaisesRegex(ValueError, "新建"):
                jobs.action(self.home, changed, "retry")
        with patch.object(_store, "CUDA_LICENSE", "https://example.test/changed"):
            self.assertEqual(1, self.run_job(terms)["stats"]["failed"])
        acquire.assert_not_called()

    def test_quote_requires_consent_match_and_sufficient_cap(self):
        self.prepare()
        call = self.mock_cloud()
        ix = self.cloud()
        j = self.run_job(ix)
        self.assertEqual(
            (j["state"], j["cost"], j["upload_bytes"], j["stats"]["quoted"]),
            ("review", 30, 2 * len(SAMPLE_PNG), 2),
        )
        self.assertEqual(j["estimated"], "0.30")
        for item in (
            {"cap": 29},
            {"consent": False},
            {"provider": "baidu"},
            {"cost": 0},
            {"count": 1},
            {"count": 2.0},
            {"cost": 30.0},
        ):
            with self.assertRaises(ValueError):
                self.approve(ix, **item)
        call.assert_not_called()
        self.approve(ix)
        r = self.run_job(ix)
        self.assertEqual((r["state"], r["reserved"], call.call_count), ("done", 30, 2))
        self.assertTrue(all(len(a.kwargs["expected_sha256"]) == 64 for a in call.call_args_list))
        repeat = self.enqueue("ocr", provider="tencent", year=self.year, repeat=True)
        self.assertEqual(self.run_job(repeat)["reserved"], 0)
        self.assertEqual(call.call_count, 2)

    def test_upload_timeout_does_not_replay_and_retry_is_new_consent(self):
        self.prepare(1)
        call = self.mock_cloud()
        self.post.side_effect = TimeoutError()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        j = self.run_job(ix)
        self.assertEqual((j["stats"]["failed"], j["reserved"]), (1, 15))
        retry = jobs.action(self.home, ix, "retry")
        self.assertNotEqual(ix, retry)
        self.assertEqual(self.run_job(retry)["state"], "review")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(self.job(ix)["reserved"], 15)

    def test_interrupt_reserves_spend_and_requires_reconfirmation(self):
        self.prepare()
        call = self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET state='running',reserved=15 WHERE id=?", (ix,))
            c.execute(
                "UPDATE tasks SET state='processing',charged=15 WHERE id=(SELECT min(id) FROM tasks WHERE job=?)",
                (ix,),
            )
        with db.connect(self.home) as c:
            jobs.recover(c)
        self.assertEqual(self.job(ix)["state"], "paused")
        jobs.action(self.home, ix, "resume")
        r = self.run_job(ix)
        self.assertEqual((r["state"], r["remaining_cost"], r["stats"]["failed"]), ("review", 15, 1))
        self.assertEqual((r["remaining_estimate"], r["estimated"]), ("0.15", "0.30"))
        call.assert_not_called()
        self.approve(ix, cap=30)
        self.assertEqual(self.run_job(ix)["reserved"], 30)
        self.assertEqual(call.call_count, 1)

    def interrupt_on_cancel(self, ix):
        def interrupt(*args, **kwargs):
            jobs.action(self.home, ix, "cancel")
            # Copying a manifest before the in-flight item finishes would omit it.
            with self.assertRaisesRegex(ValueError, "仍在处理"):
                jobs.action(self.home, ix, "retry")
            raise WorkerInterrupted()

        return interrupt

    def recover_cancelled(self, ix):
        with db.connect(self.home) as c:
            jobs.recover(c)
            first = jobs.items(c, ix)
            jobs.recover(c)
            self.assertEqual(first, jobs.items(c, ix))
        self.assertFalse(jobs.run_one(self.home, ix=ix))
        self.assertEqual(first["job"]["state"], "cancelled")
        for key in ("pending", "processing", "quoted"):
            self.assertEqual(first["job"]["stats"][key], 0)
        return first

    def test_cancel_then_crash_before_reservation_retries_all_only_after_new_review(self):
        self.prepare()
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        with (
            patch.dict(providers._ADAPTERS, tencent=self.interrupt_on_cancel(ix)),
            self.assertRaises(WorkerInterrupted),
        ):
            jobs.run_one(self.home, ix=ix)
        page = self.recover_cancelled(ix)
        self.assertEqual(page["job"]["stats"]["cancelled"], 2)
        self.assertEqual(page["job"]["reserved"], 0)
        retry = jobs.action(self.home, ix, "retry")
        self.assertNotEqual(retry, ix)
        self.assertEqual(self.run_job(retry)["stats"]["quoted"], 2)
        self.post.assert_not_called()
        self.approve(retry)
        self.assertEqual(self.run_job(retry)["reserved"], 30)
        self.assertEqual(self.post.call_count, 2)

    def test_cancel_then_crash_after_reservation_preserves_unknown_spend(self):
        self.prepare()
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        self.post.side_effect = self.interrupt_on_cancel(ix)
        with self.assertRaises(WorkerInterrupted):
            jobs.run_one(self.home, ix=ix)
        page = self.recover_cancelled(ix)
        self.assertEqual(page["job"]["reserved"], 15)
        self.assertEqual(page["job"]["estimated"], "0.15")
        self.assertEqual(
            [("failed", 15), ("cancelled", 0)], [(t["state"], t["charged"]) for t in page["results"]]
        )
        self.assertIn("计费未知", page["results"][0]["message"])
        retry = jobs.action(self.home, ix, "retry")
        self.assertEqual(self.run_job(retry)["stats"]["quoted"], 2)
        self.assertEqual(self.job(retry)["reserved"], 0)
        self.post.assert_called_once()
        self.assertEqual(self.job(ix)["reserved"], 15)

    def test_cancelled_local_crash_and_legacy_pending_tasks_require_manual_retry(self):
        self.prepare(3)
        ix = self.enqueue("ocr")
        recognize = self.mock("media.recognize", side_effect=self.interrupt_on_cancel(ix))
        with self.assertRaises(WorkerInterrupted):
            jobs.run_one(self.home, ix=ix)
        # Legacy builds could leave pending tasks under a cancelled parent.
        with db.connect(self.home) as c:
            c.execute(
                "UPDATE tasks SET state='pending' WHERE id=(SELECT max(id) FROM tasks WHERE job=?)",
                (ix,),
            )
        page = self.recover_cancelled(ix)
        self.assertEqual(page["job"]["stats"]["cancelled"], 3)
        recognize.assert_called_once()
        recognize.side_effect = None
        recognize.return_value = {"status": "ok", "text": "工作报告", "engine": "mock"}
        self.assertEqual(jobs.action(self.home, ix, "retry"), ix)
        self.assertEqual(self.run_job(ix)["stats"]["done"], 3)
        self.assertEqual(recognize.call_count, 4)

    def test_replaced_file_never_sent(self):
        self.prepare(1)
        call = self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        (self.docs / "sample0.png").write_bytes(b"replacement")
        report = self.run_job(ix)
        self.assertEqual((report["reserved"], report["stats"]["failed"]), (0, 1))
        self.assertEqual((report["remaining_estimate"], report["estimated"]), ("0", "0"))
        call.assert_not_called()

    def update_credentials(self, provider="tencent", credentials=None):
        params = {"provider": provider}
        if credentials is None:
            params["remove"] = True
        else:
            params["credentials"] = credentials
        return web.dispatch(SimpleNamespace(home=self.home), "credentials", params)

    def test_changed_ciphertext_requires_new_consent_and_never_charges_new_account(self):
        self.prepare(1)
        call = self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        version = vault.revision(self.home, "tencent")
        with db.connect(self.home) as c:
            config = jobs._job(c, ix)["config"]
            self.assertIn(version, config)
            self.assertNotIn(self.keys["secret_key"], config)
            self.assertNotIn("synthetic-0", config)
            self.assertNotIn(version, str(jobs.items(c, ix)))
        # Model an external replacement, outside the settings route.
        vault.save(self.home, "tencent", self.keys | {"secret_id": "second-account"})
        report = self.run_job(ix)
        self.assertEqual((report["state"], report["reserved"]), ("review", 0))
        call.assert_not_called()
        self.post.assert_not_called()
        self.approve(ix)
        self.assertEqual(self.run_job(ix)["reserved"], 15)
        self.post.assert_called_once()
        self.assertIn("second-account", self.post.call_args.args[2]["Authorization"])

    def test_web_credential_change_revokes_queued_and_paused_approval(self):
        self.prepare(1)
        self.mock_cloud()
        first = self.cloud()
        paused = self.cloud()
        for ix in (first, paused):
            self.run_job(ix)
            self.approve(ix)
        jobs.action(self.home, paused, "pause")
        self.update_credentials("baidu", {"api_key": "other"})
        self.assertEqual(self.job(first)["state"], "queued")
        self.assertEqual(self.job(paused)["state"], "paused")
        self.update_credentials(credentials=self.keys | {"secret_id": "second-account"})
        for ix in (first, paused):
            self.assertEqual(self.job(ix)["state"], "review")
            self.assertEqual(self.job(ix)["remaining_cost"], 15)
            self.assertFalse(jobs.run_one(self.home, ix=ix))
            self.approve(ix)
        self.update_credentials()
        for ix in (first, paused):
            self.assertEqual(self.job(ix)["state"], "review")
            with self.assertRaises(ValueError):
                self.approve(ix)
        self.post.assert_not_called()

    def test_replacement_or_cancel_while_building_payload_prevents_reservation(self):
        self.prepare(2)
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        # Force a settings mutation between credential unsealing and the
        # pre-submit check. This exercises the real worker from another thread.
        signed, proceed = threading.Event(), threading.Event()
        original = providers._ADAPTERS["tencent"]

        def sign(*args):
            result = original(*args)
            signed.set()
            if not proceed.wait(10):
                raise TimeoutError
            return result

        with patch.dict(providers._ADAPTERS, tencent=sign):
            worker = threading.Thread(target=jobs.run_one, args=(self.home,), kwargs={"ix": ix})
            worker.start()
            try:
                self.assertTrue(signed.wait(10))
                self.update_credentials(credentials=self.keys | {"secret_id": "new-account"})
            finally:
                proceed.set()
                worker.join(10)
            self.assertFalse(worker.is_alive())
        self.post.assert_not_called()
        report = self.job(ix)
        self.assertEqual(
            (report["state"], report["reserved"], report["stats"]["quoted"]), ("review", 0, 2)
        )
        self.approve(ix)

        def cancel(*args):
            jobs.action(self.home, ix, "cancel")
            return original(*args)

        with patch.dict(providers._ADAPTERS, tencent=cancel):
            report = self.run_job(ix)
        self.assertEqual(
            (report["state"], report["reserved"], report["stats"]["cancelled"]), ("cancelled", 0, 2)
        )
        self.post.assert_not_called()

    def test_worker_shutdown_before_network_stops_at_the_approval_gate(self):
        self.prepare(1)
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        stop = threading.Event()
        original = providers._ADAPTERS["tencent"]

        def closing(*args):
            stop.set()
            return original(*args)

        with patch.dict(providers._ADAPTERS, tencent=closing):
            jobs.run_one(self.home, ix=ix, stop=stop)
        report = self.job(ix)
        self.assertEqual(
            (report["state"], report["reserved"], report["stats"]["quoted"]), ("paused", 0, 1)
        )
        self.post.assert_not_called()
        with db.connect(self.home) as c:
            jobs.recover(c)
        jobs.action(self.home, ix, "resume")
        self.assertEqual(self.run_job(ix)["state"], "review")
        self.post.assert_not_called()

    def test_revoke_during_first_request_stops_next_request_but_keeps_ledger(self):
        self.prepare(2)
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)

        def revoke(*args):
            self.update_credentials()
            return self.response

        self.post.side_effect = revoke
        report = self.run_job(ix)
        self.post.assert_called_once()
        self.assertEqual((report["state"], report["reserved"]), ("review", 15))
        self.assertEqual((report["stats"]["quoted"], report["remaining_estimate"]), (1, "0.15"))
        with db.connect(self.home) as c:
            self.assertEqual([15, 0], [r["charged"] for r in jobs.items(c, ix)["results"]])
        self.update_credentials(credentials=self.keys)
        self.approve(ix)
        self.post.side_effect = None
        self.assertEqual(self.run_job(ix)["reserved"], 30)
        self.assertEqual(self.post.call_count, 2)

    def test_changed_price_or_invalid_preparation_never_reserves_or_sends(self):
        self.prepare(1)
        self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        self.approve(ix)
        with db.connect(self.home) as c:
            c.execute("UPDATE tasks SET bytes=bytes+1 WHERE job=?", (ix,))
        report = self.run_job(ix)
        self.assertEqual((report["reserved"], report["stats"]["failed"]), (0, 1))
        with db.connect(self.home) as c:
            self.assertIn("未发送", jobs.items(c, ix)["results"][0]["message"])
        self.post.assert_not_called()
        again = self.cloud()
        self.run_job(again)
        self.approve(again)
        with patch.dict(providers._ADAPTERS, tencent=lambda *_: ()):
            report = self.run_job(again)
        self.assertEqual((report["reserved"], report["stats"]["skipped"]), (0, 1))
        self.post.assert_not_called()

    def test_local_cache_hash_dedup_and_grant_invalidation(self):
        self.prepare(1)
        (self.docs / "copy.png").write_bytes((self.docs / "sample0.png").read_bytes())
        self.run_job(self.enqueue("files"))
        with db.connect(self.home) as c:
            bridge.grant(c, {"scope": "evidence", "year": self.year, "ack": True})
        local = self.mock(
            "media.recognize",
            return_value={"status": "ok", "text": "工作复盘", "engine": "mock", "partial": True},
        )
        cloud = self.mock("providers.recognize")
        first = self.run_job(self.enqueue("ocr"))
        self.assertEqual(first["total"], 1)
        self.assertEqual(bridge.search(self.home, year=self.year)["total"], 0)
        again = self.run_job(self.enqueue("ocr", repeat=True))
        self.assertEqual(again["stats"]["done"], 1)
        self.assertEqual(local.call_count, 1)
        cloud.assert_not_called()
        with db.connect(self.home) as c:
            self.assertEqual(review.search(c, {"year": self.year, "query": "工作复盘"})["total"], 2)
            self.assertEqual(c.execute("SELECT count(*) FROM cache").fetchone()[0], 1)

    def test_pause_continue_cancel_and_retry(self):
        self.prepare(3)
        ix = self.enqueue("ocr")

        def pause(*args, **kwargs):
            jobs.action(self.home, ix, "pause")
            return {"status": "ok", "text": "测试", "engine": "mock", "partial": False}

        local = self.mock("media.recognize", side_effect=pause)
        r = self.run_job(ix)
        self.assertEqual((r["state"], r["stats"]["pending"], r["stats"]["done"]), ("paused", 2, 1))
        self.assertGreater(r["rate"], 0)
        self.assertIsNone(r["eta"])
        jobs.action(self.home, ix, "resume")
        jobs.action(self.home, ix, "cancel")
        self.assertFalse(jobs.run_one(self.home, ix=ix))
        self.assertEqual(self.job(ix)["stats"]["cancelled"], 2)
        jobs.action(self.home, ix, "retry")
        local.side_effect = None
        local.return_value = {"status": "ok", "text": "测试", "engine": "mock"}
        self.assertEqual(self.run_job(ix)["stats"]["done"], 3)
        self.assertEqual(local.call_count, 3)

    def test_streaming_commit_and_resume(self):
        p = self.root / "data.jsonl"
        with p.open("w", encoding="utf-8") as f:
            for i in range(1050):
                f.write(
                    db.dump(
                        {
                            "id": str(i),
                            "chat": "组",
                            "sender": "测试",
                            "time": "2025-01-10",
                            "text": str(i),
                        }
                    )
                    + "\n"
                )
        ix = self.enqueue("chat", path=str(p))
        stop = threading.Event()
        original = jobs.save_evidence

        def interrupt(*args):
            stop.set()
            return original(*args)

        with patch("yeartrace.jobs.save_evidence", side_effect=interrupt):
            jobs.run_one(self.home, ix=ix, stop=stop)
        j = self.job(ix)
        self.assertEqual((j["cursor"], j["total"]), (200, 1050))
        with db.connect(self.home) as c:
            jobs.recover(c)
        jobs.action(self.home, ix, "resume")
        self.assertEqual(self.run_job(ix)["stats"]["done"], 1050)
        with db.connect(self.home) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM evidence").fetchone()[0], 1050)

    def test_cross_process_lock(self):
        with jobs.worker_lock(self.home), self.assertRaises(ValueError), jobs.worker_lock(self.home):
            pass

    def test_preapproval_exclusion_cannot_reenter_retry(self):
        self.prepare(2)
        call = self.mock_cloud()
        ix = self.cloud()
        self.run_job(ix)
        with db.connect(self.home) as c:
            hidden = jobs.items(c, ix)["results"][0]
        jobs.action(self.home, ix, "exclude", task=hidden["id"])
        with self.assertRaises(ValueError):
            self.approve(ix, count=2, cost=30)
        self.approve(ix)
        r = self.run_job(ix)
        self.assertEqual((r["reserved"], r["stats"]["skipped"], call.call_count), (15, 1, 1))
        self.assertNotEqual(str(call.call_args.args[0]), hidden["label"])
        self.assertEqual((r["remaining_estimate"], r["estimated"]), ("0", "0.15"))
        with self.assertRaises(ValueError):
            jobs.action(self.home, ix, "retry")

    def test_compare_reuses_scope_without_opening_media_or_spending(self):
        self.prepare(2)
        (self.docs / "sample-copy.png").write_bytes((self.docs / "sample0.png").read_bytes())
        self.run_job(self.enqueue("files"))
        with (
            db.connect(self.home) as c,
            patch("yeartrace.files.digest", side_effect=AssertionError),
            patch("yeartrace.providers._post", side_effect=AssertionError),
        ):
            selected = jobs.compare(
                c, {"module": "ocr", "year": self.year, "query": "sample", "limit": 100}
            )
            self.assertEqual(
                (selected["count"], selected["paths"], selected["bytes"]),
                (2, 3, 2 * (len(SAMPLE_PNG) + 1)),
            )
            self.assertEqual(selected["prices"]["baidu"]["reserve_fen"], 2)
            self.assertEqual(selected["prices"]["tencent"]["full_price"], "0.30")
            self.assertEqual(
                jobs.compare(c, {"module": "ocr", "year": self.year, "limit": 1})["count"], 1
            )
            self.assertEqual(
                jobs.compare(c, {"module": "ocr", "year": self.year, "project": "另一个项目"})["count"],
                0,
            )
            speech = jobs.compare(c, {"module": "asr", "year": self.year})
            self.assertEqual(speech["count"], 0)
            self.assertIsNone(speech["prices"]["volcengine"]["full_price"])
            self.assertEqual(
                c.execute("SELECT count(*) FROM jobs WHERE provider!='local'").fetchone()[0], 0
            )
