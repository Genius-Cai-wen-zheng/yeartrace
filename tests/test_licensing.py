"""Synthetic purchase receipts. No live merchant, payment provider or production key."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from yeartrace import db, edition, intake, jobs, licensing, review, web

ROOT = Path(__file__).resolve().parents[1]


class LocalPolicy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "临时资料"

    def test_trial_is_fully_offline_and_never_creates_installation_identity(self):
        self.assertFalse(edition.PAID)
        self.assertEqual(licensing.status(self.home)["paid"], False)
        licensing.require(self.home)
        with self.assertRaises(ValueError):
            licensing.request(self.home)
        with self.assertRaises(ValueError):
            licensing.activate(self.home, "invalid")
        self.assertFalse(self.home.exists())

    def test_paid_unactivated_does_not_hold_existing_records_or_queue_hostage(self):
        source = self.root / "合成.jsonl"
        source.write_text(
            db.dump({"time": "2026-01-01", "chat": "模拟群", "text": "模拟内容"}), encoding="utf-8"
        )
        cfg = {
            "module": "chat",
            "path": str(source),
            "authorized": True,
            "start": "2026-01-01",
            "end": "2026-12-31",
        }
        jid = jobs.enqueue(self.home, cfg)
        with db.connect(self.home) as c:
            review.save_fact(c, {"title": "测试", "date": "2026-01-01", "uncertainty": "已确认"})
        with patch.object(edition, "PAID", True):
            self.assertFalse(licensing.status(self.home)["active"])
            with self.assertRaisesRegex(ValueError, "授权"):
                jobs.enqueue(self.home, cfg)
            for fn in [intake.batch, intake.paste]:
                with self.assertRaisesRegex(ValueError, "授权"):
                    fn(self.home, cfg)
            self.assertTrue(jobs.run_one(self.home, ix=jid))
            with db.connect(self.home) as c:
                self.assertEqual(jobs._job(c, jid)["state"], "paused")
                self.assertEqual(len(review.export(c, 2026)["facts"]), 1)
            with self.assertRaisesRegex(ValueError, "授权"):
                jobs.action(self.home, jid, "resume")
            jobs.action(self.home, jid, "cancel")
            db.purge(self.home)

    def test_no_method_can_issue_or_upload_a_receipt_over_mcp(self):
        from yeartrace import mcp

        server = web.create_server(self.home)
        self.addCleanup(server.server_close)
        for action in ("issue", "request", "activate"):
            with self.assertRaises(ValueError):
                web.dispatch(server, "license", {"action": action, "ack": 1})
        self.assertNotIn("license", str(mcp._TOOLS))
        self.assertFalse((self.home / "licensing").exists())

    def test_no_offers_or_checkout_by_default_and_no_mcp_access(self):
        server = web.create_server(self.home)
        self.addCleanup(server.server_close)
        status = web.dispatch(server, "subscription", {"action": "status"})
        self.assertEqual(status["state"], "trial")
        listed = web.dispatch(server, "subscription", {"action": "offers"})
        self.assertEqual(listed["offers"], [])
        self.assertFalse(listed["provider_connected"] or listed["checkout_available"])
        for attempt in (
            {"action": "checkout", "ack": True},
            {"action": "renew", "ack": True},
            {"action": "apply", "ack": True, "token": "x", "price": 0, "plan": "something"},
            {"action": "request", "ack": True, "path": "anything"},
        ):
            with self.assertRaises(ValueError):
                web.dispatch(server, "subscription", attempt)
        self.assertFalse((self.home / "licensing").exists())

    def test_cancel_at_end_expiry_and_no_self_renewal(self):
        from datetime import UTC, datetime, timedelta

        end = datetime(2031, 3, 1, 12, tzinfo=UTC)
        for renewal in ("none", "automatic", "cancelled"):
            entitlement = {
                "access": "term",
                "renewal": renewal,
                "state": "active",
                "valid_until": "2031-03-01T12:00:00Z",
            }
            self.assertTrue(licensing._effective(entitlement, end - timedelta(seconds=1))["active"])
            self.assertEqual(licensing._effective(entitlement, end)["state"], "expired")
            self.assertFalse(licensing._effective(entitlement, end + timedelta(days=2))["active"])
            entitlement["state"] = "revoked"
            self.assertEqual(licensing._effective(entitlement, end)["state"], "revoked")
        self.assertTrue(licensing._effective({"access": "perpetual", "state": "active"}, end)["active"])

    def test_subscription_revisions_are_idempotent_newer_only_and_can_revoke(self):
        base = {
            "access": "term",
            "state": "active",
            "plan": "temporary_fixture",
            "renewal": "none",
            "valid_until": "2098-01-01T00:00:00Z",
        }
        stub = {
            "issue": dict(base, revision=1),
            "renew": dict(base, revision=2, valid_until="2099-01-01T00:00:00Z"),
            "cancel": dict(base, revision=3, valid_until="2099-01-01T00:00:00Z", renewal="cancelled"),
            "conflict": dict(base, revision=3),
            "past": dict(base, revision=4, valid_until="2001-01-01T00:00:00Z"),
            "refund": dict(base, revision=5, state="revoked"),
        }
        with (
            patch.object(edition, "PAID", True),
            patch.object(licensing.protection, "seal_local", side_effect=lambda x: b"fake!" + x),
            patch.object(licensing.protection, "unseal_local", side_effect=lambda x: x[5:]),
            patch.object(licensing, "_verify", side_effect=lambda _id, token: stub[token]),
        ):
            licensing.request(self.home)
            for token in ("issue", "renew", "cancel", "cancel"):
                self.assertTrue(licensing.activate(self.home, token)["active"])
            for stale in ("issue", "past", "conflict", "renew"):
                with self.assertRaises(ValueError):
                    licensing.activate(self.home, stale)
                self.assertEqual(licensing.status(self.home)["revision"], 3)
            self.assertEqual(licensing.activate(self.home, "refund")["state"], "revoked")
            with self.assertRaises(ValueError):
                licensing.activate(self.home, "renew")
            self.assertFalse(licensing.status(self.home)["active"])

    def test_creation_rejects_linked_ancestor_before_making_any_subfolder(self):
        target = self.root / "keep"
        target.mkdir()
        if os.name == "nt":
            # A real NTFS junction needs no Windows developer mode. Some
            # compatibility layers report symlink success without creating one.
            import _winapi

            try:
                _winapi.CreateJunction(str(target), str(self.home))
            except OSError as exc:
                if exc.winerror == 50 and os.environ.get("GITHUB_ACTIONS") != "true":
                    self.skipTest("This filesystem does not implement NTFS junctions")
                raise
            self.addCleanup(self.home.rmdir)
            self.assertTrue(self.home.is_junction())
        else:
            self.home.symlink_to(target, target_is_directory=True)
            self.assertTrue(self.home.is_symlink())
        with patch.object(edition, "PAID", True), self.assertRaises(ValueError):
            licensing.request(self.home / "subfolder")
        self.assertEqual(list(target.iterdir()), [])

    def test_no_loss_if_persisting_a_replacement_fails(self):
        # Mock only protected storage on non-Windows hosts. Native CI covers DPAPI.
        with (
            patch.object(edition, "PAID", True),
            patch.object(licensing.protection, "seal_local", side_effect=lambda x: b"fake!" + x),
            patch.object(licensing.protection, "unseal_local", side_effect=lambda x: x[5:]),
            patch.object(
                licensing,
                "_verify",
                side_effect=lambda _id, token: {
                    "plan": "fixture",
                    "access": "perpetual",
                    "state": "active",
                    "revision": 1 if token == "first" else 2,
                },
            ),
        ):
            ref = licensing.request(self.home)
            self.assertEqual(licensing.request(self.home), ref)
            licensing.activate(self.home, "first")
            f = self.home / "licensing" / "receipt.dpapi"
            before = f.read_bytes()
            original = licensing._read

            def inaccessible(path, prefix):
                if prefix == licensing._RECEIPT:
                    raise PermissionError("busy")
                return original(path, prefix)

            with (
                patch.object(licensing, "_read", side_effect=inaccessible),
                self.assertRaises(ValueError),
            ):
                licensing.activate(self.home, "second")
            self.assertEqual(f.read_bytes(), before)
            with (
                patch.object(
                    licensing,
                    "_verify",
                    side_effect=[
                        {"state": "active", "access": "perpetual", "revision": 2},
                        ValueError("old unavailable"),
                    ],
                ),
                self.assertRaises(ValueError),
            ):
                licensing.activate(self.home, "second")
            self.assertEqual(f.read_bytes(), before)
            with patch.object(os, "replace", side_effect=OSError), self.assertRaises(OSError):
                licensing.activate(self.home, "second")
            self.assertEqual(before, f.read_bytes())
            self.assertFalse(list(f.parent.glob("*.tmp")))
            (f.parent / "installation.dpapi").write_bytes(b"corrupt")
            self.assertFalse(licensing.status(self.home)["active"])
            with self.assertRaises(ValueError):
                licensing.request(self.home)


@unittest.skipUnless(
    os.getenv("YEARTRACE_TEST_COMMERCIAL") == "1", "Explicit disposable offline signing test"
)
class NativeCommercial(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = dict(
            os.environ,
            GOWORK="off",
            GOENV="off",
            GOPROXY="off",
            GOTOOLCHAIN="local",
            CGO_ENABLED="0",
            GOFLAGS="",
        )
        self.go = shutil.which("go")
        self.assertTrue(self.go)
        self.merchant = self.temp / "issuer.exe"
        self.keys = self.temp / "disposable"
        self.receipt = self.temp / "test.ytpass"
        self.cmd(self.go, "build", "-o", self.merchant, "./cmd/issuer", cwd=ROOT / "licensing")
        self.cmd(self.merchant, "init", "-dir", self.keys)
        self.pin = (self.keys / "issuer.pub").read_text("ascii").strip()

    def cmd(self, *args, cwd=ROOT, success=True):
        result = subprocess.run(
            [str(arg) for arg in args],
            cwd=cwd,
            env=self.env,
            check=False,
            capture_output=True,
            timeout=150,
        )
        self.assertEqual(
            result.returncode == 0,
            success,
            f"Unexpected exit {result.returncode} for {Path(args[0]).name}",
        )
        return result.stdout

    def issue(self, install):
        self.cmd(
            self.merchant,
            "issue",
            "-dir",
            self.keys,
            "-install",
            install,
            "-plan",
            "fixture",
            "-access",
            "term",
            "-until",
            "2099-01-01T00:00:00Z",
            "-revision",
            "1",
            "-out",
            self.receipt,
        )

    def test_native_pin_and_verifier_process(self):
        binary = self.temp / "verify.exe"
        self.cmd(
            self.go,
            "build",
            "-ldflags=-X main.publicKey=" + self.pin,
            "-o",
            binary,
            "./cmd/verifier",
            cwd=ROOT / "licensing",
        )
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        primary = "YT1-" + "A" * 32
        self.issue(primary)
        token = self.receipt.read_text("ascii").strip()
        with (
            patch.object(licensing, "_VERIFIER", binary),
            patch.object(edition, "VERIFIER_SHA256", digest),
        ):
            self.assertEqual(licensing._verify(primary, token)["plan"], "fixture")
            for stale, t in (
                ("YT1-" + "B" * 32, token),
                (primary, token[:20] + "!" + token[21:]),
                (primary, token * 20),
            ):
                with self.assertRaises(ValueError):
                    licensing._verify(stale, t)
            with patch.object(edition, "VERIFIER_SHA256", "0" * 64), self.assertRaises(ValueError):
                licensing._verify(primary, token)

    def test_production_format_offline_build(self):
        out = self.temp / "artifacts"
        self.cmd(
            sys.executable,
            ROOT / "packaging" / "build_windows.py",
            "--offline",
            "--zip-only",
            "--commercial-public-key",
            self.keys / "issuer.pub",
            "--out",
            out,
        )
        extract = self.temp / "安装 测试"
        with zipfile.ZipFile(out / "YearTrace-Windows-x64.zip") as z:
            self.assertIn("app/yeartrace/yeartrace-verify.exe", z.namelist())
            self.assertEqual("entitlements-v1", json.loads(z.read("app/manifest.json"))["edition"])
            private = (self.keys / "signing.key").read_bytes().strip()
            for name in z.namelist():
                self.assertFalse(name.endswith((".key", ".ytpass", "issuer.exe", "issuer.pub")))
                self.assertFalse(private in z.read(name))
            z.extractall(extract)
        if os.name != "nt":
            return
        binary = extract / "app" / "runtime" / "python.exe"
        home = self.temp / "本人 资料"

        def cli(*args, ok=True, base=home):
            data = self.cmd(
                binary, "-I", "-B", "-X", "utf8", "-m", "yeartrace", "--home", base, *args, success=ok
            )
            return json.loads(data) if ok else None

        self.assertFalse(cli("license", "status")["active"])
        cli("demo")
        self.assertFalse((home / "licensing").exists())
        code = cli("license", "request")["install"]
        self.assertEqual(code, cli("license", "request")["install"])
        self.issue(code)
        params = [
            "chat",
            extract / "app" / "examples" / "messages.jsonl",
            "--start",
            "2025-01-01",
            "--end",
            "2025-12-31",
            "--authorized",
        ]
        cli(*params, ok=False)
        self.assertTrue(cli("license", "activate", self.receipt)["active"])
        self.assertTrue(cli("license", "status")["active"])
        self.assertTrue(cli(*params)["ok"])
        alt = self.temp / "不同的安装"
        self.assertNotEqual(cli("license", "request", base=alt)["install"], code)
        cli("license", "activate", self.receipt, base=alt, ok=False)
        sealed = home / "licensing" / "receipt.dpapi"
        self.assertFalse(self.receipt.read_bytes().strip() in sealed.read_bytes())
        self.assertFalse(code.encode() in (home / "licensing" / "installation.dpapi").read_bytes())
        sealed.write_bytes(b"not a receipt")
        self.assertFalse(cli("license", "status")["active"])
        cli(*params, ok=False)
        self.assertTrue(cli("doctor")["ok"])
        self.assertIn("exported", cli("export", "--year", 2025, "--output", self.temp / "kept.json"))
        self.assertTrue(cli("license", "activate", self.receipt)["active"])


if __name__ == "__main__":
    unittest.main()
