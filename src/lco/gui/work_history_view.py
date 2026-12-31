from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .controller import GuiController


class WorkHistoryView(ttk.Frame):
    def __init__(self, master: tk.Misc, controller: GuiController) -> None:
        super().__init__(master, padding=22)
        self.controller = controller
        ttk.Label(self, text="I miei lavori", font=("Segoe UI", 18, "bold")).pack(
            anchor="w"
        )
        ttk.Label(
            self, text="In corso | Completati | Da approvare | Interrotti"
        ).pack(anchor="w", pady=(4, 12))
        columns = ("source", "status", "task", "agent", "model", "created")
        self.items = ttk.Treeview(self, columns=columns, show="headings", height=16)
        for column, label, width in (
            ("source", "Origine", 90),
            ("status", "Stato", 110),
            ("task", "Lavoro", 300),
            ("agent", "Agente", 150),
            ("model", "Modello", 150),
            ("created", "Creato", 190),
        ):
            self.items.heading(column, text=label)
            self.items.column(column, width=width, anchor="w")
        self.items.pack(fill="both", expand=True)
        self.detail = tk.StringVar(value="Seleziona un lavoro per i dettagli")
        ttk.Label(self, textvariable=self.detail, wraplength=900).pack(
            fill="x", pady=(6, 0)
        )
        self.items.bind("<<TreeviewSelect>>", self._show_selected)
        ttk.Button(self, text="Aggiorna", command=self.refresh).pack(
            anchor="w", pady=10
        )
        self.refresh()

    def refresh(self) -> None:
        for child in self.items.get_children():
            self.items.delete(child)
        for item in self.controller.all_work_history():
            self.items.insert(
                "",
                "end",
                iid=f"{item['source']}:{item['id']}",
                values=(
                    item["source"],
                    item["status"],
                    item["task"],
                    item["agent"] or "—",
                    item["model"] or "—",
                    item["created_at"],
                ),
                tags=(str(item.get("error", "")),),
            )

    def _show_selected(self, _event: object | None = None) -> None:
        selected = self.items.selection()
        if not selected:
            return
        values = self.items.item(selected[0], "values")
        error = next(iter(self.items.item(selected[0], "tags")), "")
        summary = f"{values[0]} · {values[1]} · {values[2]}"
        if error:
            summary += f"\nProblema: {' '.join(str(error).split())[:300]}"
        self.detail.set(summary)
