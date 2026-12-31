"""Governed Windows desktop controller with a synchronized visible indicator."""
from __future__ import annotations

import ctypes
import json
import os
import queue
import struct
import threading
import time
import tkinter as tk
from ctypes import wintypes
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from .activity import (
    ComputerActivityEvent,
    ComputerActivityEventType,
    ComputerActivityState,
    ComputerActivityBus,
    GLOBAL_COMPUTER_ACTIVITY_BUS,
)
from .input_monitor import PhysicalInputMonitor


class DesktopAutomationError(RuntimeError):
    """A desktop action was rejected or failed."""


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("ki", _KeyboardInput)]


class _Input(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("type", wintypes.DWORD), ("value", _InputUnion)]


class DesktopActionType(StrEnum):
    ACTIVATE = "ACTIVATE"
    MOVE = "MOVE"
    CLICK = "CLICK"
    DOUBLE_CLICK = "DOUBLE_CLICK"
    TYPE = "TYPE"
    KEY = "KEY"
    SCROLL = "SCROLL"
    SCREENSHOT = "SCREENSHOT"


@dataclass(frozen=True)
class DesktopAction:
    action: DesktopActionType
    x: int = 0
    y: int = 0
    value: str = ""
    window_title: str = ""
    conversation_id: str = ""
    request_id: str = ""
    turn_id: str = ""
    action_id: str = ""


@dataclass(frozen=True)
class DesktopActionResult:
    action: str
    status: str
    window_title: str
    point: tuple[int, int] | None
    screenshot: str
    duration_ms: float
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class _ActionIndicator:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and os.name == "nt"
        self.events: queue.Queue[tuple[str, int, int, str]] = queue.Queue()
        self.thread: threading.Thread | None = None
        if self.enabled:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def show(self, state: str, x: int, y: int, text: str) -> None:
        if self.enabled:
            self.events.put((state, x, y, text))

    def close(self) -> None:
        if self.enabled:
            self.events.put(("STOP", 0, 0, ""))
            if self.thread is not None:
                self.thread.join(timeout=2)

    def hide(self) -> None:
        if self.enabled:
            self.events.put(("HIDE", 0, 0, ""))

    def _run(self) -> None:
        root = tk.Tk()
        root.withdraw()
        overlay = tk.Toplevel(root)
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.configure(bg="#ff00ff")
        overlay.wm_attributes("-transparentcolor", "#ff00ff")
        canvas = tk.Canvas(
            overlay, width=180, height=48, bg="#ff00ff", highlightthickness=0
        )
        canvas.pack()
        dot = canvas.create_oval(4, 10, 28, 34, fill="#28a745", outline="white", width=2)
        label = canvas.create_text(38, 22, anchor="w", fill="black", text="")
        hwnd = wintypes.HWND(overlay.winfo_id())
        exstyle = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(
            hwnd, -20, exstyle | 0x20 | 0x08000000 | 0x00080000
        )
        colors = {
            "MOVE": "#1687ff",
            "CLICK": "#2ecc71",
            "TYPE": "#9b59b6",
            "WAIT": "#f1c40f",
            "ERROR": "#e74c3c",
        }

        def poll() -> None:
            try:
                while True:
                    state, x, y, text = self.events.get_nowait()
                    if state == "STOP":
                        root.destroy()
                        return
                    if state == "HIDE":
                        overlay.withdraw()
                        continue
                    canvas.itemconfigure(dot, fill=colors.get(state, "#95a5a6"))
                    canvas.itemconfigure(label, text=text)
                    overlay.geometry(f"180x48+{x + 12}+{y + 12}")
                    overlay.deiconify()
            except queue.Empty:
                pass
            root.after(25, poll)

        poll()
        root.mainloop()


