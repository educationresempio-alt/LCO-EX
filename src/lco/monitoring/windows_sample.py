"""One Toolhelp snapshot and read-only counters for accessible processes."""

import ctypes as c
from ctypes import wintypes as w


class Entry(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("usage", w.DWORD),
        ("pid", w.DWORD),
        ("heap", c.c_size_t),
        ("module", w.DWORD),
        ("threads", w.DWORD),
        ("parent", w.DWORD),
        ("priority", w.LONG),
        ("flags", w.DWORD),
        ("name", w.WCHAR * 260),
    ]


class Memory(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("faults", w.DWORD),
        ("peak", c.c_size_t),
        ("rss", c.c_size_t),
        ("unused", c.c_size_t * 6),
    ]


def collect():
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.OpenProcess.restype = w.HANDLE
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    rows = []
    count = 0
    entry = Entry()
    entry.size = c.sizeof(entry)
    memory = Memory()
    memory.size = c.sizeof(memory)
    times = (c.c_uint64 * 4)()
    refs = [c.byref(times, i * 8) for i in range(4)]
    try:
        ok = kernel.Process32FirstW(w.HANDLE(snapshot), c.byref(entry))
        while ok:
            if entry.pid:
                count += 1
                handle = kernel.OpenProcess(0x1000, False, entry.pid)
                if handle:
                    h = w.HANDLE(handle)
                    try:
                        if kernel.GetProcessTimes(
                            h, *refs
                        ) and kernel.K32GetProcessMemoryInfo(
                            h, c.byref(memory), memory.size
                        ):
                            rows.append(
                                (
                                    entry.pid,
                                    entry.name,
                                    entry.parent,
                                    times[0],
                                    (times[2] + times[3]) / 1e7,
                                    memory.rss,
                                )
                            )
                    finally:
                        kernel.CloseHandle(h)
            ok = kernel.Process32NextW(w.HANDLE(snapshot), c.byref(entry))
    finally:
        kernel.CloseHandle(w.HANDLE(snapshot))
    if not rows:
        raise OSError("Nessun contatore di processo disponibile")
    return count, rows
