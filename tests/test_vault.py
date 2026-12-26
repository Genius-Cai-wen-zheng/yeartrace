"""DPAPI round-trip on Windows and platform-independent storage failure checks."""

import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yeartrace import vault


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.credentials = {"id": "本地合成", "key": "never-persist-in-plaintext-123"}
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "年迹 工作目录"
        self.home.mkdir()

    def test_absent_remove_and_provider_validation(self):
        self.assertFalse(vault.exists(self.home, "example"))
        vault.remove(self.home, "example")
        with self.assertRaises(ValueError):
            vault.load(self.home, "example")
        for value in ("", "../x", "\\bad", "X", "provider:stream", "a" * 31, "a.", "x\n", 10):
            with self.subTest(value=value), self.assertRaises(ValueError):
                vault.save(self.home, value, self.credentials)
            with self.assertRaises(ValueError):
                vault.remove(self.home, value)
        self.assertEqual([], list(self.home.iterdir()))

    def test_invalid_credentials_fail_before_dpapi(self):
        with patch.object(vault, "_crypt") as protect:
            for invalid in (
                {},
                ["abc"],
                {"key": 1},
                {"key": ""},
                {"key": "key with spaces"},
                {"key": "synthetic\r\nvalue"},
                {"key": "x" * 4097},
                {"key": "x" * 40000},
                {"key": "\ud800"},
            ):
                with self.assertRaises(ValueError):
                    vault.save(self.home, "example", invalid)
            protect.assert_not_called()

    def test_no_plaintext_fallback_outside_windows(self):
        with patch.object(vault, "_WINDOWS", False), self.assertRaisesRegex(ValueError, "Windows"):
            vault.save(self.home, "example", self.credentials)
        self.assertEqual([], list(self.home.iterdir()))

    def test_failed_update_preserves_previous_ciphertext(self):
        with patch.object(vault, "_crypt", return_value=b"dummy ciphertext") as protect:
            vault.save(self.home, "example", self.credentials)
            self.assertFalse(any(protect.call_args.args[0]))  # mutable input buffer was wiped
            self.assertTrue(vault.exists(self.home, "example"))
            self.assertEqual(1, protect.call_count)  # exists did not read the credential
            files = list((self.home / "vault").iterdir())
            self.assertEqual(1, len(files))
            before = files[0].read_bytes()
            self.assertNotIn(self.credentials["key"].encode(), before)
            with patch.object(vault.os, "replace", side_effect=OSError("secret path")):
                with self.assertRaises(ValueError) as caught:
                    vault.save(self.home, "example", {"key": "new"})
                self.assertNotIn("secret path", str(caught.exception))
            self.assertEqual(files, list((self.home / "vault").iterdir()))
            self.assertEqual(before, files[0].read_bytes())
        vault.remove(self.home, "example")
        self.assertFalse(vault.exists(self.home, "example"))

    def test_ciphertext_revision_does_not_decrypt_or_unseal_new_credentials(self):
        with patch.object(vault, "_crypt", side_effect=[b"cipher-1", b"cipher-2"]) as protect:
            vault.save(self.home, "example", self.credentials)
            first = vault.revision(self.home, "example")
            self.assertRegex(first, r"^[0-9a-f]{64}$")
            vault.save(self.home, "example", self.credentials)
            self.assertNotEqual(first, vault.revision(self.home, "example"))
            with self.assertRaises(ValueError):
                vault.load(self.home, "example", expected_revision=first)
            self.assertEqual(protect.call_count, 2)
        vault.remove(self.home, "example")
        with self.assertRaises(ValueError):
            vault.revision(self.home, "example")

    def test_bad_format_and_swapped_provider_rejected(self):
        with patch.object(vault, "_crypt", return_value=b"dummy"):
            vault.save(self.home, "example", self.credentials)
        cleartext = bytearray(b'{"provider":"other","credentials":{"id":"not ours"}}')
        with patch.object(vault, "_crypt", return_value=cleartext), self.assertRaises(ValueError):
            vault.load(self.home, "example")
        self.assertFalse(any(cleartext))
        path = next((self.home / "vault").iterdir())
        with patch.object(vault, "_crypt") as decrypt:
            for value in (b"", b"invalid", vault._HEADER + b"0" * (64 * 1024)):
                path.write_bytes(value)
                with self.assertRaises(ValueError):
                    vault.load(self.home, "example")
            decrypt.assert_not_called()

    def test_windows_reparse_attributes_are_checked(self):
        info = Mock(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=info), self.assertRaises(ValueError):
            vault.exists(self.home, "example")

    def test_linked_directory_is_rejected(self):
        target = self.home / "target"
        target.mkdir()
        try:
            (self.home / "vault").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Creating symlinks requires OS permission")
        if not (self.home / "vault").exists():
            self.skipTest("This host accepted the link API but did not create a link")
        with self.assertRaises(ValueError):
            vault.save(self.home, "example", self.credentials)
        with self.assertRaises(ValueError):
            vault.remove(self.home, "example")
        self.assertEqual([], list(target.iterdir()))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
    def test_windows_dpapi(self):
        vault.save(self.home, "example", self.credentials)
        path = next((self.home / "vault").iterdir())
        self.assertNotIn(self.credentials["key"].encode(), path.read_bytes())
        self.assertEqual(self.credentials, vault.load(self.home, "example"))
        second = {"key": "second-value"}
        vault.save(self.home, "other", second)
        self.assertEqual(second, vault.load(self.home, "other"))
        shutil.copyfile(path, vault._path(self.home, "other"))
        with self.assertRaises(ValueError):
            vault.load(self.home, "other")
        vault.remove(self.home, "other")
        self.assertTrue(vault.exists(self.home, "example"))
        vault.save(self.home, "example", second)
        self.assertEqual(second, vault.load(self.home, "example"))
        vault.remove(self.home, "example")
        self.assertFalse(vault.exists(self.home, "example"))


if __name__ == "__main__":
    unittest.main()
