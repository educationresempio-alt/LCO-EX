"""Thread-safe, non-executing transition workflow panel."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from lco.transition import TransitionApplicationService


class TransitionPanel(ttk.LabelFrame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, text="Transizioni governate", padding=6)
        self.service = TransitionApplicationService(Path(".lco-state"))
        self.objective = tk.StringVar()
        self.status = tk.StringVar(value="Nessuna transizione")
        ttk.Entry(self, textvariable=self.objective, width=48).grid(
            row=0, column=0, sticky="ew"
        )
        ttk.Button(self, text="Crea DRAFT", command=self._create).grid(
            row=0, column=1, padx=4
        )
        ttk.Button(self, text="Aggiorna", command=self.refresh).grid(row=0, column=2)
        self.items = tk.Listbox(self, height=4)
        self.items.grid(row=1, column=0, columnspan=3, sticky="ew", pady=4)
        ttk.Label(self, textvariable=self.status).grid(
            row=2, column=0, columnspan=3, sticky="w"
        )
        self.columnconfigure(0, weight=1)
        self.refresh()

    def _create(self) -> None:
        try:
            result = self.service.create(self.objective.get(), ())
            self.status.set(
                f"{result.transition_id}: {result.state.value} — nessuna esecuzione"
            )
            self.refresh()
        except Exception as exc:
            messagebox.showerror("Transizione", str(exc), parent=self)

    def refresh(self) -> None:
        self.items.delete(0, tk.END)
        for transition_id in self.service.list_ids():
            self.items.insert(tk.END, transition_id)
