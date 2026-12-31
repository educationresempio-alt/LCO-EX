"""A41 Mission Control: real product state rendered without blocking Tk."""

from __future__ import annotations

import json
import os
import sys
import queue
import threading
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from lco.version import __version__

from .controller import GuiController


class MissionControlView(ttk.Frame):
    TAB_TITLES = (
        "HOME / CONTROL CENTER",
        "NUOVO TASK",
        "AGENTI",
        "WORKFLOW",
        "ATTIVITÀ IN CORSO",
        "RISULTATI / ARTIFACT",
        "SELF-REPAIR",
        "EXPERIENCE KB",
        "CODEX SUPERVISOR",
        "PROVIDER / MODELLI",
        "SISTEMA / PC",
        "LOG / DIAGNOSTICA",
        "SICUREZZA / HUMAN GATE",
        "BACKUP / RECOVERY",
        "SETTINGS",
    )

    def __init__(
        self,
        master: tk.Misc,
        controller: GuiController,
        navigate: Callable[[str], None],
        *,
        poll_ms: int = 2500,
    ) -> None:
        super().__init__(master, padding=10)
        self.controller = controller
        self.navigate = navigate
        self.poll_ms = max(1000, poll_ms)
        self._messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._closed = False
        self._refresh_running = False
        self._snapshot: dict[str, Any] = {}
        self._cpu_history: deque[float] = deque(maxlen=60)
        self._ram_history: deque[float] = deque(maxlen=60)
        self._gpu_history: deque[float] = deque(maxlen=60)
        self._latest_report = ""
        self._diagnosing = False
        self.diagnostic_note = tk.StringVar(value="")
        self._refresh_job: str | None = None
        self._workers: set[threading.Thread] = set()
        self._workers_lock = threading.RLock()

        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="MISSION CONTROL", font=("Segoe UI", 19, "bold")).pack(side="left")
        self.status = tk.StringVar(value=f"LCO {__version__} · caricamento stato…")
        ttk.Label(header, textvariable=self.status).pack(side="left", padx=16)
        ttk.Button(header, text="Aggiorna", command=self.refresh).pack(side="right")
        ttk.Button(header, text="Diagnostica completa", command=self.run_diagnostic).pack(side="right", padx=6)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.navigation = tk.Listbox(
            body,
            width=28,
            exportselection=False,
            activestyle="none",
            font=("Segoe UI", 10),
        )
        self.navigation.pack(side="left", fill="y", padx=(0, 8))
        self.navigation.bind("<<ListboxSelect>>", self._on_navigation)
        self.content = ttk.Frame(body)
        self.content.pack(side="left", fill="both", expand=True)
        self.content.rowconfigure(0, weight=1)
        self.content.columnconfigure(0, weight=1)
        self.pages: dict[str, ttk.Frame] = {}
        self.texts: dict[str, tk.Text] = {}
        for title in self.TAB_TITLES:
            self.navigation.insert("end", title)
            page = ttk.Frame(self.content, padding=10)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[title] = page
        self.navigation.selection_set(0)
        self._show_page(self.TAB_TITLES[0])

        self._build_home()
        self._build_task()
        self._build_agents()
        self._build_workflows()
        self._build_activities()
        self._build_artifacts()
        self._build_text_page("SELF-REPAIR", "Errori, fingerprint, patch strutturate, verifiche e rollback.")
        self._build_text_page("EXPERIENCE KB", "Esperienze verificate, degradate o invalidate.")
        self._build_supervisor()
        self._build_text_page("PROVIDER / MODELLI", "Routing, health, modello attivo e fallback.")
        self._build_system()
        self._build_diagnostics()
        self._build_security()
        self._build_recovery()
        self._build_settings()

        self._poll_job = self.after(100, self._poll_messages)
        self._refresh_job = self.after(200, self.refresh)

    @staticmethod
    def _text_widget(parent: tk.Misc) -> tk.Text:
        text = tk.Text(parent, wrap="word", height=12, font=("Segoe UI", 10), relief="flat")
        scroll = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        scroll.pack(side="right", fill="y", pady=(8, 0))
        text.configure(yscrollcommand=scroll.set)
        text.pack(fill="both", expand=True, pady=(8, 0))
        text.configure(state="disabled")
        return text

    def _build_text_page(self, key: str, description: str) -> None:
        page = self.pages[key]
        ttk.Label(page, text=key, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(page, text=description, wraplength=900).pack(anchor="w", pady=(2, 4))
        self.texts[key] = self._text_widget(page)

    def _build_home(self) -> None:
        page = self.pages["HOME / CONTROL CENTER"]
        self.home_title = tk.StringVar(value="Stato LCO in caricamento")
        ttk.Label(page, textvariable=self.home_title, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        cards = ttk.Frame(page)
        cards.pack(fill="x", pady=8)
        self.home_values: dict[str, tk.StringVar] = {}
        for index, label in enumerate(("LCO", "MODELLI", "CODEX", "PC", "SICUREZZA")):
            frame = ttk.LabelFrame(cards, text=label, padding=8)
            frame.grid(
                row=index // 3,
                column=index % 3,
                sticky="nsew",
                padx=3,
                pady=3,
            )
            cards.columnconfigure(index % 3, weight=1)
            value = tk.StringVar(value="…")
            self.home_values[label] = value
            ttk.Label(frame, textvariable=value, justify="left", wraplength=190).pack(anchor="w")
        self.texts["HOME / CONTROL CENTER"] = self._text_widget(page)

    def _build_task(self) -> None:
        page = self.pages["NUOVO TASK"]
        ttk.Label(page, text="COSA VUOI FARE?", font=("Segoe UI", 15, "bold")).pack(anchor="w")
        self.task_goal = tk.StringVar()
        entry = ttk.Entry(page, textvariable=self.task_goal, font=("Segoe UI", 11))
        entry.pack(fill="x", pady=8)
        actions = ttk.Frame(page)
        actions.pack(fill="x")
        ttk.Button(actions, text="PREPARA PIANO", command=self.preview_task).pack(side="left")
        ttk.Button(actions, text="CONTINUA IN NUOVO LAVORO", command=lambda: self.navigate("Nuovo lavoro")).pack(side="left", padx=6)
        ttk.Button(actions, text="STOP", command=self.stop_selected_workflow).pack(side="left")
        self.texts["NUOVO TASK"] = self._text_widget(page)

    def _build_agents(self) -> None:
        page = self.pages["AGENTI"]
        header = ttk.Frame(page)
        header.pack(fill="x")
        ttk.Label(header, text="AGENT CENTER", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Button(header, text="APRI GESTIONE AGENTI", command=lambda: self.navigate("Assistenti")).pack(side="right")
        self.agent_goal = tk.StringVar()
        ttk.Entry(page, textvariable=self.agent_goal).pack(fill="x", pady=(8, 2))
        agent_actions = ttk.Frame(page)
        agent_actions.pack(fill="x")
        for index, (label, command) in enumerate(
            (
                ("CREA AGENTE DA CHAT", self.create_agent_from_chat),
                ("TESTA SELEZIONATO", self.test_selected_agent),
                ("BENCHMARK", lambda: self.agent_action("benchmark")),
                ("RIPARA SAFE", lambda: self.agent_action("repair")),
                ("DUPLICA", lambda: self.agent_action("duplicate")),
                ("DISABILITA", lambda: self.agent_action("disable")),
                ("DETTAGLI", self.show_agent_details),
                ("PROVA QWEN 3", self.qwen_trial),
            )
        ):
            ttk.Button(agent_actions, text=label, command=command).grid(
                row=index // 4,
                column=index % 4,
                sticky="ew",
                padx=3,
                pady=3,
            )
            agent_actions.columnconfigure(index % 4, weight=1)
        columns = ("name", "status", "health", "model", "last_test")
        self.agent_tree = ttk.Treeview(page, columns=columns, show="headings", height=9)
        for column, title, width in (
            ("name", "Agente", 220),
            ("status", "Stato", 100),
            ("health", "Health", 100),
            ("model", "Modello", 160),
            ("last_test", "Ultimo test", 180),
        ):
            self.agent_tree.heading(column, text=title)
            self.agent_tree.column(column, width=width, anchor="w")
        self.agent_tree.pack(fill="both", expand=True, pady=8)
        self.texts["AGENTI"] = self._text_widget(page)

    def _build_workflows(self) -> None:
        page = self.pages["WORKFLOW"]
        ttk.Label(page, text="WORKFLOW", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Button(page, text="NUOVO WORKFLOW", command=lambda: self.navigate("Nuovo lavoro")).pack(anchor="w", pady=4)
        self.texts["WORKFLOW"] = self._text_widget(page)

    def _build_activities(self) -> None:
        page = self.pages["ATTIVITÀ IN CORSO"]
        actions = ttk.Frame(page)
        actions.pack(fill="x")
        ttk.Label(actions, text="ATTIVITÀ", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Button(actions, text="STOP", command=self.stop_selected_workflow).pack(side="right")
        ttk.Button(actions, text="RIPROVA", command=self.retry_selected_workflow).pack(side="right", padx=5)
        ttk.Button(actions, text="RIPRENDI", command=self.resume_selected_workflow).pack(side="right")
        columns = ("task", "status", "progress", "agent", "model")
        self.activity_tree = ttk.Treeview(page, columns=columns, show="headings", height=16)
        for column, title, width in (
            ("task", "Task", 310),
            ("status", "Stato", 110),
            ("progress", "Progress", 80),
            ("agent", "Agente", 140),
            ("model", "Modello", 160),
        ):
            self.activity_tree.heading(column, text=title)
            self.activity_tree.column(column, width=width, anchor="w")
        self.activity_tree.pack(fill="both", expand=True, pady=8)

    def _build_artifacts(self) -> None:
        page = self.pages["RISULTATI / ARTIFACT"]
        ttk.Label(page, text="RISULTATI E ARTIFACT", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.artifact_tree = ttk.Treeview(page, columns=("name", "type", "verified", "path"), show="headings", height=15)
        for column, title, width in (("name", "Nome", 200), ("type", "Tipo", 90), ("verified", "Verificato", 90), ("path", "Percorso", 500)):
            self.artifact_tree.heading(column, text=title)
            self.artifact_tree.column(column, width=width, anchor="w")
        self.artifact_tree.pack(fill="both", expand=True, pady=8)
        ttk.Button(page, text="APRI RISULTATO", command=self.open_selected_artifact).pack(anchor="e")

    def _build_supervisor(self) -> None:
        page = self.pages["CODEX SUPERVISOR"]
        actions = ttk.Frame(page)
        actions.pack(fill="x")
        ttk.Label(actions, text="CODEX SUPERVISOR", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Button(actions, text="START", command=lambda: self.choose_supervisor_prompt(False)).pack(side="left", padx=(12, 3))
        ttk.Button(actions, text="STOP", command=self.stop_supervisor).pack(side="left", padx=3)
        ttk.Button(actions, text="RESUME", command=lambda: self.choose_supervisor_prompt(True)).pack(side="left", padx=3)
        ttk.Button(actions, text="RICONCILIA", command=self.recover_supervisor).pack(side="left", padx=3)
        self.texts["CODEX SUPERVISOR"] = self._text_widget(page)

    def _build_system(self) -> None:
        page = self.pages["SISTEMA / PC"]
        header = ttk.Frame(page)
        header.pack(fill="x")
        ttk.Label(header, text="Dial AI EX  ·  Sistema", font=("Segoe UI", 14, "bold")).pack(side="left")
        self.dial_status = tk.StringVar(value="Lettura sensori…")
        ttk.Label(header, textvariable=self.dial_status).pack(side="right")
        cards = tk.Frame(page, bg="#101820")
        cards.pack(fill="x", pady=(6, 0))
        self.thermal_labels = {}
        for i, (name, color) in enumerate((("CPU", "#c5f467"), ("Scheda madre", "#66d9ef"), ("GPU", "#b9a2ff"))):
            cards.columnconfigure(i, weight=1, uniform="sensor")
            box = tk.Frame(cards, bg="#1c2936", padx=12, pady=6)
            box.grid(row=0, column=i, sticky="ew", padx=2, pady=2)
            tk.Label(box, text=name.upper(), bg="#1c2936", fg=color, font=("Segoe UI", 9, "bold")).pack(anchor="w")
            value = tk.StringVar(value="—")
            self.thermal_labels[name] = value
            tk.Label(box, textvariable=value, bg="#1c2936", fg="white", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        self.system_canvas = tk.Canvas(page, height=115, background="#101820", highlightthickness=0)
        self.system_canvas.pack(fill="x", pady=8)
        self.system_canvas.bind("<Configure>", lambda _: self._draw_graph())
        self.texts["SISTEMA / PC"] = self._text_widget(page)

    def _build_diagnostics(self) -> None:
        page = self.pages["LOG / DIAGNOSTICA"]
        actions = ttk.Frame(page)
        actions.pack(fill="x")
        ttk.Label(actions, text="LOG E DIAGNOSTICA", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Button(actions, text="DIAGNOSTICA COMPLETA", command=self.run_diagnostic).pack(side="left", padx=(12, 4))
        ttk.Button(actions, text="AUTO-FIX SAFE", command=self.run_safe_fix).pack(side="left", padx=4)
        ttk.Button(actions, text="APRI REPORT", command=self.open_latest_report).pack(side="left", padx=4)
        ttk.Label(page, textvariable=self.diagnostic_note, wraplength=540, justify="left").pack(anchor="w", pady=5)
        self.texts["LOG / DIAGNOSTICA"] = self._text_widget(page)

    def _build_recovery(self) -> None:
        page = self.pages["BACKUP / RECOVERY"]
        actions = ttk.Frame(page)
        actions.pack(fill="x")
        ttk.Label(actions, text="BACKUP E RECOVERY", font=("Segoe UI", 14, "bold")).pack(side="left")
        ttk.Button(actions, text="RICONCILIA STATO", command=self.recover_product).pack(side="left", padx=12)
        self.texts["BACKUP / RECOVERY"] = self._text_widget(page)

    def _build_security(self) -> None:
        page = self.pages["SICUREZZA / HUMAN GATE"]
        ttk.Label(
            page,
            text="SICUREZZA E HUMAN GATE",
            font=("Segoe UI", 14, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            page,
            text=(
                "Ogni approvazione è legata all'hash del piano. "
                "Le operazioni SURF REAL restano disabilitate."
            ),
            wraplength=900,
        ).pack(anchor="w", pady=(2, 6))
        controls = ttk.Frame(page)
        controls.pack(fill="x")
        for index, (label, command) in enumerate((
            ("APPROVA", self.approve_selected_action),
            ("RIFIUTA", self.reject_selected_action),
            ("FREEZE", self.freeze_selected_action),
            ("ESEGUI", self.execute_selected_action),
            ("STOP", self.stop_selected_action),
            ("ROLLBACK", self.rollback_selected_action),
        )):
            ttk.Button(controls, text=label, command=command).grid(
                row=index // 3,
                column=index % 3,
                sticky="ew",
                padx=3,
                pady=3,
            )
            controls.columnconfigure(index % 3, weight=1)
        columns = ("action", "status", "target", "risk", "hash")
        self.action_tree = ttk.Treeview(
            page,
            columns=columns,
            show="headings",
            height=8,
        )
        for column, label, width in (
            ("action", "Action ID", 190),
            ("status", "Stato", 110),
            ("target", "Target", 250),
            ("risk", "Rischio", 80),
            ("hash", "Plan hash", 210),
        ):
            self.action_tree.heading(column, text=label)
            self.action_tree.column(column, width=width, anchor="w")
        self.action_tree.pack(fill="x", pady=7)
        self.texts["SICUREZZA / HUMAN GATE"] = self._text_widget(page)

    def _build_settings(self) -> None:
        page = self.pages["SETTINGS"]
        ttk.Label(page, text="SETTINGS", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(page, text="Configurazione provider, modelli, workspace, timeout e logging.").pack(anchor="w", pady=6)
        ttk.Button(page, text="APRI IMPOSTAZIONI", command=lambda: self.navigate("Impostazioni")).pack(anchor="w")
        self.texts["SETTINGS"] = self._text_widget(page)

    def _on_navigation(self, _event: tk.Event[tk.Misc]) -> None:
        selection = self.navigation.curselection()
        if selection:
            self._show_page(self.TAB_TITLES[int(selection[0])])

    def _show_page(self, title: str) -> None:
        self.pages[title].tkraise()

    def _background(self, name: str, action: Callable[[], Any]) -> None:
        def worker() -> None:
            try:
                self._messages.put((name, action()))
            except Exception as exc:  # surfaced as friendly UI state
                self._messages.put(("error", (name, exc)))
            finally:
                with self._workers_lock:
                    self._workers.discard(threading.current_thread())

        thread = threading.Thread(
            target=worker,
            name=f"lco-mission-{name}",
            daemon=True,
        )
        with self._workers_lock:
            self._workers.add(thread)
        thread.start()

    def refresh(self) -> None:
        if self._closed or self._refresh_running:
            return
        if self._refresh_job is not None:
            try:
                self.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
        self._refresh_job = None
        self._refresh_running = True
        self._background("snapshot", self.controller.mission_control_snapshot)

    def _schedule_refresh(self) -> None:
        if self._closed:
            return
        if self._refresh_job is not None:
            try:
                self.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
        self._refresh_job = self.after(self.poll_ms, self.refresh)

    def _poll_messages(self) -> None:
        try:
            while True:
                name, payload = self._messages.get_nowait()
                if name == "snapshot":
                    self._refresh_running = False
                    self._render_snapshot(payload)
                elif name == "qwen-trial":
                    self._testing_qwen = False
                    self._write("AGENTI", [
                        f"{payload['status']} | {payload['model']} | {payload['engine']}",
                        *[f"{row['agent']}  {row['seconds']} s  {row['tokens']} token  {row['output']}" for row in payload["runs"]],
                    ])
                elif name == "task-preview":
                    self._render_task_preview(payload)
                elif name == "diagnostic":
                    self._diagnosing = False
                    self._latest_report = str(payload.get("markdown", ""))
                    checks = payload.get("payload", {}).get("health", {}).get("checks", [])
                    issues = [str(x["component"]) for x in checks if x.get("status") != "OK"]
                    result = "Completata" if payload.get("status") == "PASS" else "Da verificare"
                    if issues:
                        result += " · Avvisi su " + ", ".join(issues)
                    self.diagnostic_note.set(result + ("\n" + Path(self._latest_report).name if self._latest_report else ""))
                    self._write("LOG / DIAGNOSTICA", [f"Diagnostica: {payload.get('status', 'UNKNOWN')}", f"Report: {self._latest_report}"])
                    self.refresh()
                elif name == "safe-fix":
                    self._write("LOG / DIAGNOSTICA", [f"Auto-fix sicuro: {payload.get('status', 'UNKNOWN')}", *[f"• {item.get('action')}: {item.get('status')}" for item in payload.get("actions", [])]])
                    self.refresh()
                elif name in {
                    "workflow-action",
                    "supervisor-action",
                    "recovery",
                    "agent-create",
                    "agent-test",
                    "agent-action",
                    "real-action",
                }:
                    operation_status = (
                        str(payload.get("status", "UNKNOWN"))
                        if isinstance(payload, dict)
                        else "UNKNOWN"
                    )
                    if operation_status in {
                        "FAIL",
                        "FAILED",
                        "ERROR",
                        "REJECTED",
                        "SAFE_ABORT",
                        "BLOCKED_EXTERNAL",
                        "NEEDS_ATTENTION",
                    }:
                        self.status.set(
                            f"Operazione non completata: {operation_status}"
                        )
                    else:
                        self.status.set(f"Stato operazione: {operation_status}")
                    self.refresh()
                elif name == "error":
                    action, exc = payload
                    if action == "qwen-trial":
                        self._testing_qwen = False
                        self._write("AGENTI", ["Prova Qwen 3 non riuscita", str(exc)])
                    if action == "diagnostic":
                        self._diagnosing = False
                        self.diagnostic_note.set("Diagnostica non riuscita. Consulta il registro e riprova.")
                    if action == "snapshot":
                        self._refresh_running = False
                        self._schedule_refresh()
                    recorder = getattr(self.controller, "record_ui_error", None)
                    if callable(recorder):
                        recorder(str(action), exc)
                    self.status.set(self._friendly_error(action, exc))
        except queue.Empty:
            pass
        if not self._closed and self.winfo_exists():
            self._poll_job = self.after(150, self._poll_messages)

    @staticmethod
    def _friendly_error(action: str, exc: BaseException) -> str:
        del exc
        return (
            f"{action}: operazione non completata. "
            "LCO ha fermato il passaggio in sicurezza; apri Diagnostica o riprova."
        )

    def _write(self, key: str, lines: list[str]) -> None:
        text = self.texts[key]
        offset = text.yview()[0]
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("end", "\n".join(str(line).replace("None", "—") for line in lines))
        text.configure(state="disabled")
        text.yview_moveto(offset)

    def _render_snapshot(self, data: dict[str, Any]) -> None:
        self._snapshot = data
        status = str(data.get("status", "UNKNOWN"))
        self.status.set(f"LCO {data.get('version', __version__)} · {status}")
        system = data.get("system", {})
        security = data.get("security", {})
        real_actions = data.get("real_actions", [])
        providers = data.get("providers", [])
        supervisor = data.get("supervisor", {})
        agents = data.get("agents", {})
        run_summary = data.get("runs", {})
        self.home_title.set(f"Sistema {status} · {agents.get('count', 0)} agenti registrati")
        self.home_values["LCO"].set(f"Versione {data.get('version')}\nRun attivi: {system.get('active_runs', 0)}\nQueue: {system.get('queue_depth', 0)}")
        provider = providers[0] if providers else {}
        model_status = {"READY": "Pronto", "WARNING": "Da verificare", "ERROR": "Offline", "UNKNOWN": "In verifica"}.get(provider.get("state"), "Da verificare")
        self.home_values["MODELLI"].set(f"{provider.get('name', provider.get('provider_id', 'AUTO'))}\n{provider.get('default_model', provider.get('model', 'AUTO'))}\n{model_status}")
        self.home_values["CODEX"].set(f"{supervisor.get('status', 'IDLE')}\nIteration: {supervisor.get('iteration', supervisor.get('current_iteration', 0))}\nRetry: {supervisor.get('retries', 0)}")
        gpu_text = f"{system['gpu_percent']}%" if system.get("gpu_percent") is not None else "—"
        self.home_values["PC"].set(f"CPU {system.get('cpu_percent', '—')}%\nRAM {self._percent(system.get('ram_used_bytes'), system.get('ram_total_bytes'))}%\nGPU {gpu_text}")
        self.home_values["SICUREZZA"].set(f"SURF writes: {security.get('surf_writes', 0)}\nGate: {security.get('pending_approvals', 0)}\nOrfani: {security.get('orphan_processes', 0)}")
        health_checks = data.get("health", {}).get("checks", [])
        health_lines = [
            f"• {item.get('component', 'componente')}: "
            f"{item.get('status', 'UNKNOWN')} — {item.get('reason', '')}"
            + (
                f" · Azione: {item.get('suggested_action')}"
                if item.get("status") != "OK" and item.get("suggested_action")
                else ""
            )
            for item in sorted(health_checks, key=lambda x: isinstance(x, dict) and x.get("status") == "OK")
            if isinstance(item, dict)
        ]
        self._write(
            "HOME / CONTROL CENTER",
            [
                f"Health: {status}",
                "Task recente: "
                + (
                    str(run_summary.get("latest", {}).get("task", "nessuno"))
                    if isinstance(run_summary.get("latest"), dict)
                    else "nessuno"
                ),
                f"Artifact recenti: {len(data.get('artifacts', []))}",
                "Aggiornamento live non blocca la GUI.",
                "",
                "HEALTH CENTER",
                *health_lines,
            ],
        )
        self._render_agents(agents.get("agents", []))
        self._render_workflows(data.get("workflows", []))
        self._render_activities(data.get("workflows", []), run_summary)
        self._render_artifacts(data.get("artifacts", []))
        repair = data.get("self_repair", {})
        self._write("SELF-REPAIR", [f"Stato: {repair.get('status', 'UNKNOWN')}", f"Engine: {repair.get('engine', 'OFFLINE')}", f"Errori recenti: {repair.get('recent_error_count', 0)}", f"Tentativi sessione: {repair.get('attempts', 0)}", f"Memoria: {repair.get('experience_kb', 'UNKNOWN')}"])
        experience = data.get("experience", {})
        self._write("EXPERIENCE KB", [f"Stato: {experience.get('status', 'UNKNOWN')}", f"Esperienze persistenti: {experience.get('count', 0)}", f"Corruzione: {'sì' if experience.get('corrupted') else 'no'}", f"Esperienze verificate: {experience.get('verified', 0)}"])
        self._render_supervisor(supervisor)
        self._render_providers(
            providers,
            str(data.get("provider_refresh", "UNKNOWN")),
        )
        self._render_system(system)
        logs = data.get("logs", {})
        self._write(
            "LOG / DIAGNOSTICA",
            [
                "USER LOG",
                *logs.get("user", [])[-5:],
                "",
                "TECH LOG",
                *logs.get("technical", [])[-5:],
                "",
                "AUDIT LOG",
                *logs.get("audit", [])[-5:],
                "",
                "Gli errori tecnici restano separati dai messaggi principali.",
            ],
        )
        self._render_security(real_actions, security)
        self._write("BACKUP / RECOVERY", [f"Backup rilevati: {len(data.get('backups', []))}", *data.get("backups", [])[-10:]])
        settings = data.get("settings", {})
        self._write("SETTINGS", [f"Persistence: {settings.get('persistence_dir', '')}", f"Log: {settings.get('log_dir', '')}", f"Safe mode: {settings.get('safe_mode', True)}", f"Repository write: {settings.get('repository_write', False)}"])
        self._schedule_refresh()

    @staticmethod
    def _percent(value: Any, total: Any) -> float:
        try:
            return round(float(value) * 100 / float(total), 1) if float(total) else 0.0
        except (TypeError, ValueError, ZeroDivisionError):
            return 0.0

    def _render_agents(self, agents: list[dict[str, Any]]) -> None:
        selected = self.agent_tree.selection()
        for item in self.agent_tree.get_children():
            self.agent_tree.delete(item)
        for agent in agents:
            self.agent_tree.insert("", "end", iid=str(agent.get("agent_id")), values=(agent.get("name", ""), agent.get("status", ""), agent.get("health", ""), agent.get("preferred_model") or agent.get("coding_model", "AUTO"), agent.get("last_test_result", "")))

        if selected and self.agent_tree.exists(selected[0]):
            self.agent_tree.selection_set(selected[0])

    def qwen_trial(self) -> None:
        if getattr(self, "_testing_qwen", False):
            return
        self._testing_qwen = True
        self._write("AGENTI", ["Prova Qwen 3 8B in corso con due agenti locali..."])

        def run():
            root = Path(self.controller.application.config.persistence_dir).resolve() / "qwen-trials"
            root.mkdir(parents=True, exist_ok=True)
            result = self.controller._run_managed_command(
                [sys.executable, "-I", "-m", "lco.agents.qwen_trial", str(root)],
                cwd=root, timeout=260,
            )
            if result.returncode:
                raise RuntimeError((result.stderr.strip() or "Verifica Ollama e qwen3:8b").splitlines()[-1][:220])
            return json.loads(result.stdout)

        self._background("qwen-trial", run)

    def create_agent_from_chat(self) -> None:
        objective = self.agent_goal.get().strip()
        if not objective:
            self.status.set("Descrivi prima lo scopo del nuovo agente")
            return
        self.status.set("Blueprint, sandbox, test e benchmark in corso…")
        self._background(
            "agent-create",
            lambda: self.controller.create_agent_from_chat(objective),
        )

    def test_selected_agent(self) -> None:
        selected = self.agent_tree.selection()
        if not selected:
            self.status.set("Seleziona un agente da testare")
            return
        self.status.set("Test agente in corso…")
        self._background(
            "agent-test",
            lambda: self.controller.test_agent(str(selected[0])),
        )

    def agent_action(self, action: str) -> None:
        selected = self.agent_tree.selection()
        if not selected:
            self.status.set("Seleziona prima un agente")
            return
        agent_id = str(selected[0])
        handlers = {
            "benchmark": self.controller.benchmark_agent,
            "repair": self.controller.repair_agent,
            "duplicate": self.controller.duplicate_agent,
            "disable": self.controller.disable_agent,
        }
        handler = handlers[action]
        self.status.set(f"{action}: operazione agente in corso…")
        self._background("agent-action", lambda: handler(agent_id))

    def show_agent_details(self) -> None:
        selected = self.agent_tree.selection()
        if not selected:
            self.status.set("Seleziona prima un agente")
            return
        try:
            details = self.controller.agent_details(str(selected[0]))
        except (KeyError, RuntimeError, ValueError) as exc:
            self.status.set(self._friendly_error("dettagli agente", exc))
            return
        self._write(
            "AGENTI",
            [
                f"Nome: {details.get('name', '')}",
                f"Scopo: {details.get('description', '')}",
                f"Stato: {details.get('status', '')}",
                f"Capability: {', '.join(details.get('capabilities', []))}",
                f"Tool: {', '.join(details.get('tools', []))}",
                f"Modello: {details.get('preferred_model', '')}",
                f"Workspace: {details.get('workspace', '')}",
            ],
        )

    def _render_workflows(self, workflows: list[dict[str, Any]]) -> None:
        templates = self.controller.workflow_templates()
        lines = [f"Template disponibili: {len(templates)}", *[f"• {item.get('name', item.get('workflow_id', 'workflow'))}" for item in templates], "", f"Run in history: {len(workflows)}"]
        self._write("WORKFLOW", lines)

    def _render_activities(self, workflows: list[dict[str, Any]], run_summary: dict[str, Any]) -> None:
        for item in self.activity_tree.get_children():
            self.activity_tree.delete(item)
        for run in workflows:
            run_id = str(run.get("run_id", ""))
            self.activity_tree.insert("", "end", iid=run_id, values=(run.get("workflow_id", run.get("task", "workflow")), run.get("status", ""), f"{round(float(run.get('progress', 0)) * 100)}%", run.get("agent_id", "AUTO"), run.get("model", "AUTO")))
        latest = run_summary.get("latest")
        if isinstance(latest, dict) and latest.get("run_id") not in self.activity_tree.get_children():
            self.activity_tree.insert("", "end", iid=str(latest.get("run_id")), values=(latest.get("task", "task"), latest.get("status", ""), f"{round(float(latest.get('progress', 0)) * 100)}%", latest.get("agent_id", ""), latest.get("model", "")))

    def _render_artifacts(self, artifacts: list[dict[str, Any]]) -> None:
        for item in self.artifact_tree.get_children():
            self.artifact_tree.delete(item)
        for index, artifact in enumerate(artifacts):
            self.artifact_tree.insert("", "end", iid=f"artifact-{index}", values=(artifact.get("name", "artifact"), artifact.get("type", ""), "sì" if artifact.get("verified") else "no", artifact.get("path", "")))

    def _render_supervisor(self, supervisor: dict[str, Any]) -> None:
        self._write("CODEX SUPERVISOR", [f"Stato: {supervisor.get('status', 'IDLE')}", f"Loop: {supervisor.get('loop_id', '')}", f"Iteration: {supervisor.get('iteration', supervisor.get('current_iteration', 0))}", f"PID: {supervisor.get('pid', '—')}", f"Heartbeat: {supervisor.get('last_heartbeat', supervisor.get('updated_at', ''))}", f"Prompt: {supervisor.get('prompt', supervisor.get('current_prompt', ''))}", f"Report: {supervisor.get('last_report', '')}", f"Retry / resume: {supervisor.get('retries', 0)} / {supervisor.get('resume_count', 0)}"])

    def _render_providers(
        self,
        providers: list[dict[str, Any]],
        refresh_status: str,
    ) -> None:
        lines = [
            f"Provider configurati: {len(providers)}",
            f"Health refresh: {refresh_status}",
        ]
        for provider in providers:
            lines.extend([f"• {provider.get('name', provider.get('provider_id', 'provider'))}", f"  Stato: {provider.get('state', 'UNKNOWN')}", f"  Modello: {provider.get('default_model', provider.get('model', 'AUTO'))}", f"  Latenza: {provider.get('latency_ms', '—')} ms", f"  Ultimo errore: {provider.get('last_error') or 'nessuno'}"])
        self._write("PROVIDER / MODELLI", lines)

    def _render_system(self, system: dict[str, Any]) -> None:
        cpu = float(system.get("cpu_percent") or 0.0)
        ram = self._percent(system.get("ram_used_bytes"), system.get("ram_total_bytes"))
        gpu_raw = system.get("gpu_percent")
        gpu = float(gpu_raw) if isinstance(gpu_raw, (int, float)) else 0.0
        gpu_label = f"{gpu}%" if gpu_raw is not None else "non disponibile"
        self._cpu_history.append(cpu)
        self._ram_history.append(ram)
        if gpu_raw is not None:
            self._gpu_history.append(gpu)
        else:
            self._gpu_history.clear()
        self._draw_graph()
        dial = system.get("dial") or {}
        sensors = dial.get("temperatures", {})
        for key, label in self.thermal_labels.items():
            value = sensors.get(key)
            peak = dial.get("peaks", {}).get(key, value)
            label.set(f"{value:g} °C   ·   max {peak:g}°" if value is not None else "Non disponibile")
        alerts = dial.get("pressure") or []
        self.dial_status.set("Carico alto · " + ", ".join(alerts) if alerts else "Aggiornamento automatico")
        traffic = dial.get("disk_mib_s")
        lines = []
        if not sensors.get("CPU") and not sensors.get("Scheda madre"):
            lines.append("Per CPU e scheda madre verifica il servizio sensori di Dial AI EX.")
        if traffic:
            lines.append(f"Disco  ·  lettura {traffic[0]:g} MiB/s    scrittura {traffic[1]:g} MiB/s")
        for title, items in (("AGENTI E MONITOR", dial.get("agents")), ("PROCESSI PIÙ ATTIVI", dial.get("top"))):
            if not items:
                continue
            lines.append(title)
            for item in items:
                load = "…" if item["cpu"] is None else f"{item['cpu']:.1f}%"
                lines.append(f"{item['name']}  ×{item['count']}   ·   {item['group']}   ·   CPU {load}   ·   RAM {item['mib']} MiB")
        self._write("SISTEMA / PC", lines + [f"CPU: {cpu}% · {system.get('logical_cpus', 0)} thread", f"RAM: {ram}% · {self._bytes(system.get('ram_used_bytes'))} / {self._bytes(system.get('ram_total_bytes'))}", f"GPU: {gpu_label} · VRAM {self._bytes(system.get('vram_used_bytes'))} / {self._bytes(system.get('vram_total_bytes'))}", f"Disco libero: {self._bytes(system.get('disk_free_bytes'))}", f"Processi totali: {system.get('process_count', 0)} · misurabili: {dial.get('measured', '—')}", f"Queue: {system.get('queue_depth', 0)} · Run attivi: {system.get('active_runs', 0)} · Retry: {system.get('retry_count', 0)}"])

    def _render_security(
        self,
        actions: list[dict[str, Any]],
        security: dict[str, Any],
    ) -> None:
        for item in self.action_tree.get_children():
            self.action_tree.delete(item)
        for action in actions:
            action_id = str(action.get("action_id", ""))
            if not action_id:
                continue
            self.action_tree.insert(
                "",
                "end",
                iid=action_id,
                values=(
                    action_id,
                    action.get("status", action.get("final_status", "")),
                    action.get("target", ""),
                    action.get("risk_level", ""),
                    str(action.get("plan_hash", ""))[:24],
                ),
            )
        self._write(
            "SICUREZZA / HUMAN GATE",
            [
                f"SURF_WRITES: {security.get('surf_writes', 0)}",
                f"Azioni REAL registrate: {security.get('real_actions', 0)}",
                f"Approvazioni pendenti: {security.get('pending_approvals', 0)}",
                "Approval: legata all'hash del piano congelato",
                f"Workspace confinement: {security.get('workspace_confinement', 'UNKNOWN')}",
                f"Process integrity: {security.get('process_integrity', 'UNKNOWN')}",
                f"Remote access guard: {security.get('remote_access_guard', 'READ_ONLY')}",
            ],
        )

    @staticmethod
    def _bytes(value: Any) -> str:
        try:
            amount = float(value)
        except (TypeError, ValueError):
            return "—"
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if amount < 1024 or unit == "TB":
                return f"{amount:.1f} {unit}"
            amount /= 1024
        return "—"

    def _draw_graph(self) -> None:
        canvas = self.system_canvas
        canvas.delete("all")
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        for history, color, label in ((self._cpu_history, "#34d399", "CPU"), (self._ram_history, "#60a5fa", "RAM"), (self._gpu_history, "#f59e0b", "GPU")):
            values = list(history)
            if len(values) > 1:
                step = width / max(1, len(values) - 1)
                points = [(index * step, height - max(0.0, min(100.0, value)) * height / 100) for index, value in enumerate(values)]
                canvas.create_line(*[coordinate for point in points for coordinate in point], fill=color, width=2, smooth=True)
            canvas.create_text(12 + ("CPU", "RAM", "GPU").index(label) * 55, 12, text=label, fill=color, anchor="w")

    def preview_task(self) -> None:
        goal = self.task_goal.get().strip()
        if not goal:
            self._write("NUOVO TASK", ["Inserisci un obiettivo prima di preparare il piano."])
            return
        self._write("NUOVO TASK", ["Preparazione piano in corso…"])
        self._background("task-preview", lambda: self.controller.workflow_preview(goal))

    def _render_task_preview(self, plan: dict[str, Any]) -> None:
        gates = [str(item) for item in plan.get("human_gates", [])]
        artifacts = [str(item) for item in plan.get("artifacts", [])]
        self._write(
            "NUOVO TASK",
            [
                "PIANO: "
                + str(plan.get("workflow_name", plan.get("workflow_id", "workflow"))),
                f"AGENTE: {plan.get('agent_id', 'AUTO')}",
                f"PROVIDER: {plan.get('provider', 'PENDING')}",
                f"MODELLO: {plan.get('model', 'PENDING')}",
                "STRUMENTI: "
                + (", ".join(str(item) for item in plan.get("tools", [])) or "nessuno"),
                "RISULTATO ATTESO: "
                + (", ".join(artifacts) or "artifact verificato"),
                "RISCHIO / HUMAN GATE: " + (", ".join(gates) or "SAFE_AUTO"),
                "ROUTING: "
                + str(plan.get("routing_reason", plan.get("routing_status", "READY"))),
            ],
        )

    def _selected_run_id(self) -> str:
        selected = self.activity_tree.selection()
        return str(selected[0]) if selected else ""

    def stop_selected_workflow(self) -> None:
        run_id = self._selected_run_id()
        if not run_id:
            self.status.set("Seleziona un'attività da fermare")
            return
        self._background("workflow-action", lambda: self.controller.stop_workflow(run_id))

    def resume_selected_workflow(self) -> None:
        run_id = self._selected_run_id()
        if not run_id:
            self.status.set("Seleziona un'attività da riprendere")
            return
        self._background("workflow-action", lambda: self.controller.resume_workflow(run_id))

    def retry_selected_workflow(self) -> None:
        run_id = self._selected_run_id()
        if not run_id:
            self.status.set("Seleziona un'attività da riprovare")
            return
        self._background("workflow-action", lambda: self.controller.retry_workflow(run_id))

    def open_selected_artifact(self) -> None:
        selected = self.artifact_tree.selection()
        if not selected:
            self.status.set("Seleziona un artifact da aprire")
            return
        values = self.artifact_tree.item(selected[0], "values")
        path = Path(str(values[3])).expanduser().resolve() if len(values) > 3 else Path()
        if not path.is_file():
            self.status.set("Artifact non disponibile")
            return
        os.startfile(path)  # type: ignore[attr-defined]

    def choose_supervisor_prompt(self, resume: bool) -> None:
        prompt = filedialog.askopenfilename(parent=self, title="Seleziona prompt Codex", filetypes=(("Prompt testo", "*.txt"), ("Tutti i file", "*.*")))
        if prompt:
            self._background("supervisor-action", lambda: self.controller.supervisor_start(prompt, resume=resume))

    def stop_supervisor(self) -> None:
        self._background("supervisor-action", self.controller.supervisor_stop)

    def recover_supervisor(self) -> None:
        self._background("supervisor-action", self.controller.supervisor_recover)

    def run_diagnostic(self) -> None:
        if self._diagnosing:
            return
        self._diagnosing = True
        self.diagnostic_note.set("Diagnostica in corso…")
        self._write("LOG / DIAGNOSTICA", ["Diagnostica completa in corso…"])
        index = self.TAB_TITLES.index("LOG / DIAGNOSTICA")
        self.navigation.selection_clear(0, "end")
        self.navigation.selection_set(index)
        self.navigation.see(index)
        self._show_page("LOG / DIAGNOSTICA")
        self._background("diagnostic", self.controller.full_diagnostic)

    def run_safe_fix(self) -> None:
        self._write("LOG / DIAGNOSTICA", ["Auto-fix sicuro in corso…", "Sono consentite solo recovery e discovery locali reversibili."])
        self._background("safe-fix", self.controller.safe_auto_fix)

    def open_latest_report(self) -> None:
        path = Path(self._latest_report).expanduser().resolve() if self._latest_report else Path()
        if not path.is_file():
            self.status.set("Esegui prima Diagnostica completa")
            return
        os.startfile(path)  # type: ignore[attr-defined]

    def recover_product(self) -> None:
        self._background("recovery", self.controller.recover_product_runs)

    def _selected_action_id(self) -> str:
        selected = self.action_tree.selection()
        return str(selected[0]) if selected else ""

    def _run_real_action(self, action: Callable[[str], Any]) -> None:
        action_id = self._selected_action_id()
        if not action_id:
            self.status.set("Seleziona prima una REAL action")
            return
        self._background("real-action", lambda: action(action_id))

    def approve_selected_action(self) -> None:
        action_id = self._selected_action_id()
        if not action_id:
            self.status.set("Seleziona prima una REAL action")
            return
        details = self.controller.real_action_details(action_id)
        plan_hash = str(details.get("plan_hash", ""))
        target = str(details.get("target", ""))
        confirmed = messagebox.askyesno(
            "Approva piano congelabile",
            f"Action ID: {action_id}\nTarget: {target}\nPlan hash: {plan_hash}\n\n"
            "Approvi esattamente questo piano?",
            parent=self,
        )
        if not confirmed:
            self.status.set("Approvazione non concessa; nessuna esecuzione")
            return
        self._background(
            "real-action",
            lambda: self.controller.approve_real_action(
                action_id,
                user_confirmation_event="mission-control-explicit-click",
                plan_hash=plan_hash,
            ),
        )

    def reject_selected_action(self) -> None:
        self._run_real_action(self.controller.reject_real_action)

    def freeze_selected_action(self) -> None:
        self._run_real_action(self.controller.freeze_real_action)

    def execute_selected_action(self) -> None:
        self._run_real_action(self.controller.execute_real_action)

    def stop_selected_action(self) -> None:
        self._run_real_action(self.controller.stop_real_action)

    def rollback_selected_action(self) -> None:
        self._run_real_action(self.controller.rollback_real_action)

    def close(self) -> None:
        self._closed = True
        self.after_cancel(self._poll_job)
        if self._refresh_job is not None:
            try:
                self.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
            self._refresh_job = None
        cancel = getattr(self.controller, "cancel_background_operations", None)
        if callable(cancel):
            cancel()
        with self._workers_lock:
            workers = tuple(self._workers)
        for worker in workers:
            worker.join(timeout=0.25)


__all__ = ["MissionControlView"]
