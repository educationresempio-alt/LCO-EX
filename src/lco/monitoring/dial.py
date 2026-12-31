"""Read-only hardware and process samples. No command lines or paths are stored."""

from __future__ import annotations

import ctypes
import io
import os
import re
import shutil
import struct
import subprocess
import time
from collections import defaultdict

import psutil


def decode_sensors(payload: bytes) -> dict[str, float]:
    if not 4 <= len(payload) <= 65536:
        raise ValueError("frame size")
    stream = io.BytesIO(payload)

    def read(n: int) -> bytes:
        b = stream.read(n)
        if len(b) != n:
            raise ValueError("short frame")
        return b

    def label() -> str:
        n = read(1)[0]
        if n >= 128:
            n = n % 128 + 128 * read(1)[0]
        if n > 480:
            raise ValueError("label size")
        return read(n).decode("utf-8").strip().casefold()

    count = int.from_bytes(read(4), "little")
    if count > 256:
        raise ValueError("sensor count")
    best: dict[str, tuple[int, float]] = {}
    for _ in range(count):
        cpu = read(1)[0]
        label()
        name = label()
        acpi = read(1)[0]
        value = struct.unpack("<d", read(8))[0]
        if cpu > 1 or acpi > 1:
            raise ValueError("flags")
        if not -20 <= value <= 130:
            continue
        if cpu:
            key = "CPU"
            rank = (
                3
                if re.search(r"package|tdie|cpu die", name)
                else 2
                if "max" in name
                else 1
            )
        elif re.fullmatch(
            r"(mother ?board|main ?board|system|systin|mb|board|sys|scheda madre|sistema)( (temperature|temp))?(\s*#?\d+)?",
            name,
        ):
            key, rank = "Scheda madre", 1
        else:
            continue
        best[key] = max(best.get(key, (0, 0.0)), (rank, value))
    if stream.read():
        raise ValueError("extra data")
    return {k: round(v, 1) for k, (_, v) in best.items()}


def temperatures() -> dict[str, float]:
    if os.name != "nt":
        return {}
    import _winapi as win

    try:
        pid = psutil.win_service_get("DialEXSensors").pid()
        if not pid:
            return {}
        # Anonymous client, overlapped I/O, verified Windows service PID.
        handle = win.CreateFile(
            r"\\.\pipe\DialEX.Sensors.v1", 0x80000000, 0, 0, 3, 0x40100000, 0
        )
        try:
            actual = ctypes.c_ulong()
            if (
                not ctypes.windll.kernel32.GetNamedPipeServerProcessId(
                    ctypes.c_void_p(handle), ctypes.byref(actual)
                )
                or actual.value != pid
            ):
                return {}
            deadline = time.monotonic() + 1.2

            def receive(n: int) -> bytes:
                data = bytearray()
                while len(data) < n:
                    left = int((deadline - time.monotonic()) * 1000)
                    if left <= 0:
                        raise TimeoutError
                    op, _ = win.ReadFile(handle, n - len(data), True)
                    if win.WaitForSingleObject(op.event, left) != 0:
                        op.cancel()
                        raise TimeoutError
                    size, error = op.GetOverlappedResult(True)
                    if error or not size:
                        raise OSError(error)
                    data.extend(op.getbuffer()[:size])
                return bytes(data)

            n = int.from_bytes(receive(4), "little")
            return decode_sensors(receive(n)) if 4 <= n <= 65536 else {}
        finally:
            win.CloseHandle(handle)
    except (OSError, ValueError, psutil.Error):
        return {}


AGENTS = {"codex", "chatgpt", "ollama", "ollama app", "qwen", "qwen-code"}
SYSTEM = {
    "system",
    "svchost",
    "lsass",
    "wininit",
    "winlogon",
    "csrss",
    "dwm",
    "explorer",
    "services",
}


def read_counters():
    if os.name == "nt":
        from .windows_sample import collect

        try:
            return collect()
        except (OSError, AttributeError):
            pass
    counters = []
    count = 0
    for p in psutil.process_iter(
        ["name", "ppid", "cpu_times", "memory_info", "create_time"]
    ):
        count += 1
        a = p.info
        times, mem = a["cpu_times"], a["memory_info"]
        if p.pid and times and mem and a["create_time"]:
            counters.append(
                (
                    p.pid,
                    a["name"],
                    a["ppid"],
                    a["create_time"],
                    times.user + times.system,
                    mem.rss,
                )
            )
    return count, counters


