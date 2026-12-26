"""Opt-in local queue → native inference → Web/MCP search, using synthetic data."""

import os
import shutil
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yeartrace import db, jobs, mcp, media, web

FIXTURES = Path(__file__).with_name("test_media_fixtures").absolute()
YEAR = 2025
PHRASE = "工作报告"


@unittest.skipUnless(
    os.environ.get("YEARTRACE_TEST_MODELS"), "设置 YEARTRACE_TEST_MODELS 后运行本地识别全流程"
)
class LocalMediaPipeline(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "本地资料库"
        self.server = SimpleNamespace(home=self.home, worker=SimpleNamespace(wake=threading.Event()))
        self.client = mcp.Session(self.home)
        self.sources = root / "合成 样本"
        self.sources.mkdir()
        stamp = datetime(YEAR, 6, 10, 12, tzinfo=UTC).timestamp()
        for source, name in (
            ("report.wav", "录音.wav"),
            ("report.wav", "录音 副本.wav"),
            ("report.silk", "语音.silk"),
            ("report.png", "屏幕截图.png"),
        ):
            path = self.sources / name
            shutil.copyfile(FIXTURES / source, path)
            os.utime(path, (stamp, stamp))

        for target in (
            "socket.create_connection",
            "yeartrace.media._store.cache_asset",
            "yeartrace.providers._post",
            "yeartrace.vault.load",
        ):
            forbidden = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(forbidden.assert_not_called)

        # Redirect only the model root. Keep digest checks, the real subprocess,
        # decoding, recognition and the whole database path under test.
        self.models = Path(os.environ["YEARTRACE_TEST_MODELS"]).absolute()
        original = media.verified_paths

        def verified(model_dir, component):
            self.assertEqual(self.home / "models", model_dir)
            return original(self.models, component)

        self.enterContext(patch.object(media, "verified_paths", side_effect=verified))
        self.workers = self.enterContext(patch.object(media, "_child", wraps=media._child))

    def api(self, route, **params):
        return web.dispatch(self.server, route, params)

    def run_job(self, module, expected, **params):
        ix = self.api("enqueue", module=module, **params)["id"]
        self.assertTrue(jobs.run_one(self.home, ix=ix))
        page = self.api("items", ix=ix)
        self.assertEqual("done", page["job"]["state"], page)
        self.assertEqual(expected, page["total"], page)
        self.assertEqual(expected, page["job"]["stats"]["done"], page)
        self.assertEqual(0, page["job"]["reserved"])
        return page["results"]

    def mcp_search(self, query=""):
        reply = self.client.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                        "io.modelcontextprotocol/clientCapabilities": {},
                    },
                    "name": "yeartrace_search",
                    "arguments": {"year": YEAR, "kind": "file", "query": query},
                },
            }
        )
        self.assertNotIn("error", reply)
        result = reply["result"]
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def test_native_queue_cache_and_disclosure_versions(self):
        self.run_job(
            "files",
            4,
            authorized=True,
            path=str(self.sources),
            start=f"{YEAR}-01-01",
            end=f"{YEAR}-12-31",
        )
        search = {"year": YEAR, "kind": "file", "query": PHRASE}
        grant = {"year": YEAR, "scope": "evidence", "kind": "file", "ack": True}
        self.assertEqual(0, self.api("search", **search)["total"])
        self.assertEqual(4, self.api("grant", **grant)["count"])
        self.assertEqual(4, self.mcp_search()["total"])

        opts = {"year": YEAR, "profile": "lite", "device": "cpu"}
        self.run_job("asr", 2, **opts)
        self.assertEqual(3, self.api("search", **search)["total"])
        # Both WAV paths and SILK now hold new information outside the old grant.
        self.assertEqual(["屏幕截图.png"], [r["title"] for r in self.mcp_search()["results"]])
        self.run_job("ocr", 1, **opts)
        self.assertCountEqual(["asr", "asr", "ocr"], [c.args[0] for c in self.workers.call_args_list])
        local = self.api("search", **search)
        self.assertEqual(4, local["total"], local)
        self.assertTrue(all(PHRASE in r["transcript"] and r["engine"] for r in local["results"]))
        self.assertEqual(0, self.mcp_search()["total"])
        self.assertEqual(0, self.mcp_search(PHRASE)["total"])

        # Force a repeat after all transcripts exist. A cache hit must not
        # launch a native worker or require a new download.
        self.workers.reset_mock()
        self.workers.side_effect = AssertionError("unexpected repeated inference")
        for module, count in (("asr", 2), ("ocr", 1)):
            self.run_job(module, 0, **opts)
            tasks = self.run_job(module, count, repeat=True, **opts)
            self.assertTrue(all(t["message"] == "使用已有识别缓存" for t in tasks), tasks)
        self.workers.assert_not_called()
        with db.connect(self.home) as c:
            self.assertEqual(3, c.execute("SELECT count(*) FROM cache").fetchone()[0])
        self.assertEqual(0, self.mcp_search(PHRASE)["total"])
        self.assertEqual(4, self.api("grant", **grant)["count"])
        disclosed = self.mcp_search(PHRASE)
        self.assertEqual(4, disclosed["total"], disclosed)
        self.assertEqual(
            {r["id"]: r["transcript"] for r in local["results"]},
            {r["id"]: r["transcript"] for r in disclosed["results"]},
        )
        self.assertTrue(all(r["recognized"] and "source" not in r for r in disclosed["results"]))
        status = media.status(self.models)
        for key in ("audio", "asr", "ocr"):
            self.assertTrue(status[key]["ready"], status[key])


if __name__ == "__main__":
    unittest.main()
