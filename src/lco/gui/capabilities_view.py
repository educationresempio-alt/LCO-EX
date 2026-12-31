"""Read-only status view for governed OpenClaw-derived capabilities."""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from lco.openclaw import OpenClawCapabilityRegistry, OpenClawSkillImporter


class CapabilitiesView(ttk.Frame):
    _FILTERS = ("Tutte", "Abilitate", "Quarantena", "Filesystem", "Web", "Produttività")

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=10)
        ttk.Label(self, text="Capacità e skill", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(
            self,
            text="Le skill esterne restano in quarantena. Le capacità abilitate sono implementazioni native LCO, con provenienza e verifica visibili.",
            wraplength=760,
        ).pack(anchor="w", pady=(4, 8))
        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=(0, 8))
        self.filter_value = tk.StringVar(value="Tutte")
        ttk.Label(controls, text="Filtro:").pack(side="left")
        ttk.Combobox(controls, textvariable=self.filter_value, values=self._FILTERS, state="readonly", width=18).pack(side="left", padx=6)
        ttk.Button(controls, text="Aggiorna", command=self.refresh).pack(side="left")
        self.output = tk.Text(self, height=20, width=96, state="disabled", wrap="word")
        self.output.pack(fill="both", expand=True)
        self.refresh()

    def refresh(self) -> None:
        root = Path(os.getenv("LCO_OPENCLAW_SKILLS", ".lco-state/openclaw-quarantine"))
        imported = OpenClawSkillImporter(root).discover(root)
        selected = self.filter_value.get()
        definitions = OpenClawCapabilityRegistry().all()
        lines = [
            "Capacità abilitate LCO (Tier 4):",
        ]
        visible = 0
        for item in definitions:
            category = "Web" if item.permissions.network_read else "Filesystem"
            if selected == "Abilitate" and not item.enabled:
                continue
            if selected in {"Filesystem", "Web"} and category != selected:
                continue
            if selected == "Produttività" and item.source_skill != "wiki-maintainer":
                continue
            visible += 1
            lines.extend((
                f"• {item.name} — {item.status}",
                f"  Intent: {', '.join(item.intents)} | Rischio: {item.risk.value}",
                f"  Permessi: lettura file={item.permissions.filesystem_read}, scrittura file={item.permissions.filesystem_write}, rete={item.permissions.network_read}",
                f"  Provenienza: {item.provenance}",
                f"  Ultimo controllo: {item.last_checked}",
            ))
        if not visible:
            lines.append("Nessuna capability corrisponde al filtro.")
        lines.append("")
        lines.append(f"Skill esterne in quarantena: {len(imported)}")
        if selected in {"Tutte", "Quarantena"}:
            for skill in imported:
                lines.append(f"• {skill.name} {skill.version} · licenza {skill.license} · disabilitata")
        lines.append("Nessuna skill esterna viene eseguita direttamente da questo pannello.")
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", "\n".join(lines))
        self.output.configure(state="disabled")
