#requires -Version 5.1
# No profiles, automation actions, global UI tree, clipboard, screenshots or network.
param([Parameter(Mandatory=$true)][ValidateSet('list','read')][string]$Mode)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') { exit 2 }
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    Add-Type -AssemblyName WindowsBase, UIAutomationClient, UIAutomationTypes, System.Web.Extensions
    $json = [System.Web.Script.Serialization.JavaScriptSerializer]::new()
    $request = $json.DeserializeObject([Console]::In.ReadLine())
    if ($request.authorized -isnot [bool] -or -not $request.authorized) { exit 2 }
    $refs = @(
        [System.Diagnostics.Process].Assembly.Location,
        [System.Windows.Rect].Assembly.Location,
        [System.Windows.Automation.AutomationElement].Assembly.Location,
        [System.Windows.Automation.ControlType].Assembly.Location
    )
    Add-Type -ReferencedAssemblies $refs -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Windows;
using System.Windows.Automation;

public static class YearTraceVisible
{
    public sealed class WindowInfo
    {
        public long handle, created;
        public int pid, thread;
        public string title;
    }
    public sealed class Capture
    {
        public List<string> rows = new List<string>();
        public bool truncated;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustFile { public uint size; public IntPtr path, file, subject; }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustData
    {
        public uint size;
        public IntPtr policy, sip;
        public uint ui, revocation, choice;
        public IntPtr file;
        public uint action;
        public IntPtr state, url;
        public uint flags, context;
        public IntPtr settings;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustCert { public uint size; public IntPtr cert; }
    [StructLayout(LayoutKind.Sequential)]
    struct PointXY { public int x, y; }
    [StructLayout(LayoutKind.Sequential)]
    struct Edges { public int left, top, right, bottom; }
    delegate bool WindowCallback(IntPtr hwnd, IntPtr ignored);

    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint rights, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern bool GetProcessTimes(IntPtr process, out long start, out long end, out long kernel, out long user);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr p, uint flags, StringBuilder path, ref int size);
    [DllImport("advapi32.dll")] static extern bool OpenProcessToken(IntPtr process, uint rights, out IntPtr token);
    [DllImport("wintrust.dll", ExactSpelling=true)] static extern int WinVerifyTrust(IntPtr owner, ref Guid action, ref TrustData data);
    [DllImport("wintrust.dll")] static extern IntPtr WTHelperProvDataFromStateData(IntPtr state);
    [DllImport("wintrust.dll")] static extern IntPtr WTHelperGetProvSignerFromChain(IntPtr provider, uint index, bool counter, uint i);
    [DllImport("wintrust.dll")] static extern IntPtr WTHelperGetProvCertFromChain(IntPtr signer, uint i);
    [DllImport("crypt32.dll", CharSet=CharSet.Unicode)] static extern uint CertGetNameString(IntPtr context, uint type, uint flags, [MarshalAs(UnmanagedType.LPStr)] string oid, StringBuilder result, uint capacity);

