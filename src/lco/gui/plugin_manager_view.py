"""Small, safe GUI for the local Plugin and Capability manager."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from lco.plugins import (
    PluginError,
    PluginManager,
    official_plugin_packages,
)


class PluginManagerView(ttk.Frame):
    """GUI controls deliberately keep install and enable as distinct actions."""

    def __init__(self, master: tk.Misc, manager: PluginManager) -> None:
        super().__init__(master, padding=20)
        self.manager = manager
        self.status = tk.StringVar(
            value="Marketplace locale: seleziona un plugin, analizzalo, installalo e abilitalo separatamente."
        )
        ttk.Label(self, text="Plugin e capacità", font=("Segoe UI", 18, "bold")).pack(
            anchor="w"
        )
        ttk.Label(
            self, text="I pacchetti firmati eseguono solo tramite runtime LCO, broker dei permessi e verifica degli effetti."
        ).pack(anchor="w", pady=(2, 12))
        self.tree = ttk.Treeview(
            self,
            columns=("version", "category", "state", "risk"),
            show="headings",
            height=8,
        )
        for column, title, width in (
            ("version", "Versione", 95),
            ("category", "Categoria", 170),
            ("state", "Stato", 160),
            ("risk", "Rischio", 90),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor="w")
        self.tree.pack(fill="x", expand=False)
        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=12)
        for label, command in (
            ("Analizza", self.analyze),
            ("Installa", self.install),
            ("Abilita", self.enable),
            ("Disabilita", self.disable),
            ("Rimuovi", self.remove),
            ("Test sandbox", self.test_sandbox),
            ("Installa runtime", self.install_runtime),
            ("Test runtime", self.test_runtime),
            ("Aggiorna runtime", self.update_runtime),
            ("Ripristina", self.rollback_runtime),
            ("Aggiorna elenco", self.refresh),
        ):
            ttk.Button(controls, text=label, command=command).pack(
                side="left", padx=(0, 7)
            )
        self.details = tk.Text(self, height=12, wrap="word", state="disabled")
        self.details.pack(fill="both", expand=True)
        ttk.Label(
            self, textvariable=self.status, foreground="#24507a", wraplength=720
        ).pack(anchor="w", pady=(10, 0))
        self.refresh()

    def selected_id(self) -> str | None:
        selected = self.tree.selection()
        return selected[0] if selected else None

    def refresh(self) -> None:
        selected = self.selected_id()
        for row in self.tree.get_children():
            self.tree.delete(row)
        records = self.manager.installer.registry.load()
        secure_records = self.manager.secure_service.records()
        for item in official_plugin_packages():
            manifest = item["manifest"]
            record = records.get(manifest["plugin_id"])
            state = record.state.value if record else "MARKETPLACE"
            self.tree.insert(
                "",
                "end",
                iid=manifest["plugin_id"],
                values=(
                    manifest["version"],
                    manifest["category"],
                    state,
                    manifest["risk_level"],
                ),
            )
        for manifest in self.manager.secure_runtime_marketplace():
            plugin_id = manifest["plugin_id"]
            secure_record = secure_records.get(plugin_id)
            self.tree.insert(
                "",
                "end",
                iid=plugin_id,
                values=(
                    secure_record.active_version if secure_record else manifest["version"],
                    "Runtime firmato",
                    secure_record.state.value if secure_record else "SIGNED_MARKETPLACE",
                    "LOW",
                ),
            )
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
        self._show_details()

    def _show_details(self) -> None:
        plugin_id = self.selected_id()
        records = self.manager.installer.registry.load()
        secure_records = self.manager.secure_service.records()
        manifest = next(
            (
                item["manifest"]
                for item in official_plugin_packages()
                if item["manifest"]["plugin_id"] == plugin_id
            ),
            None,
        )
        if plugin_id in secure_records:
            payload = secure_records[plugin_id].as_dict() | {
                "runtime": "subprocess dedicato; IPC JSON; Permission Broker LCO",
                "isolation": "Job Object/process containment; non sandbox OS completa",
            }
        elif plugin_id in records:
            payload = records[plugin_id].as_dict()
        else:
            payload = {
                "manifest": manifest or {},
                "state": "MARKETPLACE",
                "actions": "Analizza → Installa (disabilitato) → Abilita",
            }
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", _pretty(payload))
        self.details.configure(state="disabled")

    def _run(self, operation: str) -> None:
        plugin_id = self.selected_id()
        if not plugin_id:
            self.status.set("Seleziona prima un plugin.")
            return
        try:
            secure = {item["plugin_id"]: item for item in self.manager.secure_runtime_marketplace()}
            if plugin_id in secure:
                if operation == "install_runtime":
                    record = self.manager.install_secure_runtime_fixture(
                        plugin_id, secure[plugin_id]["permissions"]
                    )
                elif operation == "enable":
                    record = self.manager.enable_secure_runtime(plugin_id)
                elif operation == "disable":
                    record = self.manager.secure_service.disable(plugin_id)
                    self.manager.refresh_bindings()
                elif operation == "update_runtime":
                    if not messagebox.askyesno("Aggiorna plugin", "Verificare firma, health check e aggiornare il runtime firmato?", parent=self):
                        return
                    record = self.manager.install_secure_runtime_fixture(
                        plugin_id, secure[plugin_id]["permissions"], version="1.1.0"
                    )
                elif operation == "rollback_runtime":
                    if not messagebox.askyesno("Ripristina versione", "Ripristinare la versione precedente del plugin?", parent=self):
                        return
                    record = self.manager.secure_service.rollback(plugin_id)
                    self.manager.refresh_bindings()
                else:
                    self.status.set("Questa azione non si applica al plugin runtime firmato.")
                    return
                self.status.set(f"{record.plugin_id}: {record.state.value}; firma {record.signature_state.value}; health {record.health}.")
                self.refresh()
                return
            if operation == "analyze":
                record = self.manager.installer.analyze(_fixture_path(plugin_id))
            elif operation == "install":
                manifest = next(
                    item["manifest"]
                    for item in official_plugin_packages()
                    if item["manifest"]["plugin_id"] == plugin_id
                )
                record = self.manager.install_official(
                    plugin_id, manifest["permissions"]["requested"]
                )
            elif operation == "enable":
                record = self.manager.installer.enable(plugin_id)
                self.manager.refresh_bindings()
            elif operation == "disable":
                record = self.manager.installer.disable(plugin_id)
                self.manager.refresh_bindings()
            elif operation == "remove":
                if not messagebox.askyesno(
                    "Rimuovi plugin",
                    "Rimuovere il pacchetto? I documenti dell'utente non saranno eliminati.",
                    parent=self,
                ):
                    return
                record = self.manager.installer.remove(plugin_id)
                self.manager.refresh_bindings()
            else:
                return
            self.status.set(
                f"{record.manifest.name}: {record.state.value}. {record.reason}"
            )
        except (PluginError, ValueError) as exc:
            self.status.set(f"Operazione rifiutata: {exc}")
        self.refresh()

    def analyze(self) -> None:
        self._run("analyze")

    def install(self) -> None:
        self._run("install")

    def enable(self) -> None:
        self._run("enable")

    def disable(self) -> None:
        self._run("disable")

    def remove(self) -> None:
        self._run("remove")

    def install_runtime(self) -> None:
        self._run("install_runtime")

    def test_runtime(self) -> None:
        plugin_id = self.selected_id()
        if plugin_id is None:
            self.status.set("Seleziona un plugin runtime firmato.")
            return
        if plugin_id not in {item["plugin_id"] for item in self.manager.secure_runtime_marketplace()}:
            self.status.set("Seleziona un plugin runtime firmato.")
            return
        try:
            record = self.manager.secure_service.records().get(plugin_id)
            if record is None:
                self.status.set("Installa e abilita prima il plugin runtime.")
                return
            if record.state.value != "ENABLED":
                self.status.set("Abilita prima il plugin runtime.")
                return
            smoke_root = self.manager.secure_service.root / "gui-smoke"
            smoke_root.mkdir(parents=True, exist_ok=True)
            if plugin_id == "lco-filesystem-worker":
                target = smoke_root / "filesystem-worker-smoke.txt"
                execution = self.manager.execute_secure_runtime(
                    plugin_id,
                    "CREATE_TEXT_FILE",
                    {"path": str(target), "content": "LCO GUI plugin smoke PASS"},
                    allowed_paths=(smoke_root,),
                    granted_permissions=("filesystem_read", "filesystem_write", "filesystem_move"),
                )
            else:
                target = smoke_root / "documents-worker-smoke.md"
                execution = self.manager.execute_secure_runtime(
                    plugin_id,
                    "CREATE_MARKDOWN",
                    {"path": str(target), "content": "# LCO GUI plugin smoke PASS"},
                    allowed_paths=(smoke_root,),
                    granted_permissions=("filesystem_read", "filesystem_write"),
                )
            verified = target.exists() and "LCO GUI plugin smoke PASS" in target.read_text(encoding="utf-8")
            self.status.set(
                f"Runtime {plugin_id}: {execution.status}; verifier={'PASS' if verified else 'FAIL'}; "
                f"execution_id={execution.execution_id}; process_cleaned={execution.process_cleaned}."
            )
        except (PluginError, ValueError) as exc:
            self.status.set(f"Test runtime non disponibile: {exc}")

    def update_runtime(self) -> None:
        self._run("update_runtime")

    def rollback_runtime(self) -> None:
        self._run("rollback_runtime")

    def test_sandbox(self) -> None:
        try:
            self.status.set(
                f"Sandbox: {self.manager.installer.sandbox_health()['status']} (isolamento processuale, rete negata)"
            )
        except PluginError as exc:
            self.status.set(f"Sandbox non disponibile: {exc}")


def _fixture_path(plugin_id: str) -> Path:
    return next(
        item["path"]
        for item in official_plugin_packages()
        if item["manifest"]["plugin_id"] == plugin_id
    )


def _pretty(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