class ProcessMeter:
    def __init__(self) -> None:
        self.previous: dict[tuple[int, float], float] = {}
        self.stamp = 0.0
        self.disk: tuple[int, int] | None = None

    def sample(self) -> dict:
        now = time.monotonic()
        elapsed = now - self.stamp
        rows = {}
        current = {}
        count, counters = read_counters()
        browsers = 0
        for pid, raw_name, parent, created, seconds, rss in counters:
            key = (pid, created)
            current[key] = seconds
            cpu = 0.0
            if key in self.previous and elapsed > 0:
                cpu = (
                    max(0.0, current[key] - self.previous[key])
                    * 100
                    / elapsed
                    / (os.cpu_count() or 1)
                )
            name = (raw_name or "sconosciuto").casefold().removesuffix(".exe")
            browsers += int(name in {"chrome", "msedge", "firefox"})
            rows[pid] = (name, parent, cpu, rss, created)
        totals: dict[tuple[str, str], list] = defaultdict(lambda: [0.0, 0, 0])
        for pid, (name, parent, cpu, rss, created) in rows.items():
            group = "Windows" if name in SYSTEM else "App"
            visited = set()
            cursor = pid
            while cursor in rows and cursor not in visited:
                visited.add(cursor)
                owner, parent, _, _, birth = rows[cursor]
                if birth > created:
                    break
                if cursor == os.getpid():
                    group, name = "Monitor", "LCO"
                    break
                if owner in AGENTS:
                    group, name = "AI", owner
                    break
                cursor, created = parent, birth
            agg = totals[group, name]
            agg[0] += cpu
            agg[1] += rss
            agg[2] += 1
        traffic = None
        try:
            disks = psutil.disk_io_counters()
        except (OSError, psutil.Error):
            disks = None
        if disks:
            pair = (disks.read_bytes, disks.write_bytes)
            if self.disk and elapsed > 0:
                traffic = [
                    round(max(0, v - prev) / elapsed / 2**20, 2)
                    for v, prev in zip(pair, self.disk)
                ]
            self.disk = pair
        else:
            self.disk = None
        ready = bool(self.previous) and elapsed > 0
        self.previous, self.stamp = current, now
        entries = [
            {
                "group": g,
                "name": n,
                "cpu": round(c, 1) if ready else None,
                "mib": round(m / 2**20),
                "count": k,
            }
            for (g, n), (c, m, k) in totals.items()
        ]
        entries.sort(key=lambda r: (r["cpu"] or 0, r["mib"]), reverse=True)
        return {
            "count": count,
            "measured": len(rows),
            "browser_count": browsers,
            "agents": [r for r in entries if r["group"] in {"AI", "Monitor"}],
            "top": [r for r in entries if r["group"] in {"App", "Windows"}][:5],
            "disk_mib_s": traffic,
        }


def pressure(cpu, ram, sensors):
    reasons = []
    if cpu is not None and cpu >= 95:
        reasons.append("CPU ≥ 95%")
    if ram >= 92:
        reasons.append("RAM ≥ 92%")
    for key, threshold in (("CPU", 90), ("GPU", 85)):
        if sensors.get(key, 0) >= threshold:
            reasons.append(f"{key} ≥ {threshold} °C")
    return reasons


def gpu_temperature():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            timeout=1,
            capture_output=True,
            text=True,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return max(
            (int(v) for v in result.stdout.split() if v.isdigit() and int(v) <= 130),
            default=None,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def resource_delay(stop, seconds=15):
    """Bounded backoff before new supervisor iterations only."""
    deadline = time.monotonic() + seconds
    while not stop.is_set() and time.monotonic() < deadline:
        cpu = psutil.cpu_percent(interval=0.15)
        sensors = temperatures()
        gpu = gpu_temperature()
        if gpu is not None:
            sensors["GPU"] = gpu
        if not pressure(cpu, psutil.virtual_memory().percent, sensors):
            break
        stop.wait(min(2, max(0, deadline - time.monotonic())))
