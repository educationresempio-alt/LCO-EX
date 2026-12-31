from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from lco.runtime.coding_agent import (
    CodingAgentAnalysis,
    CodingAgentConfig,
    CodingAgentRunResult,
    CodingAgentRuntime,
)


class DeveloperAgentView(ttk.LabelFrame):
    """Governed developer-agent workspace for one-action coding cycles."""

    def __init__(self, master: tk.Misc, workspace: Path | None = None) -> None:
        super().__init__(master, text="LCO AI · Agente sviluppatore", padding=10)
        self.workspace: tk.StringVar = tk.StringVar(value=str((workspace or Path.cwd()).resolve()))
        self.objective: tk.StringVar = tk.StringVar()
        self.model: tk.StringVar = tk.StringVar(value="")
        self._default_model = "gemma3:12b"
        self.max_steps: tk.IntVar = tk.IntVar(value=4)
        self.retry_limit: tk.IntVar = tk.IntVar(value=2)
        self.budget_minutes: tk.DoubleVar = tk.DoubleVar(value=30.0)
        self.command_timeout: tk.DoubleVar = tk.DoubleVar(value=300.0)
        self.required_tests: tk.StringVar = tk.StringVar(value="pytest -q")
        self.allowed_commands: tk.StringVar = tk.StringVar(
            value="git-status,git-diff,compileall,pytest,ruff,mypy,build"
        )
        self.status: tk.StringVar = tk.StringVar(value="Agente non inizializzato")
        self.phase: tk.StringVar = tk.StringVar(value="ANALYZE")
        self.budget: tk.StringVar = tk.StringVar(value="steps=0/4 · retry=0/2")
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._runtime_agent: CodingAgentRuntime | None = None
        self._analysis: CodingAgentAnalysis | None = None
        self._approved = False
        self._closed = False
        self._build()
        self.after(60, self._poll)

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        fields: tuple[tuple[str, tk.Variable], ...] = (
            ("Workspace", self.workspace),
            ("Obiettivo", self.objective),
            ("Modello AI avanzato", self.model),
            ("Test richiesti", self.required_tests),
            ("Comandi allowlist", self.allowed_commands),
        )
        for row, (label, variable) in enumerate(fields):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(self, textvariable=variable).grid(
                row=row, column=1, sticky="ew", padx=6
            )
        limits = ttk.Frame(self)
        limits.grid(row=0, column=2, rowspan=5, sticky="n")
        ttk.Label(limits, text="Limiti").pack(anchor="w")
        for label, variable in (
            ("Passi max", self.max_steps),
            ("Retry max", self.retry_limit),
            ("Budget min", self.budget_minutes),
            ("Timeout s", self.command_timeout),
        ):
            limit_row = ttk.Frame(limits)
            limit_row.pack(anchor="w", fill="x", pady=1)
            ttk.Label(limit_row, text=label, width=12).pack(side="left")
            ttk.Entry(limit_row, textvariable=variable, width=8).pack(side="left")
        buttons = ttk.Frame(self)
        buttons.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 4))
        for label, command in (
            ("Analizza", self.analyze),
            ("Avvia", self.start),
            ("Pausa", self.pause),
            ("Riprendi", self.resume),
            ("Stop", self.stop),
            ("Approva diff", self.approve_diff),
            ("Rifiuta", self.reject_diff),
            ("Rollback", self.rollback),
        ):
            ttk.Button(buttons, text=label, command=command).pack(side="left", padx=3)
        ttk.Label(self, textvariable=self.status, wraplength=900).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(6, 2)
        )
        ttk.Label(self, textvariable=self.phase).grid(
            row=7, column=0, columnspan=3, sticky="w"
        )
        ttk.Label(self, textvariable=self.budget).grid(
            row=8, column=0, columnspan=3, sticky="w"
        )
        details = ttk.Frame(self)
        details.grid(row=9, column=0, columnspan=3, sticky="nsew")
        details.columnconfigure(0, weight=2)
        details.columnconfigure(1, weight=1)
        self.plan_box = self._text_box(details, "Piano / fase", 0, 0, 24, 92)
        right = ttk.Frame(details)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.rowconfigure(1, weight=1)
        self.files_box = self._list_box(right, "File modificati", 0)
        self.tests_box = self._list_box(right, "Test / comandi", 1)
        self.errors_box = self._text_box(right, "Errori", 2, 0, 7, 42)
        self.diff_box = self._text_box(details, "Diff / osservazione", 0, 2, 24, 92)

    def _text_box(self, master: tk.Misc, label: str, row: int, column: int, height: int, width: int) -> tk.Text:
        frame = ttk.LabelFrame(master, text=label, padding=4)
        frame.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)
        text = tk.Text(frame, height=height, width=width, wrap="word", state="disabled")
        text.pack(fill="both", expand=True)
        return text

    def _list_box(self, master: tk.Misc, label: str, row: int) -> tk.Listbox:
        frame = ttk.LabelFrame(master, text=label, padding=4)
        frame.grid(row=row, column=0, sticky="nsew", pady=4)
        box = tk.Listbox(frame, height=7)
        box.pack(fill="both", expand=True)
        return box

    def _config(self) -> CodingAgentConfig:
        workspace = Path(self.workspace.get().strip() or ".").resolve()
        allowed_commands = tuple(
            item.strip()
            for item in self.allowed_commands.get().split(",")
            if item.strip()
        )
        return CodingAgentConfig(
            workspace=workspace,
            state_dir=workspace / ".lco-state" / "coding-agent",
            model=self.model.get().strip() or self._default_model,
            max_steps=max(1, int(self.max_steps.get())),
            retry_limit=max(0, int(self.retry_limit.get())),
            budget_minutes=max(1.0, float(self.budget_minutes.get())),
            command_timeout_seconds=max(5.0, float(self.command_timeout.get())),
            allowed_commands=allowed_commands,
            allowed_roots=(workspace,),
        )

    def _get_runtime(self) -> CodingAgentRuntime:
        cfg = self._config()
        if (
            self._runtime_agent is None
            or self._runtime_agent.workspace != cfg.workspace
            or self._runtime_agent.config.model != cfg.model
        ):
            self._runtime_agent = CodingAgentRuntime(
                cfg.workspace,
                state_dir=cfg.state_dir,
                model=cfg.model,
                max_steps=cfg.max_steps,
                retry_limit=cfg.retry_limit,
                max_files=cfg.max_files,
                budget_minutes=cfg.budget_minutes,
                command_timeout_seconds=cfg.command_timeout_seconds,
                allowed_commands=cfg.allowed_commands,
            )
        return self._runtime_agent

    def analyze(self) -> None:
        if not self.objective.get().strip():
            messagebox.showerror("Agente sviluppatore", "Inserisci un obiettivo", parent=self)
            return
        threading.Thread(target=self._analyze_worker, daemon=True).start()

    def _analyze_worker(self) -> None:
        try:
            runtime = self._get_runtime()
            self._queue.put(("analysis", runtime.analyze(self.objective.get().strip())))
        except Exception as exc:
            self._queue.put(("error", f"Analisi non disponibile: {exc}"))

    def start(self) -> None:
        if self._analysis is None:
            self.analyze()
            return
        if not self._approved:
            messagebox.showerror(
                "Agente sviluppatore",
                "Approva il diff prima di avviare il ciclo.",
                parent=self,
            )
            return
        threading.Thread(target=self._run_worker, daemon=True).start()

    def _run_worker(self) -> None:
        try:
            runtime = self._get_runtime()
            runtime.start(self.objective.get().strip(), approval_required=True)
            result = runtime.run_until_complete(
                approval=True, max_cycles=int(self.max_steps.get())
            )
            self._queue.put(("run", result))
        except Exception as exc:
            self._queue.put(("error", f"Esecuzione non disponibile: {exc}"))

    def approve_diff(self) -> None:
        if self._analysis is None or self._analysis.plan is None:
            messagebox.showerror(
                "Agente sviluppatore",
                "Analizza prima il piano.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Approva diff",
            "Confermi l'esecuzione del diff proposto nel workspace autorizzato?",
            parent=self,
        ):
            self.status.set("Diff rifiutato dall'utente")
            self._approved = False
            return
        self._approved = True
        self.status.set("Diff approvato: pronto per Avvia")

    def reject_diff(self) -> None:
        self._approved = False
        self.status.set("Diff rifiutato")

    def pause(self) -> None:
        try:
            self._get_runtime().pause()
            self.status.set("Pausa richiesta")
            self.phase.set("PAUSED")
        except Exception as exc:
            messagebox.showerror("Agente sviluppatore", str(exc), parent=self)

    def resume(self) -> None:
        try:
            self._get_runtime().resume()
            self.status.set("Ripresa richiesta")
        except Exception as exc:
            messagebox.showerror("Agente sviluppatore", str(exc), parent=self)

    def stop(self) -> None:
        try:
            self._get_runtime().stop()
            self.status.set("Stop richiesto")
            self.phase.set("BLOCKED")
        except Exception as exc:
            messagebox.showerror("Agente sviluppatore", str(exc), parent=self)

    def rollback(self) -> None:
        try:
            state = self._get_runtime().rollback()
            self.phase.set(state.phase.value)
            self.status.set("Rollback governato completato")
            self.refresh()
        except Exception as exc:
            messagebox.showerror("Agente sviluppatore", str(exc), parent=self)

    def refresh(self) -> None:
        try:
            payload = self._get_runtime().status()
            self._apply_status(payload)
        except Exception as exc:
            self.status.set(f"Stato non disponibile: {exc}")

    def _apply_status(self, payload: dict[str, object]) -> None:
        self.phase.set(str(payload.get("phase", "ANALYZE")))
        budget = payload.get("budget", {})
        if isinstance(budget, dict):
            errors = payload.get("errors", [])
            error_count = len(errors) if isinstance(errors, (list, tuple)) else 0
            self.budget.set(
                "steps={}/{} · retry={}/{} · budget={}m".format(
                    payload.get("step_index", 0),
                    budget.get("max_steps", 0),
                    error_count,
                    budget.get("retry_limit", 0),
                    budget.get("budget_minutes", 0),
                )
            )
        self.status.set(
            " | ".join(
                part
                for part in (
                    f"task={payload.get('task_id', '')}",
                    f"phase={payload.get('phase', '')}",
                    f"objective={str(payload.get('objective', ''))[:100]}",
                )
                if part
            )
        )
        plan = payload.get("last_plan", {})
        if isinstance(plan, dict):
            self._set_text(self.plan_box, json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
        self._set_text(
            self.diff_box,
            json.dumps(
                {
                    "last_observation": payload.get("last_observation", {}),
                    "last_review": payload.get("last_review", {}),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ),
        )
        self.files_box.delete(0, tk.END)
        modified_files = payload.get("modified_files", [])
        if isinstance(modified_files, (list, tuple)):
            for path in modified_files:
                self.files_box.insert(tk.END, str(path))
        self.tests_box.delete(0, tk.END)
        tests = payload.get("tests", [])
        if isinstance(tests, (list, tuple)):
            for item in tests:
                if isinstance(item, dict):
                    self.tests_box.insert(tk.END, str(item.get("description", item.get("command", ""))))
                else:
                    self.tests_box.insert(tk.END, str(item))
        errors = payload.get("errors", [])
        if isinstance(errors, (list, tuple)):
            self._set_text(self.errors_box, "\n".join(str(error) for error in errors) or "Nessun errore")
        else:
            self._set_text(self.errors_box, "Nessun errore")

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def _poll(self) -> None:
        if self._closed:
            return
        try:
            kind, value = self._queue.get_nowait()
        except queue.Empty:
            self.after(60, self._poll)
            return
        if kind == "analysis":
            analysis = value
            if isinstance(analysis, CodingAgentAnalysis):
                self._analysis = analysis
                self._approved = False
                self.phase.set(analysis.plan.phase.value if analysis.plan else "BLOCKED")
                self.status.set(f"Analisi {('PASS' if analysis.valid else 'BLOCCATA')}: {analysis.reason}")
                self._set_text(
                    self.plan_box,
                    json.dumps(analysis.as_dict(), ensure_ascii=False, indent=2, sort_keys=True),
                )
                self.files_box.delete(0, tk.END)
                for item in analysis.repo_map.files:
                    self.files_box.insert(tk.END, item.path)
                self.tests_box.delete(0, tk.END)
                for citation in analysis.repo_map.search_terms:
                    self.tests_box.insert(tk.END, citation)
                self._set_text(self.errors_box, "\n".join(analysis.risks) or "Nessun rischio rilevato")
        elif kind == "run":
            result = value
            if isinstance(result, tuple):
                self.status.set(f"Ciclo completato: {len(result)} iterazioni")
                if result:
                    self._apply_result(result[-1])
        elif kind == "error":
            self.status.set(str(value))
        self.after(60, self._poll)

    def _apply_result(self, result: CodingAgentRunResult) -> None:
        self.phase.set(result.status.value)
        self.status.set(f"Ciclo completato: {result.status.value}")
        self._set_text(
            self.diff_box,
            json.dumps(result.as_dict(), ensure_ascii=False, indent=2, sort_keys=True),
        )
        state = result.state.snapshot()
        errors = state.get("errors", [])
        self.budget.set(
            "steps={}/{} · retry={}/{} · budget={}m".format(
                state.get("step_index", 0),
                state.get("max_steps", 0),
                len(errors) if isinstance(errors, (list, tuple)) else 0,
                state.get("retry_limit", 0),
                state.get("budget_minutes", 0),
            )
        )
        self.files_box.delete(0, tk.END)
        modified_files = state.get("modified_files", [])
        if isinstance(modified_files, (list, tuple)):
            for path in modified_files:
                self.files_box.insert(tk.END, str(path))
        self.tests_box.delete(0, tk.END)
        tests = state.get("tests", [])
        if isinstance(tests, (list, tuple)):
            for item in tests:
                if isinstance(item, dict):
                    self.tests_box.insert(tk.END, str(item.get("description", item.get("command", ""))))
                else:
                    self.tests_box.insert(tk.END, str(item))
        if isinstance(errors, (list, tuple)):
            self._set_text(self.errors_box, "\n".join(str(error) for error in errors) or "Nessun errore")
        else:
            self._set_text(self.errors_box, "Nessun errore")

    def destroy(self) -> None:
        self._closed = True
        super().destroy()
