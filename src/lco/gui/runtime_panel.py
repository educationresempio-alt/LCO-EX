from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import Any


class RuntimePanel(ttk.LabelFrame):
    def __init__(self, master: tk.Misc, controller: Any) -> None:
        super().__init__(master, text="Runtime", padding=8)
        self.controller = controller
        self.output = tk.StringVar(value="Runtime non inizializzato")
        ttk.Label(self, textvariable=self.output, wraplength=680).pack(anchor="w")
        controls = ttk.Frame(self)
        controls.pack(anchor="w", pady=(6, 0))
        ttk.Button(controls, text="Aggiorna runtime", command=self.refresh).pack(side="left")
        ttk.Button(controls, text="Controlla salute", command=self.refresh_health).pack(side="left", padx=6)
        self.health = tk.StringVar(value="Salute: non verificata")
        ttk.Label(self, textvariable=self.health, wraplength=680).pack(anchor="w", pady=(6, 0))

    def refresh(self) -> None:
        getter = getattr(self.controller, "control_center_status", self.controller.runtime_status)
        self.output.set(self._format(getter()))

    def refresh_health(self) -> None:
        try:
            health = self.controller.provider_health(run_inference=False)
            self.health.set(f"Salute: {health.get('status', 'UNKNOWN')} · {health.get('checks', [])}")
        except Exception as exc:
            self.health.set(f"Salute: errore controllato · {exc}")

    @staticmethod
    def _format(payload: object) -> str:
        if not isinstance(payload, dict):
            return str(payload)
        run = payload.get("run")
        if isinstance(run, dict):
            return (
                f"Agente: {run.get('agent_id', 'lco')} · "
                f"Stato: {run.get('status', 'IDLE')} · "
                f"Fase: {run.get('phase', '—')} · "
                f"Retry: {run.get('retry_count', 0)} · "
                f"File modificati: {len(run.get('files_changed', ())) if isinstance(run.get('files_changed', ()), (list, tuple)) else 0}"
            )
        return "Nessuna attività corrente · pronto"
