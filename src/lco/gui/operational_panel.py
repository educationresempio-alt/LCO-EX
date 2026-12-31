"""Small read-only operational views for the desktop composition."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk


class OperationalPanel(ttk.Frame):
    """Expose an existing application status provider without adding side effects."""

    def __init__(
        self, master: tk.Misc, title: str, provider: Callable[[], object]
    ) -> None:
        super().__init__(master, padding=10)
        self._provider = provider
        self.status = tk.StringVar(value="Pronto")
        ttk.Label(self, text=title, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(self, textvariable=self.status, wraplength=680).pack(
            fill="x", pady=10
        )
        ttk.Button(self, text="Aggiorna", command=self.refresh).pack(anchor="w")
        self.refresh()

    def refresh(self) -> None:
        try:
            self.status.set(self._format(self._provider()))
        except Exception as exc:  # surface operational errors in the view
            detail = " ".join(str(exc).split())[:240]
            self.status.set(
                "Aggiornamento non completato"
                + (f": {detail}" if detail else ". Consulta il log tecnico.")
            )

    @staticmethod
    def _format(value: object) -> str:
        if isinstance(value, dict):
            lines: list[str] = []
            for key, item in value.items():
                label = str(key).replace("_", " ").strip().capitalize()
                if item is None:
                    rendered = "—"
                elif isinstance(item, bool):
                    rendered = "sì" if item else "no"
                elif isinstance(item, (list, tuple)):
                    rendered = f"{len(item)} elementi"
                elif isinstance(item, dict):
                    rendered = f"{len(item)} dettagli"
                else:
                    rendered = str(item)
                lines.append(f"{label}: {rendered}")
            return "\n".join(lines) or "Nessun dato disponibile"
        if value is None:
            return "Nessun dato disponibile"
        return str(value)