    [DllImport("user32.dll")] static extern bool EnumThreadWindows(int tid, WindowCallback cb, IntPtr data);
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr hwnd, out int pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out Edges rect);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder result, int length);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(PointXY pt);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint kind);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr hwnd, int name, out uint value, int size);

    // Verify the Authenticode publisher using only local trust information. A
    // matching executable name, path or version resource alone is insufficient.
    static bool TrustedPublisher(string path)
    {
        Guid policy = new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");
        TrustFile file = new TrustFile();
        TrustData data = new TrustData();
        file.size = (uint)Marshal.SizeOf(typeof(TrustFile));
        file.path = Marshal.StringToCoTaskMemUni(path);
        try
        {
            data.size = (uint)Marshal.SizeOf(typeof(TrustData));
            data.ui = 2; data.choice = 1; data.action = 1;
            data.flags = 0x1000; // WTD_CACHE_ONLY_URL_RETRIEVAL
            data.file = Marshal.AllocHGlobal((int)file.size);
            Marshal.StructureToPtr(file, data.file, false);
            if (WinVerifyTrust(new IntPtr(-1), ref policy, ref data) != 0 || data.state == IntPtr.Zero) return false;
            IntPtr provider = WTHelperProvDataFromStateData(data.state);
            if (provider == IntPtr.Zero) return false;
            IntPtr signer = WTHelperGetProvSignerFromChain(provider, 0, false, 0);
            if (signer == IntPtr.Zero) return false;
            IntPtr chain = WTHelperGetProvCertFromChain(signer, 0);
            if (chain == IntPtr.Zero) return false;
            IntPtr cert = ((TrustCert)Marshal.PtrToStructure(chain, typeof(TrustCert))).cert;
            if (cert == IntPtr.Zero) return false;
            StringBuilder org = new StringBuilder(240);
            if (CertGetNameString(cert, 3, 0, "2.5.4.10", org, (uint)org.Capacity) <= 1) return false;
            string company = org.ToString().Normalize(NormalizationForm.FormKC).Replace(" ", "").ToLowerInvariant();
            return company == "tencenttechnology(shenzhen)companylimited" ||
                   company == "tencenttechnology(shenzhen)co.,ltd." ||
                   company == "\u817e\u8baf\u79d1\u6280(\u6df1\u5733)\u6709\u9650\u516c\u53f8";
        }
        finally
        {
            if (data.state != IntPtr.Zero)
            {
                data.action = 2;
                WinVerifyTrust(new IntPtr(-1), ref policy, ref data);
            }
            if (data.file != IntPtr.Zero) Marshal.FreeHGlobal(data.file);
            Marshal.FreeCoTaskMem(file.path);
        }
    }

    static bool Allowed(string name)
    {
        return String.Equals(name, "Weixin", StringComparison.OrdinalIgnoreCase) ||
               String.Equals(name, "WeChat", StringComparison.OrdinalIgnoreCase);
    }

    // PROCESS_QUERY_LIMITED_INFORMATION and TOKEN_QUERY only. No VM access.
    static long Identity(Process candidate, int session, SecurityIdentifier user)
    {
        if (candidate.SessionId != session || !Allowed(candidate.ProcessName)) return 0;
        IntPtr p = OpenProcess(0x1000, false, candidate.Id);
        if (p == IntPtr.Zero) return 0;
        IntPtr token = IntPtr.Zero;
        try
        {
            if (!OpenProcessToken(p, 8, out token)) return 0;
            using (WindowsIdentity owner = new WindowsIdentity(token))
                if (!user.Equals(owner.User)) return 0;
            int length = 2048;
            StringBuilder buffer = new StringBuilder(length);
            if (!QueryFullProcessImageName(p, 0, buffer, ref length)) return 0;
            string path = buffer.ToString();
            if (path.Length < 4 || path[1] != ':' || path[2] != '\\' ||
                new DriveInfo(path.Substring(0, 3)).DriveType != DriveType.Fixed ||
                !String.Equals(Path.GetFileName(path), candidate.ProcessName + ".exe", StringComparison.OrdinalIgnoreCase)) return 0;
            if (!TrustedPublisher(path)) return 0;
            FileVersionInfo info = FileVersionInfo.GetVersionInfo(path);
            if (!String.IsNullOrWhiteSpace(info.OriginalFilename))
            {
                if (!String.Equals(info.OriginalFilename.Trim(), Path.GetFileName(path), StringComparison.OrdinalIgnoreCase)) return 0;
            }
            else if (!Allowed(info.ProductName) && info.ProductName != "\u5fae\u4fe1") return 0;
            long created, end, kernel, cpu;
            return GetProcessTimes(p, out created, out end, out kernel, out cpu) ? created : 0;
        }
        finally
        {
            if (token != IntPtr.Zero) CloseHandle(token);
            CloseHandle(p);
        }
    }

    static string Title(IntPtr hwnd, int pid, int tid)
    {
        int actual;
        uint cloaked;
        Edges box;
        if (GetWindowThreadProcessId(hwnd, out actual) != tid || actual != pid ||
            !IsWindowVisible(hwnd) || IsIconic(hwnd) || GetAncestor(hwnd, 2) != hwnd ||
            DwmGetWindowAttribute(hwnd, 14, out cloaked, 4) != 0 || cloaked != 0 ||
            !GetWindowRect(hwnd, out box) || box.right-box.left < 160 || box.bottom-box.top < 100) return null;
        StringBuilder title = new StringBuilder(122);
        int size = GetWindowText(hwnd, title, title.Capacity);
        if (size < 1 || size > 120) return null;
        string value = title.ToString().Trim();
        foreach (char ch in value) if (Char.IsControl(ch)) return null;
        return value.Length == 0 ? null : value;
    }

    public static List<WindowInfo> Windows(bool requireEmpty)
    {
        var result = new List<WindowInfo>();
        var watch = Stopwatch.StartNew();
        int session = Process.GetCurrentProcess().SessionId;
        SecurityIdentifier user;
        using (WindowsIdentity me = WindowsIdentity.GetCurrent()) user = me.User;
        int inspected = 0;
        foreach (string name in new string[] { "Weixin", "WeChat" })
        {
            foreach (Process p in Process.GetProcessesByName(name))
            using (p)
            {
                // The CI smoke test must never inspect a real user's titles.
                if (requireEmpty) throw new InvalidOperationException();
                if (++inspected > 16 || result.Count >= 20 || watch.ElapsedMilliseconds > 4500) return result;
                try
                {
                    long created = Identity(p, session, user);
                    if (created == 0) continue;
                    int pid = p.Id;
                    int threads = 0;
                    foreach (ProcessThread thread in p.Threads)
                    {
                        if (++threads > 128 || watch.ElapsedMilliseconds > 4500 || result.Count >= 20) break;
                        int tid = thread.Id;
                        EnumThreadWindows(tid, delegate(IntPtr hwnd, IntPtr ignored) {
                            string title = Title(hwnd, pid, tid);
                            if (title != null) result.Add(new WindowInfo {
                                handle = hwnd.ToInt64(), created = created, pid = pid, thread = tid, title = title
                            });
                            return result.Count < 20 && watch.ElapsedMilliseconds <= 4500;
                        }, IntPtr.Zero);
                    }
                }
                catch (Exception) { /* client exited, inaccessible or untrusted */ }
            }
        }
        return result;
    }

    static bool OnTop(IntPtr hwnd, double x, double y)
    {
        PointXY point = new PointXY { x = (int)Math.Floor(x), y = (int)Math.Floor(y) };
        IntPtr at = WindowFromPoint(point);
        return at != IntPtr.Zero && GetAncestor(at, 2) == hwnd;
    }
    static bool VisibleBox(IntPtr hwnd, Rect r, Rect clip)
    {
        if (r.IsEmpty || !clip.Contains(r) || r.Width < 3 || r.Height < 3 ||
            r.Width > 8192 || r.Height > 8192) return false;
        return OnTop(hwnd, r.Left+1, r.Top+1) && OnTop(hwnd, r.Right-1, r.Top+1) &&
               OnTop(hwnd, r.Left+1, r.Bottom-1) && OnTop(hwnd, r.Right-1, r.Bottom-1) &&
               OnTop(hwnd, r.Left+r.Width/2, r.Top+r.Height/2);
    }

    sealed class Reader
    {
        public readonly Capture output = new Capture();
        public IntPtr hwnd;
        public int pid, thread;
        public string title;
        int visited, characters;
        readonly Stopwatch watch = Stopwatch.StartNew();
        readonly TreeWalker walker = TreeWalker.RawViewWalker;

        bool Limit()
        {
            if (visited >= 1200 || output.rows.Count >= 200 || characters >= 16000 ||
                watch.ElapsedMilliseconds >= 3500)
            {
                output.truncated = true;
                return true;
            }
            return false;
        }
        string VisibleText(AutomationElement el)
        {
            object pattern;
            if (!el.TryGetCurrentPattern(TextPattern.Pattern, out pattern))
                return el.Current.Name; // visible text-only leaf, never a parent or edit control
            var ranges = ((TextPattern)pattern).GetVisibleRanges();
            if (ranges == null || ranges.Length == 0) return null;
            if (ranges.Length > 16) { output.truncated = true; return null; }
            var text = new StringBuilder();
            foreach (var range in ranges)
            {
                if (Limit()) return null;
                string value = range.GetText(2049);
                if (value.Length + text.Length > 2048) { output.truncated = true; return null; }
                text.Append(value);
            }
            return text.ToString();
        }
        public void Walk(AutomationElement el, Rect clip, int depth)
        {
            if (Limit()) return;
            visited++;
            if (depth > 16) { output.truncated = true; return; }
            if (el.Current.ProcessId != pid || el.Current.IsOffscreen || el.Current.IsPassword) return;
            ControlType type = el.Current.ControlType;
            if (depth > 0 && (type == ControlType.Window || type == ControlType.Edit ||
                type == ControlType.Button || type == ControlType.Menu || type == ControlType.MenuBar ||
                type == ControlType.ToolBar || type == ControlType.TitleBar || type == ControlType.Tab ||
                type == ControlType.ToolTip || type == ControlType.ScrollBar)) return;
            Rect box = el.Current.BoundingRectangle;
            if (box.IsEmpty || !box.IntersectsWith(clip)) return;
            AutomationElement child = walker.GetFirstChild(el);
            if (child == null && (type == ControlType.Text || type == ControlType.ListItem))
            {
                if (!VisibleBox(hwnd, box, clip) || Limit()) return;
                if (Title(hwnd, pid, thread) != title) throw new InvalidOperationException();
                string part = VisibleText(el);
                if (String.IsNullOrWhiteSpace(part)) return;
                part = part.Trim();
                if (part.Length > 2048 || characters + part.Length + 1 > 16000)
                {
                    output.truncated = true;
                    return;
                }
                if (el.Current.IsOffscreen || el.Current.IsPassword ||
                    !VisibleBox(hwnd, el.Current.BoundingRectangle, clip)) return;
                output.rows.Add(part);
                characters += part.Length + 1;
                return;
            }
            clip.Intersect(box);
            while (child != null && !Limit())
            {
                Walk(child, clip, depth+1);
                if (Limit()) return;
                child = walker.GetNextSibling(child);
            }
        }
    }

    public static Capture Read(long handle, int pid, int thread, long created, string titleHash)
    {
        IntPtr hwnd = new IntPtr(handle);
        using (Process process = Process.GetProcessById(pid))
        using (WindowsIdentity me = WindowsIdentity.GetCurrent())
        {
            if (Identity(process, Process.GetCurrentProcess().SessionId, me.User) != created ||
                created <= 0) return null;
            string title = Title(hwnd, pid, thread);
            if (title == null) return null;
            using (var hash = SHA256.Create())
            {
                string expected = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(title))).Replace("-", "");
                if (!String.Equals(expected, titleHash, StringComparison.OrdinalIgnoreCase)) return null;
            }
            AutomationElement root = AutomationElement.FromHandle(hwnd);
            if (root == null || root.Current.ProcessId != pid ||
                root.Current.NativeWindowHandle != hwnd.ToInt32()) return null;
            var reader = new Reader { hwnd = hwnd, pid = pid, thread = thread, title = title };
            reader.Walk(root, root.Current.BoundingRectangle, 0);
            if (Title(hwnd, pid, thread) != title) return null;
            return reader.output;
        }
    }
}
'@
    if ($Mode -eq 'list') {
        $noClient = $env:GITHUB_ACTIONS -eq 'true'
        $result = [YearTraceVisible]::Windows($noClient)
    } else {
        if ($env:GITHUB_ACTIONS -eq 'true') { exit 3 }
        $selection = $request.selection
        $result = [YearTraceVisible]::Read($selection.handle, $selection.pid, $selection.thread,
                                            $selection.created, $selection.titleHash)
        if ($null -eq $result) { exit 3 }
    }
    [Console]::Out.Write($json.Serialize($result))
    exit 0
} catch {
    exit 2
}
