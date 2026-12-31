"""Small read-only economy/governance panel backed by local ledger primitives."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from lco.economy import EconomyLedger


class EconomyPanel(ttk.LabelFrame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, text="AI Economy e Governance", padding=6)
        self.status = tk.StringVar(value="Nessun dato locale")
        ttk.Label(self, textvariable=self.status).pack(anchor="w")
        ttk.Button(self, text="Aggiorna economia", command=self.refresh).pack(
            anchor="w", pady=(4, 0)
        )

    def refresh(self) -> None:
        report = EconomyLedger().report()
        self.status.set(
            f"Local-first: {report.local_first_rate:.0%} | Risparmio stimato: {report.estimated_cost_avoided:.4f}"
        )
