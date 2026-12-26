"""Offline synthetic media and mock HTTP responses only. No paid API calls."""

import base64
import hashlib
import hmac
import json
import os
import ssl
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from yeartrace import providers
from yeartrace.media.prepare import InputError, image_snapshot, pcm_to_wav

FIXTURES = Path(__file__).with_name("test_media_fixtures")


def _png_chunk(label, contents):
    return (
        struct.pack(">I", len(contents))
        + label
        + contents
        + struct.pack(">I", zlib.crc32(label + contents))
    )


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.image = self.folder / "不应上传文件名.png"
        self.sound = self.folder / "机密资料.wav"
        png = (FIXTURES / "report.png").read_bytes()
        self.clean = image_snapshot(png)
        self.image.write_bytes(
            png[:33] + _png_chunk(b"tEXt", b"Source\0private-name") + png[33:] + b"trailing"
        )
        self.wav = (FIXTURES / "report.wav").read_bytes()
        self.sound.write_bytes(self.wav + b"extra wav metadata")
        # Even if a mock fails to intercept a future transport refactor, never use a network.
        self.connect = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))

    def tearDown(self):
        self.connect.assert_not_called()

    @staticmethod
    def keys(provider):
        return {k: "test-value-" + k for k in providers.catalog()[provider]["fields"]}

    def call(self, provider, kind, **overrides):
        path = self.sound if kind == "asr" else self.image
        options = {
            "expected_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "credentials": self.keys(provider),
            "before_submit": lambda quote: True,
        }
        return providers.recognize(path, kind, provider, **(options | overrides))

    def test_catalog_not_mutable_and_all_routes_have_documented_prices(self):
        catalog = providers.catalog()
        self.assertTrue({"tencent", "aliyun", "aliyunasr", "baidu", "volcengine"} <= catalog.keys())
        for key, service in catalog.items():
            self.assertRegex(key, r"^[a-z]+$")
            self.assertTrue(service["url"].startswith("https://"))
            for kind in ("asr", "ocr"):
                if service[kind]:
                    self.assertTrue(service["pricing"][kind]["url"].startswith("https://"))
        catalog["tencent"]["fields"].clear()
        self.assertEqual(providers.catalog()["tencent"]["fields"], ["secret_id", "secret_key"])

    def test_approved_scope_and_file_digest_required(self):
        with patch.object(providers, "_post") as post:
            for values in (
                {"expected_sha256": None},
                {"before_submit": None},
                {"before_submit": lambda quote: False},
                {"before_submit": lambda quote: 1},
                {"expected_sha256": "0" * 64},
                {"credentials": {}},
                {"credentials": {"secret_id": "user\nInjected", "secret_key": "x"}},
                {"credentials": {"secret_id": "x", "secret_key": " "}},
            ):
                result = self.call("tencent", "ocr", **values)
                self.assertFalse(result["submitted"])
                self.assertEqual(result["status"], "skipped")
            estimate = providers.quote(self.image, "ocr", "tencent")
            self.image.write_bytes(self.clean + b"edited")
            self.assertFalse(
                self.call("tencent", "ocr", expected_sha256=estimate["sha256"])["submitted"]
            )
            post.assert_not_called()

    def test_quote_preserves_subcent_amounts_and_rounds_up_reservations(self):
        with patch.object(providers, "_post") as post:
            for provider, kind, yuan, fen in (
                ("tencent", "ocr", "0.15", 15),
                ("baidu", "ocr", "0.0050", 1),
                ("aliyun", "ocr", "0.0825", 9),
                ("tencent", "asr", "0.0032", 1),
                ("aliyunasr", "asr", "0.0035", 1),
            ):
                path = self.sound if kind == "asr" else self.image
                estimate = providers.quote(path, kind, provider)
                self.assertEqual(estimate["status"], "ok")
                self.assertEqual(estimate["price_yuan"], yuan)
                self.assertEqual(estimate["price_fen"], fen)
                self.assertEqual(estimate["units"], 1)
                self.assertEqual(estimate["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.sound.write_bytes(pcm_to_wav(b"\0" * (9 * 32000), 16000))
            result = providers.quote(self.sound, "asr", "volcengine")
            self.assertEqual(result["seconds"], 9.0)
            self.assertEqual(result["units"], 9)
            self.assertEqual(result["price_yuan"], "0.01125")
            self.assertEqual(result["price_fen"], 2)
            post.assert_not_called()

    def test_audio_duration_and_no_splitting(self):
        for rate in (8000, 16000):
            self.sound.write_bytes(pcm_to_wav(b"\0" * (rate * 120), rate))
            self.assertEqual(providers.quote(self.sound, "asr", "tencent")["seconds"], 60.0)
            self.sound.write_bytes(pcm_to_wav(b"\0" * (rate * 120 + 2), rate))
            self.assertIn("60", providers.quote(self.sound, "asr", "tencent")["reason"])
            self.assertFalse(self.call("tencent", "asr")["submitted"])
        self.sound.write_bytes(self.wav[:-32])
        self.assertEqual("skipped", providers.quote(self.sound, "asr", "tencent")["status"])
        missing = self.folder / "missing"
        quote = providers.quote(FIXTURES / "report.silk", "asr", "tencent", model_dir=missing)
        self.assertEqual("skipped", quote["status"])
        self.assertFalse(missing.exists())

    def test_reject_unsupported_files_and_routes_before_network(self):
        self.assertEqual("skipped", providers.quote(self.sound, "asr", "baidu")["status"])
        self.assertEqual("skipped", providers.quote(self.image, "ocr", "http://example.com")["status"])
        self.assertEqual("skipped", providers.quote(self.sound, "ocr", "tencent")["status"])
        for invalid in (b"", b"not an image", b"%PDF-1.5\n", self.clean[:80], b"0" * 5_000_001):
            self.image.write_bytes(invalid)
            self.assertFalse(self.call("baidu", "ocr")["submitted"])
        self.image.write_bytes(self.clean)
        linked = self.folder / "linked.png"
        try:
            os.link(self.image, linked)
        except OSError:
            return
        self.assertFalse(self.call("baidu", "ocr")["submitted"])

    def test_png_metadata_bad_crc_animation_and_size(self):
        self.assertEqual(image_snapshot(self.image.read_bytes()), self.clean)
        for invalid in (
            self.clean[:33] + _png_chunk(b"acTL", bytes(8)) + self.clean[33:],
            self.clean[:8]
            + _png_chunk(b"IHDR", struct.pack(">II", 8192, 120) + self.clean[24:29])
            + self.clean[33:],
            self.clean[:-1] + b"\0",
        ):
            with self.assertRaises(InputError):
                image_snapshot(invalid)

    def test_jpeg_exif_comments_and_trailing_data_removed(self):
        exif = b"\xff\xe1\x00\x0cExif\0\0GPS!"
        comment = b"\xff\xfe\x00\x09private"
        sof = b"\xff\xc0\x00\x0b\x08\x00\x80\x00\x80\x01\x01\x11\x00"
        scan = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x01\xff\x00\x22"
        sample = b"\xff\xd8" + exif + sof + comment + scan + b"\xff\xd9secret"
        self.assertEqual(image_snapshot(sample), b"\xff\xd8" + sof + scan + b"\xff\xd9")
        with self.assertRaises(InputError):
            image_snapshot(sample[:12])

    def test_tencent_api_version_and_body_signed_without_raw_credential(self):
        for kind in ("asr", "ocr"):
            response = (
                {"Result": "工作"} if kind == "asr" else {"TextDetections": [{"DetectedText": "工作"}]}
            )
            with (
                patch.object(providers.time, "time", return_value=1551113065),
                patch.object(providers, "_post", return_value=({"Response": response}, None)) as post,
            ):
                result = self.call("tencent", kind)
            post.assert_called_once()
            self.assertEqual(result["text"], "工作")
            host, path, headers, body = post.call_args.args
            self.assertEqual(host, f"{kind}.tencentcloudapi.com")
            self.assertEqual(path, "/")
            self.assertNotIn("test-value-secret_key", str(headers))
            self.assertIn("/2019-02-25/", headers["Authorization"])
            data = json.loads(body)
            self.assertNotIn("Url", data)
            self.assertNotIn("ImageUrl", data)
            if kind == "asr":
                self.assertEqual(headers["X-TC-Action"], "SentenceRecognition")
                self.assertEqual("2019-06-14", headers["X-TC-Version"])
                self.assertEqual(1, data["SourceType"])
                self.assertEqual("16k_zh", data["EngSerViceType"])
                self.assertEqual(self.wav, base64.b64decode(data["Data"]))
                self.assertEqual(len(self.wav), data["DataLen"])
            else:
                self.assertEqual("GeneralBasicOCR", headers["X-TC-Action"])
                self.assertEqual("2018-11-19", headers["X-TC-Version"])
                self.assertEqual("ap-guangzhou", headers["X-TC-Region"])
                self.assertEqual(self.clean, base64.b64decode(data["ImageBase64"]))
            # Rebuild canonical bytes independently from the received HTTP values.
            actual = {k.lower(): v.lower() for k, v in headers.items()}
            signed = "content-type;host;x-tc-action"
            canonical = "".join(name + ":" + actual[name] + "\n" for name in signed.split(";"))
            request = "\n".join(["POST", "/", "", canonical, signed, hashlib.sha256(body).hexdigest()])
            scope = f"2019-02-25/{kind}/tc3_request"
            message = "\n".join(
                ["TC3-HMAC-SHA256", "1551113065", scope, hashlib.sha256(request.encode()).hexdigest()]
            )
            key = b"TC3test-value-secret_key"
            for component in scope.split("/"):
                key = hmac.new(key, component.encode(), hashlib.sha256).digest()
            expected = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
            self.assertTrue(headers["Authorization"].endswith(expected))

    def test_baidu_bearer_without_url_token(self):
        with patch.object(
            providers,
            "_post",
            return_value=({"words_result": [{"words": "甲"}, {"words": "乙"}]}, None),
        ) as post:
            result = self.call("baidu", "ocr")
        self.assertEqual(result["text"], "甲\n乙")
        host, path, headers, body = post.call_args.args
        self.assertEqual(host, "aip.baidubce.com")
        self.assertEqual(path, "/rest/2.0/ocr/v1/general_basic")
        self.assertEqual(headers["Authorization"], "Bearer test-value-api_key")
        self.assertEqual(base64.b64decode(parse_qs(body)[b"image"][0]), self.clean)

    def test_aliyun_separate_services_and_schemas(self):
        with patch.object(
            providers, "_post", return_value=({"Data": json.dumps({"content": "工作文件"})}, None)
        ) as post:
            result = self.call("aliyun", "ocr")
        self.assertEqual("工作文件", result["text"])
        host, path, headers, body = post.call_args.args
        self.assertEqual(body, self.clean)
        self.assertEqual((host, path), ("ocr-api.cn-hangzhou.aliyuncs.com", "/"))
        self.assertEqual(headers["x-acs-action"], "RecognizeGeneral")
        self.assertEqual(headers["x-acs-content-sha256"], hashlib.sha256(body).hexdigest())
        authorization = headers.pop("Authorization")
        signed = ";".join(sorted(headers))
        canonical = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
        request = f"POST\n/\n\n{canonical}\n{signed}\n{hashlib.sha256(body).hexdigest()}"
        message = "ACS3-HMAC-SHA256\n" + hashlib.sha256(request.encode()).hexdigest()
        expected = hmac.new(
            b"test-value-access_key_secret", message.encode(), hashlib.sha256
        ).hexdigest()
        self.assertTrue(authorization.endswith(expected))
        self.assertNotIn("access_key_secret", authorization)
        with patch.object(
            providers, "_post", return_value=({"status": 20000000, "result": "测试"}, None)
        ) as post:
            result = self.call("aliyunasr", "asr")
        self.assertEqual(result["text"], "测试")
        host, path, headers, body = post.call_args.args
        self.assertEqual(body, self.wav)
        self.assertEqual(host, "nls-gateway-cn-shanghai.aliyuncs.com")
        self.assertIn("format=wav", path)
        self.assertNotIn("token", path)
        self.assertEqual(headers["X-NLS-Token"], "test-value-nls_token")

    def test_volcengine_synchronous_request_no_audio_url_and_no_key_in_body(self):
        with patch.object(
            providers, "_post", return_value=({"result": {"text": "已提交"}}, "20000000")
        ) as post:
            result = self.call("volcengine", "asr")
        self.assertEqual(result["text"], "已提交")
        host, path, headers, body = post.call_args.args
        self.assertEqual(host + path, "openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash")
        self.assertNotIn(b"test-value-api_key", body)
        self.assertEqual(headers["X-Api-Resource-Id"], "volc.bigasr.auc_turbo")
        self.assertEqual(headers["X-Api-Sequence"], "-1")
        self.assertEqual(set(json.loads(body)["audio"]), {"data"})
        self.assertEqual(self.wav, base64.b64decode(json.loads(body)["audio"]["data"]))

    def test_fail_closed_no_retry_no_external_exception_or_echo(self):
        for outcome in (
            TimeoutError("private network error"),
            ({"Response": {"Error": {"Code": "private data"}, "Result": "misleading"}}, None),
            ({"Response": {"Result": "test-value-secret_id"}}, None),
            ({"Response": {"Result": ""}}, None),
            ({"Response": {"Result": []}}, None),
            ({}, None),
        ):
            with patch.object(providers, "_post", side_effect=[outcome]) as post:
                result = self.call("tencent", "asr")
            post.assert_called_once()
            self.assertEqual(result["status"], "error")
            self.assertTrue(result["submitted"])
            self.assertEqual(result["text"], "")
            self.assertNotIn("private", str(result))
            self.assertNotIn("test-value-", str(result))
            self.assertIn("可能已计费", result["reason"])

    def test_redirects_and_oversize_responses_never_retried(self):
        keylog = self.folder / "ssl-keys"
        self.enterContext(patch.dict(os.environ, {"SSLKEYLOGFILE": str(keylog)}))
        for code, length, data in (
            (302, 0, b"{}"),
            (200, 3_000_000, b"{}"),
            (200, None, b"a" * 2_000_001),
        ):
            reply = Mock(status=code, length=length)
            reply.read.return_value = data
            with patch.object(providers.http.client, "HTTPSConnection") as https:
                conn = https.return_value
                conn.getresponse.return_value = reply
                result = self.call("baidu", "ocr")
                self.assertEqual(result["status"], "error")
                https.assert_called_once()
                context = https.call_args.kwargs["context"]
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)
                self.assertIsNone(getattr(context, "keylog_filename", None))
                self.assertFalse(keylog.exists())
                conn.request.assert_called_once()
                conn.close.assert_called_once()

    def test_long_reply_marks_incompleteness(self):
        with patch.object(
            providers, "_post", return_value=({"Response": {"Result": "文" * 64001}}, None)
        ):
            result = self.call("tencent", "asr")
        self.assertEqual(len(result["text"]), 64000)
        self.assertTrue(result["partial"])
        self.assertTrue(result["reason"])
