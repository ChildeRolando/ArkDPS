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
        private static extern SafeProcessHandle OpenProcess(uint access, bool inherit, int id);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetProcessTimes(SafeProcessHandle h, out long creation, out long exit,
            out long kernel, out long user);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern bool GetExitCodeProcess(SafeProcessHandle h, out uint code);
        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern bool TerminateProcess(SafeProcessHandle h, uint code);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint WaitForSingleObject(SafeProcessHandle h, uint millis);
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

        public static SafeFileHandle AcquireLaunchGate(string runsRoot)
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
                acquired = true;
                return handle;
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
