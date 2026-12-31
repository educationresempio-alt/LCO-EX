"""Safe, observable Windows application operations for autonomous tasks.

This adapter is intentionally narrower than :class:`DesktopController`: it
does not synthesize mouse or keyboard input.  It resolves and launches only a
small allowlist of harmless applications, then proves the PID/window before a
task can be marked successful.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class DesktopResolverError(RuntimeError):
    """A desktop application was unavailable or outside policy."""


@dataclass(frozen=True)
class DesktopApplication:
    application_id: str
    executable: Path
    source: str

    def as_dict(self) -> dict[str, str]:
        return {
            "application_id": self.application_id,
            "executable": str(self.executable),
            "source": self.source,
        }


@dataclass
class DesktopLaunch:
    application: DesktopApplication
    pid: int
    window_handle: int
    window_title: str
    started_at: float
    process: subprocess.Popen[str]
    verified: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "application": self.application.as_dict(),
            "pid": self.pid,
            "window_handle": self.window_handle,
            "window_title": self.window_title,
            "started_at": self.started_at,
            "verified": self.verified,
        }


class DesktopApplicationResolver:
    """Resolver/launcher for harmless, read-only desktop operations."""

    _KNOWN = {
        "notepad": "notepad.exe",
        "notepad.exe": "notepad.exe",
        "calcolatrice": "calc.exe",
        "calculator": "calc.exe",
        "calc": "calc.exe",
        "calc.exe": "calc.exe",
        "paint": "mspaint.exe",
        "mspaint": "mspaint.exe",
        "mspaint.exe": "mspaint.exe",
    }

    def __init__(self, *, allowed_applications: Sequence[str] | None = None) -> None:
        allowed = allowed_applications or tuple(self._KNOWN)
        self.allowed_applications = frozenset(str(item).casefold() for item in allowed)

    def resolve(self, name: str) -> DesktopApplication:
        requested = Path(name.strip()).name.casefold()
        if requested not in self.allowed_applications:
            raise DesktopResolverError("applicazione non autorizzata")
        executable_name = self._KNOWN.get(requested, requested)
        candidates: list[tuple[Path, str]] = []
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        candidates.append((windir / "System32" / executable_name, "windows-system32"))
        found = shutil.which(executable_name)
        if found:
            candidates.append((Path(found).resolve(), "PATH"))
        for candidate, source in candidates:
            if candidate.is_file():
                return DesktopApplication(requested.removesuffix(".exe"), candidate, source)
        raise DesktopResolverError(f"applicazione non trovata: {name}")

    def launch(self, name: str, *, timeout_seconds: float = 10.0, args: Sequence[str] = ()) -> DesktopLaunch:
        if os.name != "nt":
            raise DesktopResolverError("desktop operations richiedono Windows")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        application = self.resolve(name)
        if any("\x00" in str(item) for item in args):
            raise DesktopResolverError("argomento non valido")
        try:
            process = subprocess.Popen(
                [str(application.executable), *(str(item) for item in args)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                text=True,
            )
        except OSError as exc:
            raise DesktopResolverError(str(exc)) from exc
        deadline = time.monotonic() + timeout_seconds
        try:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise DesktopResolverError("applicazione terminata senza finestra")
                window = self._window_for_pid(process.pid)
                if window is not None:
                    handle, title = window
                    return DesktopLaunch(application, int(process.pid), handle, title, time.time(), process, True)
                time.sleep(0.1)
        except Exception:
            self.stop(process)
            raise
        self.stop(process)
        raise DesktopResolverError("finestra applicazione non rilevata")

    @staticmethod
    def stop(launch: DesktopLaunch | subprocess.Popen[str]) -> None:
        process = launch.process if isinstance(launch, DesktopLaunch) else launch
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

    @staticmethod
    def _window_for_pid(pid: int) -> tuple[int, str] | None:
        if os.name != "nt":
            return None
        user32 = ctypes.windll.user32
        found: list[tuple[int, str]] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd: int, _lparam: int) -> bool:
            owner = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if int(owner.value) != int(pid) or not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = buffer.value.strip()
            if title:
                found.append((int(hwnd), title))
                return False
            return True

        user32.EnumWindows(callback_type(callback), 0)
        return found[0] if found else None


__all__ = ["DesktopApplication", "DesktopApplicationResolver", "DesktopLaunch", "DesktopResolverError"]
