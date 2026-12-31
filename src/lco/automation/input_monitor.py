"""Best-effort Windows physical-input detector for governed desktop control."""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from typing import Callable

from .activity import (
    ComputerActivityBus,
    ComputerActivityEvent,
    ComputerActivityEventType,
    ComputerActivityState,
)


class _Point(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MouseHookData(ctypes.Structure):
    _fields_ = [
        ("pt", _Point),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KeyboardHookData(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class PhysicalInputMonitor:
    """Pause active control when a non-injected mouse or keyboard event arrives.

    This is a standard-user hook, not a security boundary. It deliberately
    ignores events marked as injected and a short window around LCO input.
    """

    def __init__(
        self,
        bus: ComputerActivityBus,
        on_user_input: Callable[[], None],
    ) -> None:
        self.bus = bus
        self.on_user_input = on_user_input
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._synthetic_until = 0.0
        self._callbacks: list[object] = []
        self._hooks: list[int] = []

    def start(self) -> None:
        if os.name != "nt" or self._thread is not None:
            return
        self._stopping.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="lco-physical-input-monitor", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2)

    def mark_synthetic(self, seconds: float = 0.2) -> None:
        self._synthetic_until = max(self._synthetic_until, time.monotonic() + seconds)

    def close(self) -> None:
        self._stopping.set()
        if self._thread_id and os.name == "nt":
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._thread = None
        self._thread_id = 0

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def mouse_callback(code: int, wparam: int, lparam: int) -> int:
            if code >= 0:
                data = ctypes.cast(lparam, ctypes.POINTER(_MouseHookData)).contents
                if not (data.flags & 0x00000001):
                    self._detected("mouse", int(data.pt.x), int(data.pt.y))
            return int(user32.CallNextHookEx(0, code, wparam, lparam))

        def keyboard_callback(code: int, wparam: int, lparam: int) -> int:
            if code >= 0:
                data = ctypes.cast(lparam, ctypes.POINTER(_KeyboardHookData)).contents
                if not (data.flags & 0x00000010):
                    self._detected("keyboard", 0, 0)
            return int(user32.CallNextHookEx(0, code, wparam, lparam))

        mouse_ref = callback_type(mouse_callback)
        keyboard_ref = callback_type(keyboard_callback)
        self._callbacks = [mouse_ref, keyboard_ref]
        mouse_hook = int(user32.SetWindowsHookExW(14, mouse_ref, 0, 0))
        keyboard_hook = int(user32.SetWindowsHookExW(13, keyboard_ref, 0, 0))
        self._hooks = [hook for hook in (mouse_hook, keyboard_hook) if hook]
        self._ready.set()
        message = wintypes.MSG()
        while not self._stopping.is_set() and user32.GetMessageW(ctypes.byref(message), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        for hook in self._hooks:
            user32.UnhookWindowsHookEx(hook)
        self._hooks.clear()

    def _detected(self, input_type: str, x: int, y: int) -> None:
        if time.monotonic() <= self._synthetic_until:
            return
        session = self.bus.session
        if session is None or self.bus.state is not ComputerActivityState.CONTROLLING:
            return
        self.bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.USER_INPUT_DETECTED,
                "BLOCKED_USER_INPUT",
                "Controllo sospeso: stai usando il computer",
                turn_id=session.turn_id,
                application=session.current_application,
                window_title=session.current_window_title,
                target=session.current_target,
                input_type=input_type,
                mouse_x=x,
                mouse_y=y,
                state=ComputerActivityState.PAUSED,
            )
        )
        self.on_user_input()


__all__ = ["PhysicalInputMonitor"]
