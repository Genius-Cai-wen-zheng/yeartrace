"""Windows UIA integration on an in-process synthetic form, never a client session.

Compile the unmodified embedded C# next to a test-only fixture. The public entry
must reject PowerShell. Unit-test the inner reader independently on the fixture
itself, with no caller-selected process, window, UI element or input text.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from yeartrace import visible

_HEADER = r"""#requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    [Console]::Out.Write('policy')
    exit 0
}
Add-Type -AssemblyName WindowsBase,UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing
$refs = @(
    [System.Diagnostics.Process].Assembly.Location,
    [System.Windows.Rect].Assembly.Location,
    [System.Windows.Automation.AutomationElement].Assembly.Location,
    [System.Windows.Automation.ControlType].Assembly.Location,
    [System.Windows.Forms.Form].Assembly.Location,
    [System.Drawing.Point].Assembly.Location
)
Add-Type -ReferencedAssemblies $refs -TypeDefinition @'
using System.Threading;
using System.Reflection;
using Forms = System.Windows.Forms;
"""

_FIXTURE = r"""
public sealed class SyntheticPanel : Forms.Form
{
    const string Expected = "2025 \u5408\u6210\u6837\u672c";
    const string Caption = "YearTrace UIA fixture";
    readonly Forms.Label sample;
    IntPtr hwnd, sampleHandle;
    System.Drawing.Point samplePoint;
    protected override bool ShowWithoutActivation { get { return true; } }

