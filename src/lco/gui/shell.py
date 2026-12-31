from __future__ import annotations

import json
import queue
import tkinter as tk
import ctypes
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tkinter import ttk

from lco.automation import (
    ComputerActivityEvent,
    ComputerActivityState,
    GLOBAL_COMPUTER_ACTIVITY_BUS,
)
from lco.plugins import PluginManager
from lco.version import __version__

from .assistants_view import AssistantsView
from .automation_view import AutomationView
from .controller import GuiController
from .mission_control import MissionControlView
from .new_work_view import NewWorkView
from .onboarding import OnboardingDialog, schedule_first_run
from .settings_view import SettingsView
from .thread_guard import GLOBAL_THREAD_MONITOR, ThreadFailure
from .usability import UsabilityRecorder
from .view_models import WorkMode
from .work_history_view import WorkHistoryView


class ApplicationShell(ttk.Frame):
    SECTIONS = (
        "Mission Control",
        "Nuovo lavoro",
        "I miei lavori",
        "Assistenti",
        "Automazioni",
        "Impostazioni",
    )

    def __init__(
        self,
        master: tk.Tk,
        controller: GuiController,
        plugin_manager: PluginManager | None = None,
    ) -> None:
        super().__init__(master)
        self.controller = controller
        self.usability = UsabilityRecorder.from_environment()
        if hasattr(ctypes, "windll"):
            try:
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LCO.Alpha")
            except Exception:
                pass
        master.title(f"LCO EX — Mission Control · {__version__}")
        master.geometry("1040x700")
        master.minsize(840, 560)
        master.protocol("WM_DELETE_WINDOW", self.close)
        self.pack(fill="both", expand=True)
        self._activity_queue: queue.Queue[ComputerActivityEvent] = queue.Queue()
        self._activity_history: list[ComputerActivityEvent] = []
        self._thread_failures: list[ThreadFailure] = []
        self._activity_pulse_job: str | None = None
        self._activity_pulse_on = False
        self._control_overlay: tk.Toplevel | None = None
        self._control_overlay_label: tk.StringVar | None = None
        self._activity_unsubscribe = GLOBAL_COMPUTER_ACTIVITY_BUS.subscribe(
            self._queue_activity_event
        )
        self._build_activity_bar()
        self.nav = ttk.Frame(self, padding=(14, 18))
        self.nav.pack(side="left", fill="y")
        ttk.Label(self.nav, text="LCO EX", font=("Segoe UI", 19, "bold")).pack(
            anchor="w", pady=(0, 20)
        )
        self.content = ttk.Frame(self)
        self.content.pack(side="left", fill="both", expand=True)
        self.new_work = NewWorkView(self.content, controller, self.usability)
        self.onboarding_marker = Path(controller.application.config.persistence_dir) / "gui-onboarding.json"
        self.onboarding: OnboardingDialog | None = None
        if plugin_manager is None:
            plugin_manager = getattr(controller.application, "plugin_manager", None)
        if plugin_manager is None:
            from lco.plugins import PluginManager
            plugin_manager = PluginManager(Path(".lco-state") / "plugins")
        self.settings = SettingsView(
            self.content, controller, self.open_onboarding, plugin_manager=plugin_manager
        )
        self.mission_control = MissionControlView(self.content, controller, self.show)
        self.views: dict[str, ttk.Frame] = {
            "Mission Control": self.mission_control,
            "Nuovo lavoro": self.new_work,
            "I miei lavori": WorkHistoryView(self.content, controller),
            "Assistenti": AssistantsView(self.content, controller),
            "Automazioni": AutomationView(self.content),
            "Impostazioni": self.settings,
        }
        for section in self.SECTIONS:
            ttk.Button(
                self.nav,
                text=section,
                command=partial(self.show, section),
                width=20,
            ).pack(fill="x", pady=3)
        self.show("Mission Control")
        self.after(50, self._poll_activity)
        self.after(75, self._poll_thread_failures)
        schedule_first_run(master, self.onboarding_marker, self.open_onboarding)

    def _build_activity_bar(self) -> None:
        bar = ttk.Frame(self, padding=(14, 6))
        bar.pack(side="top", fill="x")
        self.activity_dot = tk.Canvas(bar, width=18, height=18, highlightthickness=0)
        self.activity_dot.pack(side="left", padx=(0, 6))
        self._activity_dot_item = self.activity_dot.create_oval(
            3, 3, 15, 15, fill="#808080", outline=""
        )
        self.activity_label = tk.StringVar(value="LCO non sta controllando il computer")
        ttk.Label(bar, textvariable=self.activity_label).pack(side="left")
        ttk.Button(bar, text="Ferma", command=self._stop_computer_control).pack(side="right", padx=(4, 0))
        ttk.Button(bar, text="Riprendi", command=self._resume_computer_control).pack(side="right", padx=4)
        ttk.Button(bar, text="Pausa", command=self._pause_computer_control).pack(side="right")
        ttk.Button(bar, text="Dettagli attività", command=self._show_activity_details).pack(
            side="right"
        )
        self.activity_detail = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.activity_detail).pack(side="right", padx=12)

    def _queue_activity_event(self, event: ComputerActivityEvent) -> None:
        self._activity_queue.put(event)

    def _pause_computer_control(self) -> None:
        GLOBAL_COMPUTER_ACTIVITY_BUS.pause_session()

    def _resume_computer_control(self) -> None:
        GLOBAL_COMPUTER_ACTIVITY_BUS.resume_session()

    def _stop_computer_control(self) -> None:
        GLOBAL_COMPUTER_ACTIVITY_BUS.cancel_session()

    def _poll_activity(self) -> None:
        try:
            # Render one transition at a time so short real actions still make
            # THINKING/CONTROLLING/VERIFIED observable instead of collapsing
            # the whole queue into a single final frame.
            event = self._activity_queue.get_nowait()
            self._activity_history.append(event)
            self._render_activity(event)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(75 if not self._activity_queue.empty() else 50, self._poll_activity)

    def _render_activity(self, event: ComputerActivityEvent) -> None:
        colors = {
            ComputerActivityState.GRAY: "#808080",
            ComputerActivityState.THINKING: "#e0a800",
            ComputerActivityState.CONTROLLING: "#c0392b",
            ComputerActivityState.VERIFIED: "#1f9d55",
            ComputerActivityState.FAILED: "#c0392b",
            ComputerActivityState.PAUSED: "#2878c8",
        }
        labels = {
            ComputerActivityState.GRAY: "LCO non sta controllando il computer",
            ComputerActivityState.THINKING: "LCO AI sta preparando il lavoro",
            ComputerActivityState.CONTROLLING: "LCO sta controllando il computer",
            ComputerActivityState.VERIFIED: "Controllo del computer completato",
            ComputerActivityState.FAILED: "Controllo del computer non riuscito",
            ComputerActivityState.PAUSED: "Controllo sospeso",
        }
        state = event.state
        self.activity_dot.itemconfigure(self._activity_dot_item, fill=colors[state])
        self.activity_label.set(labels[state])
        details = event.application or event.window_title or event.target
        self.activity_detail.set(f"{details} · {event.message_it}" if details else event.message_it)
        if state is ComputerActivityState.CONTROLLING:
            self._start_activity_pulse()
            self._show_control_overlay(event)
        else:
            self._stop_activity_pulse()
            self._hide_control_overlay()

    def _show_control_overlay(self, event: ComputerActivityEvent) -> None:
        if self._control_overlay is None or not self._control_overlay.winfo_exists():
            overlay = tk.Toplevel(self)
            overlay.overrideredirect(True)
            overlay.attributes("-topmost", True)
            overlay.configure(bg="#c0392b")
            label_value = tk.StringVar()
            tk.Label(
                overlay,
                textvariable=label_value,
                justify="left",
                bg="#fff5f5",
                fg="#7b1710",
                padx=12,
                pady=8,
                font=("Segoe UI", 9, "bold"),
            ).pack(padx=2, pady=2)
            overlay.update_idletasks()
            x = max(12, overlay.winfo_screenwidth() - overlay.winfo_reqwidth() - 24)
            overlay.geometry(f"+{x}+24")
            if hasattr(ctypes, "windll"):
                try:
                    hwnd = overlay.winfo_id()
                    style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
                    ctypes.windll.user32.SetWindowLongW(
                        hwnd,
                        -20,
                        style | 0x20 | 0x08000000,
                    )
                except Exception:
                    pass
            self._control_overlay = overlay
            self._control_overlay_label = label_value
        application = event.application or "applicazione"
        action = event.message_it or "azione controllata"
        if self._control_overlay_label is not None:
            self._control_overlay_label.set(
                f"LCO sta usando il computer\nApplicazione: {application}\nAzione: {action}"
            )

    def _hide_control_overlay(self) -> None:
        overlay = self._control_overlay
        self._control_overlay = None
        self._control_overlay_label = None
        if overlay is not None:
            try:
                if overlay.winfo_exists():
                    overlay.destroy()
            except tk.TclError:
                pass

    def _start_activity_pulse(self) -> None:
        if self._activity_pulse_job is not None:
            return
        self._activity_pulse_on = True
        self._activity_pulse_tick()

    def _activity_pulse_tick(self) -> None:
        if not self._activity_pulse_on or not self.winfo_exists():
            self._activity_pulse_job = None
            return
        current = self.activity_dot.itemcget(self._activity_dot_item, "fill")
        self.activity_dot.itemconfigure(
            self._activity_dot_item, fill="#e74c3c" if current == "#c0392b" else "#c0392b"
        )
        self._activity_pulse_job = self.after(300, self._activity_pulse_tick)

    def _stop_activity_pulse(self) -> None:
        self._activity_pulse_on = False
        if self._activity_pulse_job is not None:
            try:
                self.after_cancel(self._activity_pulse_job)
            except tk.TclError:
                pass
            self._activity_pulse_job = None

    def _show_activity_details(self) -> None:
        window = tk.Toplevel(self)
        window.title("Dettagli attività LCO")
        window.geometry("620x360")
        text = tk.Text(window, wrap="word")
        text.pack(fill="both", expand=True, padx=10, pady=10)
        for event in self._activity_history[-100:]:
            target = event.target or event.window_title or ""
            text.insert(
                "end",
                f"{event.started_at} — {event.message_it}"
                + (f" · {target}" if target else "")
                + "\n",
            )
        if self._thread_failures:
            text.insert("end", "\nErrori interni rilevati:\n")
            for failure in self._thread_failures[-20:]:
                text.insert(
                    "end",
                    f"{failure.timestamp} — {failure.thread_name}: {failure.exception_type} — {failure.message}\n",
                )
        text.configure(state="disabled")

    def _poll_thread_failures(self) -> None:
        failures = GLOBAL_THREAD_MONITOR.drain()
        if failures:
            self._thread_failures.extend(failures)
            latest = failures[-1]
            self.activity_dot.itemconfigure(self._activity_dot_item, fill="#c0392b")
            self.activity_label.set("Errore interno: attività non completata")
            self.activity_detail.set(f"{latest.thread_name} · {latest.exception_type}")
            self._stop_activity_pulse()
        if self.winfo_exists():
            self.after(75, self._poll_thread_failures)

    def open_onboarding(self) -> None:
        if self.onboarding is not None and self.onboarding.winfo_exists():
            self.onboarding.lift()
            return
        self.onboarding = OnboardingDialog(self, self.onboarding_marker)

    def show(self, name: str) -> None:
        if name == "Nuovo lavoro" and hasattr(self, "mission_control"):
            self.new_work.set_objective(self.mission_control.task_goal.get())
        for view in self.views.values():
            view.pack_forget()
        self.views[name].pack(fill="both", expand=True)
        self.usability.record(name, "screen_viewed")

    def start_work(self, mode: WorkMode) -> None:
        self.usability.record("Home", f"start_{mode.value}")
        self.new_work.set_mode(mode)
        self.show("Nuovo lavoro")

    def close(self) -> None:
        root = self.winfo_toplevel()
        self._audit_shutdown("requested")
        try:
            self.usability.record("Application", "close", completed=True)
            self._audit_shutdown("usability-recorded")
            if self.onboarding is not None and self.onboarding.winfo_exists():
                self.onboarding.destroy()
            for view in self.views.values():
                close = getattr(view, "close", None)
                if not callable(close):
                    continue
                self._audit_shutdown("view-close-start", type(view).__name__)
                try:
                    close()
                except Exception as exc:  # pragma: no cover - defensive teardown
                    GLOBAL_THREAD_MONITOR.record_exception(
                        exc,
                        request_id="application-close",
                    )
                self._audit_shutdown("view-close-end", type(view).__name__)
            self._stop_activity_pulse()
            self._audit_shutdown("pulse-stopped")
            self._hide_control_overlay()
            self._audit_shutdown("overlay-stopped")
            self._activity_unsubscribe()
            self._audit_shutdown("activity-unsubscribed")
            GLOBAL_THREAD_MONITOR.restore()
            self._audit_shutdown("thread-monitor-restored")
        finally:
            # Windows hooks are already stopped by the views; optional errors
            # cannot prevent the visible process from being destroyed.
            self._audit_shutdown("root-destroy-start")
            root.destroy()
            self._audit_shutdown("root-destroy-end")

    @staticmethod
    def _audit_shutdown(phase: str, component: str = "") -> None:
        try:
            path = Path.home() / ".lco" / "logs" / "gui-shutdown.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "timestamp": datetime.now(UTC).isoformat(),
                "phase": phase,
                "component": component,
            }
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass
