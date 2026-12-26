"""Opt-in native inference on synthetic fixtures. Never downloads or uploads data."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace import media, providers

FIXTURES = Path(__file__).with_name("test_media_fixtures").absolute()


@unittest.skipUnless(
    os.environ.get("YEARTRACE_TEST_MODELS"), "设置 YEARTRACE_TEST_MODELS 后运行真实本地推理"
)
class NativeMediaTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(os.environ["YEARTRACE_TEST_MODELS"]).absolute()
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("No network")))

    def test_native_ocr_lite(self):
        result = media.recognize(FIXTURES / "report.png", "ocr", self.directory, profile="lite")
        self.assertEqual("ok", result["status"], result)
        self.assertIn("年度工作报告", result["text"].replace(" ", ""))
        self.assertFalse(result["partial"])

    def test_native_ocr_standard(self):
        result = media.recognize(FIXTURES / "report.png", "ocr", self.directory, profile="standard")
        self.assertEqual("ok", result["status"], result)
        self.assertIn("工作报告", result["text"].replace(" ", ""))

    def test_native_asr_lite_wechat_style_silk(self):
        result = media.recognize(FIXTURES / "report.silk", "asr", self.directory, profile="lite")
        self.assertEqual("ok", result["status"], result)
        self.assertIn("工作报告", result["text"].replace(" ", ""))
        self.assertFalse(result["partial"])

    def test_native_asr_standard_wav(self):
        result = media.recognize(FIXTURES / "report.wav", "asr", self.directory, profile="standard")
        self.assertEqual("ok", result["status"], result)
        self.assertIn("工作报告", result["text"].replace(" ", ""))

    def test_native_silk_duration_only_no_cloud_call(self):
        with patch.object(providers, "_post") as post:
            item = providers.quote(FIXTURES / "report.silk", "asr", "tencent", model_dir=self.directory)
        self.assertEqual("ok", item["status"], item)
        self.assertAlmostEqual(1.92, item["seconds"], places=2)
        self.assertEqual(1, item["price_fen"])
        post.assert_not_called()

    def test_validation_after_worker_exit_no_implicit_mutations(self):
        state = media.status(self.directory)
        for name in ("asr", "ocr", "audio"):
            self.assertTrue(state[name]["ready"], state)

    @unittest.skipUnless(os.environ.get("YEARTRACE_TEST_WHISPER"), "需另安装 Whisper CPU 模型")
    def test_whisper_local_cpu(self):
        result = media.recognize(FIXTURES / "report.wav", "asr", self.directory, device="whisper")
        self.assertEqual("ok", result["status"], result)
        self.assertIn("工作", result["text"].replace(" ", ""))
        self.assertTrue(media.status(self.directory)["whisper"]["ready"])


if __name__ == "__main__":
    unittest.main()
