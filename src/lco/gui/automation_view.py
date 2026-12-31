"""Advanced, governed controls for visible browser and desktop automation."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from lco.automation import DesktopAction, DesktopActionType, DesktopController


class AutomationView(ttk.Frame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=12)
        self.status = tk.StringVar(value="Automazione ferma")
        self.controller: DesktopController | None = None
        ttk.Label(self, text="Automazioni", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(
            self,
            text=(
                "Le automazioni eseguono workflow predefiniti con trigger, condizioni e "
                "passaggi deterministici. Non cambiano liberamente obiettivo e non usano "
                "la memoria conversazionale degli Assistenti."
            ),
            wraplength=720,
        ).pack(anchor="w", pady=(4, 12))
        ttk.Label(
            self,
            text="Trigger: manuale  ·  Workflow: screenshot governato  ·  Retry: nessuno",
        ).pack(anchor="w")
        ttk.Label(self, textvariable=self.status).pack(anchor="w", pady=8)
        controls = ttk.Frame(self)
        controls.pack(anchor="w")
        ttk.Button(controls, text="Acquisisci screenshot governato", command=self._screenshot).pack(
            side="left"
        )
        ttk.Button(controls, text="Pausa", command=self._pause).pack(
            side="left", padx=4
        )
        ttk.Button(controls, text="Riprendi", command=self._resume).pack(side="left")
        ttk.Button(controls, text="Stop", command=self._stop).pack(
            side="left", padx=4
        )

    def _get_controller(self) -> DesktopController:
        if self.controller is None or self.controller.stopped:
            self.controller = DesktopController(
                Path(".lco-state") / "desktop-automation",
                # The shell activity bar is the canonical GUI indicator.
                # A second Tk interpreter in a worker thread can deadlock
                # Windows teardown when the main application is closed.
                indicator=False,
            )
        return self.controller

    def _screenshot(self) -> None:
        result = self._get_controller().execute(
            DesktopAction(DesktopActionType.SCREENSHOT)
        )
        self.status.set(
            f"Screenshot verificato e salvato: {result.screenshot}"
            if result.status == "PASS"
            else "Screenshot non acquisito: "
            + (" ".join(result.error.split())[:180] or "consulta il log tecnico")
        )

    def _pause(self) -> None:
        self._get_controller().pause()
        self.status.set("Automazione in pausa")

    def _resume(self) -> None:
        self._get_controller().resume()
        self.status.set("Automazione ripresa")

    def _stop(self) -> None:
        if self.controller is not None:
            self.controller.stop()
        self.status.set("Automazione fermata")

    def close(self) -> None:
        self._stop()
