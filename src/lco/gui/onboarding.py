from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Callable


class OnboardingDialog(tk.Toplevel):
    """Short, optional first-run tour for the simple GUI."""

    STEPS = (
        ("Benvenuto", "LCO ti aiuta a scegliere tra lavoro locale e lavoro combinato."),
        (
            "Controlla il modello locale",
            "Puoi usare LCO senza Codex e senza inviare dati al cloud.",
        ),
        (
            "Controlla Codex",
            "Codex è opzionale e viene usato soltanto dopo la tua approvazione.",
        ),
        (
            "Scegli la modalità",
            "Puoi cambiare tra Solo locale e Più sistemi insieme in ogni nuovo lavoro.",
        ),
        (
            "Esegui una prova sicura",
            "Inizia con una richiesta breve; potrai fermare il lavoro in ogni momento.",
        ),
    )

    def __init__(self, master: tk.Misc, marker: Path) -> None:
        super().__init__(master)
        self.marker = marker
        self.step = 0
        self.title("Primo avvio di LCO EX")
        self.geometry("620x330")
        self.minsize(520, 300)
        self.transient(master.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.later)
        body = ttk.Frame(self, padding=28)
        body.pack(fill="both", expand=True)
        self.progress = ttk.Label(body)
        self.progress.pack(anchor="w")
        self.heading = ttk.Label(body, font=("Segoe UI", 18, "bold"))
        self.heading.pack(anchor="w", pady=(22, 8))
        self.description = ttk.Label(body, wraplength=540)
        self.description.pack(anchor="w")
        actions = ttk.Frame(body)
        actions.pack(side="bottom", fill="x", pady=(24, 0))
        ttk.Button(actions, text="Salta", command=self.later).pack(side="left")
        ttk.Button(actions, text="Non mostrare più", command=self.disable).pack(
            side="left", padx=8
        )
        self.next_button = ttk.Button(actions, text="Avanti", command=self.next)
        self.next_button.pack(side="right")
        self.render()

    def render(self) -> None:
        title, text = self.STEPS[self.step]
        self.progress.configure(text=f"Passo {self.step + 1} di {len(self.STEPS)}")
        self.heading.configure(text=title)
        self.description.configure(text=text)
        self.next_button.configure(
            text="Inizia" if self.step == len(self.STEPS) - 1 else "Avanti"
        )

    def next(self) -> None:
        if self.step == len(self.STEPS) - 1:
            self.disable()
            return
        self.step += 1
        self.render()

    def later(self) -> None:
        self.destroy()

    def disable(self) -> None:
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(
            json.dumps({"schema": 1, "show_on_start": False}), encoding="utf-8"
        )
        self.destroy()


def schedule_first_run(
    master: tk.Misc, marker: Path, opener: Callable[[], None]
) -> None:
    if not marker.exists():
        master.after_idle(opener)