    private SyntheticPanel()
    {
        Text = Caption;
        ShowInTaskbar = false;
        FormBorderStyle = Forms.FormBorderStyle.None;
        StartPosition = Forms.FormStartPosition.CenterScreen;
        AutoScaleMode = Forms.AutoScaleMode.None;
        ClientSize = new System.Drawing.Size(360, 205);
        sample = new Forms.Label { Text = Expected, AutoSize = false };
        AddRow(sample, 12);
        AddRow(new Forms.TextBox { Text = "synthetic input" }, 50);
        AddRow(new Forms.TextBox { Text = "synthetic secret", UseSystemPasswordChar = true }, 88);
        AddRow(new Forms.Button { Text = "synthetic button" }, 126);
        AddRow(new Forms.Label { Text = "synthetic hidden", Visible = false }, 164);
    }
    private void AddRow(Forms.Control control, int y)
    {
        control.SetBounds(20, y, 310, 26);
        Controls.Add(control);
    }

    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr hwnd, out int pid);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(System.Drawing.Point point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, int kind);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr hwnd, int name, out uint value, int size);

    // Called on a separate MTA while the STA keeps processing its own events.
    // This method is private and obtains all handles from this form, never from
    // its caller, the command line, a selector, window enumeration or a title.
    private string Check()
    {
        int pid, labelOwner;
        int thread = GetWindowThreadProcessId(hwnd, out pid);
        using (Process own = Process.GetCurrentProcess())
        using (var hash = SHA256.Create())
        {
            if (thread == 0 || pid != own.Id ||
                GetWindowThreadProcessId(sampleHandle, out labelOwner) != thread ||
                labelOwner != own.Id) return "owner";
            string digest = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(Caption))).Replace("-", "");
            if (YearTraceVisible.Read(hwnd.ToInt64(), pid, thread,
               own.StartTime.ToFileTimeUtc(), digest) != null) return "identity";
        }
        uint cloaked;
        if (DwmGetWindowAttribute(hwnd, 14, out cloaked, 4) != 0 || cloaked != 0) return "desktop";
        // A locked desktop may still report UserInteractive. Probe one point
        // of our own label before attempting any AutomationElement operation.
        IntPtr front = WindowFromPoint(samplePoint);
        if (front == IntPtr.Zero || GetAncestor(front, 2) != hwnd) return "covered";
        var root = AutomationElement.FromHandle(hwnd);
        var label = AutomationElement.FromHandle(sampleHandle);
        if (root == null || label == null || root.Current.ProcessId != pid ||
            label.Current.ProcessId != pid || root.Current.NativeWindowHandle != hwnd.ToInt32())
            return "owner";
        var box = label.Current.BoundingRectangle;
        if (root.Current.IsOffscreen || label.Current.IsOffscreen || box.IsEmpty ||
            !root.Current.BoundingRectangle.Contains(box)) return "desktop";
        // Test only the fixture's own geometry. No properties of an occluder are inspected.
        foreach (double x in new double[] { box.Left + 1, box.Right - 1, box.Left + box.Width / 2 })
        foreach (double y in new double[] { box.Top + 1, box.Bottom - 1, box.Top + box.Height / 2 })
        {
            IntPtr at = WindowFromPoint(new System.Drawing.Point((int)x, (int)y));
            if (at == IntPtr.Zero || GetAncestor(at, 2) != hwnd) return "covered";
        }
        if (label.Current.ControlType != ControlType.Text || label.Current.Name != Expected)
            return "label";
        // Only the inner traversal is under test here. The production process,
        // publisher and selection checks above remain in force on the public Read.
        var readerType = typeof(YearTraceVisible).GetNestedType("Reader", BindingFlags.NonPublic);
        var reader = Activator.CreateInstance(readerType, true);
        readerType.GetField("hwnd").SetValue(reader, hwnd);
        readerType.GetField("pid").SetValue(reader, pid);
        readerType.GetField("thread").SetValue(reader, thread);
        readerType.GetField("title").SetValue(reader, Caption);
        readerType.GetMethod("Walk").Invoke(reader, new object[] {root, root.Current.BoundingRectangle, 0});
        var result = (YearTraceVisible.Capture)readerType.GetField("output").GetValue(reader);
        if (result.truncated || result.rows.Count != 1 || result.rows[0] != Expected) return "rows";
        return "ok";
    }

    public static string Run()
    {
        if (!Environment.UserInteractive || Process.GetCurrentProcess().SessionId == 0 ||
            Forms.Screen.PrimaryScreen == null || Forms.Screen.PrimaryScreen.WorkingArea.Width < 400 ||
            Forms.Screen.PrimaryScreen.WorkingArea.Height < 250) return "desktop";
        string result = "timeout";
        using (var panel = new SyntheticPanel())
        {
            panel.Shown += delegate {
                panel.BeginInvoke(new Action(delegate {
                    panel.Update();
                    panel.hwnd = panel.Handle;
                    panel.sampleHandle = panel.sample.Handle;
                    panel.samplePoint = panel.sample.PointToScreen(new System.Drawing.Point(10, 10));
                    var worker = new Thread(delegate() {
                        try { result = panel.Check(); }
                        catch (Exception) { result = "uia"; }
                        finally {
                            try { panel.BeginInvoke(new Action(panel.Close)); }
                            catch (InvalidOperationException) { }
                        }
                    });
                    worker.IsBackground = true;
                    worker.SetApartmentState(ApartmentState.MTA);
                    worker.Start();
                }));
            };
            Forms.Application.Run(panel);
        }
        return result;
    }
}
"""

_FOOTER = r"""'@
[Console]::Out.Write([SyntheticPanel]::Run())
"""


def _script():
    # No string replacements or changes to the production C# declaration.
    helper = visible._HELPER.read_text("utf8")
    _, marker, rest = helper.partition("-TypeDefinition @'\n")
    source, end, _ = rest.partition("\n'@")
    if not marker or not end or not source.startswith("using System;"):
        raise ValueError("Cannot locate the native UIA component")
    return _HEADER + source + "\n" + _FIXTURE + _FOOTER


class NativeVisibleTests(unittest.TestCase):
    def test_fixture_has_no_external_window_or_data_selection(self):
        self.assertIn("public static class YearTraceVisible", _script())
        self.assertIn("YearTraceVisible.Read(", _FIXTURE)
        for denied in (
            "YearTraceVisible.Windows(",
            "GetProcesses",
            "EnumWindows",
            "EnumThreadWindows",
            "RootElement",
            "FocusedElement",
            "GetForegroundWindow",
            "FindWindow",
            "SendKeys",
            "Clipboard",
            "GetEnvironmentVariable",
            "ReadLine",
            "ExecutionPolicy",
        ):
            self.assertNotIn(denied, _HEADER + _FIXTURE + _FOOTER)

    @unittest.skipUnless(
        os.name == "nt"
        and (
            os.environ.get("GITHUB_ACTIONS") == "true"
            or os.environ.get("YEARTRACE_TEST_VISIBLE_NATIVE") == "1"
        ),
        "requires Windows CI or explicit opt-in to a short-lived synthetic window",
    )
    def test_public_guard_rejects_fixture_and_reader_only_returns_visible_label(self):
        shell = visible._system_shell()
        with tempfile.TemporaryDirectory(prefix="yeartrace-uia-") as folder:
            script = Path(folder) / "SyntheticPanel.ps1"
            script.write_text(_script(), encoding="utf-8-sig")
            process = subprocess.run(
                [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-File", str(script)],
                cwd=shell.parent,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=25,
                check=False,
            )
        if process.returncode and b"PSSecurityException" in process.stderr:
            self.skipTest("Windows PowerShell policy prevents local scripts")
        self.assertEqual(process.returncode, 0, "Windows synthetic UIA fixture did not run")
        reason = process.stdout.strip()
        if reason in (b"desktop", b"covered", b"policy"):
            self.skipTest("Synthetic window unavailable: " + reason.decode("ascii"))
        if reason != b"ok":
            stage = (
                reason.decode("ascii")
                if reason in {b"owner", b"identity", b"label", b"rows", b"uia", b"timeout"}
                else "unknown"
            )
            self.fail("Synthetic UIA check failed at stage " + stage)


if __name__ == "__main__":
    unittest.main()
