"""Portable installer failure-path tests. The distribution tests run separately on Windows."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


def load(name):
    file = Path(__file__).resolve().parents[1] / "packaging" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = load("installer")
builder = load("build_windows")


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.temp = Path(temporary).resolve()
        self.profile = self.temp / "年迹 个人"
        self.root = self.profile / "AppData" / "Local" / "YearTrace"
        self.app = self.root / "app"
        self.wb = self.profile / ".workbuddy"
        self.wb.mkdir(parents=True)
        self.config = self.wb / "mcp.json"
        self.backup = self.wb / "mcp.json.yeartrace.bak"
        self.skill = self.wb / "skills" / "yeartrace"
        self.source = self.temp / "release"
        self.fixture("0.1.0")
        self.probe = self.enterContext(patch.object(setup, "smoke"))
        self.output = self.enterContext(patch("builtins.print"))

    def fixture(self, version):
        files = {
            "runtime/python.exe": b"fake",
            "yeartrace/__main__.py": version.encode(),
            "skills/yeartrace/SKILL.md": version.encode(),
            "skills/yeartrace/manifest.yaml": b"name: yeartrace",
        }
        files[builder.SKILL_NAME] = builder.skill_zip(files)
        for name, data in files.items():
            path = self.source / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        manifest = {
            "version": version,
            "edition": "trial",
            "format": 1,
            "product": "YearTrace",
            "files": {k: setup.sha(v) for k, v in files.items()},
        }
        (self.source / setup.MANIFEST).write_bytes(setup.encode(manifest))

    def owner(self):
        return setup.Setup(self.root, self.profile, self.source)

    def install(self, *, skip=False, path=None):
        run = self.owner()
        with run.exclusive():
            run.install(config=None if skip else (path or self.config), skill=not skip)
        return run

    def uninstall(self, purge=False):
        run = self.owner()
        with run.exclusive():
            run.uninstall(purge=purge)
        return run

    def test_first_install_and_idempotent_repair_keep_credentials_out_of_metadata(self):
        original = b'\xef\xbb\xbf{\r\n "mcpServers":{"other":{"env":{"token":"never-print-this"}}}\r\n}'
        self.config.write_bytes(original)
        first = self.install()
        self.assertEqual(first.warnings, [])
        self.assertIn("Authenticode", str(self.output.call_args_list))
        self.assertIn("SHA-256", str(self.output.call_args_list))
        self.assertEqual(self.backup.read_bytes(), original)
        merged = json.loads(self.config.read_bytes())
        self.assertEqual(merged["mcpServers"]["yeartrace"], setup.mcp_entry(self.app))
        self.assertEqual(merged["mcpServers"]["other"]["env"]["token"], "never-print-this")
        self.assertNotIn("never-print-this", str(self.output.call_args_list))
        for name in ("yeartrace-install.json", "mcp.json"):
            self.assertNotIn(b"never-print-this", (self.root / name).read_bytes())
        self.assertFalse((self.root / "data").exists())
        (self.root / "Diagnose.cmd").unlink()
        self.assertFalse(self.install().warnings)
        self.assertTrue((self.root / "Diagnose.cmd").is_file())
        self.assertEqual(self.backup.read_bytes(), original)
        self.assertFalse(self.uninstall().warnings)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.root.exists())

    def test_skip_integrations_creates_manual_import_files(self):
        self.install(skip=True)
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(
            (self.root / builder.SKILL_NAME).read_bytes(),
            (self.source / builder.SKILL_NAME).read_bytes(),
        )
        with zipfile.ZipFile(self.root / "YearTrace-Skill.zip") as archive:
            self.assertEqual(
                sorted(archive.namelist()), ["yeartrace/SKILL.md", "yeartrace/manifest.yaml"]
            )
        self.assertIn(b"yeartrace", (self.root / "mcp.json").read_bytes())

    def test_non_trial_manifest_never_promises_pricing_or_payment(self):
        path = self.source / setup.MANIFEST
        path.write_bytes(
            setup.encode(setup.strict_json(path.read_bytes()) | {"edition": "entitlements-v1"})
        )
        self.install(skip=True)
        for forbidden in ("试用版", "不收取授权费", "已收款", "已付款", "购买价格"):
            self.assertNotIn(forbidden, str(self.output.call_args_list))
        self.assertNotRegex(str(self.output.call_args_list), r"\d+\s*元")

    def test_config_parse_failures_do_not_rewrite_existing_json(self):
        for raw in (
            b'{"a": 1, "a": 2}',
            b'{"bad":NaN}',
            b"// comment\n{}",
            b"[]",
            b'{"mcpServers":null}',
            b'{"mcpServers":{"YearTrace":{}}}',
            b"\xff",
            b"",
        ):
            with self.subTest(raw=raw):
                self.config.write_bytes(raw)
                self.assertTrue(self.install().warnings)
                self.assertEqual(self.config.read_bytes(), raw)
                self.assertFalse(self.backup.exists())

    def test_unowned_entries_and_preexisting_skill_are_preserved(self):
        entry = {"mcpServers": {"yeartrace": setup.mcp_entry(self.app)}}
        self.config.write_bytes(setup.encode(entry))
        shutil.copytree(self.source / "skills" / "yeartrace", self.skill)
        self.install()
        self.uninstall()
        self.assertEqual(setup.strict_json(self.config.read_bytes()), entry)
        self.assertTrue((self.skill / "SKILL.md").is_file())

    def test_uninstall_retains_user_skill_changes_and_removes_only_its_server(self):
        self.config.write_text('{"theme":"blue"}', encoding="utf8")
        self.install()
        document = setup.strict_json(self.config.read_bytes())
        document["mcpServers"]["other"] = {"command": "local.exe"}
        self.config.write_bytes(setup.encode(document))
        (self.skill / "notes.md").write_text("my changes", encoding="utf8")
        self.assertTrue(self.uninstall().warnings)
        self.assertEqual(
            setup.strict_json(self.config.read_bytes()),
            {"theme": "blue", "mcpServers": {"other": {"command": "local.exe"}}},
        )
        self.assertTrue(self.backup.exists())
        self.assertTrue((self.skill / "notes.md").exists())

    def test_multiple_configs_with_manual_edits(self):
        custom = self.temp / "project" / ".workbuddy" / "mcp.json"
        self.install(path=custom)
        self.install()
        changed = b'{"mcpServers":{"yeartrace":{"command":"my-own.exe"}}}'
        self.config.write_bytes(changed)
        self.assertTrue(self.install().warnings)
        self.assertTrue(self.uninstall().warnings)
        self.assertFalse(custom.exists())
        self.assertEqual(self.config.read_bytes(), changed)

    def test_reinstall_after_removing_yeartrace_never_reverts_new_user_services(self):
        # Replacing a generated file must not make it safe to delete the new user configuration.
        self.install()
        replacement = b'{"mcpServers":{"additional":{"command":"my-server.exe"}}}'
        self.config.write_bytes(replacement)
        self.install()
        self.uninstall()
        self.assertEqual(self.config.read_bytes(), replacement)
        # A pre-existing backup from another install is never overwritten or consumed.
        self.backup.write_bytes(b"private old backup")
        self.assertFalse(self.install().warnings)
        self.uninstall()
        self.assertEqual(self.config.read_bytes(), replacement)
        self.assertEqual(self.backup.read_bytes(), b"private old backup")
        self.assertEqual(list(self.wb.glob("mcp.json.yeartrace.*.bak")), [])

    def test_uninstall_preserves_changed_jsonc_and_continues(self):
        self.install()
        changed = b"// Hand-edited config\n{}"
        self.config.write_bytes(changed)
        self.assertTrue(self.uninstall().warnings)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.config.read_bytes(), changed)

    def test_access_control_failure_keeps_the_original_without_a_secret_copy(self):
        original = b'{"mcpServers":{"other":{"env":{"api_token":"must-not-leak"}}}}'
        self.config.write_bytes(original)
        with patch.object(setup, "preserve_dacl", side_effect=PermissionError("ACL denied")):
            self.assertTrue(self.install().warnings)
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.backup.exists())
        self.assertEqual(list(self.wb.glob(".yeartrace-*")), [])
        self.assertNotIn("must-not-leak", str(self.output.call_args_list))

    def test_overlarge_configuration_is_preserved_without_parsing(self):
        with self.config.open("wb") as output:
            output.truncate(5 * 1024**2)
        self.assertTrue(self.install().warnings)
        self.assertEqual(self.config.stat().st_size, 5 * 1024**2)
        self.assertFalse(self.backup.exists())

    def test_hardlinked_configuration_is_not_copied(self):
        source = self.temp / "private-config.json"
        raw = b'{"other":{"env":{"token":"never-print-this"}}}'
        source.write_bytes(raw)
        self.config.hardlink_to(source)
        self.assertTrue(self.install().warnings)
        self.assertEqual(self.config.read_bytes(), raw)
        self.assertEqual(source.read_bytes(), raw)
        self.assertFalse(self.backup.exists())
        self.assertNotIn("never-print-this", str(self.output.call_args_list))

    def test_uninstall_keeps_concurrently_updated_config(self):
        self.config.write_bytes(b"{}")
        self.install()
        read = setup.mcp_config_bytes
        changed = b'{"new":"keep"}'
        calls = 0

        def change_on_second_read(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.config.write_bytes(changed)
            return read(path)

        with patch.object(setup, "mcp_config_bytes", side_effect=change_on_second_read):
            self.assertTrue(self.uninstall().warnings)
        self.assertEqual(self.config.read_bytes(), changed)
        self.assertEqual(self.backup.read_bytes(), b"{}")

    def test_staging_failure_does_not_replace_installed_version(self):
        self.install()
        self.fixture("0.2.0")
        self.probe.side_effect = RuntimeError("simulated failure")
        with self.assertRaisesRegex(RuntimeError, "simulated"):
            self.install()
        self.assertEqual(setup.verify(self.app)["version"], "0.1.0")
        self.assertFalse((self.root / "app.staging").exists())
        self.probe.side_effect = None
        self.install()
        self.assertEqual(setup.verify(self.app)["version"], "0.2.0")
        self.assertEqual((self.skill / "SKILL.md").read_text(encoding="utf8"), "0.2.0")

    @staticmethod
    def lock_error(code):
        exc = OSError("simulated Windows lock")
        exc.winerror = code
        return exc

    def test_temporary_stage_handle_releases_after_bounded_windows_retries(self):
        rename = os.rename
        failures = [self.lock_error(code) for code in (5, 32, 33)]

        def delayed(source, target):
            if source.name == "app.staging" and failures:
                raise failures.pop(0)
            return rename(source, target)

        with (
            patch.object(setup.os, "rename", side_effect=delayed),
            patch.object(setup.time, "sleep") as sleep,
        ):
            self.install(skip=True)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.05, 0.1, 0.2])
        self.assertEqual(setup.verify(self.app), setup.verify(self.source))
        self.assertFalse((self.root / "app.staging").exists())

    @unittest.skipUnless(os.name == "nt", "requires Windows directory sharing semantics")
    def test_real_directory_handle_released_before_retry(self):
        import ctypes as ct
        from ctypes.wintypes import DWORD, HANDLE, LPCWSTR

        kernel = ct.WinDLL("kernel32.dll", winmode=0x0800, use_last_error=True)
        kernel.CreateFileW.argtypes = [LPCWSTR, DWORD, DWORD, HANDLE, DWORD, DWORD, HANDLE]
        kernel.CreateFileW.restype = HANDLE
        kernel.CloseHandle.argtypes = [HANDLE]
        # Open our synthetic directory for listing. Share reads and writes but
        # deliberately omit FILE_SHARE_DELETE, the source of Windows rename races.
        handle = kernel.CreateFileW(str(self.source), 1, 3, None, 3, 0x02000000, None)
        if handle == HANDLE(-1).value:
            raise ct.WinError(ct.get_last_error())

        def release(*_):
            nonlocal handle
            if handle:
                kernel.CloseHandle(handle)
                handle = None

        target = self.temp / "moved"
        self.addCleanup(release)
        with patch.object(setup.time, "sleep", side_effect=release) as sleep:
            setup.move_directory(self.source, target)
        sleep.assert_called()
        self.assertEqual(setup.verify(target)["version"], "0.1.0")

    def test_persistent_lock_restores_previous_version_and_releases_for_repair(self):
        self.install()
        self.fixture("0.2.0")
        rename = os.rename

        def blocked(source, target):
            if source.name == "app.staging":
                raise self.lock_error(5)
            return rename(source, target)

        with (
            patch.object(setup.os, "rename", side_effect=blocked),
            patch.object(setup.time, "sleep") as sleep,
            self.assertRaises(OSError),
        ):
            self.install()
        self.assertEqual(sleep.call_count, len(setup._RENAME_DELAYS))
        self.assertLess(sum(call.args[0] for call in sleep.call_args_list), 3)
        self.assertEqual(setup.verify(self.app)["version"], "0.1.0")
        self.assertEqual((self.skill / "SKILL.md").read_bytes(), b"0.1.0")
        self.assertFalse((self.root / "app.previous").exists())
        self.install()
        self.assertEqual(setup.verify(self.app)["version"], "0.2.0")

    def test_retry_never_trusts_a_different_self_consistent_release(self):
        digest = setup.sha_file(self.source / setup.MANIFEST)
        with (
            patch.object(setup.os, "rename", side_effect=self.lock_error(32)) as move,
            patch.object(setup.time, "sleep", side_effect=lambda _: self.fixture("0.2.0")),
            self.assertRaisesRegex(ValueError, "清单"),
        ):
            setup.move_directory(self.source, self.temp / "target", manifest_sha=digest)
        move.assert_called_once()
        self.assertEqual(setup.verify(self.source)["version"], "0.2.0")

    def test_retry_refuses_a_new_target_and_does_not_retry_unrelated_errors(self):
        target = self.temp / "target"
        with (
            patch.object(setup.os, "rename", side_effect=self.lock_error(112)),
            patch.object(setup.time, "sleep") as sleep,
            self.assertRaises(OSError),
        ):
            setup.move_directory(self.source, target)
        sleep.assert_not_called()
        with (
            patch.object(setup.os, "rename", side_effect=self.lock_error(33)) as move,
            patch.object(setup.time, "sleep", side_effect=lambda _: target.mkdir()),
            self.assertRaisesRegex(ValueError, "并发"),
        ):
            setup.move_directory(self.source, target)
        move.assert_called_once()
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual(setup.verify(self.source)["version"], "0.1.0")

    def test_recover_interrupted_upgrade_before_and_after_swap(self):
        for after in (False, True):
            with self.subTest(after=after):
                first = self.install()
                self.fixture("0.3.0" if after else "0.2.0")
                first.state["pending"] = setup.sha((self.source / setup.MANIFEST).read_bytes())
                first.save()
                self.app.rename(self.root / "app.previous")
                if after:
                    shutil.copytree(self.source, self.app)
                else:
                    (self.root / "app.staging").mkdir()
                self.assertFalse(self.install().warnings)
                self.assertEqual(setup.verify(self.app), setup.verify(self.source))
                for name in ("app.previous", "app.staging"):
                    self.assertFalse((self.root / name).exists())

    def test_interrupted_same_version_repair_can_be_retried_without_deleting_data(self):
        self.install()
        personal = self.root / "data" / "archived.txt"
        personal.parent.mkdir()
        personal.write_bytes(b"keep")
        damaged = self.app / "yeartrace" / "__main__.py"
        damaged.unlink()
        self.probe.side_effect = RuntimeError("interrupted")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.install()
        self.assertFalse(damaged.exists())
        self.probe.side_effect = None
        self.install()
        self.assertEqual(setup.verify(self.app), setup.verify(self.source))
        self.assertEqual(personal.read_bytes(), b"keep")

    def test_unexpected_release_during_recovery_preserves_old_tree(self):
        current = self.install()
        self.fixture("0.2.0")
        current.state["pending"] = setup.sha_file(self.source / setup.MANIFEST)
        current.save()
        previous = self.root / "app.previous"
        self.app.rename(previous)
        self.fixture("0.3.0")
        shutil.copytree(self.source, self.app)
        with self.assertRaisesRegex(ValueError, "保留原版本"):
            self.install()
        self.assertEqual(setup.verify(previous)["version"], "0.1.0")
        self.assertEqual(setup.verify(self.app)["version"], "0.3.0")

    def test_tampered_source_is_rejected_before_smoke_test(self):
        (self.source / "yeartrace" / "__main__.py").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "完整性"):
            self.install()
        self.probe.assert_not_called()
        self.assertFalse(self.app.exists())
        self.assertFalse(self.config.exists())

    def test_manual_files_are_never_removed_by_repair_or_uninstall(self):
        self.install()
        personal = self.app / "我的材料.txt"
        personal.write_text("personal", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "额外文件"):
            self.install()
        with self.assertRaisesRegex(ValueError, "额外文件"):
            self.uninstall()
        self.assertEqual(personal.read_text(encoding="utf8"), "personal")
        self.assertTrue(self.config.exists())

    def test_archive_data_is_separate_from_the_managed_application(self):
        self.install()
        data = self.root / "data"
        data.mkdir()
        marker = data / "marker"
        marker.write_bytes(b"preserve")
        self.fixture("0.2.0")
        self.install()
        self.uninstall()
        self.assertEqual(marker.read_bytes(), b"preserve")
        self.uninstall(purge=True)
        self.assertEqual(marker.read_bytes(), b"preserve")
        self.install()
        self.uninstall(purge=True)
        self.assertFalse(marker.exists())

    def test_unknown_directory_is_never_claimed(self):
        self.app.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "安装记录"):
            self.install()
        self.uninstall(purge=True)
        self.assertTrue(self.app.is_dir())

    @unittest.skipIf(os.name == "nt", "symlink creation requires additional Windows privileges")
    def test_refuse_symlinked_integration_or_data(self):
        outside = self.temp / "outside"
        outside.mkdir()
        file = outside / "mcp.json"
        file.write_bytes(b"{}")
        self.config.symlink_to(file)
        self.assertTrue(self.install().warnings)
        self.assertEqual(file.read_bytes(), b"{}")
        (self.root / "data").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "链接"):
            self.uninstall(purge=True)
        self.assertTrue(file.exists())

    def test_refuse_traversal_and_concurrent_configuration_change(self):
        with self.assertRaises(ValueError):
            setup.plain(self.temp / ".." / "outside")
        self.config.write_bytes(b'{"changed":true}')
        with self.assertRaisesRegex(ValueError, "并发修改"):
            setup.atomic(self.config, b'{"new":true}', previous=b"{}", compare=True)
        self.assertEqual(self.config.read_bytes(), b'{"changed":true}')

    def test_installation_lock_prevents_competing_writers(self):
        with (
            self.owner().exclusive(),
            self.assertRaisesRegex(RuntimeError, "正在运行"),
            self.owner().exclusive(),
        ):
            self.fail("competing installer should not acquire lock")


class ReleaseIsolationTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.base / "模拟 分发"
        self.out.mkdir()
        self.version = tomllib.loads((builder.ROOT / "pyproject.toml").read_text("utf8"))["project"][
            "version"
        ]

    def emit(self, folder, edition="trial", *, version=None, zip_only=False, label=b"demo"):
        manifest = {"product": "YearTrace", "version": version or self.version, "format": 1}
        if edition:
            manifest["edition"] = edition
        app = {"app/manifest.json": builder.encode(manifest), "app/fixture": label}
        if edition == builder.COMMERCIAL:
            app["app/yeartrace/yeartrace-verify.exe"] = b"fixture"
        builder.make_zip(app, folder / builder.ZIP_NAME)
        names = [builder.ZIP_NAME, builder.SKILL_NAME, builder.PROMPT_NAME]
        if not zip_only:
            names.extend([builder.EXE_NAME, builder.BOOTSTRAP])
        for name in names[1:]:
            (folder / name).write_bytes(label)
        (folder / builder.CHECKSUMS).write_text(
            "".join(f"{builder.digest((folder / name).read_bytes())}  {name}\n" for name in names),
            "ascii",
        )

    def snapshot(self):
        return {item.name: item.read_bytes() for item in self.out.iterdir()}

    def test_commercial_cli_requires_separate_explicit_output_before_any_build(self):
        default = builder.ROOT / "dist"
        for requested in (None, default, default / "retail", default / ".." / "dist"):
            argv = ["build", "--commercial-public-key", "synthetic.pub"]
            if requested:
                argv.extend(["--out", str(requested)])
            with (
                self.subTest(output=requested),
                patch.object(sys, "argv", argv),
                patch.object(sys, "stderr", new_callable=io.StringIO) as errors,
                patch.object(builder, "build") as build,
                self.assertRaises(SystemExit) as stopped,
            ):
                builder.main()
            self.assertEqual(stopped.exception.code, 2)
            self.assertIn("--out", errors.getvalue())
            build.assert_not_called()
        self.assertEqual(builder.output_directory(None, False), default.resolve())
        self.assertEqual(builder.output_directory(self.out, True), self.out)

    def test_no_cross_edition_version_or_stale_exe_overwrites(self):
        for current, new, version, zip_only in (
            ("trial", builder.COMMERCIAL, None, False),
            (builder.COMMERCIAL, "trial", None, False),
            (None, builder.COMMERCIAL, None, False),
            ("trial", "trial", "0.0.0", False),
            ("trial", "trial", None, True),
        ):
            with self.subTest(current=current, target=new, version=version, zip_only=zip_only):
                self.emit(self.out, current, version=version)
                before = self.snapshot()
                with (
                    self.assertRaisesRegex(builder.OutputError, "--out"),
                    builder.release_target(self.out, new, zip_only),
                ):
                    self.fail("should refuse before building")
                self.assertEqual(self.snapshot(), before)

    def test_unrecognized_or_changed_files_and_concurrent_build_never_overwritten(self):
        for name in (*builder.RELEASE_FILES, builder.ZIP_NAME.lower()):
            file = self.out / name
            file.write_bytes(b"existing")
            with (
                self.assertRaises(builder.OutputError),
                builder.release_target(self.out, "trial", False),
            ):
                self.fail()
            self.assertEqual(file.read_bytes(), b"existing")
            file.unlink()
        self.emit(self.out)
        with (
            self.assertRaises(builder.OutputError),
            builder.release_target(self.out, "trial", False) as tmp,
        ):
            self.emit(tmp, label=b"new")
            with (
                self.assertRaises(builder.OutputError),
                builder.release_target(self.out, "trial", False),
            ):
                self.fail()
            (self.out / builder.EXE_NAME).write_bytes(b"changed concurrently")
        self.assertEqual((self.out / builder.EXE_NAME).read_bytes(), b"changed concurrently")
        self.assertFalse(list(self.out.glob(".yeartrace-*")))

    def test_legacy_trial_and_same_edition_rebuild_with_rollback_on_lock(self):
        self.emit(self.out, None)
        (self.out / "notes.md").write_bytes(b"preserve")
        with builder.release_target(self.out, "trial", False) as tmp:
            self.emit(tmp, label=b"new")
        self.assertEqual((self.out / builder.EXE_NAME).read_bytes(), b"new")
        self.assertEqual((self.out / "notes.md").read_bytes(), b"preserve")
        before = self.snapshot()
        rename = os.rename

        def occupied(source, target):
            if target == self.out / builder.EXE_NAME and not source.parent.name.startswith(
                ".yeartrace-"
            ):
                raise PermissionError("simulated shared executable")
            return rename(source, target)

        with (
            patch.object(builder.os, "rename", side_effect=occupied),
            self.assertRaisesRegex(builder.OutputError, "已恢复"),
            builder.release_target(self.out, "trial", False) as tmp,
        ):
            self.emit(tmp, label=b"staged")
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(builder.OutputError), builder.release_target(self.out, "trial", False):
            pass  # A missing new build cannot erase a previously verified distribution.
        self.assertEqual(self.snapshot(), before)


class BuildTests(unittest.TestCase):
    def test_skill_archive_is_isolated_repeatable_and_complete(self):
        entries = {
            "skills/yeartrace/SKILL.md": "年度核对".encode(),
            "skills/yeartrace/manifest.yaml": b"name: yeartrace",
            "skills/other/SKILL.md": b"unexpected",
            "docs/private.md": b"never",
        }
        archive = builder.skill_zip(entries)
        self.assertEqual(archive, builder.skill_zip(dict(reversed(entries.items()))))
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            self.assertEqual(z.namelist(), ["yeartrace/SKILL.md", "yeartrace/manifest.yaml"])
            for path in z.namelist():
                self.assertEqual(z.getinfo(path).compress_type, zipfile.ZIP_STORED)
                self.assertEqual(z.read(path), entries[f"skills/{path}"])
        del entries["skills/yeartrace/manifest.yaml"]
        with self.assertRaisesRegex(ValueError, "manifest"):
            builder.skill_zip(entries)

    def test_source_inventory_covers_locked_windows_assets(self):
        inventory = builder.source_inventory()
        self.assertEqual(set(inventory["bundled"]), set(builder.SOURCES))
        groups = inventory["optional_compatibility"]["windows-cp314"]
        for name in ("audio", "asr", "ocr", "whisper", "cuda"):
            group = groups[name]
            self.assertRegex(group["tree_sha256"], "^[a-f0-9]{64}$")
            for key in group["assets"]:
                asset = inventory["optional_downloads"][key]
                self.assertGreater(asset["bytes"], 0)
                self.assertTrue(asset["url"].startswith("https://"))

    def test_fixed_inputs_and_offline_cache_validation(self):
        dependencies = (builder.HERE / "test-requirements.txt").read_text("ascii")
        self.assertIn(f"pypdf=={builder.PYPDF}", dependencies)
        self.assertIn(builder.SOURCES[builder.PDF_WHL][1], dependencies)
        for url, digest in builder.SOURCES.values():
            self.assertTrue(url.startswith("https://"))
            self.assertRegex(digest, "^[a-f0-9]{64}$")
        with tempfile.TemporaryDirectory() as name:
            cache = Path(name)
            with self.assertRaises(FileNotFoundError):
                builder.fetch(builder.PY_ZIP, cache, offline=True)
            (cache / builder.PY_ZIP).write_bytes(b"incorrect")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                builder.fetch(builder.PY_ZIP, cache, offline=False)

    def test_dependency_archive_rejects_nonlocal_names(self):
        for member in (
            "../target",
            "C:/target",
            "/target",
            "..\\bad.py",
            "ads:payload",
            "lib//x",
            "lib/COM1.txt",
            "lib/aux",
            "dir /a",
            "lib/name.",
            "lib/?.md",
        ):
            with self.subTest(member=member):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as z:
                    z.writestr(member, b"unsafe")
                with self.assertRaises(ValueError):
                    builder.library_entries(data.getvalue(), "lib")

    def test_only_checked_synthetic_examples_are_distributed(self):
        for name, pin in builder.SAMPLES.items():
            self.assertEqual(builder.digest(builder.checked_sample(name)), pin)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            name = "examples/messages.jsonl"
            source = root / name
            source.parent.mkdir()
            original = builder.checked_sample(name)
            with patch.object(builder, "ROOT", root):
                source.write_bytes(original.replace(b"\n", b"\r\n"))
                self.assertEqual(builder.checked_sample(name), original)
                source.write_bytes(b"local chat, should never ship")
                with self.assertRaisesRegex(ValueError, "隐私"):
                    builder.checked_sample(name)

    def test_deterministic_zip_and_case_collision_check(self):
        with tempfile.TemporaryDirectory() as name:
            target = Path(name) / builder.ZIP_NAME
            builder.make_zip({"a": b"1", "b": b"2"}, target)
            before = target.read_bytes()
            builder.make_zip({"b": b"2", "a": b"1"}, target)
            self.assertEqual(target.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, "Windows"):
                builder.make_zip({"a": b"1", "A": b"2"}, target)


if __name__ == "__main__":
    unittest.main()