class DesktopController:
    """Standard-user SendInput controller; structured browser actions remain preferred."""

    def __init__(
        self,
        state_dir: Path,
        *,
        indicator: bool = True,
        activity_bus: ComputerActivityBus | None = None,
    ) -> None:
        if os.name != "nt":
            raise DesktopAutomationError("desktop controller requires Windows")
        self.state_dir = state_dir.resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.indicator = _ActionIndicator(indicator)
        self.activity_bus = activity_bus or GLOBAL_COMPUTER_ACTIVITY_BUS
        self.paused = False
        self.stopped = False
        self.audit = self.state_dir / "desktop-audit.jsonl"
        self.input_monitor = PhysicalInputMonitor(self.activity_bus, self._on_physical_input)

    def windows(self) -> tuple[tuple[int, str], ...]:
        found: list[tuple[int, str]] = []
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )

        def callback(hwnd: int, _: int) -> bool:
            if not ctypes.windll.user32.IsWindowVisible(hwnd):
                return True
            length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            ctypes.windll.user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value.strip():
                found.append((int(hwnd), buffer.value))
            return True

        ctypes.windll.user32.EnumWindows(callback_type(callback), 0)
        return tuple(found)

    def pause(self) -> None:
        self.paused = True
        session = self.activity_bus.session
        if session is not None:
            self.activity_bus.publish(
                ComputerActivityEvent(
                    session.session_id,
                    session.request_id,
                    session.action_id,
                    ComputerActivityEventType.CONTROL_PAUSED,
                    "PAUSED",
                    "Controllo sospeso",
                    turn_id=session.turn_id,
                    application=session.current_application,
                    target=session.current_target,
                    state=ComputerActivityState.PAUSED,
                )
            )

    def resume(self) -> None:
        if not self.stopped:
            self.paused = False
            session = self.activity_bus.session
            if session is not None:
                self.activity_bus.publish(
                    ComputerActivityEvent(
                        session.session_id,
                        session.request_id,
                        session.action_id,
                        ComputerActivityEventType.CONTROL_RESUMED,
                        "RUNNING",
                        "Controllo ripreso",
                        turn_id=session.turn_id,
                        application=session.current_application,
                        target=session.current_target,
                        state=ComputerActivityState.CONTROLLING,
                    )
                )

    def stop(self) -> None:
        self.stopped = True
        session = self.activity_bus.session
        if session is not None:
            self.activity_bus.cancel_session("Controllo fermato dall'utente")
        self.input_monitor.close()
        self.indicator.close()

    def execute(self, action: DesktopAction) -> DesktopActionResult:
        started = time.perf_counter()
        if self.stopped:
            raise DesktopAutomationError("desktop controller is stopped")
        if self.paused:
            raise DesktopAutomationError("desktop controller is paused")
        self.input_monitor.start()
        point: tuple[int, int] | None = None
        screenshot = ""
        session = self.activity_bus.begin_session(
            conversation_id=action.conversation_id,
            request_id=action.request_id or f"desktop-{int(time.time() * 1000)}",
            turn_id=action.turn_id,
            action_id=action.action_id or action.action.value,
            application=action.window_title,
            target=action.window_title,
        )
        self.activity_bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_STARTED,
                "RUNNING",
                "Controllo del computer avviato",
                turn_id=session.turn_id,
                application=action.window_title,
                window_title=action.window_title,
                target=action.window_title,
                state=(
                    ComputerActivityState.THINKING
                    if action.action is DesktopActionType.SCREENSHOT
                    else ComputerActivityState.CONTROLLING
                ),
            )
        )
        try:
            if self.paused or self.stopped:
                raise DesktopAutomationError("desktop control is not active")
            if action.action is DesktopActionType.ACTIVATE:
                self._activate(action.window_title)
                self._activity(ComputerActivityEventType.WINDOW_FOCUSED, "Finestra portata in primo piano", action)
            elif action.action is DesktopActionType.MOVE:
                point = (action.x, action.y)
                self.indicator.show("MOVE", action.x, action.y, "Sto cercando")
                self.input_monitor.mark_synthetic()
                ctypes.windll.user32.SetCursorPos(action.x, action.y)
                self._activity(ComputerActivityEventType.MOUSE_MOVED, "Puntatore spostato", action)
            elif action.action in {
                DesktopActionType.CLICK,
                DesktopActionType.DOUBLE_CLICK,
            }:
                point = (action.x, action.y)
                self.indicator.show("CLICK", action.x, action.y, "Sto cliccando")
                self.input_monitor.mark_synthetic()
                ctypes.windll.user32.SetCursorPos(action.x, action.y)
                count = 2 if action.action is DesktopActionType.DOUBLE_CLICK else 1
                for _ in range(count):
                    ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)
                    ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)
                self._activity(ComputerActivityEventType.CLICK_PERFORMED, "Clic eseguito", action)
            elif action.action is DesktopActionType.TYPE:
                self.indicator.show("TYPE", action.x, action.y, "Sto scrivendo")
                self.input_monitor.mark_synthetic(max(0.2, len(action.value) * 0.02))
                self._type_unicode(action.value)
                self._activity(ComputerActivityEventType.TEXT_TYPED, "Testo inserito", action)
            elif action.action is DesktopActionType.KEY:
                self.input_monitor.mark_synthetic()
                self._press_key(action.value)
                self._activity(ComputerActivityEventType.TEXT_TYPED, "Tasto premuto", action)
            elif action.action is DesktopActionType.SCROLL:
                point = (action.x, action.y)
                self.input_monitor.mark_synthetic()
                ctypes.windll.user32.mouse_event(
                    0x0800, 0, 0, int(action.value or "0"), 0
                )
                self._activity(ComputerActivityEventType.PAGE_SCROLLED, "Pagina fatta scorrere", action)
            elif action.action is DesktopActionType.SCREENSHOT:
                screenshot = str(self._screenshot())
                self._activity(
                    ComputerActivityEventType.SCREENSHOT_CAPTURED,
                    "Screenshot acquisito",
                    action,
                )
            else:
                raise DesktopAutomationError("unsupported desktop action")
            result = DesktopActionResult(
                action.action.value,
                "PASS",
                action.window_title,
                point,
                screenshot,
                round((time.perf_counter() - started) * 1000, 2),
            )
        except (OSError, ValueError, DesktopAutomationError) as exc:
            self.indicator.show("ERROR", action.x, action.y, "Errore")
            result = DesktopActionResult(
                action.action.value,
                "FAILED",
                action.window_title,
                point,
                screenshot,
                round((time.perf_counter() - started) * 1000, 2),
                str(exc),
            )
        if result.status == "PASS":
            self.activity_bus.end_session(verified=True, message="Azione del computer verificata")
        else:
            self.activity_bus.end_session(verified=False, message=result.error or "Azione non riuscita")
        self.indicator.hide()
        try:
            with self.audit.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(result.as_dict(), sort_keys=True) + "\n")
        finally:
            # Physical hooks exist only while an actual control action is in
            # progress. Keeping a global hook alive makes Tk input and window
            # teardown unreliable after the action has already completed.
            self.input_monitor.close()
        return result

    def _activity(
        self,
        event_type: ComputerActivityEventType,
        message: str,
        action: DesktopAction,
    ) -> None:
        session = self.activity_bus.session
        if session is None:
            return
        self.activity_bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                event_type,
                "RUNNING",
                message,
                turn_id=session.turn_id,
                application=action.window_title,
                window_title=action.window_title,
                target=action.window_title,
                input_type=(
                    "mouse"
                    if action.action
                    in {
                        DesktopActionType.MOVE,
                        DesktopActionType.CLICK,
                        DesktopActionType.DOUBLE_CLICK,
                        DesktopActionType.SCROLL,
                    }
                    else "keyboard"
                ),
                mouse_x=action.x,
                mouse_y=action.y,
                state=(
                    ComputerActivityState.THINKING
                    if action.action is DesktopActionType.SCREENSHOT
                    else ComputerActivityState.CONTROLLING
                ),
            )
        )

    def _on_physical_input(self) -> None:
        self.paused = True

    def _activate(self, title: str) -> None:
        match = next(
            ((hwnd, value) for hwnd, value in self.windows() if title.casefold() in value.casefold()),
            None,
        )
        if match is None:
            raise DesktopAutomationError(f"window not found: {title}")
        ctypes.windll.user32.ShowWindow(match[0], 5)
        if not ctypes.windll.user32.SetForegroundWindow(match[0]):
            raise DesktopAutomationError("could not activate window")

    @staticmethod
    def _type_unicode(text: str) -> None:
        for character in text:
            code = ord(character)
            events = (_Input * 2)(
                _Input(1, _InputUnion(ki=_KeyboardInput(0, code, 0x0004, 0, 0))),
                _Input(
                    1,
                    _InputUnion(
                        ki=_KeyboardInput(0, code, 0x0004 | 0x0002, 0, 0)
                    ),
                ),
            )
            if ctypes.windll.user32.SendInput(2, events, ctypes.sizeof(_Input)) != 2:
                raise DesktopAutomationError("text input was not accepted")

    @staticmethod
    def _press_key(value: str) -> None:
        keys = {
            "ENTER": 0x0D,
            "ESC": 0x1B,
            "TAB": 0x09,
            "SPACE": 0x20,
        }
        key = keys.get(value.upper())
        if key is None:
            raise DesktopAutomationError("key is not allowlisted")
        ctypes.windll.user32.keybd_event(key, 0, 0, 0)
        ctypes.windll.user32.keybd_event(key, 0, 0x0002, 0)

    def _screenshot(self) -> Path:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        screen_dc = user32.GetDC(0)
        memory_dc = gdi32.CreateCompatibleDC(screen_dc)
        bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        previous = gdi32.SelectObject(memory_dc, bitmap)
        gdi32.BitBlt(memory_dc, 0, 0, width, height, screen_dc, 0, 0, 0x00CC0020)
        header_size = 40
        row_size = ((width * 3 + 3) // 4) * 4
        pixels = ctypes.create_string_buffer(row_size * height)
        info = struct.pack(
            "<IiiHHIIiiII",
            header_size,
            width,
            height,
            1,
            24,
            0,
            len(pixels),
            0,
            0,
            0,
            0,
        )
        info_buffer = ctypes.create_string_buffer(info)
        gdi32.GetDIBits(memory_dc, bitmap, 0, height, pixels, info_buffer, 0)
        target = self.state_dir / f"desktop-{int(time.time() * 1000)}.bmp"
        file_size = 14 + header_size + len(pixels)
        target.write_bytes(
            struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
            + info
            + pixels.raw
        )
        gdi32.SelectObject(memory_dc, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(0, screen_dc)
        return target
