"""Deterministic queue tests. Every credential and cloud response is synthetic."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace import bridge, db, files, jobs, review


class Queue(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.home=self.root/"store"
        self.docs=self.root/"docs"
        self.docs.mkdir()
    def enqueue(self,module,**opts):
        return jobs.enqueue(self.home,dict(module=module,path=str(self.docs),authorized=True,
             start="1900-01-01",end="2100-12-31")|opts)
    def run_job(self,ix):
        self.assertTrue(jobs.run_one(self.home,ix=ix))
        return self.job(ix)
    def job(self,ix):
        with db.connect(self.home) as c:return jobs.report(c,jobs._job(c,ix))
    def prepare(self,count=2):
        for n in range(count):
            (self.docs/f"sample{n}.png").write_bytes(b"synthetic"+bytes([n]))
        self.run_job(self.enqueue("files"))
        with db.connect(self.home) as c:
            self.year=int(c.execute("SELECT stamp FROM evidence LIMIT 1").fetchone()[0][:4])
    def mock(self,name,**kw):
        p=patch("yeartrace."+name,**kw)
        self.addCleanup(p.stop)
        return p.start()
    def approve(self,ix,**opts):
        r=self.job(ix)
        return jobs.action(self.home,ix,"approve",**(dict(cost=r["cost"],count=r["stats"]["quoted"],provider="tencent",cap=r["cost"],consent=True)|opts))
    def quote(self,path,*args,**kw):
        return dict(status="ok",description="模拟价格",sha256=files.digest(path),seconds=0,units=1,price_fen=15,price_yuan="0.15",upload_bytes=10)
    def mock_cloud(self):
        self.mock("providers.quote",side_effect=self.quote)
        self.mock("vault.exists",return_value=True)
        self.mock("vault.load",return_value={"secret_id":"example","secret_key":"not real"})
        return self.mock("providers.recognize",return_value=dict(status="ok",text="验收清单",engine="测试",partial=False))
    def cloud(self):
        return self.enqueue("ocr",provider="tencent",year=self.year)
    def test_quote_requires_consent_match_and_sufficient_cap(self):
        self.prepare()
        call=self.mock_cloud()
        ix=self.cloud()
        j=self.run_job(ix)
        self.assertEqual((j["state"],j["cost"],j["upload_bytes"],j["stats"]["quoted"]),("review",30,20,2))
        self.assertEqual(j["estimated"],"0.30")
        for item in (dict(cap=29),dict(consent=False),dict(provider="baidu"),dict(cost=0),dict(count=1)):
            with self.assertRaises(ValueError):self.approve(ix,**item)
        call.assert_not_called()
        self.approve(ix)
        r=self.run_job(ix)
        self.assertEqual((r["state"],r["reserved"],call.call_count),("done",30,2))
        self.assertTrue(all(len(a.kwargs["expected_sha256"])==64 for a in call.call_args_list))
        repeat=self.enqueue("ocr",provider="tencent",year=self.year,repeat=True)
        self.assertEqual(self.run_job(repeat)["reserved"],0)
        self.assertEqual(call.call_count,2)
    def test_upload_timeout_does_not_replay_and_retry_is_new_consent(self):
        self.prepare(1)
        call=self.mock_cloud()
        call.side_effect=TimeoutError()
        ix=self.cloud()
        self.run_job(ix)
        self.approve(ix)
        j=self.run_job(ix)
        self.assertEqual((j["stats"]["failed"],j["reserved"]),(1,15))
        retry=jobs.action(self.home,ix,"retry")
        self.assertNotEqual(ix,retry)
        self.assertEqual(self.run_job(retry)["state"],"review")
        self.assertEqual(call.call_count,1)
        self.assertEqual(self.job(ix)["reserved"],15)
    def test_interrupt_reserves_spend_and_requires_reconfirmation(self):
        self.prepare()
        call=self.mock_cloud()
        ix=self.cloud()
        self.run_job(ix)
        self.approve(ix)
        with db.connect(self.home) as c:
            c.execute("UPDATE jobs SET state='running',reserved=15 WHERE id=?",(ix,))
            c.execute("UPDATE tasks SET state='processing',charged=15 WHERE id=(SELECT min(id) FROM tasks WHERE job=?)",(ix,))
        with db.connect(self.home) as c:jobs.recover(c)
        self.assertEqual(self.job(ix)["state"],"paused")
        jobs.action(self.home,ix,"resume")
        r=self.run_job(ix)
        self.assertEqual((r["state"],r["remaining_cost"],r["stats"]["failed"]),("review",15,1))
        call.assert_not_called()
        self.approve(ix,cap=30)
        self.assertEqual(self.run_job(ix)["reserved"],30)
        self.assertEqual(call.call_count,1)
    def test_replaced_file_never_sent(self):
        self.prepare(1)
        call=self.mock_cloud()
        ix=self.cloud()
        self.run_job(ix)
        self.approve(ix)
        (self.docs/"sample0.png").write_bytes(b"replacement")
        report=self.run_job(ix)
        self.assertEqual((report["reserved"],report["stats"]["failed"]),(0,1))
        call.assert_not_called()
    def test_local_cache_hash_dedup_and_grant_invalidation(self):
        self.prepare(1)
        (self.docs/"copy.png").write_bytes((self.docs/"sample0.png").read_bytes())
        self.run_job(self.enqueue("files"))
        with db.connect(self.home) as c:
            bridge.grant(c,dict(scope="evidence",year=self.year,ack=True))
        local=self.mock("media.recognize",return_value=dict(status="ok",text="工作复盘",engine="mock",partial=True))
        cloud=self.mock("providers.recognize")
        first=self.run_job(self.enqueue("ocr"))
        self.assertEqual(first["total"],1)
        self.assertEqual(bridge.search(self.home,year=self.year)["total"],0)
        again=self.run_job(self.enqueue("ocr",repeat=True))
        self.assertEqual(again["stats"]["done"],1)
        self.assertEqual(local.call_count,1)
        cloud.assert_not_called()
        with db.connect(self.home) as c:
            self.assertEqual(review.search(c,dict(year=self.year,query="工作复盘"))["total"],2)
            self.assertEqual(c.execute("SELECT count(*) FROM cache").fetchone()[0],1)
    def test_pause_continue_cancel_and_retry(self):
        self.prepare(3)
        ix=self.enqueue("ocr")
        def pause(*args,**kwargs):
            jobs.action(self.home,ix,"pause")
            return dict(status="ok",text="测试",engine="mock",partial=False)
        local=self.mock("media.recognize",side_effect=pause)
        r=self.run_job(ix)
        self.assertEqual((r["state"],r["stats"]["pending"],r["stats"]["done"]),("paused",2,1))
        self.assertGreater(r["rate"],0)
        self.assertIsNone(r["eta"])
        jobs.action(self.home,ix,"resume")
        jobs.action(self.home,ix,"cancel")
        self.assertFalse(jobs.run_one(self.home,ix=ix))
        self.assertEqual(self.job(ix)["stats"]["cancelled"],2)
        jobs.action(self.home,ix,"retry")
        local.side_effect=None
        local.return_value=dict(status="ok",text="测试",engine="mock")
        self.assertEqual(self.run_job(ix)["stats"]["done"],3)
        self.assertEqual(local.call_count,3)
    def test_streaming_commit_and_resume(self):
        p=self.root/"data.jsonl"
        with p.open("w",encoding="utf-8") as f:
            for i in range(1050):
                f.write(db.dump(dict(id=str(i),chat="组",sender="测试",time="2025-01-10",text=str(i)))+"\n")
        ix=self.enqueue("chat",path=str(p))
        stop=threading.Event()
        original=jobs.save_evidence
        def interrupt(*args):
            stop.set()
            return original(*args)
        with patch("yeartrace.jobs.save_evidence",side_effect=interrupt):
            jobs.run_one(self.home,ix=ix,stop=stop)
        j=self.job(ix)
        self.assertEqual((j["cursor"],j["total"]),(200,1050))
        with db.connect(self.home) as c:jobs.recover(c)
        jobs.action(self.home,ix,"resume")
        self.assertEqual(self.run_job(ix)["stats"]["done"],1050)
        with db.connect(self.home) as c:self.assertEqual(c.execute("SELECT count(*) FROM evidence").fetchone()[0],1050)
    def test_cross_process_lock(self):
        with jobs.worker_lock(self.home):
            with self.assertRaises(ValueError),jobs.worker_lock(self.home):pass
    def test_preapproval_exclusion_cannot_reenter_retry(self):
        self.prepare(2)
        call=self.mock_cloud()
        ix=self.cloud()
        self.run_job(ix)
        with db.connect(self.home) as c:
            hidden=jobs.items(c,ix)["results"][0]
        jobs.action(self.home,ix,"exclude",task=hidden["id"])
        with self.assertRaises(ValueError):self.approve(ix,count=2,cost=30)
        self.approve(ix)
        r=self.run_job(ix)
        self.assertEqual((r["reserved"],r["stats"]["skipped"],call.call_count),(15,1,1))
        self.assertNotEqual(str(call.call_args.args[0]),hidden["label"])
        with self.assertRaises(ValueError):jobs.action(self.home,ix,"retry")
