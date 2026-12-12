// ARK-40 M1 observer. No injection, tracing, socket traffic, or global state changes.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace Ark40M1
{
    public sealed class ProcessRow
    {
        public int Pid;
        public int Parent;
        public string Name;
    }

    public sealed class TcpRow
    {
        public int Pid;
        public string Address;
        public int Port;
        public int State;
    }

    public sealed class ProcessStart
    {
        public int Pid;
        public Observed Process;
        public string Error;
    }

    // Per-launch process accounting, including processes which exit between samples.
    // No job termination, kill-on-close, breakaway, UI or resource limits are enabled.
    public sealed class ProcessStarts : IDisposable
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct PortAssociation { public IntPtr Key, Port; }
        [StructLayout(LayoutKind.Sequential)]
        private struct Accounting
        {
            public long User, Kernel, PeriodUser, PeriodKernel;
            public uint Faults, Total, Active, Terminated;
        }
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct Startup
        {
            public int Size;
            public string Reserved, Desktop, Title;
            public int X, Y, Width, Height, XChars, YChars, Fill, Flags;
            public short Show, ReservedSize;
            public IntPtr ReservedBytes, Input, Output, Error;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct Created { public IntPtr Process, Thread; public int Pid, Tid; }
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern SafeFileHandle CreateJobObjectW(IntPtr security, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern SafeFileHandle CreateIoCompletionPort(IntPtr file, IntPtr port, IntPtr key, uint threads);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref PortAssociation info, int size);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool QueryInformationJobObject(SafeFileHandle job, int kind, out Accounting info, int size, IntPtr returned);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetQueuedCompletionStatus(SafeFileHandle port, out uint message, out IntPtr key, out IntPtr value, uint wait);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool CreateProcessW(string image, StringBuilder command, IntPtr ps, IntPtr ts,
            bool inherit, uint flags, IntPtr environment, string directory, ref Startup startup, out Created created);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint ResumeThread(IntPtr thread);
        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool IsProcessInJob(SafeProcessHandle process, SafeFileHandle job, out bool member);

        private SafeFileHandle job, port;
        private readonly HashSet<int> seen = new HashSet<int>();
        public readonly long ArmedFiletime;
        public int RootPid { get; private set; }
        public bool Failed { get; private set; }
        public int StartsSeen { get { return seen.Count; } }
        public bool RootSeen { get { return seen.Contains(RootPid); } }

        public ProcessStarts()
        {
            try
            {
                job = CreateJobObjectW(IntPtr.Zero, null);
                if (job.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error());
                port = CreateIoCompletionPort(new IntPtr(-1), IntPtr.Zero, IntPtr.Zero, 1);
                if (port.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error());
                var association = new PortAssociation { Key = new IntPtr(1), Port = port.DangerousGetHandle() };
                if (!SetInformationJobObject(job, 7, ref association, Marshal.SizeOf(typeof(PortAssociation))))
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                ArmedFiletime = DateTime.UtcNow.ToFileTimeUtc();
            }
            catch { Dispose(); throw; }
        }

        public System.Diagnostics.Process Launch(string image, string arguments, string directory, bool hidden)
        {
            if (RootPid != 0 || !Path.IsPathRooted(image) || image.Contains("\""))
                throw new InvalidOperationException("One absolute launch per process recorder");
            var startup = new Startup { Size = Marshal.SizeOf(typeof(Startup)), Flags = 1, Show = (short)(hidden ? 0 : 1) };
            Created created;
            // Nothing in the new process executes until accounting and notifications
            // are attached. Failure closes only this exact suspended launch.
            if (!CreateProcessW(image, new StringBuilder("\"" + image + "\" " + arguments), IntPtr.Zero, IntPtr.Zero,
                false, hidden ? 0x08000004u : 0x14u, IntPtr.Zero, directory, ref startup, out created)) // SUSPENDED | NO_WINDOW/NEW_CONSOLE
                throw new Win32Exception(Marshal.GetLastWin32Error());
            System.Diagnostics.Process process = null;
            bool resumed = false;
            using (var launchHandle = new SafeProcessHandle(created.Process, true))
            try
            {
                if (!AssignProcessToJobObject(job, created.Process))
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Assign suspended root to process recorder");
                RootPid = created.Pid;
                process = System.Diagnostics.Process.GetProcessById(created.Pid);
                var retained = process.Handle;
                if (ResumeThread(created.Thread) == UInt32.MaxValue)
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                resumed = true;
                return process;
            }
            finally
            {
                CloseHandle(created.Thread);
                if (!resumed)
                {
                    try
                    {
                        if (!Native.TerminateProcess(launchHandle, 1) && !Native.Signaled(launchHandle))
                            throw new Win32Exception(Marshal.GetLastWin32Error(), "Stop failed suspended launch");
                        if (Native.WaitForSingleObject(launchHandle, 10000) != 0)
                            throw new InvalidOperationException("Failed suspended launch exit unconfirmed");
                    }
                    finally { if (process != null) process.Dispose(); }
                }
            }
        }

        public ProcessStart[] Drain()
        {
            var result = new List<ProcessStart>();
            for (int index = 0; index < 4096; index++)
            {
                uint message; IntPtr key, value;
                if (!GetQueuedCompletionStatus(port, out message, out key, out value, 0))
                {
                    int error = Marshal.GetLastWin32Error();
                    if (error == 258) return result.ToArray();
                    Failed = true;
                    throw new Win32Exception(error);
                }
                if (key != new IntPtr(1)) { Failed = true; continue; }
                if (message != 6) continue; // JOB_OBJECT_MSG_NEW_PROCESS
                int pid = checked((int)value.ToInt64());
                var row = new ProcessStart { Pid = pid };
                result.Add(row);
                if (!seen.Add(pid)) { Failed = true; row.Error = "process_id_reused_or_duplicate_start"; continue; }
                if (pid == RootPid) continue;
                SafeProcessHandle handle = null;
                try
                {
                    handle = Native.OpenProcess(0x101000, false, pid);
                    if (handle.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error());
                    bool member;
                    if (!IsProcessInJob(handle, job, out member) || !member)
                        throw new InvalidOperationException("Process start no longer belongs to this launch");
                    row.Process = new Observed(handle, true, false);
                    handle = null;
                }
                catch (Exception error) { row.Error = "process_start_identity_unavailable: " + error.Message; }
                finally { if (handle != null) handle.Dispose(); }
            }
            Failed = true;
            throw new InvalidOperationException("Process notification drain exceeded bound");
        }

        public uint[] Counts()
        {
            Accounting info;
            if (!QueryInformationJobObject(job, 1, out info, Marshal.SizeOf(typeof(Accounting)), IntPtr.Zero))
            {
                Failed = true;
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            return new[] { info.Total, info.Active };
        }

        public void Dispose()
        {
            if (port != null) port.Dispose();
            if (job != null) job.Dispose();
        }
    }

    public sealed class Observed : IDisposable
    {
        private readonly SafeProcessHandle handle;
        private readonly bool ownsHandle;
        public readonly int Pid;
        public readonly int Parent;
        public readonly long Born;
        public readonly string Image;

        internal Observed(SafeProcessHandle handle, bool owns, bool root)
        {
            this.handle = handle;
            ownsHandle = owns;
            Pid = (int)Native.GetProcessId(handle);
            if (Pid == 0) throw new Win32Exception(Marshal.GetLastWin32Error());
            long exited;
            Native.Times(handle, out Born, out exited);
            var path = new StringBuilder(32768);
            int size = path.Capacity;
            if (Native.QueryFullProcessImageNameW(handle, 0, path, ref size))
                Image = path.ToString();
            // A very short-lived root still has its original launch handle and time.
            // Descendants require a native image and the parent on the same handle.
            if (!root)
            {
                if (Image == null) throw new InvalidOperationException("Native image unavailable");
                Native.Basic info;
                int length;
                int status = Native.NtQueryInformationProcess(handle, 0, out info,
                    Marshal.SizeOf(typeof(Native.Basic)), out length);
                if (status != 0 || info.Id.ToInt64() != Pid)
                    throw new InvalidOperationException("Native parent lookup failed 0x" + status.ToString("X8"));
                Parent = checked((int)info.Parent.ToInt64());
            }
        }

        public bool Exited { get { return Native.Signaled(handle); } }
        public long ExitTime
        {
            get
            {
                if (!Exited) return 0;
                long creation, exit;
                Native.Times(handle, out creation, out exit);
                if (exit == 0 || creation != Born)
                    throw new InvalidOperationException("Incomplete native exit time");
                return exit;
            }
        }
        public uint ExitCode
        {
            get
            {
                if (!Exited) throw new InvalidOperationException("Process is still live");
                uint result;
                if (!Native.GetExitCodeProcess(handle, out result))
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                return result;
            }
        }

        public void StopRoot()
        {
            if (ownsHandle) throw new InvalidOperationException("Only the retained launch handle can terminate");
            if (Exited || Native.TerminateProcess(handle, 1)) return;
            int error = Marshal.GetLastWin32Error();
            if (!Exited) throw new Win32Exception(error);
        }

        public string[] SdkOpenFiles(string copyRoot)
        {
            if (Image == null || !Image.StartsWith(copyRoot + "\\", StringComparison.OrdinalIgnoreCase) || Exited)
                return new string[0];
            string[] files = Native.SdkOpenFiles(Pid, copyRoot);
            return Exited ? new string[0] : files;
        }

        public void Dispose() { if (ownsHandle) handle.Dispose(); }
    }

    // The exclusive handle serializes owners; the journal survives owner exit.
    // Never clear it on Dispose: the next owner must prove each helper exited.
    public sealed class LaunchGate : IDisposable
    {
        private const string Header = "M1-HELPERS-1\n";
        private readonly FileStream stream;
        private readonly Dictionary<string, string> helpers = new Dictionary<string, string>();

        internal LaunchGate(SafeFileHandle handle)
        {
            stream = new FileStream(handle, FileAccess.ReadWrite);
            try
            {
                if (stream.Length > 1024) throw new InvalidOperationException("Invalid M1 helper journal size");
                var bytes = new byte[(int)stream.Length];
                if (stream.Read(bytes, 0, bytes.Length) != bytes.Length)
                    throw new IOException("Incomplete M1 helper journal read");
                string text = new UTF8Encoding(false, true).GetString(bytes);
                if (text.Length != 0)
                {
                    if (!text.StartsWith(Header, StringComparison.Ordinal) || !text.EndsWith("\n"))
                        throw new InvalidOperationException("Invalid M1 helper journal; recovery required");
                    foreach (string line in text.Substring(Header.Length).Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries))
                    {
                        string[] fields = line.Split(' ');
                        int pid;
                        long born;
                        if (fields.Length != 3 || !int.TryParse(fields[1], out pid) || pid <= 0 ||
                            !long.TryParse(fields[2], out born) || born <= 0)
                            throw new InvalidOperationException("Unconfirmed M1 helper launch; recovery required: " + line);
                        using (var process = Native.OpenProcess(0x101000, false, pid))
                        {
                            if (process.IsInvalid)
                            {
                                int error = Marshal.GetLastWin32Error();
                                if (error == 87) continue; // no such PID
                                throw new Win32Exception(error, "Cannot confirm prior M1 helper exit");
                            }
                            long actual, exited;
                            Native.Times(process, out actual, out exited);
                            if (actual == born && !Native.Signaled(process))
                                throw new InvalidOperationException("Prior M1 helper is still active: " + line);
                        }
                    }
                }
                Save();
            }
            catch { stream.Dispose(); throw; }
        }

        private void Save()
        {
            var text = new StringBuilder(Header);
            foreach (var helper in helpers) text.Append(helper.Key).Append(' ').Append(helper.Value).Append('\n');
            byte[] bytes = Encoding.UTF8.GetBytes(text.ToString());
            stream.Position = 0;
            stream.Write(bytes, 0, bytes.Length);
            stream.SetLength(bytes.Length);
            stream.Flush(true);
        }

        public void BeginHelper(string name)
        {
            if (name != "coexistence" && name != "sdk") throw new ArgumentException("Unknown M1 helper");
            helpers.Add(name, "pending");
            Save(); // persist intent before Start-Process; uncertain launches fail closed
        }

        public void RecordHelper(string name, SafeProcessHandle process)
        {
            if (!helpers.ContainsKey(name)) throw new InvalidOperationException("Missing M1 helper intent");
            long born, exited;
            Native.Times(process, out born, out exited);
            uint pid = Native.GetProcessId(process);
            if (pid == 0) throw new Win32Exception(Marshal.GetLastWin32Error());
            helpers[name] = pid.ToString() + " " + born.ToString();
            Save();
        }

        public void Dispose() { stream.Dispose(); }
    }

    public static class Native
    {
        [StructLayout(LayoutKind.Sequential)]
        internal struct Basic
        {
            public IntPtr ExitStatus, Peb, Affinity, Priority, Id, Parent;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct Entry
        {
            public uint Size, Usage, Pid;
            public UIntPtr Heap;
            public uint Module, Threads, Parent, Priority, Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Name;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern uint GetProcessId(SafeProcessHandle h);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern SafeProcessHandle OpenProcess(uint access, bool inherit, int id);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetProcessTimes(SafeProcessHandle h, out long creation, out long exit,
            out long kernel, out long user);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern bool GetExitCodeProcess(SafeProcessHandle h, out uint code);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern bool TerminateProcess(SafeProcessHandle h, uint code);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern uint WaitForSingleObject(SafeProcessHandle h, uint millis);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        internal static extern bool QueryFullProcessImageNameW(SafeProcessHandle h, int flags, StringBuilder path,
            ref int size);
        [DllImport("ntdll.dll")]
        internal static extern int NtQueryInformationProcess(SafeProcessHandle h, int kind, out Basic info,
            int size, out int returned);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern SafeFileHandle CreateToolhelp32Snapshot(uint flags, uint pid);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern bool Process32FirstW(SafeFileHandle snapshot, ref Entry row);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern bool Process32NextW(SafeFileHandle snapshot, ref Entry row);
        [DllImport("iphlpapi.dll")]
        private static extern int GetExtendedTcpTable(IntPtr table, ref int size, bool sorted,
            int family, int tableClass, uint reserved);

        [StructLayout(LayoutKind.Sequential)]
        private struct IoStatus
        {
            public IntPtr Status, Information;
        }

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern SafeFileHandle CreateFileW(string path, uint access, uint share, IntPtr security,
            uint disposition, uint flags, IntPtr template);
        [StructLayout(LayoutKind.Sequential)]
        private struct FileAttributeTag
        {
            public uint Attributes, ReparseTag;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandleEx(SafeFileHandle file, int kind,
            out FileAttributeTag info, uint size);
        [DllImport("ntdll.dll")]
        private static extern int NtQueryInformationFile(SafeFileHandle file, out IoStatus io,
            IntPtr buffer, uint size, int kind);

        public static LaunchGate AcquireLaunchGate(string runsRoot)
        {
            string path = Path.Combine(runsRoot, ".m1-host-direct.lock");
            // OPEN_ALWAYS, no sharing, and inspect the final component without following it.
            var handle = CreateFileW(path, 0xC0000000, 0, IntPtr.Zero, 4, 0x00200000, IntPtr.Zero);
            bool acquired = false;
            try
            {
                if (handle.IsInvalid)
                {
                    int error = Marshal.GetLastWin32Error();
                    if (error == 32) throw new Win32Exception(error, "M1 launch gate is held by another run");
                    throw new Win32Exception(error, "CreateFileW(M1 launch gate)");
                }
                FileAttributeTag info;
                if (!GetFileInformationByHandleEx(handle, 9, out info, 8)) // FileAttributeTagInfo
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Read M1 launch gate attributes");
                if ((info.Attributes & 0x410) != 0) // FILE_ATTRIBUTE_REPARSE_POINT | DIRECTORY
                    throw new InvalidOperationException("M1 launch gate must be a regular file");
                var gate = new LaunchGate(handle);
                acquired = true;
                return gate;
            }
            finally { if (!acquired) handle.Dispose(); }
        }

        // Point-in-time file use. A match does not prove a read or reveal transient opens.
        internal static string[] SdkOpenFiles(int pid, string copyRoot)
        {
            var result = new List<string>();
            foreach (string relative in new[] { @"sdkdata\sdk_hgsdk_config.bin", @"sdkdata\sdk_hgsdk_config.gryph", "config.ini" })
            {
                string file = Path.Combine(copyRoot, relative);
                string directory = Path.GetDirectoryName(file);
                if (Directory.Exists(directory) && (File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("Linked SDK observation directory");
                if (File.Exists(file) && (File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("Linked SDK observation input");

                // Read attributes only and share all access, including delete.
                using (var handle = CreateFileW(file, 0x80, 7, IntPtr.Zero, 3, 0x00200000, IntPtr.Zero))
                {
                    if (handle.IsInvalid)
                    {
                        int error = Marshal.GetLastWin32Error();
                        if (error == 2 || error == 3) continue;
                        throw new Win32Exception(error, "CreateFileW(SDK file attributes)");
                    }
                    const int size = 8192;
                    IntPtr buffer = Marshal.AllocHGlobal(size);
                    try
                    {
                        IoStatus io;
                        int status = NtQueryInformationFile(handle, out io, buffer, size, 47); // FileProcessIdsUsingFileInformation
                        if (status != 0)
                            throw new InvalidOperationException("NtQueryInformationFile(FileProcessIdsUsingFileInformation): 0x" +
                                status.ToString("X8"));
                        long used = io.Information.ToInt64();
                        if (used < 8 || used > size) throw new InvalidOperationException("Invalid SDK file use buffer length");
                        int count = Marshal.ReadInt32(buffer);
                        if (count < 0 || count > (used - 8) / 8) throw new InvalidOperationException("Invalid SDK file use entry count");
                        for (int index = 0; index < count; ++index)
                        {
                            if (Marshal.ReadInt64(buffer, 8 + index * 8) == pid)
                            {
                                result.Add(relative);
                                break;
                            }
                        }
                    }
                    finally { Marshal.FreeHGlobal(buffer); }
                }
            }
            return result.ToArray();
        }

        internal static bool Signaled(SafeProcessHandle h)
        {
            uint status = WaitForSingleObject(h, 0);
            if (status == 0) return true;
            if (status == 258) return false;
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        internal static void Times(SafeProcessHandle h, out long creation, out long exit)
        {
            long kernel, user;
            if (!GetProcessTimes(h, out creation, out exit, out kernel, out user))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        public static Observed FromLaunch(SafeProcessHandle h)
        {
            return new Observed(h, false, true);
        }

        public static Observed OpenChild(ProcessRow row, Observed parent)
        {
            if (row.Parent != parent.Pid || row.Pid == parent.Pid) return null;
            var handle = OpenProcess(0x101000, false, row.Pid); // SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            try
            {
                if (handle.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error());
                var child = new Observed(handle, true, false);
                long parentExit = parent.ExitTime;
                if (child.Pid != row.Pid || child.Parent != parent.Pid || child.Born <= parent.Born ||
                    (parentExit != 0 && child.Born > parentExit) ||
                    !String.Equals(System.IO.Path.GetFileName(child.Image), row.Name, StringComparison.OrdinalIgnoreCase))
                    return null;
                handle = null;
                return child;
            }
            finally { if (handle != null) handle.Dispose(); }
        }

        public static List<ProcessRow> Snapshot()
        {
            using (var snapshot = CreateToolhelp32Snapshot(2, 0))
            {
                if (snapshot.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error());
                var entry = new Entry { Size = (uint)Marshal.SizeOf(typeof(Entry)) };
                var rows = new List<ProcessRow>();
                for (bool ok = Process32FirstW(snapshot, ref entry); ok; ok = Process32NextW(snapshot, ref entry))
                    rows.Add(new ProcessRow { Pid = (int)entry.Pid, Parent = (int)entry.Parent, Name = entry.Name });
                int error = Marshal.GetLastWin32Error();
                if (error != 18) throw new Win32Exception(error); // ERROR_NO_MORE_FILES
                return rows;
            }
        }

        public static List<TcpRow> Tcp(bool ipv6)
        {
            int size = 0;
            int family = ipv6 ? 23 : 2;
            int status = GetExtendedTcpTable(IntPtr.Zero, ref size, false, family, 5, 0);
            if (status != 122) throw new Win32Exception(status);
            for (int attempt = 0; attempt < 3; attempt++)
            {
                if (size < 4 || size > 8 * 1024 * 1024)
                    throw new InvalidOperationException("Unusable TCP table size");
                int capacity = size;
                var buffer = Marshal.AllocHGlobal(capacity);
                try
                {
                    status = GetExtendedTcpTable(buffer, ref size, false, family, 5, 0);
                    if (status == 122) continue;
                    if (status != 0) throw new Win32Exception(status);
                    int count = Marshal.ReadInt32(buffer);
                    int width = ipv6 ? 56 : 24;
                    if (count < 0 || count > (capacity - 4) / width)
                        throw new InvalidOperationException("Invalid TCP table row count");
                    var rows = new List<TcpRow>();
                    for (int i = 0; i < count; i++)
                    {
                        var entry = IntPtr.Add(buffer, 4 + i * width);
                        int state = Marshal.ReadInt32(entry, ipv6 ? 48 : 0);
                        if (state == 2) continue; // Listener has no peer.
                        var address = new byte[ipv6 ? 16 : 4];
                        Marshal.Copy(IntPtr.Add(entry, ipv6 ? 24 : 12), address, 0, address.Length);
                        int portOffset = ipv6 ? 44 : 16;
                        int port = Marshal.ReadByte(entry, portOffset) * 256 + Marshal.ReadByte(entry, portOffset + 1);
                        if (port == 0) continue;
                        long scope = ipv6 ? (uint)IPAddress.NetworkToHostOrder(Marshal.ReadInt32(entry, 40)) : 0L;
                        var peer = ipv6 ? new IPAddress(address, scope) : new IPAddress(address);
                        rows.Add(new TcpRow { Pid = Marshal.ReadInt32(entry, ipv6 ? 52 : 20),
                            Address = peer.ToString(), Port = port, State = state });
                    }
                    return rows;
                }
                finally { Marshal.FreeHGlobal(buffer); }
            }
            throw new Win32Exception(status);
        }
    }
}
