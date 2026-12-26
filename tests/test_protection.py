"""Per-user export tests with a synthetic store and optional native Windows calls."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yeartrace import db, review
from yeartrace import protection as p


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "合成 资料"
        self.encrypted = self.root / "加密 归档.dpapi"
        self.restored = self.root / "还原 资料.json"
        self.c = self.enterContext(db.connect(self.home))
        for year, title, state in (
            (2025, "季度复盘-已核对", "已确认"),
            (2025, "内部草稿", "待确认"),
            (2025, "取消的计划", "已排除"),
            (2024, "去年的项目", "已确认"),
        ):
            review.save_fact(self.c, {"date": f"{year}-06-02", "title": title, "uncertainty": state})
        self.original = review.export(self.c, 2025)
        network = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.addCleanup(network.assert_not_called)

    def simulate(self):
        # Opaque lookup handles only. No algorithm substitutes for DPAPI in the product.
        records = {}

        def crypt(data, purpose, *, decrypt):
            if decrypt:
                if (purpose, bytes(data)) not in records:
                    raise ValueError("模拟的用户配置不匹配")
                return bytearray(records[purpose, bytes(data)])
            token = f"synthetic-{len(records)}".encode("ascii")
            records[purpose, token] = bytes(data)
            return bytearray(token)

        self.crypt = self.enterContext(patch.object(p, "_crypt", side_effect=crypt))
        if os.name != "nt":
            self.enterContext(
                patch.object(p, "_create", side_effect=lambda path: path.open("xb", buffering=0))
            )
            self.enterContext(
                patch.object(p, "_discard", side_effect=lambda stream: Path(stream.name).unlink())
            )

    def test_round_trip_preserves_plain_export_and_only_confirmed_year(self):
        self.simulate()
        result = p.export(self.c, 2025, str(self.encrypted))
        self.assertEqual(
            {"count": 1, "year": 2025, "encrypted": True, "path": str(self.encrypted)}, result
        )
        self.assertNotIn("季度复盘".encode(), self.encrypted.read_bytes())
        self.assertFalse(any(self.crypt.call_args.args[0]))
        self.assertFalse(self.restored.exists())
        clear = p.restore(str(self.encrypted), self.restored)
        self.assertEqual(
            {"count": 1, "year": 2025, "encrypted": False, "path": str(self.restored)}, clear
        )
        self.assertEqual(self.original, json.loads(self.restored.read_bytes()))
        self.assertEqual(self.original, review.export(self.c, 2025))
        self.assertEqual({self.restored, self.encrypted, self.home}, set(self.root.iterdir()))

    def test_opaque_tokens_use_separate_dpapi_context(self):
        self.simulate()
        token = p.seal_local(b"\x00account/123\xff")
        self.assertEqual(b"\x00account/123\xff", p.unseal_local(token))
        self.assertNotIn(b"account", token)
        self.encrypted.write_bytes(p._EXPORT + token[len(p._LOCAL) :])
        with self.assertRaises(ValueError):
            p.restore(self.encrypted, self.restored)
        self.assertFalse(self.restored.exists())
        for invalid in (None, "", b"", bytearray(b"x"), b"unknown"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                p.unseal_local(invalid)
        with self.assertRaises(ValueError):
            p.seal_local(b"")

    def test_no_dpapi_no_plaintext_fallback(self):
        with patch.object(p, "_WINDOWS", False), patch.object(p, "_create") as create:
            with self.assertRaisesRegex(ValueError, "Windows"):
                p.seal_local(b"secret")
            with self.assertRaisesRegex(ValueError, "Windows"):
                p.export(self.c, 2025, self.encrypted)
            self.assertFalse(self.encrypted.exists())
            create.assert_not_called()

    def test_wrong_user_damaged_file_and_oversize_fail_before_writing(self):
        self.simulate()
        p.export(self.c, 2025, self.encrypted)
        original = self.encrypted.read_bytes()
        for value in (b"", b"invalid", original[:-1], original + b"garbage"):
            self.encrypted.write_bytes(value)
            with self.assertRaises(ValueError):
                p.restore(self.encrypted, self.restored)
            self.assertFalse(self.restored.exists())
        self.encrypted.write_bytes(original)
        with patch.object(p, "_MAX_SEALED", len(original) - 1), patch.object(p, "_crypt") as decrypt:
            with self.assertRaises(ValueError):
                p.restore(self.encrypted, self.restored)
            decrypt.assert_not_called()
        with patch.object(p, "_MAX_CLEAR", 8):
            target = self.root / "short.dpapi"
            with self.assertRaises(ValueError):
                p.export(self.c, 2025, target)
            self.assertFalse(target.exists())

    def test_invalid_unsealed_payload_never_reaches_disk_and_buffer_is_wiped(self):
        self.simulate()
        p.export(self.c, 2025, self.encrypted)
        first = self.original["facts"][0]
        for value in (
            b"private-content",
            b"{}",
            json.dumps(self.original | {"year": 2024}).encode(),
            json.dumps(self.original | {"facts": [first | {"uncertainty": "待确认"}]}).encode(),
        ):
            raw = bytearray(value)
            with patch.object(p, "_crypt", return_value=raw), self.assertRaises(ValueError) as caught:
                p.restore(self.encrypted, self.restored)
            self.assertNotIn("private-content", str(caught.exception))
            self.assertFalse(any(raw))
            self.assertFalse(self.restored.exists())

    def test_exclusive_create_never_replaces_existing_or_racing_targets(self):
        self.simulate()
        self.encrypted.write_bytes(b"preserve")
        with self.assertRaises(ValueError):
            p.export(self.c, 2025, self.encrypted)
        self.assertEqual(b"preserve", self.encrypted.read_bytes())
        self.encrypted.unlink()
        p.export(self.c, 2025, self.encrypted)
        self.restored.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            p.restore(self.encrypted, self.restored)
        self.assertEqual(b"existing", self.restored.read_bytes())
        self.restored.unlink()
        create = p._create

        def race(path):
            path.write_bytes(b"concurrent")
            return create(path)

        with patch.object(p, "_create", side_effect=race), self.assertRaises(ValueError):
            p.restore(self.encrypted, self.restored)
        self.assertEqual(b"concurrent", self.restored.read_bytes())

    def test_failed_fsync_removes_the_partial_plaintext(self):
        self.simulate()
        p.export(self.c, 2025, self.encrypted)
        with (
            patch.object(os, "fsync", side_effect=OSError("private path")),
            self.assertRaises(ValueError) as caught,
        ):
            p.restore(self.encrypted, self.restored)
        self.assertNotIn("private path", str(caught.exception))
        self.assertEqual({self.home, self.encrypted}, set(self.root.iterdir()))

    def test_only_explicit_local_paths_no_devices_no_streams(self):
        self.simulate()
        p.export(self.c, 2025, self.encrypted)
        self.crypt.reset_mock()
        for path in (
            None,
            "",
            "relative.json",
            "//server/share/file.json",
            r"\\?\C:\file.json",
            self.root / "not-json.txt",
            self.root / "NUL.json",
            self.root / "COM1.json",
            self.root / "other:stream.json",
            self.root / ".." / "outside.json",
            self.root / "missing" / "output.json",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                p.restore(self.encrypted, path)
        self.crypt.assert_not_called()
        self.assertEqual({self.home, self.encrypted}, set(self.root.iterdir()))

    def test_reparse_paths_and_hard_links_rejected(self):
        self.simulate()
        p.export(self.c, 2025, self.encrypted)
        info = SimpleNamespace(
            st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
        with patch.object(Path, "lstat", return_value=info), self.assertRaises(ValueError):
            p.restore(self.encrypted, self.restored)
        link = self.root / "link.dpapi"
        try:
            os.link(self.encrypted, link)
        except OSError:
            self.skipTest("当前文件系统不支持硬链接")
        with self.assertRaises(ValueError):
            p.restore(link, self.restored)
        self.assertFalse(self.restored.exists())

    def test_status_reads_only_metadata_reports_unknown_when_absent(self):
        missing = self.root / "no-data"
        with (
            patch.object(p, "_crypt", side_effect=AssertionError),
            patch.object(db, "connect", side_effect=AssertionError),
        ):
            result = p.status(missing)
        self.assertIsNone(result["index_encrypted"])
        self.assertIsNone(result["directory_encrypted"])
        self.assertIsNone(result["bitlocker"])
        self.assertFalse(missing.exists())
        if os.name != "nt":
            self.assertFalse(result["windows"])
            self.assertFalse(result["dpapi_available"])
            self.assertIsNone(result["efs_supported"])

    def test_status_does_not_infer_file_protection_from_directory_or_volume(self):
        directory = SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_ENCRYPTED)
        with (
            patch.object(p, "_WINDOWS", True),
            patch.object(p, "_system", side_effect=OSError),
            patch.object(p, "_local_path", return_value=self.home),
            patch.object(p, "_check_directory", return_value=directory),
            patch.object(p, "_efs_support", return_value=True),
            patch.object(
                p, "_inspect", side_effect=[SimpleNamespace(st_file_attributes=0), PermissionError()]
            ),
        ):
            state = p.status(self.home)
            unknown = p.status(self.home)
        self.assertTrue(state["windows"])
        self.assertTrue(state["efs_supported"])
        self.assertTrue(state["directory_encrypted"])
        self.assertFalse(state["index_encrypted"])
        self.assertFalse(state["dpapi_available"])
        self.assertIsNone(unknown["index_encrypted"])

    @unittest.skipUnless(os.name == "nt", "Windows path aliases")
    def test_windows_dos_parent_supports_same_file_only(self):
        import ctypes as ct

        folder = self.root / "yeartrace temporary parent with spaces"
        folder.mkdir()
        short = p._kernel("GetShortPathNameW", ct.c_uint32, ct.c_wchar_p, ct.c_wchar_p, ct.c_uint32)
        out = ct.create_unicode_buffer(32768)
        length = short(str(folder), out, len(out))
        if not 0 < length < len(out) or "~" not in out.value:
            self.skipTest("No 8.3 alias on this volume")
        alias = Path(out.value)
        self.assertTrue(alias.samefile(folder))
        name = "test.dpapi"
        with (alias / name).open("xb") as stream:
            p._verify_handle(stream, alias / name)
            with self.assertRaises(ValueError):
                p._verify_handle(stream, alias / "wrong.dpapi")
        other = self.root / "different directory"
        other.mkdir()
        with (other / name).open("xb") as stream, self.assertRaises(ValueError):
            p._verify_handle(stream, alias / name)

    @unittest.skipUnless(os.name == "nt", "需要 Windows DPAPI")
    def test_windows_dpapi_export_restore_with_real_files(self):
        status = p.status(self.home)
        self.assertTrue(status["windows"])
        self.assertTrue(status["dpapi_available"])
        self.assertIsInstance(status["index_encrypted"], bool)
        p.export(self.c, 2025, self.encrypted)
        data = self.encrypted.read_bytes()
        self.assertNotIn("季度复盘".encode(), data)
        self.assertTrue(data.startswith(p._EXPORT))
        p.restore(self.encrypted, self.restored)
        self.assertEqual(self.original, json.loads(self.restored.read_bytes()))
        self.restored.unlink()
        with self.assertRaises(ValueError):
            p.unseal_local(p._LOCAL + data[len(p._EXPORT) :])
        token = p.seal_local(b"x" * 65536)
        self.assertEqual(b"x" * 65536, p.unseal_local(token))
        self.encrypted.write_bytes(data[: len(data) // 2])
        with self.assertRaises(ValueError):
            p.restore(self.encrypted, self.restored)
        self.assertFalse(self.restored.exists())


if __name__ == "__main__":
    unittest.main()
