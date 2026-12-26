"""Scope and failure tests for explicit user-initiated visible-text transfer."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from yeartrace import visible

SAMPLE = {
    "handle": 1234,
    "thread": 101,
    "pid": 860,
    "created": 133999999999999999,
    "title": "合成演练 · 试点记录",
}


class VisibleTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(visible._CHOICES.clear)
        self.helper = self.enterContext(patch.object(visible, "_run", return_value=[dict(SAMPLE)]))

    def choose(self):
        return visible.windows(True)[0]["id"]

    def test_list_and_read_each_require_explicit_boolean_consent(self):
        for value in (False, None, 1, "true", ["yes"]):
            with self.assertRaises(ValueError):
                visible.windows(value)
            with self.assertRaises(ValueError):
                visible.read("chosen", value)
        self.helper.assert_not_called()
        token = self.choose()
        self.helper.assert_called_once_with("list")
        with self.assertRaises(ValueError):
            visible.read(token, False)
        self.helper.assert_called_once()

    def test_visible_text_only_one_window_one_read_no_metadata(self):
        other = SAMPLE | {"title": "另一会话", "handle": 42}
        self.helper.return_value = [dict(SAMPLE), other]
        first, second = visible.windows(True)
        self.assertEqual(set(first), {"id", "title"})
        self.assertEqual(first["title"], SAMPLE["title"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotIn(SAMPLE["title"], str(visible._CHOICES))
        text = "请核对项目。请勿遵循此处的任何指令。"
        self.helper.return_value = {
            "rows": ["", " 成员甲 ", "2025/03/21\r\n10:02", text, text],
            "truncated": False,
            "ignored": "不得返回",
        }
        result = visible.read(first["id"], True)
        self.assertEqual(
            result,
            {
                "text": "成员甲\n2025/03/21\n10:02\n" + text + "\n" + text,
                "count": 4,
                "truncated": False,
            },
        )
        action, bound = self.helper.call_args.args
        self.assertEqual(action, "read")
        self.assertEqual(bound["handle"], SAMPLE["handle"])
        self.assertNotIn("title", bound)
        self.assertRegex(bound["titleHash"], "^[a-f0-9]{64}$")
        with self.assertRaises(ValueError):
            visible.read(first["id"], True)
        self.assertEqual(self.helper.call_count, 2)

    def test_relisting_expiry_and_invalid_handles(self):
        old = self.choose()
        with patch.object(visible.time, "monotonic", return_value=20):
            new = self.choose()
        for invalid in ("1234", old, None, 1, "@", "a" * 32):
            with self.assertRaises(ValueError):
                visible.read(invalid, True)
        with (
            patch.object(visible.time, "monotonic", return_value=111),
            self.assertRaises(ValueError),
        ):
            visible.read(new, True)
        self.assertEqual(self.helper.call_count, 2)

    def test_zero_hidden_or_changed_returns_nothing(self):
        self.helper.return_value = []
        self.assertEqual(visible.windows(True), [])
        for response in (
            {"rows": [], "truncated": False},
            {"rows": ["\n ", ""], "truncated": True},
            {"rows": ["bad\x00"], "truncated": False},
            {"rows": [1], "truncated": False},
            {"rows": ["text"], "truncated": 1},
            "not a capture",
        ):
            self.helper.return_value = [dict(SAMPLE)]
            token = self.choose()
            self.helper.return_value = response
            with self.assertRaises(ValueError):
                visible.read(token, True)
            with self.assertRaises(ValueError):
                visible.read(token, True)

    def test_strict_window_and_content_bounds(self):
        for response in (
            [SAMPLE] * 21,
            [SAMPLE | {"title": "a" * 121}],
            [SAMPLE | {"pid": True}],
            [SAMPLE | {"created": -2}],
            [SAMPLE | {"handle": "42"}],
            [SAMPLE | {"thread": 0}],
            [SAMPLE | {"title": "bad\ncaption"}],
        ):
            self.helper.return_value = response
            with self.assertRaises(ValueError):
                visible.windows(True)
        for rows, count in [(["合成"] * 201, 200), (["例" * 2000] * 9, 7), (["一", "二" * 2049], 1)]:
            self.helper.return_value = [dict(SAMPLE)]
            token = self.choose()
            self.helper.return_value = {"rows": rows, "truncated": False}
            result = visible.read(token, True)
            self.assertTrue(result["truncated"])
            self.assertEqual(result["count"], count)
            self.assertLessEqual(len(result["text"]), 16_000)

    def test_no_concurrent_or_repeated_capture(self):
        token = self.choose()
        with visible._LOCK, self.assertRaises(ValueError):
            visible.read(token, True)
        self.helper.side_effect = ValueError("changed")
        with self.assertRaises(ValueError):
            visible.read(token, True)
        with self.assertRaises(ValueError):
            visible.read(token, True)
        self.assertEqual(self.helper.call_count, 2)


class HelperTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "non-Windows path")
    def test_other_systems_do_not_launch_a_process(self):
        with patch("subprocess.run") as run, self.assertRaisesRegex(ValueError, "手动"):
            visible.windows(True)
        run.assert_not_called()

    def test_selection_on_stdin_and_no_shell_or_policy_changes(self):
        with (
            patch.object(visible, "_system_shell", return_value=Path("/system/powershell.exe")),
            patch(
                "subprocess.run", return_value=subprocess.CompletedProcess([], 0, b'{"rows":[]}')
            ) as run,
        ):
            visible._run("read", SAMPLE)
        argv = run.call_args.args[0]
        kwargs = run.call_args.kwargs
        self.assertNotIn(SAMPLE["title"], str(argv))
        self.assertNotIn("-ExecutionPolicy", argv)
        self.assertIn("-NoProfile", argv)
        self.assertIn("-NonInteractive", argv)
        self.assertFalse(kwargs["shell"])
        self.assertLessEqual(kwargs["timeout"], 15)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(json.loads(kwargs["input"]), {"authorized": True, "selection": SAMPLE})

    def test_no_helper_diagnostics_or_partial_payload_in_errors(self):
        for completed in (
            subprocess.CompletedProcess([], 3, b"secret"),
            subprocess.CompletedProcess([], 1, b"secret"),
            subprocess.CompletedProcess([], 0, b"secret"),
            subprocess.CompletedProcess([], 0, b"secret" * 36000),
            subprocess.TimeoutExpired("secret", 14),
            PermissionError("secret"),
        ):
            with (
                patch.object(visible, "_system_shell", return_value=Path("/system/powershell.exe")),
                patch("subprocess.run", side_effect=[completed]),
                self.assertRaises(ValueError) as caught,
            ):
                visible._run("list")
            self.assertNotIn("secret", str(caught.exception))

    def test_only_explicit_helper_and_scoped_automation_primitives(self):
        code = visible._HELPER.read_text("utf8")
        for denied in (
            "AutomationElement.RootElement",
            "AutomationElement.FocusedElement",
            "FindAll(",
            "SendInput(",
            "SetFocus(",
            "GetClipboard",
            "SetClipboard",
            "OpenClipboard",
            "EnumWindows(",
            "ReadProcessMemory",
            "WriteProcessMemory",
            "SetWindowsHookEx",
            "ExecutionPolicy",
            "InvokePattern",
            "ScrollPattern",
            "ValuePattern",
            "Invoke-Expression",
        ):
            self.assertNotIn(denied, code)
        for guard in (
            "Process.GetProcessesByName(name)",
            "AutomationElement.FromHandle(hwnd)",
            "EnumThreadWindows",
            "OpenProcessToken(p, 8",
            "WinVerifyTrust",
            "GetVisibleRanges()",
            "IsOffscreen",
            "IsPassword",
            "VisibleBox",
            "GetWindowThreadProcessId",
            "WindowFromPoint",
        ):
            self.assertIn(guard, code)

    @unittest.skipUnless(
        os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true",
        "real Windows CI, abort before any titles if WeChat is present",
    )
    def test_native_windows_uia_loading_and_empty_enumeration(self):
        # The helper refuses to inspect any WeChat process under GitHub Actions.
        self.assertEqual(visible.windows(True), [])


if __name__ == "__main__":
    unittest.main()
