from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from .view_models import WorkMode


class HomeView(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        start: Callable[[WorkMode], None],
        navigate: Callable[[str], None],
    ) -> None:
        super().__init__(master, padding=28)
        ttk.Label(
            self,
            text="LCO — Usa meglio la tua intelligenza artificiale",
            font=("Segoe UI", 22, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            self,
            text="LCO coordina modelli locali e strumenti come Codex per ridurre l’uso del cloud e mantenere il controllo.",
            wraplength=820,
            font=("Segoe UI", 11),
        ).pack(anchor="w", pady=(8, 24))
        cards = ttk.Frame(self)
        cards.pack(fill="x")
        self._card(
            cards,
            "Usa più sistemi insieme",
            "Il modello locale prepara e controlla. Codex interviene solo quando serve, dopo la tua approvazione.",
            lambda: start(WorkMode.ORCHESTRATED),
        ).pack(side="left", fill="both", expand=True, padx=(0, 10))
        self._card(
            cards,
            "Usa solo LCO e il modello locale",
            "Lavora in locale con maggiore privacy, anche offline e senza utilizzare Codex.",
            lambda: start(WorkMode.LOCAL_ONLY),
        ).pack(side="left", fill="both", expand=True, padx=(10, 0))
        secondary = ttk.Frame(self)
        secondary.pack(anchor="w", pady=(24, 0))
        ttk.Button(
            secondary,
            text="Continua ultimo lavoro",
            command=lambda: navigate("I miei lavori"),
        ).pack(side="left")
        ttk.Button(
            secondary, text="Impostazioni", command=lambda: navigate("Impostazioni")
        ).pack(side="left", padx=8)

    @staticmethod
    def _card(
        master: tk.Misc, title: str, text: str, command: Callable[[], None]
    ) -> ttk.LabelFrame:
        frame = ttk.LabelFrame(master, text=title, padding=18)
        ttk.Label(frame, text=text, wraplength=340, font=("Segoe UI", 11)).pack(
            anchor="w", fill="x"
        )
        ttk.Button(frame, text="Inizia", command=command).pack(anchor="w", pady=(18, 0))
        return frame
