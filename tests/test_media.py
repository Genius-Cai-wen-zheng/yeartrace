"""Unit tests independent of downloaded models, GPUs or cloud credentials."""

import hashlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from models import offline
from yeartrace import media
from yeartrace.media import _store, _worker
from yeartrace.media._lock import ASSETS, GROUPS
from yeartrace.media.prepare import InputError, read_local

FIXTURES = Path(__file__).with_name("test_media_fixtures").absolute()


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.root = self.folder / "数据 总结" / "models"
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.hw = {
            "cpu_count": 2,
            "memory_mb": 4096,
            "available_mb": 2000,
            "threads": 1,
            "profile": "lite",
            "platform": "windows-cp314",
            "nvidia_detected": False,
        }

    def test_lock_targets_https_and_complete_cpu_groups(self):
        used = set()
        for key in ("windows-cp312", "windows-cp313", "windows-cp314", "linux-cp312"):
            defs = GROUPS[key]
            self.assertTrue({"audio", "asr", "ocr", "whisper"} <= defs.keys())
            for digest, names in defs.values():
                self.assertRegex(digest, r"^[a-f0-9]{64}$")
                for name in names:
                    url, size, checksum = ASSETS[name]
                    split = urlsplit(url)
                    self.assertEqual(split.scheme, "https")
                    self.assertIn(
                        split.hostname,
                        {
                            "files.pythonhosted.org",
                            "alphacephei.com",
                            "github.com",
                            "huggingface.co",
                            "developer.download.nvidia.com",
                            "raw.githubusercontent.com",
                        },
                    )
                    self.assertGreater(size, 1)
                    self.assertRegex(checksum, r"^[a-f0-9]{64}$")
                    used.add(name)
        self.assertEqual(used, ASSETS.keys())

    def test_cuda_runtime_and_license_only_when_explicitly_selected(self):
        for platform, groups in GROUPS.items():
            if not platform.startswith("windows-"):
                self.assertNotIn("cuda", groups)
                continue
            for component in ("audio", "all", "asr", "ocr", "whisper"):
                self.assertNotIn("cublas", offline.assets_for(component, platform))
            self.assertEqual(("whisper", "cublas", "ggml"), groups["cuda"][1])
        with patch.object(_store, "hardware", return_value=self.hw):
            status = media.status(self.root)
        self.assertEqual(750_661_333, status["cuda"]["download_bytes"])
        self.assertEqual(_store.CUDA_LICENSE, status["cuda"]["license_url"])
        self.assertEqual(urlsplit(ASSETS["cublas"][0]).hostname, "developer.download.nvidia.com")
        # Choosing the accelerated engine, then declining its license, must not
        # even request the first audio dependency from the upstream server.
        output = io.StringIO()
        with (
            patch.object(offline, "menu", return_value="cuda"),
            patch("builtins.input", return_value=""),
            patch.object(_store, "cache_asset") as acquire,
            redirect_stdout(output),
        ):
            self.assertEqual(0, offline.main(["prepare", "--interactive"]))
        self.assertIn(_store.CUDA_LICENSE, output.getvalue())
        self.assertIn("750.7 MB", output.getvalue())
        acquire.assert_not_called()

    def test_cuda_archive_keeps_the_runtime_beside_cli_without_other_tools(self):
        folder = self.folder / "engine"
        folder.mkdir()
        archive = self.folder / "nvidia.zip"
        with zipfile.ZipFile(archive, "w") as package:
            for item in (
                "bin/cublas64_11.dll",
                "bin/cublasLt64_11.dll",
                "bin/nvblas64_11.dll",
                "LICENSE",
                "src/fortran.c",
                "extra/cublas64_11.dll",
            ):
                package.writestr(_store._CUBLAS_ROOT + item, item.encode())
        _store._unpack(archive, "cublas", folder)
        with zipfile.ZipFile(archive, "w") as package:
            for item in (
                "ggml-cuda.dll",
                "cudart64_110.dll",
                "whisper-cli.exe",
                "whisper-server.exe",
                "cuinj64_118.dll",
                "cudart32_110.dll",
                "SDL2.dll",
                "parakeet.dll",
            ):
                package.writestr("Release/" + item, item.encode())
        _store._unpack(archive, "whisper", folder)
        self.assertEqual({"NVIDIA-CUDA-LICENSE.txt", "Release"}, {p.name for p in folder.iterdir()})
        self.assertEqual(
            {
                "cublas64_11.dll",
                "cublasLt64_11.dll",
                "ggml-cuda.dll",
                "cudart64_110.dll",
                "whisper-cli.exe",
            },
            {p.name for p in (folder / "Release").iterdir()},
        )
        checksum = _store._tree(folder, "cuda")
        self.assertTrue(_store._ready(folder, checksum, "cuda"))
        (folder / "Release" / "cublasLt64_11.dll").unlink()
        self.assertFalse(_store._ready(folder, checksum, "cuda"))

    def test_hardware_detection_and_auto_profiles(self):
        detected = media.hardware()
        self.assertGreaterEqual(detected["cpu_count"], 1)
        self.assertLessEqual(detected["threads"], 3)
        self.assertIn(detected["profile"], ("lite", "standard", "skip"))
        self.assertEqual("lite", _store._profile(4096, 2500, 2))
        self.assertEqual("lite", _store._profile(0, 0, 1))
        self.assertEqual("skip", _store._profile(8192, 300, 8))
        self.assertEqual("standard", _store._profile(8192, 4096, 8))
        self.assertEqual(
            ("audio", "ocr"), _store.select_groups("auto", self.hw | {"available_mb": 700})
        )
        self.assertNotIn("cuda", _store.select_groups("auto", self.hw | {"nvidia_detected": True}))
        with patch.object(_store, "hardware", return_value=self.hw | {"profile": "skip"}):
            self.assertEqual(media.install(self.root, "auto")["status"], "skipped")
            self.assertFalse(self.root.exists())

    def test_no_network_or_files_on_probe_or_empty_recognition(self):
        with patch.object(_store.urllib.request, "build_opener") as opener:
            self.assertFalse(media.status(self.root)["asr"]["ready"])
            for profile in ("lite", "standard", "skip", "auto"):
                result = media.recognize(FIXTURES / "report.png", "ocr", self.root, profile=profile)
                self.assertEqual(result["status"], "skipped")
                self.assertTrue(result["reason"])
            opener.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_bad_options_and_unavailable_gpu(self):
        with (
            patch.object(media, "hardware", return_value=self.hw),
            patch.object(media, "_child") as child,
        ):
            with self.assertRaises(ValueError):
                media.recognize(Path("foo"), "command", self.root)
            with self.assertRaises(ValueError):
                media.recognize(Path("foo"), "asr", self.root, device="path/to/cli")
            self.assertIn(
                "NVIDIA", media.recognize(Path("foo"), "asr", self.root, device="cuda")["reason"]
            )
            child.assert_not_called()
        self.assertEqual(media.install(self.root, "../../")["status"], "error")

    def test_cache_fingerprint_follows_engine_and_profile_not_personal_path(self):
        with patch.object(media, "hardware", return_value=self.hw):
            a = media.fingerprint("asr", self.root)
            self.assertEqual(a, media.fingerprint("asr", self.folder, profile="lite"))
            self.assertNotEqual(a, media.fingerprint("asr", self.root, device="cuda"))
            self.assertNotEqual(a, media.fingerprint("asr", self.root, device="whisper"))
            self.assertNotEqual(a, media.fingerprint("asr", self.root, profile="standard"))
            self.assertNotEqual(a, media.fingerprint("ocr", self.root))

    def test_limited_isolated_worker_receives_only_bytes_and_control_fields(self):
        fake = Mock(returncode=0, stdout=json.dumps({"status": "ok", "text": "年终总结"}).encode())
        with (
            patch.object(media, "hardware", return_value=self.hw),
            patch.object(media, "verified_paths", return_value={"ocr": str(self.root)}),
            patch.dict(os.environ, {"TEST_CREDENTIAL": "never-share", "PYTHONPATH": "untrusted"}),
            patch.object(media.subprocess, "run", return_value=fake) as run,
        ):
            result = media.recognize(FIXTURES / "report.png", "ocr", self.root)
        self.assertEqual("年终总结", result["text"])
        command = run.call_args.args[0]
        self.assertIn("-I", command)
        self.assertIn("-S", command)
        self.assertNotIn("report.png", str(command))
        options = run.call_args.kwargs
        self.assertNotIn("TEST_CREDENTIAL", options["env"])
        self.assertNotIn("PYTHONPATH", options["env"])
        self.assertFalse(options.get("shell", False))
        self.assertGreater(options["timeout"], 0)
        header, data = options["input"].split(b"\n", 1)
        self.assertEqual((FIXTURES / "report.png").read_bytes(), data)
        self.assertEqual("lite", json.loads(header)["profile"])

    def test_worker_timeout_unsupported_data_and_file_change(self):
        with (
            patch.object(media, "hardware", return_value=self.hw),
            patch.object(media, "verified_paths", return_value={"ocr": str(self.root)}),
            patch.object(media, "_child", side_effect=subprocess.TimeoutExpired("private", 1)) as child,
        ):
            stale = media.recognize(FIXTURES / "report.png", "ocr", self.root, expected_sha256="1" * 64)
            self.assertIn("变化", stale["reason"])
            child.assert_not_called()
            timeout = media.recognize(FIXTURES / "report.png", "ocr", self.root)
            self.assertIn("超时", timeout["reason"])
            self.assertNotIn("private", timeout["reason"])
        with self.assertRaises(InputError):
            read_local(FIXTURES / "report.png", 5)

    def test_clipping_is_explicit_and_cloud_cannot_clip(self):
        with patch.object(_worker, "_decoded", return_value=[bytes(16000), bytes(16000), bytes(1000)]):
            info = {}
            output = b"".join(_worker._chunks(b"", 1, info, strict=False))
            self.assertEqual(len(output), 32000)
            self.assertTrue(info["partial"])
            with self.assertRaises(_worker.Rejected):
                list(_worker._chunks(b"", 1, {}, strict=True))
        for data in (b"#!SILK_V3", b"\x02#!SILK_V3\x01", b"#!SILK_V3\xff\x7f"):
            with self.assertRaises(_worker.Rejected):
                _worker._silk(data)

    def test_https_only_and_checksum_before_download_install(self):
        with self.assertRaises(_store.PackageError):
            _store._HTTPSOnly().redirect_request(None, None, 303, "", {}, "http://example.test/model")
        package = ("https://example.test/model.bin", 4, hashlib.sha256(b"safe").hexdigest())
        opener = Mock()
        opener.open.side_effect = [
            io.BytesIO(b"evil"),
            io.BytesIO(b"oversized"),
            _store.http.client.IncompleteRead(b"partial"),
            io.BytesIO(b"safe"),
        ]
        with (
            patch.dict(_store.ASSETS, {"sample": package}),
            patch.object(_store.urllib.request, "build_opener", return_value=opener),
        ):
            for _ in range(3):
                with self.assertRaises(_store.PackageError):
                    _store.cache_asset(self.root, "sample")
                self.assertFalse((self.root / "model.bin").exists())
            result = _store.cache_asset(self.root, "sample")
            self.assertEqual(b"safe", result.read_bytes())
            self.assertEqual(result, _store.cache_asset(self.root, "sample"))
            self.assertEqual(4, opener.open.call_count)

    def test_unsafe_archive_members_never_escape_or_become_executable(self):
        for name in (
            "../evil",
            "/absolute",
            "x\\evil",
            "C:/x",
            "plain:stream",
            "AUX.txt",
            "x./out",
            "symlink",
        ):
            with self.subTest(name=name):
                archive = self.folder / "package.zip"
                with zipfile.ZipFile(archive, "w") as output:
                    item = zipfile.ZipInfo(name.replace(chr(92), "#"))
                    if name == "symlink":
                        item.external_attr = (stat.S_IFLNK | 0o777) << 16
                    output.writestr(item, b"untrusted")
                # Windows zipfile normalizes backslashes when creating ZipInfo.
                # Write a literal separator in the header on both platforms.
                if chr(92) in name:
                    archive.write_bytes(archive.read_bytes().replace(b"x#evil", name.encode()))
                with self.assertRaises(_store.PackageError):
                    _store._unpack(archive, "example", self.folder)
        self.assertEqual([self.folder / "package.zip"], list(self.folder.iterdir()))

    def test_repair_atomic_idempotent_quarantines_unknown_content(self):
        cache = self.folder / "downloads"
        cache.mkdir()
        asset = cache / "model.bin"
        body = b"synthetic bytes"
        asset.write_bytes(body)
        package = ("https://example.test/model.bin", len(body), hashlib.sha256(body).hexdigest())
        digest = _store._tree(cache)
        group = (digest, ("synthetic",))
        with (
            patch.dict(_store.ASSETS, {"synthetic": package}),
            patch.dict(_store.GROUPS, {"test": {"ocr": group}}),
            patch.object(_store, "_target", return_value="test"),
            patch.object(_store.urllib.request, "build_opener") as network,
        ):

            def install():
                return media.install(self.root, "ocr", cache_dir=cache, offline=True)

            self.assertEqual("ok", install()["status"])
            directory = _store._directory(self.root, "ocr", group)
            model = directory / "model.bin"
            self.assertTrue(media.status(self.root)["ocr"]["ready"])
            stamp = model.stat().st_mtime_ns
            self.assertEqual("ok", install()["status"])
            self.assertEqual(stamp, model.stat().st_mtime_ns)
            (directory / "extra.py").write_bytes(b"will not run")
            self.assertFalse(media.status(self.root)["ocr"]["ready"])
            with self.assertRaises(_store.PackageError):
                _store.verified_paths(self.root, "ocr")
            asset.write_bytes(b"tampered")
            self.assertEqual("error", install()["status"])
            self.assertTrue((directory / "extra.py").exists())
            asset.write_bytes(body)
            self.assertEqual("ok", install()["status"])
            self.assertFalse((directory / "extra.py").exists())
            self.assertTrue(any(self.root.glob(".invalid-ocr-*/extra.py")))
            network.assert_not_called()

    def test_cuda_requires_verified_gpu_log_and_rejects_silence(self):
        if not hasattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS"):
            # The helper is also testable on non-Windows via its CPU flag path.
            self.assertNotEqual(os.name, "nt")
        completed = Mock(returncode=0, stdout="语音".encode(), stderr=b"using CUDA0 backend")
        with patch.object(_worker.subprocess, "run", return_value=completed) as run:
            with self.assertRaises(_worker.Rejected):
                _worker._whisper(self.root, [bytes(32000)], 1, gpu=True)
            run.assert_not_called()
            voiced = b"\x01\x10" * 16000
            self.assertEqual("语音", _worker._whisper(self.root, [voiced], 1, gpu=True))
            self.assertEqual(b"RIFF", run.call_args.kwargs["input"][:4])
            self.assertNotIn("-otxt", run.call_args.args[0])
            completed.stderr = b"no GPU found"
            with self.assertRaises(_worker.Rejected):
                _worker._whisper(self.root, [voiced], 1, gpu=True)
