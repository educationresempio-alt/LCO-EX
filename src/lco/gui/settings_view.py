from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from lco.plugins import PluginManager

from .advanced_view import AdvancedView
from .assistant_panel import AssistantPanel
from .controller import GuiController
from .plugin_manager_view import PluginManagerView
from .operational_panel import OperationalPanel


class SettingsView(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        controller: GuiController,
        show_onboarding: Callable[[], None],
        plugin_manager: PluginManager | None = None,
    ) -> None:
        super().__init__(master, padding=18)
        ttk.Label(self, text="Impostazioni", font=("Segoe UI", 18, "bold")).pack(
            anchor="w"
        )
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, pady=10)
        local = ttk.Frame(tabs)
        tabs.add(local, text="LCO AI")
        self.assistant = AssistantPanel(local)
        for name, panel in (
            ("Codex", OperationalPanel(tabs, "Codex Supervisor", controller.supervisor_status)),
            ("Privacy", OperationalPanel(tabs, "Privacy e sicurezza", controller.privacy_status)),
            ("Limiti", OperationalPanel(tabs, "Budget e limiti", controller.limits_status)),
            ("Backup", OperationalPanel(tabs, "Backup e recovery", controller.backup_status)),
        ):
            tabs.add(panel, text=name)
        self.advanced = AdvancedView(tabs, controller)
        tabs.add(self.advanced, text="Avanzate")
        if plugin_manager is not None:
            tabs.add(PluginManagerView(tabs, plugin_manager), text="Plugin e capacità")
        ttk.Button(self, text="Ripeti la guida iniziale", command=show_onboarding).pack(
            anchor="w"
        )

    def close(self) -> None:
        self.assistant.close()
        self.advanced.close()
