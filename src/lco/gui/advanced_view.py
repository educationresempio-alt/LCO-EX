from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from lco.validation import ValidationCampaign

from .controller import GuiController
from .economy_panel import EconomyPanel
from .operational_panel import OperationalPanel
from .runtime_panel import RuntimePanel
from .transition_panel import TransitionPanel
from .capabilities_view import CapabilitiesView
from .local_intelligence_view import LocalIntelligenceView
from .automation_view import AutomationView


class AdvancedView(ttk.Frame):
    def __init__(self, master: tk.Misc, controller: GuiController) -> None:
        super().__init__(master, padding=8)
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        self.local_intelligence = LocalIntelligenceView(tabs)
        self.automation = AutomationView(tabs)
        panels = (
            ("Prestazioni", self.local_intelligence),
            ("Browser e desktop", self.automation),
            ("Capacità e skill", CapabilitiesView(tabs)),
            (
                "Strumenti AI",
                OperationalPanel(tabs, "Provider", controller.diagnostics),
            ),
            (
                "Scelta dello strumento",
                OperationalPanel(tabs, "Routing", controller.runtime_status),
            ),
            ("Motore di lavoro", RuntimePanel(tabs, controller)),
            ("Avanzamento", TransitionPanel(tabs)),
            ("Risparmio", EconomyPanel(tabs)),
            (
                "Controllo e autorizzazioni",
                OperationalPanel(tabs, "Governance", controller.settings),
            ),
            (
                "Controlli",
                OperationalPanel(
                    tabs,
                    "Validation",
                    lambda: {
                        "status": "AVAILABLE",
                        "campaign": ValidationCampaign.__name__,
                    },
                ),
            ),
        )
        for title, panel in panels:
            tabs.add(panel, text=title)

    def close(self) -> None:
        self.local_intelligence.close()
        self.automation.close()
