"""The installer's optional media smoke test never needs indexed evidence."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace.media import check


class OfflineDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "测试年迹"
        self.models = self.home / "models"
        for name in (
            "socket.create_connection",
            "yeartrace.db.connect",
            "yeartrace.vault.load",
            "yeartrace.providers._post",
            "yeartrace.media._store.cache_asset",
        ):
            self.enterContext(patch(name, side_effect=AssertionError("should not be called")))

    def test_no_models_no_writes(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = check.main(["--home", str(self.home), "--json"])
        self.assertEqual(result, 1)
        self.assertFalse(self.home.exists())
        self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_only_pinned_synthetic_inputs_and_no_recognized_text_in_output(self):
        current = check.status(self.models)
        current["hardware"]["profile"] = "lite"
        for name in check._CASES:
            current[name]["ready"] = True
        with (
            patch.object(check, "status", return_value=current),
            patch.object(check, "decode_audio", return_value=b"\1" * 61440) as audio,
            patch.object(
                check, "recognize", return_value={"status": "ok", "partial": False, "text": "工作私密"}
            ) as recognize,
        ):
            result = check.diagnose(self.models)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["checks"]), 5)
        self.assertNotIn("私密", str(result))
        self.assertEqual(audio.call_args.args[0], (check._FIXTURES / "report.silk").read_bytes())
        self.assertEqual(recognize.call_count, 4)
        for call in recognize.call_args_list:
            path = call.args[0]
            self.assertEqual(path.parent, check._FIXTURES)
            self.assertEqual(call.kwargs["expected_sha256"], check._SAMPLES[path.suffix[1:]])

    def test_changed_fixture_stops_before_worker(self):
        current = check.status(self.models)
        current["hardware"]["profile"] = "lite"
        current["ocr"]["ready"] = True
        self.home.mkdir()
        (self.home / "report.png").write_bytes(b"substituted sample")
        with (
            patch.object(check, "status", return_value=current),
            patch.object(check, "_FIXTURES", self.home),
            patch.object(check, "recognize") as worker,
        ):
            result = check.diagnose(self.models, "ocr")
        self.assertFalse(result["ok"])
        self.assertIn("校验失败", result["checks"][0]["reason"])
        worker.assert_not_called()
